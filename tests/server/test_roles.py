import pytest
from conftest import PASSWORD, as_parent, dev_headers, enroll_device, login, make_child

from ogk.common.policy import default_policy_body
from ogk.server.models import Parent
from scripts.create_admin import create_admin


def test_child_access_and_child_view_permissions(client):
    csrf = login(client)
    cid1 = make_child(client, csrf, name="Bé An")
    cid2 = make_child(client, csrf, name="Bé Bình")
    dev1 = enroll_device(client, csrf, cid1)

    assert client.post(f"/children/{cid1}/child-access", json={"password": "12345"},
                       headers={"X-CSRF-Token": csrf}).status_code == 422
    assert client.post(f"/children/{cid1}/child-access", json={"password": "matkhau-tre"}).status_code == 403
    r_set = client.post(f"/children/{cid1}/child-access", json={"password": "matkhau-tre"},
                        headers={"X-CSRF-Token": csrf})
    assert r_set.status_code == 200 and r_set.json() == {"child_id": cid1, "enabled": True}

    csrf_b = as_parent(client, "b@example.com")
    assert client.post(f"/children/{cid1}/child-access", json={"password": "matkhau-tre"},
                       headers={"X-CSRF-Token": csrf_b}).status_code == 404

    client.cookies.clear()
    assert client.post("/auth/child-login", json={"child_id": cid2, "password": "matkhau-tre"}).status_code == 401
    assert client.post("/auth/child-login", json={"child_id": cid1, "password": "sai-roi"}).status_code == 401

    r_login = client.post("/auth/child-login", json={"child_id": cid1, "password": "matkhau-tre"})
    assert r_login.status_code == 200
    body = r_login.json()
    assert body["role"] == "child-view" and body["child_id"] == cid1 and body["csrf_token"]
    child_csrf = body["csrf_token"]

    me = client.get("/auth/me").json()
    assert me == {"id": cid1, "child_id": cid1, "email": None, "role": "child-view", "csrf_token": child_csrf}

    # Được đọc report, audit, requests của chính mình
    assert client.get(f"/children/{cid1}/report").status_code == 200
    assert client.get(f"/children/{cid1}/audit").status_code == 200
    assert client.get(f"/children/{cid1}/requests").status_code == 200
    assert "child_login" in [a["action"] for a in client.get(f"/children/{cid1}/audit").json()]

    # Không được đọc của trẻ khác
    assert client.get(f"/children/{cid2}/report").status_code == 403
    assert client.get(f"/children/{cid2}/audit").status_code == 403
    assert client.get(f"/children/{cid2}/requests").status_code == 403

    # Mọi route khác của phụ huynh hoặc admin đều 403
    assert client.get("/children").status_code == 403
    assert client.get(f"/children/{cid1}").status_code == 403
    assert client.get(f"/children/{cid1}/policy").status_code == 403
    assert client.post("/children", json={"name": "X", "birth_year": 2018},
                       headers={"X-CSRF-Token": child_csrf}).status_code == 403
    assert client.put(f"/children/{cid1}/policy", json=default_policy_body().model_dump(),
                      headers={"X-CSRF-Token": child_csrf}).status_code == 403
    assert client.delete(f"/children/{cid1}/data", headers={"X-CSRF-Token": child_csrf}).status_code == 403
    assert client.post(f"/devices/{dev1['device_id']}/commands", json={"kind": "lock"},
                       headers={"X-CSRF-Token": child_csrf}).status_code == 403
    assert client.get("/admin/stats").status_code == 403

    assert client.post("/auth/logout", headers={"X-CSRF-Token": child_csrf}).status_code == 204
    assert client.get("/auth/me").status_code == 401


def test_child_login_rate_limit(client):
    codes = [client.post("/auth/child-login", json={"child_id": 999, "password": "abc"}).status_code
             for _ in range(21)]
    assert codes[:20] == [401] * 20 and codes[20] == 429


