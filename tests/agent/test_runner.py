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


def test_store_kv_prefix_and_wipe_clears_cat(tmp_path):
    from ogk.agent.budgets import CategoryBudgets

    store = LocalStore(tmp_path / "b.db")
    store.set("device_id", "7")
    store.set("cat:2026-11-27:games", "120")
    store.set("cat:2026-11-27:entertainment", "45")
    store.set("cat:2026-11-28:games", "30")

    assert store.kv_prefix("cat:2026-11-27:") == {
        "cat:2026-11-27:games": "120",
        "cat:2026-11-27:entertainment": "45",
    }
    budgets = CategoryBudgets(store)
    assert budgets.used("2026-11-27") == {"games": 120, "entertainment": 45}

    store.save_usage("2026-11-27", 100.0, 60)
    store.add_event("locked", "quota", T0)
    store.wipe()
    assert store.kv_prefix("cat:") == {}
    assert store.get("device_id") == "7"
    assert store.load_usage("2026-11-27") == (0.0, 0)
    assert store.pending_events() == []


def test_dedup_commands_and_wipe_resets_limiter(tmp_path):
    env = Env(tmp_path, quota_min=10)
    env.run(5)
    assert env.agent.limiter.used_sec == 5

    # Gửi trùng cmd id=55 hai lần -> chỉ cộng thêm 1 lần
    env.agent.apply([{"id": 55, "kind": "add_time", "arg": 5}, {"id": 55, "kind": "add_time", "arg": 5}])
    assert len(env.events("override_granted")) == 1
    assert env.agent.limiter._bonus == 300

    # Khử trùng tối đa 500 id gần nhất
    for i in range(100, 605):
        env.agent.apply([{"id": i, "kind": "unlock", "arg": 0}])
    assert len(env.agent._seen_cmd_ids) == 500

    # Lệnh wipe xóa kho + đặt lại bộ nhớ limiter
    env.agent.apply([{"id": 999, "kind": "wipe", "arg": 0}])
    assert env.store.pending_events() == []
    assert env.agent.limiter._day is None
    assert env.agent.limiter._used == 0.0
    assert env.agent.limiter._bonus == 0
    env.run(2)
    assert env.agent.limiter.used_sec == 2


def test_ipc_idle_overrides_local_idle_within_15s(tmp_path):
    from ogk.agent.ipc import IpcState

    m = [0.0]
    ipc = IpcState(mono=lambda: m[0])
    store = LocalStore(tmp_path / "a.db")
    clock = TrustedClock(store, mono=lambda: m[0], wall=lambda: T0)
    cache = PolicyCache(store, KEY.public_key(), child_id=1)
    body = {**default_policy_body().model_dump(), "schedule": ["1" * 48] * 7}
    p = Policy(child_id=1, version=2, issued_at=T0, **body)
    cache.accept(p.model_dump(mode="json"), sign_policy(p, KEY), now=T0)
    agent = Agent(
        store, cache, clock, Limiter(store), syncer=None, tz=TZ,
        is_locked=lambda: False, idle_seconds=lambda: 0.0, lock=lambda: None,
        mono=lambda: m[0], ipc=ipc,
    )

    m[0] = 10.0
    ipc.tray_seen(400.0)  # rảnh > 300s theo tray
    m[0] = 20.0  # cách heartbeat 10s (<= 15s) -> không đếm giờ
    agent.tick()
    assert agent.limiter.used_sec == 0

    m[0] = 26.0  # cách heartbeat 16s (> 15s, elapsed=6s > MAX_TICK_SEC nên capped 0) -> quay lại _idle() = 0.0
    agent.tick()
    assert agent.limiter.used_sec == 0

    m[0] = 28.0
    agent.tick()
    assert agent.limiter.used_sec == 2


