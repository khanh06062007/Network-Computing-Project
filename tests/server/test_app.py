import pytest
from pydantic import ValidationError
from sqlalchemy import text

from ogk.server.config import Settings


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_sqlite_wal(app):
    with app.state.sessionmaker() as s:
        assert s.execute(text("PRAGMA journal_mode")).scalar() == "wal"


def test_short_jwt_secret_rejected(tmp_path):
    with pytest.raises(ValidationError):
        Settings(db_url=f"sqlite:///{tmp_path}/x.db", jwt_secret="short")


def test_old_db_missing_column_is_migrated(settings):
    import sqlite3

    from conftest import dev_headers, enroll_device, login, make_child
    from fastapi.testclient import TestClient

    from ogk.server.main import create_app
    app = create_app(settings)
    client = TestClient(app, base_url="https://testserver")
    csrf = login(client)
    dev = enroll_device(client, csrf, make_child(client, csrf))
    app.state.sessionmaker.kw["bind"].dispose()
    with sqlite3.connect(settings.db_url.removeprefix("sqlite:///")) as c:  # giả lập DB phiên bản cũ
        c.execute("ALTER TABLE devices DROP COLUMN last_status")

    client = TestClient(create_app(settings), base_url="https://testserver")
    r = client.post("/heartbeat", json={"policy_version": 1, "quota_used_sec": 0, "status": "paused"},
                    headers=dev_headers(dev))
    assert r.status_code == 200, r.text
