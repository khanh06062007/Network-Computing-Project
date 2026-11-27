from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ogk.agent.limiter import Limiter
from ogk.agent.store import LocalStore
from ogk.common.policy import Policy, default_policy_body

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
FRI = datetime(2026, 11, 27, 10, 0, tzinfo=TZ)  # Thứ Sáu
ALL_DAY = ["1" * 48] * 7


def make_policy(**overrides) -> Policy:
    return Policy(child_id=1, version=1, issued_at=datetime(2026, 11, 27, tzinfo=timezone.utc),
                  **{**default_policy_body().model_dump(), **overrides})


def run(lim, policy, start, seconds, counting=True):
    """Chạy `seconds` bước 1 s từ start+1s; trả danh sách (giây, Decision)."""
    return [(i, lim.step(start + timedelta(seconds=i), 1, counting, policy)) for i in range(1, seconds + 1)]


def test_quota_3_minutes_locks_on_time(tmp_path):
    lim = Limiter(LocalStore(tmp_path / "a.db"))
    p = make_policy(weekday_quota_min=3, schedule=ALL_DAY)
    out = run(lim, p, FRI, 250)
    assert [(i, d.warnings) for i, d in out if d.warnings] == [(120, [1])]
    states = {i: d.state for i, d in out}
    assert states[179] == "ok" and states[180] == "grace"
    assert states[239] == "grace" and states[240] == "locked" and states[250] == "locked"
    assert [i for i, d in out if d.became_locked] == [240]
    assert out[-1][1].reason == "quota" and out[-1][1].remaining_sec == 0


def test_warnings_10_5_1(tmp_path):
    lim = Limiter(LocalStore(tmp_path / "a.db"))
    out = run(lim, make_policy(weekday_quota_min=11, schedule=ALL_DAY), FRI, 660)
    assert [(i, d.warnings) for i, d in out if d.warnings] == [(60, [10]), (360, [5]), (600, [1])]


def test_not_counting_does_not_use_quota(tmp_path):
    lim = Limiter(LocalStore(tmp_path / "a.db"))
    out = run(lim, make_policy(), FRI, 600, counting=False)
    assert lim.used_sec == 0
    assert out[-1][1].state == "ok"


def test_outside_schedule_locks_immediately(tmp_path):
    lim = Limiter(LocalStore(tmp_path / "a.db"))
    d = lim.step(FRI.replace(hour=22), 1, True, make_policy())
    assert (d.state, d.reason, d.remaining_sec, d.became_locked) == ("locked", "schedule", 0, True)


def test_schedule_end_gives_grace(tmp_path):
    lim = Limiter(LocalStore(tmp_path / "a.db"))
    p = make_policy()
    start = FRI.replace(hour=20, minute=59)
    d = lim.step(start, 1, True, p)
    assert d.state == "ok" and d.remaining_sec == 60
    out = dict(run(lim, p, start, 60))
    assert out[59].state == "ok"
    assert (out[60].state, out[60].reason) == ("grace", "schedule")
    out = dict(run(lim, p, start + timedelta(seconds=60), 60))
    assert out[59].state == "grace"
    assert out[60].state == "locked" and out[60].became_locked  # 21:01:00


def test_weekend_quota(tmp_path):
    p = make_policy(weekday_quota_min=10, weekend_quota_min=20, schedule=ALL_DAY)
    sat = FRI + timedelta(days=1)
    assert sat.weekday() == 5
    assert Limiter(LocalStore(tmp_path / "a.db")).step(sat, 0, True, p).remaining_sec == 1200
    assert Limiter(LocalStore(tmp_path / "b.db")).step(FRI, 0, True, p).remaining_sec == 600


def test_midnight_resets(tmp_path):
    lim = Limiter(LocalStore(tmp_path / "a.db"))
    p = make_policy(weekday_quota_min=11, weekend_quota_min=11, schedule=ALL_DAY)
    start = FRI.replace(hour=23, minute=40)
    run(lim, p, start, 720)  # 660 s quota + 60 s ân hạn → khóa lúc 23:52
    d = lim.step(FRI.replace(hour=23, minute=59), 1, True, p)
    assert (d.state, d.reason) == ("locked", "quota")
    midnight = start.replace(hour=0, minute=0, second=1) + timedelta(days=1)
    d = lim.step(midnight, 1, True, p)
    assert d.state == "ok" and lim.used_sec == 0
    out = run(lim, p, midnight, 60)
    assert out[-1][1].warnings == [10]


def test_add_time_unlocks_and_rewarns(tmp_path):
    lim = Limiter(LocalStore(tmp_path / "a.db"))
    p = make_policy(weekday_quota_min=0, schedule=ALL_DAY)
    assert lim.step(FRI, 1, True, p).state == "locked"
    lim.add_time(15)
    d = lim.step(FRI + timedelta(seconds=1), 1, True, p)
    assert d.state == "ok" and d.remaining_sec == 899
    out = run(lim, p, FRI + timedelta(seconds=1), 300)
    assert [(i, d.warnings) for i, d in out if d.warnings] == [(299, [10])]


def test_parent_lock_unlock(tmp_path):
    lim = Limiter(LocalStore(tmp_path / "a.db"))
    p = make_policy()
    assert lim.step(FRI, 1, True, p).state == "ok"
    lim.force_lock()
    d = lim.step(FRI + timedelta(seconds=1), 1, True, p)
    assert (d.state, d.reason, d.became_locked) == ("locked", "parent", True)
    lim.force_unlock()
    d = lim.step(FRI + timedelta(seconds=2), 1, True, p)
    assert (d.state, d.reason) == ("ok", None)


def test_usage_persisted(tmp_path):
    store = LocalStore(tmp_path / "a.db")
    lim = Limiter(store)
    p = make_policy()
    run(lim, p, FRI, 30)
    lim.add_time(5)
    lim2 = Limiter(store)
    d = lim2.step(FRI + timedelta(seconds=31), 0, True, p)
    assert lim2.used_sec == 30
    assert d.remaining_sec == (90 + 5) * 60 - 30


def test_parent_lock_survives_restart(tmp_path):
    store = LocalStore(tmp_path / "a.db")
    p = make_policy(schedule=ALL_DAY)
    lim = Limiter(store)
    lim.force_lock()
    run(lim, p, FRI, 1)
    assert Limiter(store).step(FRI + timedelta(seconds=5), 1, True, p).reason == "parent"


def test_policy_blocking_current_slot_locks_without_grace(tmp_path):
    lim = Limiter(LocalStore(tmp_path / "a.db"))
    run(lim, make_policy(schedule=ALL_DAY), FRI, 5)
    blocked = make_policy(schedule=["0" * 48] * 7)  # phụ huynh chặn khung giờ hiện tại
    d = lim.step(FRI + timedelta(seconds=6), 1, True, blocked)
    assert d.state == "locked" and d.reason == "schedule" and d.became_locked