def test_tray_watchdog_pauses_after_3_failures_and_resumes(tmp_path):
    from ogk.agent.dnsfilter import CategoryDB, DomainDecision
    from ogk.agent.ipc import IpcState

    m = [0.0]
    locked_calls: list[float] = []
    scan_calls = 0
    launches: list[float] = []
    ipc = IpcState(mono=lambda: m[0])
    store = LocalStore(tmp_path / "w.db")
    clock = TrustedClock(store, mono=lambda: m[0], wall=lambda: T0)
    cache = PolicyCache(store, KEY.public_key(), child_id=1)
    body = {**default_policy_body().model_dump(), "weekday_quota_min": 0, "schedule": ["1" * 48] * 7}
    p = Policy(child_id=1, version=2, issued_at=T0, **body)
    cache.accept(p.model_dump(mode="json"), sign_policy(p, KEY), now=T0)

    class FakeApps:
        def scan(self):
            nonlocal scan_calls
            scan_calls += 1
            return set()

    def launch():
        launches.append(m[0])
        return True

    cats = CategoryDB({"facebook.com": "social"})
    agent = Agent(
        store, cache, clock, Limiter(store), syncer=None, tz=TZ,
        is_locked=lambda: False, idle_seconds=lambda: 0.0,
        lock=lambda: locked_calls.append(m[0]), mono=lambda: m[0],
        ipc=ipc, apps=FakeApps(), cats=cats, watchdog_launch=launch,
    )

    # Giả sử vừa thấy tray tại t=0
    ipc.tray_seen(0.0)
    m[0] = 1.0
    agent.tick()
    assert not agent.paused
    assert agent.decide_dns("facebook.com").action == "block"
    assert len(locked_calls) == 1
    assert scan_calls == 1

    # Tray biến mất > 60s -> lần launch 1 tại t=62
    m[0] = 62.0
    agent.tick()
    assert launches == [62.0] and not agent.paused

    # Sau 60s chưa thấy tray -> fail 1, launch 2 tại t=123
    m[0] = 123.0
    agent.tick()
    assert launches == [62.0, 123.0] and not agent.paused

    # Sau 60s chưa thấy tray -> fail 2, launch 3 tại t=184
    m[0] = 184.0
    agent.tick()
    assert launches == [62.0, 123.0, 184.0] and not agent.paused

    # Sau 60s nữa không thấy tray -> fail 3 -> tạm dừng áp luật!
    locks_before_pause = len(locked_calls)
    scans_before_pause = scan_calls
    m[0] = 245.0
    agent.tick()
    assert agent.paused is True
    assert launches == [62.0, 123.0, 184.0]
    assert agent.decide_dns("facebook.com") == DomainDecision("allow", "safe", None, None)
    assert len(locked_calls) == locks_before_pause
    assert scan_calls == scans_before_pause
    assert any(e["type"] == "unlock_request" and e["subject"] == "tray_watchdog_paused"
               for e in store.pending_events())

    # Vẫn tạm dừng ở tick tiếp theo
    m[0] = 250.0
    agent.tick()
    assert len(locked_calls) == locks_before_pause
    assert scan_calls == scans_before_pause

    # Tray heartbeat quay lại -> tiếp tục áp luật
    ipc.tray_seen(0.0)
    m[0] = 251.0
    agent.tick()
    assert agent.paused is False
    assert agent.decide_dns("facebook.com").action == "block"
    assert len(locked_calls) > locks_before_pause
    assert scan_calls > scans_before_pause


