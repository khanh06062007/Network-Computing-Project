import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows Service")


def test_service_class_importable():
    from ogk.agent.service import OGKAgentService
    assert OGKAgentService._svc_name_ == "OGKAgent"
    # chạy bằng python.exe của venv để thấy đúng site-packages (không dùng pythonservice.exe)
    assert OGKAgentService._exe_name_ == sys.executable
    assert OGKAgentService._exe_args_.strip('"').endswith("service.py")
