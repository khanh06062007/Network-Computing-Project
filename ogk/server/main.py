from pathlib import Path

from cryptography.hazmat.primitives.serialization import load_pem_private_key
from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker

from ogk.server import models  # noqa: F401  (đăng ký bảng vào Base.metadata)
from ogk.server import routes_auth, routes_children, routes_devices, routes_events, routes_policy
from ogk.server.config import Settings
from ogk.server.db import Base, make_engine
from ogk.server.ratelimit import RateLimiter


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="OGK Server")
    engine = make_engine(settings.db_url)
    Base.metadata.create_all(engine)
    app.state.settings = settings
    app.state.sessionmaker = sessionmaker(engine, expire_on_commit=False)
    app.state.signing_key = load_pem_private_key(Path(settings.signing_key_path).read_bytes(), None)
    app.state.login_limiter = RateLimiter(20, 60)
    app.state.enroll_limiter = RateLimiter(10, 60)
    app.include_router(routes_auth.router)
    app.include_router(routes_children.router)
    app.include_router(routes_devices.router)
    app.include_router(routes_policy.router)
    app.include_router(routes_events.router)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app


def make_app() -> FastAPI:
    return create_app(Settings())