def test_dns_callbacks_throttle_and_notices(tmp_path):
    from ogk.agent.appcontrol import AppDecision
    from ogk.agent.budgets import CategoryBudgets
    from ogk.agent.dnsfilter import CategoryDB, DomainDecision
    from ogk.agent.ipc import IpcState

    m = [0.0]
    ipc = IpcState(mono=lambda: m[0])
    store = LocalStore(tmp_path / "d.db")
    clock = TrustedClock(store, mono=lambda: m[0], wall=lambda: T0)
    cache = PolicyCache(store, KEY.public_key(), child_id=1)
    body = {**default_policy_body().model_dump(), "schedule": ["1" * 48] * 7}
    p = Policy(child_id=1, version=2, issued_at=T0, **body)
    cache.accept(p.model_dump(mode="json"), sign_policy(p, KEY), now=T0)

    agent = Agent(
        store, cache, clock, Limiter(store), syncer=None, tz=TZ,
        is_locked=lambda: False, idle_seconds=lambda: 0.0, lock=lambda: None,
        mono=lambda: m[0], ipc=ipc, budgets=CategoryBudgets(store),
        cats=CategoryDB({"khanacademy.org": "education", "facebook.com": "social"}),
        child_name="Bé An", parent_email="me@example.com",
    )

    # Query allowed domain 2 lần trong 600s -> chỉ ghi 1 domain_query
    d_ok = agent.decide_dns("www.khanacademy.org")
    agent.on_dns_query("www.khanacademy.org", d_ok)
    m[0] = 100.0
    agent.on_dns_query("khanacademy.org", d_ok)
    assert [e["subject"] for e in store.pending_events() if e["type"] == "domain_query"] == ["khanacademy.org"]

    # Sau 600s ghi lại
    m[0] = 601.0
    agent.on_dns_query("khanacademy.org", d_ok)
    assert len([e for e in store.pending_events() if e["type"] == "domain_query"]) == 2

    # Blocked domain: tối đa 1 event + 1 notice mỗi 60s
    d_blk = agent.decide_dns("facebook.com")
    assert d_blk == DomainDecision("block", "category", "social", None)
    agent.on_dns_query("facebook.com", d_blk)
    m[0] = 620.0
    agent.on_dns_query("facebook.com", d_blk)
    assert len([e for e in store.pending_events() if e["type"] == "blocked_domain"]) == 1
    notices = [n for n in ipc.notices(0) if n["kind"] == "blocked_domain"]
    assert len(notices) == 1
    assert notices[0]["rule_by"] == "Bố/mẹ (me@example.com)"
    assert notices[0]["can_request"] is True

    # App block notice
    agent.notify_app_block("game.exe", AppDecision("block", "category_budget", "games"))
    app_notices = [n for n in ipc.notices(0) if n["kind"] == "blocked_app"]
    assert len(app_notices) == 1 and app_notices[0]["subject"] == "game.exe"

    # Offline report/audit providers
    assert ipc.report_provider() == {"offline": True}
    assert ipc.audit_provider() == []
    assert ipc.status()["child_name"] == "Bé An"


def test_winsys_launch_in_user_session_mocked(monkeypatch):
    import sys
    from types import SimpleNamespace
    from ogk.agent import winsys

    popen_calls = []
    monkeypatch.setattr(winsys, "_in_session_zero", lambda: False)
    monkeypatch.setattr(winsys.subprocess, "Popen", lambda cmd, shell=False: popen_calls.append((cmd, shell)))
    assert winsys.launch_in_user_session('"pythonw.exe" -m ogk.tray') is True
    assert popen_calls == [('"pythonw.exe" -m ogk.tray', False)]

    # Session 0 nhưng không có active console session
    monkeypatch.setattr(winsys, "_in_session_zero", lambda: True)
    monkeypatch.setattr(winsys, "_console_session", lambda: winsys._NO_SESSION)
    assert winsys.launch_in_user_session("pythonw.exe -m ogk.tray") is False

    # Session 0 có console session -> gọi WTSQueryUserToken + CreateProcessAsUser
    monkeypatch.setattr(winsys, "_console_session", lambda: 1)
    closed = []

    class FakeHandle:
        def __init__(self, tag):
            self.tag = tag

        def Close(self):
            closed.append(self.tag)

    monkeypatch.setattr(winsys.win32ts, "WTSQueryUserToken", lambda sid: FakeHandle("tok"))
    monkeypatch.setattr(winsys.win32profile, "CreateEnvironmentBlock", lambda tok, inh: {"ENV": "1"})
    monkeypatch.setattr(winsys.win32process, "STARTUPINFO", lambda: SimpleNamespace(lpDesktop=""))
    created = []
    monkeypatch.setattr(
        winsys.win32process,
        "CreateProcessAsUser",
        lambda *args: created.append(args) or (FakeHandle("proc"), FakeHandle("thr"), 10, 20),
    )
    assert winsys.launch_in_user_session('"C:\\py\\pythonw.exe" -m ogk.tray') is True
    assert len(created) == 1
    assert created[0][2] == '"C:\\py\\pythonw.exe" -m ogk.tray'
    assert created[0][6] == (winsys.win32con.CREATE_NO_WINDOW | winsys.win32con.CREATE_UNICODE_ENVIRONMENT)
    assert created[0][9].lpDesktop == r"winsta0\default"
    assert set(closed) == {"tok", "proc", "thr"}

    # Lỗi Win32 -> trả False
    monkeypatch.setattr(winsys.win32ts, "WTSQueryUserToken", lambda sid: (_ for _ in ()).throw(OSError("boom")))
    assert winsys.launch_in_user_session("pythonw.exe -m ogk.tray") is False
    assert sys.platform == "win32" or True


