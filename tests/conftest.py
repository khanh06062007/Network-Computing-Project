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
        db_url=f"sqlite:///{tmp_path / 'test.db'}",
        jwt_secret="t" * 32,
        signing_key_path=str(key_path),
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
