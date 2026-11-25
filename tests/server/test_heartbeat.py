from conftest import as_parent, dev_headers, enroll_device, login, make_child

from ogk.common.policy import default_policy_body
from ogk.server.models import Device

HB = {"policy_version": 1, "quota_used_sec": 0, "status": "active"}


def _setup(client):
    csrf = login(client)
    cid = make_child(client, csrf)
    return csrf, cid, enroll_device(client, csrf, cid)


def test_heartbeat_reports_latest_version(client):
    csrf, cid, t = _setup(client)
    assert client.post("/heartbeat", json=HB, headers=dev_headers(t)).json()["policy_version"] == 1
    client.put(f"/children/{cid}/policy", json=default_policy_body().model_dump(), headers={"X-CSRF-Token": csrf})
    r = client.post("/heartbeat", json=HB, headers=dev_headers(t)).json()
    assert r["policy_version"] == 2 and "server_time" in r


def test_command_delivered_once(client):
    csrf, _, t = _setup(client)
    r = client.post(f"/devices/{t['device_id']}/commands", json={"kind": "add_time", "arg": 15},
                    headers={"X-CSRF-Token": csrf})
    assert r.status_code == 201
    cmds = client.post("/heartbeat", json=HB, headers=dev_headers(t)).json()["commands"]
    assert cmds == [{"id": r.json()["id"], "kind": "add_time", "arg": 15}]
    assert client.post("/heartbeat", json=HB, headers=dev_headers(t)).json()["commands"] == []


def test_commands_in_order(client):
    csrf, _, t = _setup(client)
    for kind in ("lock", "unlock"):
        client.post(f"/devices/{t['device_id']}/commands", json={"kind": kind}, headers={"X-CSRF-Token": csrf})
    kinds = [c["kind"] for c in client.post("/heartbeat", json=HB, headers=dev_headers(t)).json()["commands"]]
    assert kinds == ["lock", "unlock"]


def test_add_time_arg_validation(client):
    csrf, _, t = _setup(client)
    url, h = f"/devices/{t['device_id']}/commands", {"X-CSRF-Token": csrf}
    assert client.post(url, json={"kind": "add_time", "arg": 0}, headers=h).status_code == 422
    assert client.post(url, json={"kind": "add_time", "arg": 241}, headers=h).status_code == 422
    assert client.post(url, json={"kind": "lock", "arg": 5}, headers=h).status_code == 422
    assert client.post(url, json={"kind": "shutdown"}, headers=h).status_code == 422


def test_command_idor(client):
    csrf, _, t = _setup(client)
    own = client.post(f"/devices/{t['device_id']}/commands", json={"kind": "lock"}, headers={"X-CSRF-Token": csrf})
    assert own.status_code == 201
    csrf_b = as_parent(client, "b@example.com")
    r = client.post(f"/devices/{t['device_id']}/commands", json={"kind": "lock"}, headers={"X-CSRF-Token": csrf_b})
    assert r.status_code == 404


def test_command_is_audited(client):
    csrf, cid, t = _setup(client)
    client.post(f"/devices/{t['device_id']}/commands", json={"kind": "lock"}, headers={"X-CSRF-Token": csrf})
    assert "command_lock" in [e["action"] for e in client.get(f"/children/{cid}/audit").json()]


def test_heartbeat_updates_device_state(app, client):
    _, _, t = _setup(client)
    client.post("/heartbeat", json={**HB, "quota_used_sec": 1200}, headers=dev_headers(t))
    with app.state.sessionmaker() as s:
        d = s.get(Device, t["device_id"])
        assert d.quota_used_sec == 1200 and d.policy_version == 1


def test_heartbeat_rejects_bad_status(client):
    _, _, t = _setup(client)
    assert client.post("/heartbeat", json={**HB, "status": "hacked"}, headers=dev_headers(t)).status_code == 422
    assert client.post("/heartbeat", json={**HB, "quota_used_sec": -1}, headers=dev_headers(t)).status_code == 422
