from conftest import as_parent, dev_headers, enroll_device, login, make_child, new_code

from ogk.server.models import Device

ALPHABET = set("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")


def _setup(client):
    csrf = login(client)
    return csrf, make_child(client, csrf)


def test_code_format(client):
    csrf, cid = _setup(client)
    code = new_code(client, csrf, cid)
    assert len(code) == 8 and set(code) <= ALPHABET


def test_enroll_happy_path(client):
    csrf, cid = _setup(client)
    t = enroll_device(client, csrf, cid)
    assert t["child_id"] == cid and t["expires_in"] == 900
    me = client.get("/devices/me", headers=dev_headers(t)).json()
    assert me == {"id": t["device_id"], "child_id": cid, "child_name": "Bé An", "parent_email": "ba@example.com"}


def test_code_normalized(client):
    csrf, cid = _setup(client)
    code = new_code(client, csrf, cid)
    assert client.post("/enroll", json={"code": f"  {code.lower()} ", "fingerprint": "PC"}).status_code == 201


def test_code_single_use(client):
    csrf, cid = _setup(client)
    code = new_code(client, csrf, cid)
    assert client.post("/enroll", json={"code": code, "fingerprint": "PC"}).status_code == 201
    assert client.post("/enroll", json={"code": code, "fingerprint": "PC"}).status_code == 400


def test_code_expires_after_10_min(client, frozen_clock):
    csrf, cid = _setup(client)
    code = new_code(client, csrf, cid)
    frozen_clock.advance(minutes=10, seconds=1)
    assert client.post("/enroll", json={"code": code, "fingerprint": "PC"}).status_code == 400


def test_access_token_expires_15_min(client, frozen_clock):
    csrf, cid = _setup(client)
    t = enroll_device(client, csrf, cid)
    frozen_clock.advance(minutes=14, seconds=59)
    assert client.get("/devices/me", headers=dev_headers(t)).status_code == 200
    frozen_clock.advance(seconds=2)
    assert client.get("/devices/me", headers=dev_headers(t)).status_code == 401


def test_bad_bearer_rejected(client):
    assert client.get("/devices/me").status_code == 401
    assert client.get("/devices/me", headers={"Authorization": "Bearer abc"}).status_code == 401


def test_refresh_rotates(client):
    csrf, cid = _setup(client)
    t = enroll_device(client, csrf, cid)
    r = client.post("/token/refresh", json={"device_id": t["device_id"], "refresh_token": t["refresh_token"]})
    assert r.status_code == 200
    assert client.get("/devices/me", headers=dev_headers(r.json())).status_code == 200
    again = client.post("/token/refresh", json={"device_id": t["device_id"], "refresh_token": t["refresh_token"]})
    assert again.status_code == 401


def test_revoke_blocks_immediately(client):
    csrf, cid = _setup(client)
    t = enroll_device(client, csrf, cid)
    assert client.delete(f"/devices/{t['device_id']}", headers={"X-CSRF-Token": csrf}).status_code == 204
    assert client.get("/devices/me", headers=dev_headers(t)).status_code == 401
    r = client.post("/token/refresh", json={"device_id": t["device_id"], "refresh_token": t["refresh_token"]})
    assert r.status_code == 403  # gỡ thật → 403 (khác token sai → 401)


def test_revoke_idor(client):
    csrf, cid = _setup(client)
    t = enroll_device(client, csrf, cid)
    csrf_b = as_parent(client, "b@example.com")
    assert client.delete(f"/devices/{t['device_id']}", headers={"X-CSRF-Token": csrf_b}).status_code == 404
    assert client.get("/devices/me", headers=dev_headers(t)).status_code == 200


def test_enroll_code_idor(client):
    csrf, cid = _setup(client)
    new_code(client, csrf, cid)  # chủ sở hữu tạo được
    csrf_b = as_parent(client, "b@example.com")
    assert client.post(f"/children/{cid}/enroll-codes", headers={"X-CSRF-Token": csrf_b}).status_code == 404


def test_enroll_rate_limit(client):
    codes = [client.post("/enroll", json={"code": "AAAAAAAA", "fingerprint": "PC"}).status_code for _ in range(11)]
    assert codes[:10] == [400] * 10 and codes[10] == 429


def test_secrets_not_stored_plain(app, client):
    csrf, cid = _setup(client)
    t = enroll_device(client, csrf, cid, fingerprint="PC-SECRET")
    with app.state.sessionmaker() as s:
        d = s.get(Device, t["device_id"])
        assert d.refresh_hash != t["refresh_token"] and len(d.refresh_hash) == 64
        assert d.fingerprint_hash != "PC-SECRET" and len(d.fingerprint_hash) == 64


def test_enroll_is_audited(client):
    csrf, cid = _setup(client)
    enroll_device(client, csrf, cid)
    actions = [e["action"] for e in client.get(f"/children/{cid}/audit").json()]
    assert "device_enrolled" in actions and "enroll_code_created" in actions
