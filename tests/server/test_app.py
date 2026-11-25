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
