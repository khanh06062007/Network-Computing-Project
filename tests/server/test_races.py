"""Tái hiện race bằng cách chèn một request lồng vào giữa bước đọc và bước ghi của request ngoài."""
from conftest import PASSWORD, login, make_child, new_code

from ogk.server import routes_auth, routes_devices
from ogk.server.models import Device


def test_parallel_wrong_logins_still_lock(client, monkeypatch):
    client.post("/auth/register", json={"email": "a@x.com", "password": PASSWORD})
    real_verify, fired = routes_auth.verify_password, []

    def verify(pw, hashed):
        if not fired:  # trong lúc request ngoài đang băm, 4 request sai khác chạy xong
            fired.append(1)
            for _ in range(4):
                client.post("/auth/login", json={"email": "a@x.com", "password": "sai-mat-khau-1"})
        return real_verify(pw, hashed)

    monkeypatch.setattr(routes_auth, "verify_password", verify)
    assert client.post("/auth/login", json={"email": "a@x.com", "password": "sai-mat-khau-1"}).status_code == 401
    assert client.post("/auth/login", json={"email": "a@x.com", "password": PASSWORD}).status_code == 423


def test_unknown_email_still_runs_argon2(client, monkeypatch):
    calls = []
    real_verify = routes_auth.verify_password
    monkeypatch.setattr(routes_auth, "verify_password", lambda pw, h: calls.append(1) or real_verify(pw, h))
    assert client.post("/auth/login", json={"email": "khong@x.com", "password": "abcdefghijk"}).status_code == 401
    assert calls == [1]


def test_parallel_enroll_same_code_pairs_one_device(app, client, monkeypatch):
    csrf = login(client)
    cid = make_child(client, csrf)
    code = new_code(client, csrf, cid)
    real_token, fired = routes_devices.new_token, []

    def token(*a):
        if not fired:
            fired.append(1)
            client.post("/enroll", json={"code": code, "fingerprint": "PC-2"})
        return real_token(*a)

    monkeypatch.setattr(routes_devices, "new_token", token)
    client.post("/enroll", json={"code": code, "fingerprint": "PC-1"})
    with app.state.sessionmaker() as s:
        assert s.query(Device).filter_by(child_id=cid).count() == 1


def test_parallel_refresh_same_token_one_wins(client, monkeypatch):
    csrf = login(client)
    cid = make_child(client, csrf)
    code = new_code(client, csrf, cid)
    t = client.post("/enroll", json={"code": code, "fingerprint": "PC"}).json()
    body = {"device_id": t["device_id"], "refresh_token": t["refresh_token"]}
    real_token, inner = routes_devices.new_token, []

    def token(*a):
        if not inner:
            inner.append(None)
            inner[0] = client.post("/token/refresh", json=body).status_code
        return real_token(*a)

    monkeypatch.setattr(routes_devices, "new_token", token)
    outer = client.post("/token/refresh", json=body).status_code
    assert sorted([outer, inner[0]]) == [200, 401]
