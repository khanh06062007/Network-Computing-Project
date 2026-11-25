from pathlib import Path

from cryptography.hazmat.primitives.serialization import load_pem_private_key
from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker

from ogk.server import models  # noqa: F401  (đăng ký bảng vào Base.metadata)
from ogk.server.config import Settings
from ogk.server.db import Base, make_engine


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="OGK Server")
    engine = make_engine(settings.db_url)
    Base.metadata.create_all(engine)
    app.state.settings = settings
    app.state.sessionmaker = sessionmaker(engine, expire_on_commit=False)
    app.state.signing_key = load_pem_private_key(Path(settings.signing_key_path).read_bytes(), None)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app


def make_app() -> FastAPI:
    return create_app(Settings())
