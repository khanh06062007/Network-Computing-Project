import uuid
from datetime import timedelta

from conftest import enroll_device, login, make_child
from fastapi.testclient import TestClient

from ogk.server import clock
from ogk.server.db import Base, make_engine
from ogk.server.main import create_app
from ogk.server.models import AuditLog, ChildRequest, Command, DailyUsage, EnrollCode, Event, WebSession
from ogk.server.retention import purge
from sqlalchemy.orm import sessionmaker


def test_purge_deletes_older_than_90_days(app, client, frozen_clock):
    csrf = login(client)
    cid = make_child(client, csrf)
    dev = enroll_device(client, csrf, cid)
    now = frozen_clock.value
    old_ts = now - timedelta(days=91)
    keep_ts = now - timedelta(days=89)

    with app.state.sessionmaker() as s:
        s.add_all([
            Event(event_id=str(uuid.uuid4()), ts=old_ts, device_id=dev["device_id"], child_id=cid,
                  type="app_stop", subject="old.exe", duration_sec=60),
            Event(event_id=str(uuid.uuid4()), ts=keep_ts, device_id=dev["device_id"], child_id=cid,
                  type="app_stop", subject="new.exe", duration_sec=60),
            ChildRequest(child_id=cid, device_id=dev["device_id"], kind="more_time", created_at=old_ts),
            ChildRequest(child_id=cid, device_id=dev["device_id"], kind="more_time", created_at=keep_ts),
            DailyUsage(child_id=cid, device_id=dev["device_id"], day="2026-08-26", used_sec=100),
            DailyUsage(child_id=cid, device_id=dev["device_id"], day="2026-08-28", used_sec=100),
            AuditLog(child_id=cid, action="old_act", ts=old_ts),
            AuditLog(child_id=cid, action="new_act", ts=keep_ts),
        ])
        s.commit()

        counts = purge(s, now)
        assert counts["events"] == 1
        assert counts["child_requests"] == 1
        assert counts["daily_usage"] == 1
        assert counts["audit_log"] >= 1
        assert s.query(Event).count() == 1
        assert s.query(ChildRequest).count() == 1
        assert s.query(DailyUsage).count() == 1
        assert s.query(AuditLog).filter_by(action="old_act").count() == 0
        assert s.query(AuditLog).filter_by(action="new_act").count() == 1


def test_purge_commands_sessions_enroll_codes(app, client, frozen_clock):
    csrf = login(client)
    cid = make_child(client, csrf)
    dev = enroll_device(client, csrf, cid)
    now = frozen_clock.value
    d = dev["device_id"]

    with app.state.sessionmaker() as s:
        pid = s.query(WebSession).first().parent_id
        s.query(Command).delete()
        s.query(EnrollCode).delete()
        s.query(WebSession).delete()
        s.add_all([
            Command(device_id=d, kind="a", created_at=now - timedelta(days=8), delivered_at=now - timedelta(days=8)),   # xóa
            Command(device_id=d, kind="b", created_at=now - timedelta(days=8), delivered_at=now - timedelta(days=6)),   # giữ
            Command(device_id=d, kind="c", created_at=now - timedelta(days=91)),                                        # xóa
            Command(device_id=d, kind="d", created_at=now - timedelta(days=30)),                                        # giữ
            WebSession(token_hash="x" * 64, parent_id=pid, csrf_token="c", expires_at=now - timedelta(seconds=1)),     # xóa
            WebSession(token_hash="y" * 64, parent_id=pid, csrf_token="c", expires_at=now + timedelta(hours=1)),       # giữ
            EnrollCode(code="OLD00000", child_id=cid, expires_at=now - timedelta(days=1, minutes=1)),                  # xóa
            EnrollCode(code="NEW00000", child_id=cid, expires_at=now - timedelta(hours=2)),                            # giữ
        ])
        s.commit()

        counts = purge(s, now)
        assert (counts["commands"], counts["web_sessions"], counts["enroll_codes"]) == (2, 1, 1)
        assert sorted(c.kind for c in s.query(Command)) == ["b", "d"]
        assert [w.token_hash[0] for w in s.query(WebSession)] == ["y"]
        assert [e.code for e in s.query(EnrollCode)] == ["NEW00000"]


def test_startup_purges_and_lifespan_stops_cleanly(settings, frozen_clock, monkeypatch):
    monkeypatch.setattr(clock, "now", frozen_clock)
    engine = make_engine(settings.db_url)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(engine, expire_on_commit=False)

    app_tmp = create_app(settings)
    with TestClient(app_tmp, base_url="https://testserver") as c:
        csrf = login(c)
        cid = make_child(c, csrf)
        dev = enroll_device(c, csrf, cid)

    with SessionLocal() as s:
        s.add_all([
            Event(event_id=str(uuid.uuid4()), ts=frozen_clock.value - timedelta(days=95),
                  device_id=dev["device_id"], child_id=cid, type="app_stop", subject="ancient.exe"),
            Event(event_id=str(uuid.uuid4()), ts=frozen_clock.value - timedelta(days=5),
                  device_id=dev["device_id"], child_id=cid, type="app_stop", subject="recent.exe"),
        ])
        s.commit()
    engine.dispose()

    app2 = create_app(settings)
    with app2.state.sessionmaker() as s:
        subjects = [e.subject for e in s.query(Event).all()]
        assert subjects == ["recent.exe"]

    with TestClient(app2, base_url="https://testserver") as c2:
        assert c2.get("/health").json() == {"status": "ok"}


def test_retention_loop_survives_exception(settings, monkeypatch):
    import threading
    import time
    from ogk.server import main, retention

    calls = []
    done = threading.Event()

    def flaky_purge(db, now):
        calls.append(len(calls) + 1)
        if len(calls) == 2:
            raise RuntimeError("lỗi tạm thời")
        if len(calls) >= 3:
            done.set()
        return {"events": 0, "child_requests": 0, "daily_usage": 0, "audit_log": 0}

    monkeypatch.setattr(main, "_PURGE_INTERVAL_SEC", 0.02)
    monkeypatch.setattr(retention, "purge", flaky_purge)
    app_flaky = create_app(settings)
    with TestClient(app_flaky, base_url="https://testserver"):
        assert done.wait(timeout=2.0), f"luồng nền không tiếp tục sau ngoại lệ, calls={calls}"
        time.sleep(0.01)
    assert len(calls) >= 3