def test_notices_warning_grace_locked_and_request_retry_on_sync_error(tmp_path):
    from types import SimpleNamespace
    import httpx
    from ogk.agent.ipc import IpcState

    m = [0.0]
    ipc = IpcState(mono=lambda: m[0])
    store = LocalStore(tmp_path / "n.db")
    clock = TrustedClock(store, mono=lambda: m[0], wall=lambda: T0)
    cache = PolicyCache(store, KEY.public_key(), child_id=1)
    body = {**default_policy_body().model_dump(), "weekday_quota_min": 2, "schedule": ["1" * 48] * 7}
    p = Policy(child_id=1, version=2, issued_at=T0, **body)
    cache.accept(p.model_dump(mode="json"), sign_policy(p, KEY), now=T0)

    post_fail = [True]

    class FakeClient:
        http = SimpleNamespace(base_url="")

        def request(self, method, path, **kw):
            if method == "POST" and path == "/device/requests":
                if post_fail[0]:
                    raise httpx.ConnectError("offline")
                resp = SimpleNamespace(status_code=201, json=lambda: {"id": 10})
                resp.raise_for_status = lambda: resp
                return resp
            if method == "GET" and path == "/device/requests":
                resp = SimpleNamespace(
                    status_code=200,
                    json=lambda: [{"id": 10, "kind": "more_time", "subject": "", "status": "denied", "response": "Học xong đã"}],
                )
                resp.raise_for_status = lambda: resp
                return resp
            raise AssertionError(f"Unexpected {method} {path}")

    class FakeSyncer:
        client = FakeClient()

        def sync_once(self, status, used_sec):
            return []

    agent = Agent(
        store, cache, clock, Limiter(store), FakeSyncer(), tz=TZ,  # type: ignore[arg-type]
        is_locked=lambda: False, idle_seconds=lambda: 0.0, lock=lambda: None,
        mono=lambda: m[0], ipc=ipc,
    )

    # Chạy hết quota 2 phút (120s) + 60s ân hạn -> phát warning (1m), grace, locked notices
    for _ in range(185):
        m[0] += 1.0
        agent.tick()
    kinds = [n["kind"] for n in ipc.notices(0)]
    assert "warning" in kinds
    assert "grace" in kinds
    assert "locked" in kinds

    # Yêu cầu bị lỗi mạng khi sync -> phải giữ lại trong ipc.requests
    ipc.requests.put({"kind": "more_time", "subject": "", "note": "5 phút"})
    agent.sync()
    assert len(ipc.requests) == 1

    # Lần sync sau thành công -> đẩy được lên server, và khi từ chối -> đẩy notice request_answered
    post_fail[0] = False
    agent.sync()
    assert len(ipc.requests) == 0
    answered = [n for n in ipc.notices(0) if n["kind"] == "request_answered"]
    assert len(answered) == 1 and "từ chối" in answered[0]["message"] and "Học xong đã" in answered[0]["message"]

