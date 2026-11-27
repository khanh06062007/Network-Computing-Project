from datetime import datetime, timedelta, timezone

import pytest

from ogk.agent.clock import TrustedClock
from ogk.agent.store import LocalStore

T0 = datetime(2026, 11, 27, 1, 0, tzinfo=timezone.utc)


class Fake:
    """mono (giây) và wall (giờ hệ thống) điều khiển độc lập."""

    def __init__(self):
        self.m, self.w = 1000.0, T0

    def mono(self):
        return self.m

    def wall(self):
        return self.w

    def run(self, sec):
        self.m += sec
        self.w += timedelta(seconds=sec)


@pytest.fixture
def env(tmp_path):
    f = Fake()
    store = LocalStore(tmp_path / "a.db")
    return f, store, TrustedClock(store, mono=f.mono, wall=f.wall)


def test_follows_monotonic(env):
    f, _, c = env
    f.run(90)
    assert c.now() == T0 + timedelta(seconds=90)
    assert c.check() is None


def test_wall_back_3h_detected_once(env):
    f, _, c = env
    f.run(10)
    f.w -= timedelta(hours=3)
    assert c.check() == pytest.approx(-10800)
    assert c.check() is None
    f.run(60)
    assert c.now() == T0 + timedelta(seconds=70)  # giờ tin cậy không lùi


def test_small_drift_ignored(env):
    f, _, c = env
    f.w += timedelta(seconds=30)
    assert c.check() is None


def test_reboot_after_clock_rollback(tmp_path):
    f, store = Fake(), LocalStore(tmp_path / "a.db")
    first = TrustedClock(store, mono=f.mono, wall=f.wall)
    f.run(3600)
    first.now()  # lưu last_trusted = T0 + 1h
    g = Fake()
    g.m, g.w = 5.0, T0 - timedelta(hours=2)  # khởi động lại, đồng hồ bị lùi lúc tắt máy
    c = TrustedClock(store, mono=g.mono, wall=g.wall)
    assert c.now() >= T0 + timedelta(hours=1)
    assert c.check() < -120
    assert c.check() is None


def test_server_sync_reanchors(env):
    f, _, c = env
    f.w -= timedelta(hours=3)
    c.check()
    c.sync(T0 + timedelta(minutes=5))
    assert c.now() == T0 + timedelta(minutes=5)
    assert c.check() is None  # độ lệch đã biết, không báo lại


def test_local_timezone(env):
    from zoneinfo import ZoneInfo
    _, _, c = env
    assert c.local(ZoneInfo("Asia/Ho_Chi_Minh")).hour == 8
