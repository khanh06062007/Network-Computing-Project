import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="chỉ chạy trên Windows")


def test_session_locked_returns_bool():
    from ogk.agent import winsys

    assert isinstance(winsys.session_locked(), bool)


def test_idle_seconds_in_user_session():
    from ogk.agent import winsys

    idle = winsys.user_idle_seconds()
    assert idle is not None and idle >= 0


def test_fingerprint_stable():
    from ogk.agent import winsys

    a, b = winsys.machine_fingerprint(), winsys.machine_fingerprint()
    assert a == b
    assert len(a) == 36