def test_admin_create_stats_and_isolation(app, settings, client):
    with pytest.raises(ValueError):
        create_admin(settings.db_url, "admin@example.com", "short")

    csrf = login(client, email="parent1@example.com")
    cid = make_child(client, csrf)
    dev = enroll_device(client, csrf, cid)
    client.post("/events", json={"events": [{
        "event_id": "11111111-1111-1111-1111-111111111111",
        "ts": "2026-11-25T08:00:00+07:00",
        "type": "app_stop",
        "subject": "notepad.exe",
        "duration_sec": 60,
    }]}, headers=dev_headers(dev))

    # Phụ huynh thường không vào được /admin/stats
    assert client.get("/admin/stats").status_code == 403

    admin_id = create_admin(settings.db_url, "Admin@Example.com", "admin-pass-123")
    with app.state.sessionmaker() as s:
        assert s.get(Parent, admin_id).role == "admin"

    # Gọi lại create_admin trên tài khoản đã tồn tại vẫn nâng quyền an toàn
    client.post("/auth/register", json={"email": "promote@example.com", "password": PASSWORD})
    promoted_id = create_admin(settings.db_url, "promote@example.com", "admin-pass-456")
    with app.state.sessionmaker() as s:
        assert s.get(Parent, promoted_id).role == "admin"

    client.cookies.clear()
    r = client.post("/auth/login", json={"email": "admin@example.com", "password": "admin-pass-123"})
    assert r.status_code == 200
    admin_csrf = r.json()["csrf_token"]

    me = client.get("/auth/me").json()
    assert me == {"id": admin_id, "email": "admin@example.com", "role": "admin", "csrf_token": admin_csrf}

    stats = client.get("/admin/stats").json()
    assert stats == {"parents": 1, "children": 1, "devices": 1, "events": 1}

    # Admin không được đọc dữ liệu trẻ hay sửa chính sách
    assert client.get("/children").status_code == 403
    assert client.get(f"/children/{cid}/report").status_code == 403
    assert client.get(f"/children/{cid}/audit").status_code == 403
    assert client.put(f"/children/{cid}/policy", json=default_policy_body().model_dump(),
                      headers={"X-CSRF-Token": admin_csrf}).status_code == 403

    assert client.post("/auth/logout", headers={"X-CSRF-Token": admin_csrf}).status_code == 204


def test_create_admin_cli(settings, monkeypatch):
    from scripts import create_admin as ca_mod

    monkeypatch.setattr("sys.argv", [
        "create_admin.py",
        "--email", "cli-admin@example.com",
        "--password", "cli-admin-pass-1",
        "--db-url", settings.db_url,
    ])
    ca_mod.main()


def test_child_view_audit_omits_ip_while_parent_keeps_ip(client):
    csrf = login(client)
    cid = make_child(client, csrf)
    assert client.post(f"/children/{cid}/child-access", json={"password": "matkhau-tre"},
                       headers={"X-CSRF-Token": csrf}).status_code == 200

    parent_entries = client.get(f"/children/{cid}/audit").json()
    assert len(parent_entries) >= 1 and all("ip" in e for e in parent_entries)

    client.cookies.clear()
    assert client.post("/auth/child-login", json={"child_id": cid, "password": "matkhau-tre"}).status_code == 200
    child_entries = client.get(f"/children/{cid}/audit").json()
    assert len(child_entries) >= 1 and all("ip" not in e for e in child_entries)


def test_child_access_reset_revokes_existing_child_view_sessions(app, client):
    from fastapi.testclient import TestClient

    csrf = login(client)
    cid = make_child(client, csrf)
    assert client.post(f"/children/{cid}/child-access", json={"password": "matkhau-1"},
                       headers={"X-CSRF-Token": csrf}).status_code == 200

    child_client = TestClient(app, base_url="https://testserver")
    assert child_client.post("/auth/child-login", json={"child_id": cid, "password": "matkhau-1"}).status_code == 200
    assert child_client.get("/auth/me").status_code == 200

    assert client.post(f"/children/{cid}/child-access", json={"password": "matkhau-2"},
                       headers={"X-CSRF-Token": csrf}).status_code == 200
    assert child_client.get("/auth/me").status_code == 401
    assert client.get("/auth/me").status_code == 200

