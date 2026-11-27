import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows Service")


def test_service_class_importable():
    from ogk.agent.service import OGKAgentService
    assert OGKAgentService._svc_name_ == "OGKAgent"
    # python.exe gốc (không phải trình chuyển hướng của venv, nó sinh tiến trình con → SCM lỗi 1053)
    assert OGKAgentService._exe_name_ == sys._base_executable
    assert OGKAgentService._exe_args_.strip('"').endswith("service.py")
