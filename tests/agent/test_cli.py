import os
import subprocess
import sys


def _cli(tmp_path, *args):
    env = {**os.environ, "OGK_AGENT_DATA": str(tmp_path), "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, "-m", "ogk.agent", *args], capture_output=True, text=True,
                          encoding="utf-8", env=env, timeout=30)


def test_status_before_enroll(tmp_path):
    r = _cli(tmp_path, "status")
    assert r.returncode == 1 and "Chưa ghép đôi" in r.stdout


def test_status_after_store_written(tmp_path):
    from ogk.agent.store import LocalStore
    s = LocalStore(tmp_path / "agent.db")
    s.set("device_id", "5")
    s.set("child_id", "2")
    r = _cli(tmp_path, "status")
    assert r.returncode == 0 and "thiết bị 5" in r.stdout and "Sự kiện chờ gửi: 0" in r.stdout


def test_enroll_https_without_ca_exits_2(tmp_path):
    r = _cli(tmp_path, "enroll", "--code", "ABCD1234", "--server", "https://127.0.0.1:9")
    assert r.returncode == 2, r.stderr
    assert "--ca" in r.stdout and "Traceback" not in r.stderr
