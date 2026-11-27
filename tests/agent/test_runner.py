from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ogk.agent.clock import TrustedClock
from ogk.agent.limiter import Limiter
from ogk.agent.policy_cache import PolicyCache
from ogk.agent.runner import Agent
from ogk.agent.store import LocalStore
from ogk.common.policy import Policy, default_policy_body, sign_policy

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
T0 = datetime(2026, 11, 27, 3, 0, tzinfo=timezone.utc)  # 10:00 giờ VN, Thứ Sáu
KEY = Ed25519PrivateKey.generate()


class Env:
    def __init__(self, tmp_path, quota_min=90):
        self.m, self.w = 0.0, T0
        self.locked, self.idle, self.lock_calls = False, 0.0, []
        self.store = LocalStore(tmp_path / "a.db")
        self.clock = TrustedClock(self.store, mono=lambda: self.m, wall=lambda: self.w)
        self.cache = PolicyCache(self.store, KEY.public_key(), child_id=1)
        body = {**default_policy_body().model_dump(), "weekday_quota_min": quota_min, "schedule": ["1" * 48] * 7}
        p = Policy(child_id=1, version=2, issued_at=T0, **body)
        assert self.cache.accept(p.model_dump(mode="json"), sign_policy(p, KEY), now=T0)
        self.agent = Agent(self.store, self.cache, self.clock, Limiter(self.store), syncer=None, tz=TZ,
                           is_locked=lambda: self.locked, idle_seconds=lambda: self.idle,
                           lock=lambda: self.lock_calls.append(self.m), mono=lambda: self.m)

    def run(self, seconds):
        for _ in range(int(seconds)):
            self.m += 1
            self.w += timedelta(seconds=1)
            self.agent.tick()

    def events(self, type_):
        return [e["subject"] for e in self.store.pending_events() if e["type"] == type_]


def test_tick_counts_only_when_active(tmp_path):
    env = Env(tmp_path)
    env.run(10)
    assert env.agent.limiter.used_sec == 10
    env.idle = 400
    env.run(10)
    env.idle, env.locked = 0, True
    env.run(10)
    assert env.agent.limiter.used_sec == 10


def test_lock_called_when_locked_and_session_unlocked(tmp_path):
    env = Env(tmp_path, quota_min=0)
    env.run(1)
    assert env.lock_calls == [1.0]  # hết quota ngay từ đầu → khóa ngay, không ân hạn
    env.run(3)
    assert env.lock_calls == [1.0, 4.0]  # trẻ mở khóa lại → khóa lại trong ≤ 5 s
    env.locked = True
    env.run(10)
    assert len(env.lock_calls) == 2


def test_events_emitted(tmp_path):
    env = Env(tmp_path, quota_min=3)
    env.run(250)
    assert env.events("quota_warning") == ["quota_1m"]
    assert env.events("locked") == ["quota"]
    before = env.agent.limiter.used_sec  # 180 s quota + 60 s ân hạn
    env.w -= timedelta(hours=3)
    env.run(5)
    assert env.events("clock_tamper") == ["system_clock"]
    assert env.agent.limiter.used_sec == before == 240 and env.agent.decision.state == "locked"


def test_apply_add_time(tmp_path):
    env = Env(tmp_path, quota_min=0)
    env.run(1)
    env.agent.commands.put({"id": 1, "kind": "add_time", "arg": 15})
    env.run(1)
    assert env.agent.decision.state == "ok"
    assert env.events("override_granted") == ["parent"]


def test_parent_lock_command(tmp_path):
    env = Env(tmp_path)
    env.agent.apply([{"id": 1, "kind": "lock", "arg": 0}])
    env.run(1)
    assert env.agent.decision.state == "locked" and env.events("locked") == ["parent"]
    assert env.lock_calls


def test_quota_3min_end_to_end(app, client, tmp_path):
    """Server thật: phụ huynh đặt quota 3 phút → agent đồng bộ, khóa máy, sự kiện 'locked' về tới server."""
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from conftest import login, make_child, new_code
    from ogk.agent.sync import ServerClient, Syncer
    from ogk.server.models import Event

    csrf = login(client)
    cid = make_child(client, csrf)
    body = {**default_policy_body().model_dump(), "weekday_quota_min": 3, "weekend_quota_min": 3,
            "schedule": ["1" * 48] * 7}
    assert client.put(f"/children/{cid}/policy", json=body, headers={"X-CSRF-Token": csrf}).status_code == 200

    m, lock_calls = [0.0], []
    store = LocalStore(tmp_path / "agent.db")
    sc = ServerClient(TestClient(app, base_url="https://testserver"), store)
    sc.enroll(new_code(client, csrf, cid), "PC-1")
    clock = TrustedClock(store, mono=lambda: m[0])
    cache = PolicyCache(store, app.state.signing_key.public_key(), cid)
    agent = Agent(store, cache, clock, Limiter(store), Syncer(sc, store, cache, clock), tz=TZ,
                  is_locked=lambda: False, idle_seconds=lambda: 0.0, lock=lambda: lock_calls.append(m[0]),
                  mono=lambda: m[0])
    agent.sync()
    assert cache.version == 2
    for _ in range(240):
        m[0] += 1
        agent.tick()
    assert agent.decision.state == "locked" and lock_calls
    agent.sync()
    with app.state.sessionmaker() as db:
        types = {e.type for e in db.scalars(select(Event).where(Event.child_id == cid))}
    assert {"quota_warning", "locked"} <= types


def test_sleep_not_counted(tmp_path):
    env = Env(tmp_path)
    env.run(10)
    env.m += 10 * 3600  # gập máy 10 giờ: monotonic (GetTickCount64) vẫn chạy
    env.w += timedelta(hours=10)
    env.agent.tick()
    assert env.agent.limiter.used_sec <= 11
