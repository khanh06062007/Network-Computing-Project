import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from cryptography.hazmat.primitives.serialization import load_pem_private_key
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine, text
from sqlalchemy.orm import sessionmaker

from ogk.server import models  # noqa: F401  (đăng ký bảng vào Base.metadata)
from ogk.server import (clock, crypto, retention, routes_admin, routes_auth, routes_children, routes_devices,
                        routes_events, routes_policy, routes_reports, routes_requests, routes_ws, web)
from ogk.server.config import Settings
from ogk.server.db import Base, add_missing_columns, make_engine
from ogk.server.ratelimit import RateLimiter

_PURGE_INTERVAL_SEC = 86400
log = logging.getLogger(__name__)


def _has_ciphertext(engine: Engine) -> bool:
    """DB đã có giá trị mã hóa "v1:" ở bất kỳ cột EncryptedText nào chưa."""
    with engine.connect() as c:
        for t in Base.metadata.sorted_tables:
            for col in t.columns:
                if isinstance(col.type, crypto.EncryptedText) and c.execute(
                        text(f'SELECT 1 FROM "{t.name}" WHERE "{col.name}" LIKE :p LIMIT 1'), {"p": "v1:%"}).first():
                    return True
    return False


def create_app(settings: Settings) -> FastAPI:
    engine = make_engine(settings.db_url)
    Base.metadata.create_all(engine)
    add_missing_columns(engine, Base.metadata)
    crypto.set_key(crypto.load_data_key(settings, lambda: _has_ciphertext(engine)))
    SessionLocal = sessionmaker(engine, expire_on_commit=False)
    with SessionLocal() as s:
        retention.purge(s, clock.now())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = threading.Event()

        def _loop():
            while not stop.wait(_PURGE_INTERVAL_SEC):
                try:
                    with app.state.sessionmaker() as s:
                        retention.purge(s, clock.now())
                except Exception:
                    log.exception("Lỗi dọn dữ liệu 90 ngày")

        t = threading.Thread(target=_loop, daemon=True, name="ogk-retention")
        t.start()
        try:
            yield
        finally:
            stop.set()
            t.join(timeout=5)

    app = FastAPI(title="OGK Server", lifespan=lifespan)
    app.state.settings = settings
    app.state.sessionmaker = SessionLocal
    app.state.signing_key = load_pem_private_key(Path(settings.signing_key_path).read_bytes(), None)
    app.state.login_limiter = RateLimiter(20, 60)
    app.state.enroll_limiter = RateLimiter(10, 60)
    app.include_router(routes_auth.router)
    app.include_router(routes_children.router)
    app.include_router(routes_devices.router)
    app.include_router(routes_policy.router)
    app.include_router(routes_events.router)
    app.include_router(routes_requests.router)
    app.include_router(routes_reports.router)
    app.include_router(routes_ws.router)
    app.include_router(routes_admin.router)
    app.mount("/static", StaticFiles(directory=str(web.STATIC_DIR)), name="static")
    app.include_router(web.router)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app


def make_app() -> FastAPI:
    return create_app(Settings())
