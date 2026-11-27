"""Tray chỉ chạy một phiên: mutex có tên (dùng tên riêng cho test)."""
import sys
import uuid

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="mutex có tên chỉ có trên Windows")
def test_second_instance_refused():
    from ogk.tray.__main__ import acquire_single_instance, release_single_instance
    name = f"Local\\OGK-Tray-test-{uuid.uuid4().hex}"
    h = acquire_single_instance(name)
    assert h
    assert acquire_single_instance(name) is None
    release_single_instance(h)
    h2 = acquire_single_instance(name)
    assert h2
    release_single_instance(h2)
