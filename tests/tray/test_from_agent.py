"""Tray do agent chạy (--from-agent) bỏ qua mutex; tray lạ (heartbeat ok:false x3) tự thoát."""
import httpx

from ogk.agent import winsys
from ogk.agent import __main__ as cli
from ogk.tray.__main__ import should_run
from ogk.tray.app import IpcClient, TrayController


def test_should_run():
    assert should_run(["--from-agent"], mutex_existed=True)      # trẻ tự giữ mutex cũng không chặn được
    assert should_run(["--from-agent"], mutex_existed=False)
    assert should_run([], mutex_existed=False)
    assert not should_run([], mutex_existed=True)                # chạy tay: vẫn một phiên


def test_controller_stops_after_three_rejected_heartbeats():
    answers = [{"ok": False}, {"ok": False}, {"ok": True}, {"ok": False}, {"ok": False}, {"ok": False}]
    http = httpx.Client(base_url="http://x", transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json=answers.pop(0))))
    rejected = []
    ctrl = TrayController(IpcClient("http://x", "t", client=http), on_rejected=lambda: rejected.append(1))
    for _ in range(5):
        ctrl.send_heartbeat()
    assert not ctrl.rejected and rejected == []  # ok:true ở giữa đặt lại bộ đếm
    ctrl.send_heartbeat()
    assert ctrl.rejected and rejected == [1]


def test_launch_cmdlines_have_from_agent(monkeypatch):
    assert "--from-agent" in winsys.tray_cmdline("C:\py\pythonw.exe")
    seen = []
    monkeypatch.setattr(cli.subprocess, "Popen", lambda cmd, **kw: seen.append(cmd))
    cli._launch_tray()
    assert "--from-agent" in seen[0]
