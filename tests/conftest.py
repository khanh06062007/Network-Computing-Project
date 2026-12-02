from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from ogk.server import clock
from ogk.server.config import Settings
from ogk.server.main import create_app


@pytest.fixture
def settings(tmp_path):
    key_path = tmp_path / "signing.pem"
    key_path.write_bytes(
        Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return Settings(
        _env_file=None,  # không đọc .env của máy đang chạy test (vd. OGK_COOKIE_SECURE=false)
        db_url=f"sqlite:///{tmp_path / 'test.db'}",
        jwt_secret="t" * 32,
        signing_key_path=str(key_path),
        data_key="dGVzdC1rZXktMzItYnl0ZXMtZm9yLW9nay10ZXN0cyE=",  # khóa thử cố định, 32 byte
    )


@pytest.fixture
def app(settings):
    return create_app(settings)


@pytest.fixture
def client(app):
    return TestClient(app, base_url="https://testserver")


PASSWORD = "matkhau-du-dai"


def login(client, email="ba@example.com", password=PASSWORD) -> str:
    """Đăng ký (nếu chưa có) + đăng nhập; trả CSRF token. Cookie phiên nằm trong client."""
    client.post("/auth/register", json={"email": email, "password": password})
    r = client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["csrf_token"]


def as_parent(client, email) -> str:
    """Bỏ phiên hiện tại, đăng nhập bằng phụ huynh khác; trả CSRF."""
    client.cookies.clear()
    return login(client, email=email)


def make_child(client, csrf, name="Bé An", birth_year=2017) -> int:
    r = client.post("/children", json={"name": name, "birth_year": birth_year}, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def new_code(client, csrf, child_id) -> str:
    r = client.post(f"/children/{child_id}/enroll-codes", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 201, r.text
    return r.json()["code"]


def enroll_device(client, csrf, child_id, fingerprint="PC-1") -> dict:
    r = client.post("/enroll", json={"code": new_code(client, csrf, child_id), "fingerprint": fingerprint})
    assert r.status_code == 201, r.text
    return r.json()


def dev_headers(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


class FrozenClock:
    def __init__(self):
        self.value = datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.value

    def advance(self, **kw):
        self.value += timedelta(**kw)


@pytest.fixture
def frozen_clock(monkeypatch):
    fc = FrozenClock()
    monkeypatch.setattr(clock, "now", fc)
    return fc
