import pytest
from conftest import dev_headers, enroll_device, login, make_child
from starlette.websockets import WebSocketDisconnect

from ogk.server.models import Command


def _setup(client):
    csrf = login(client)
    cid = make_child(client, csrf)
    dev = enroll_device(client, csrf, cid)
    return csrf, cid, dev


def test_ws_delivers_queued_and_live_commands(app, client):
    csrf, _, dev = _setup(client)
    r1 = client.post(f"/devices/{dev['device_id']}/commands", json={"kind": "lock"},
                     headers={"X-CSRF-Token": csrf})
    assert r1.status_code == 201

    with client.websocket_connect("/ws/device", headers=dev_headers(dev)) as ws:
        msg1 = ws.receive_json()
        assert msg1 == {"type": "command", "id": r1.json()["id"], "kind": "lock", "arg": 0}

        r2 = client.post(f"/devices/{dev['device_id']}/commands", json={"kind": "add_time", "arg": 15},
                         headers={"X-CSRF-Token": csrf})
        assert r2.status_code == 201
        msg2 = ws.receive_json()
        assert msg2 == {"type": "command", "id": r2.json()["id"], "kind": "add_time", "arg": 15}

    with app.state.sessionmaker() as s:
        assert s.get(Command, r1.json()["id"]).delivered_at is not None
        assert s.get(Command, r2.json()["id"]).delivered_at is not None

    hb = client.post("/heartbeat", json={"policy_version": 1, "quota_used_sec": 0, "status": "active"},
                     headers=dev_headers(dev)).json()
    assert hb["commands"] == []


def test_ws_query_token_auth(client):
    csrf, _, dev = _setup(client)
    r = client.post(f"/devices/{dev['device_id']}/commands", json={"kind": "unlock"},
                    headers={"X-CSRF-Token": csrf})
    with client.websocket_connect(f"/ws/device?token={dev['access_token']}") as ws:
        assert ws.receive_json() == {"type": "command", "id": r.json()["id"], "kind": "unlock", "arg": 0}


def test_ws_rejects_bad_expired_and_revoked(client, frozen_clock):
    csrf, _, dev = _setup(client)

    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/device"):
            pass
    assert exc.value.code == 1008

    with pytest.raises(WebSocketDisconnect) as exc2:
        with client.websocket_connect("/ws/device?token=not-a-jwt"):
            pass
    assert exc2.value.code == 1008

    client.delete(f"/devices/{dev['device_id']}", headers={"X-CSRF-Token": csrf})
    with pytest.raises(WebSocketDisconnect) as exc3:
        with client.websocket_connect("/ws/device", headers=dev_headers(dev)):
            pass
    assert exc3.value.code == 1008

    dev2 = enroll_device(client, csrf, make_child(client, csrf, name="Bé 2"), fingerprint="PC-2")
    frozen_clock.advance(minutes=16)
    with pytest.raises(WebSocketDisconnect) as exc4:
        with client.websocket_connect("/ws/device", headers=dev_headers(dev2)):
            pass
    assert exc4.value.code == 1008


def test_atomic_command_claim_prevents_double_delivery(client, monkeypatch):
    from ogk.server import routes_devices, routes_ws

    csrf, _, dev = _setup(client)
    hb_body = {"policy_version": 1, "quota_used_sec": 0, "status": "active"}

    # Tranh chấp giữa hai heartbeat đồng thời: chỉ một lần giao lệnh
    client.post(f"/devices/{dev['device_id']}/commands", json={"kind": "lock"},
                headers={"X-CSRF-Token": csrf})
    real_dev_select = routes_devices.select
    inner_cmds = []

    def raced_dev_select(*args, **kwargs):
        q = real_dev_select(*args, **kwargs)
        if not inner_cmds and args and args[0] is Command:
            inner_cmds.append(None)
            inner_cmds[0] = client.post("/heartbeat", json=hb_body, headers=dev_headers(dev)).json()["commands"]
        return q

    monkeypatch.setattr(routes_devices, "select", raced_dev_select)
    outer_cmds = client.post("/heartbeat", json=hb_body, headers=dev_headers(dev)).json()["commands"]
    monkeypatch.undo()
    assert sorted([len(outer_cmds), len(inner_cmds[0])]) == [0, 1]

    # Tranh chấp giữa WebSocket và heartbeat: nếu heartbeat đã giành lệnh sau SELECT thì WS không gửi nữa
    r_claimed = client.post(f"/devices/{dev['device_id']}/commands", json={"kind": "unlock"},
                            headers={"X-CSRF-Token": csrf}).json()["id"]
    real_ws_select = routes_ws.select
    ws_raced = []

    def raced_ws_select(*args, **kwargs):
        q = real_ws_select(*args, **kwargs)
        if not ws_raced and args and args[0] is Command:
            ws_raced.append(1)
            claimed = client.post("/heartbeat", json=hb_body, headers=dev_headers(dev)).json()["commands"]
            assert [c["id"] for c in claimed] == [r_claimed]
        return q

    monkeypatch.setattr(routes_ws, "select", raced_ws_select)
    with client.websocket_connect("/ws/device", headers=dev_headers(dev)) as ws:
        r_live = client.post(f"/devices/{dev['device_id']}/commands", json={"kind": "add_time", "arg": 5},
                             headers={"X-CSRF-Token": csrf}).json()["id"]
        msg = ws.receive_json()
        assert msg == {"type": "command", "id": r_live, "kind": "add_time", "arg": 5}

