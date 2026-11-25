from conftest import PASSWORD, login

from ogk.server.models import Parent


def test_password_too_short(client):
    r = client.post("/auth/register", json={"email": "a@example.com", "password": "123456789"})
    assert r.status_code == 422


def test_email_case_insensitive(client):
    assert client.post("/auth/register", json={"email": "A@x.com", "password": PASSWORD}).status_code == 201
    assert client.post("/auth/register", json={"email": "a@x.com", "password": PASSWORD}).status_code == 409
    assert client.post("/auth/login", json={"email": "A@X.COM", "password": PASSWORD}).status_code == 200


def test_login_cookie_flags(client):
    client.post("/auth/register", json={"email": "a@x.com", "password": PASSWORD})
    r = client.post("/auth/login", json={"email": "a@x.com", "password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    for flag in ("ogk_session=", "httponly", "secure", "samesite=lax", "max-age=43200"):
        assert flag in cookie
    assert r.json()["csrf_token"]


def test_lockout_after_5_failures(client, frozen_clock):
    client.post("/auth/register", json={"email": "a@x.com", "password": PASSWORD})
    for _ in range(5):
        assert client.post("/auth/login", json={"email": "a@x.com", "password": "sai-mat-khau-1"}).status_code == 401
    assert client.post("/auth/login", json={"email": "a@x.com", "password": PASSWORD}).status_code == 423
    frozen_clock.advance(minutes=15, seconds=1)
    assert client.post("/auth/login", json={"email": "a@x.com", "password": PASSWORD}).status_code == 200


def test_rate_limit_login(client):
    codes = [client.post("/auth/login", json={"email": "x@x.com", "password": "khong-ton-tai"}).status_code
             for _ in range(21)]
    assert codes[:20] == [401] * 20
    assert codes[20] == 429


def test_logout_kills_server_session(client):
    csrf = login(client)
    old = client.cookies.get("ogk_session")
    assert client.post("/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 204
    assert old
    client.cookies.clear()
    assert client.get("/auth/me", headers={"Cookie": f"ogk_session={old}"}).status_code == 401


def test_write_without_csrf_forbidden(client):
    login(client)
    assert client.post("/auth/logout").status_code == 403
    assert client.post("/auth/logout", headers={"X-CSRF-Token": "sai"}).status_code == 403


def test_session_expires_after_12h(client, frozen_clock):
    login(client)
    assert client.get("/auth/me").status_code == 200
    frozen_clock.advance(hours=12, seconds=1)
    assert client.get("/auth/me").status_code == 401


def test_password_stored_as_argon2id(app, client):
    login(client)
    with app.state.sessionmaker() as s:
        assert s.query(Parent).one().password_hash.startswith("$argon2id$")
