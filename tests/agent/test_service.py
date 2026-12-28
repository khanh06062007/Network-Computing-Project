import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows Service")


def test_import_is_light_so_scm_does_not_time_out():
    code = ("import sys, ogk.agent.service; "
            "print([m for m in ('httpx', 'pydantic', 'websockets', 'cryptography', 'psutil') if m in sys.modules])")
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip() == "[]"


def test_service_class_importable():
    from ogk.agent.service import OGKAgentService
    assert OGKAgentService._svc_name_ == "OGKAgent"


def test_exe_target_venv(monkeypatch):
    from ogk.agent.service import _exe_target
    monkeypatch.delattr(sys, "frozen", raising=False)
    exe, args = _exe_target()
    # python.exe gốc (không phải trình chuyển hướng của venv, nó sinh tiến trình con → SCM lỗi 1053)
    assert exe == sys._base_executable
    assert args.strip('"').endswith("service.py")


def test_exe_target_frozen(monkeypatch):
    from ogk.agent.service import _exe_target
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert _exe_target() == (sys.executable, "service-run")


def test_service_run_subcommand_hosts_service(monkeypatch):
    import servicemanager

    import ogk.__main__ as entry
    from ogk.agent.service import OGKAgentService
    calls = []
    monkeypatch.setattr(servicemanager, "Initialize", lambda: calls.append("init"))
    monkeypatch.setattr(servicemanager, "PrepareToHostSingle", lambda cls: calls.append(cls))
    monkeypatch.setattr(servicemanager, "StartServiceCtrlDispatcher", lambda: calls.append("dispatch"))
    assert entry.main(["service-run"]) == 0
    assert calls == ["init", OGKAgentService, "dispatch"]
