"""ogk demo: prepare() dựng server + agent đã ghép đôi trong tmp_path, không GUI/trình duyệt/vòng lặp."""
import socket

import httpx

from ogk.demo import QUOTA_MIN, prepare


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_prepare_enrolls_agent_that_receives_policy_v2(tmp_path):
    env = prepare(tmp_path / "demo", port=_free_port())
    try:
        assert httpx.get(f"{env.base_url}/health").json() == {"status": "ok"}
        assert env.agent.store.get("device_id") is not None
        env.agent.sync()
        pol = env.agent.cache.current
        assert pol.version == 2
        assert pol.weekday_quota_min == pol.weekend_quota_min == QUOTA_MIN
        env.agent._lock()  # khóa giả: không khóa thật, chỉ báo tray
        assert any(n["title"] == "KHÓA MÁY (demo)" for n in env.agent.ipc.notices(0))
    finally:
        env.close()
    assert not env.server_thread.is_alive()


def test_dispatch_forwards_tray_argv(monkeypatch):
    """`OGK.exe -m ogk.tray --from-agent` (agent đóng gói tự chạy tray) và `ogk tray ...` chuyển argv cho tray."""
    import ogk.tray.__main__ as tray_main
    from ogk.__main__ import main

    got = []
    monkeypatch.setattr(tray_main, "main", lambda argv=None: got.append(argv))
    assert main(["-m", "ogk.tray", "--from-agent"]) == 0
    assert main(["tray", "--from-agent"]) == 0
    assert got == [["--from-agent"], ["--from-agent"]]


def test_demo_launches_frozen_tray_from_agent(monkeypatch, tmp_path):
    import sys

    from ogk import demo

    cmds = []
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(demo.subprocess, "Popen", lambda cmd, **kw: cmds.append(cmd))
    demo._launch_tray(type("E", (), {"data_dir": tmp_path, "ipc_port": 0})())
    assert cmds == [[sys.executable, "tray", "--from-agent"]]
