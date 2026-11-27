"""`ogk demo`: thử nhanh trên máy thật mà không đụng cấu hình hệ thống.

Server HTTP 127.0.0.1:8770 + agent cùng tiến trình (khóa máy giả, kill ứng dụng giả,
proxy DNS 127.0.0.1:5399, không đổi DNS hệ thống) + tray + trình duyệt.
"""
from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ogk.agent.config import AgentSettings
from ogk.agent.ipc import IpcServer, ensure_tray_token
from ogk.agent.runner import Agent, build_agent, open_store, server_client, start_dns, stop_dns
from ogk.common.policy import default_policy_body

EMAIL = "phuhuynh@example.com"
PASSWORD = "matkhau-demo-123"
QUOTA_MIN = 5


def default_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", ".")) / "OGK-Demo"


@dataclass
class DemoEnv:
    data_dir: Path
    base_url: str
    server: uvicorn.Server
    server_thread: threading.Thread
    agent: Agent
    settings: AgentSettings
    child_id: int
    dns_port: int = 5399
    ipc_port: int = 47800
    _cleanup: list = field(default_factory=list)

    def close(self) -> None:
        for fn in reversed(self._cleanup):
            try:
                fn()
            except Exception:
                logging.getLogger("ogk.demo").exception("Lỗi khi dừng")
        self._cleanup.clear()
        self.server.should_exit = True
        self.server_thread.join(timeout=10)


def _secrets(d: Path) -> dict:
    """Bước 1: khóa ký chính sách + JWT secret + khóa dữ liệu, lưu trong thư mục demo."""
    key = d / "policy_signing.pem"  # agent đọc policy_signing.pub.pem cùng thư mục
    if not key.exists():
        k = Ed25519PrivateKey.generate()
        key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
        key.with_suffix(".pub.pem").write_bytes(k.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    sec = d / "secrets.json"
    if not sec.exists():
        sec.write_text(json.dumps({"jwt_secret": secrets.token_urlsafe(48),
                                   "data_key": base64.b64encode(secrets.token_bytes(32)).decode()}))
    return {**json.loads(sec.read_text()), "signing_key_path": str(key)}


def _start_server(d: Path, port: int, sec: dict) -> tuple[uvicorn.Server, threading.Thread]:
    """Bước 2: server HTTP thường trong luồng phụ (chế độ demo, không TLS)."""
    from ogk.server.__main__ import make_config
    from ogk.server.config import Settings
    from ogk.server.main import create_app

    app = create_app(Settings(db_url=f"sqlite:///{(d / 'server.db').as_posix()}", cookie_secure=False, **sec))
    server = uvicorn.Server(make_config(app, "127.0.0.1", port, None))
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    t = threading.Thread(target=server.run, name="ogk-demo-server", daemon=True)
    t.start()
    deadline = time.monotonic() + 20
    while not server.started:
        if not t.is_alive() or time.monotonic() > deadline:
            raise RuntimeError(f"Không chạy được server ở cổng {port} (cổng bận?)")
        time.sleep(0.05)
    return server, t


def _create_family(base_url: str) -> str:
    """Bước 3: phụ huynh + trẻ "Bé An", quota 5 phút, lịch cả ngày; trả mã ghép."""
    with httpx.Client(base_url=base_url, timeout=10) as c:
        c.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})  # 409 nếu đã có
        r = c.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).raise_for_status()
        h = {"X-CSRF-Token": r.json()["csrf_token"]}
        child = c.post("/children", json={"name": "Bé An", "birth_year": 2017}, headers=h).raise_for_status().json()
        body = {**default_policy_body().model_dump(), "weekday_quota_min": QUOTA_MIN,
                "weekend_quota_min": QUOTA_MIN, "schedule": ["1" * 48] * 7}
        c.put(f"/children/{child['id']}/policy", json=body, headers=h).raise_for_status()
        return c.post(f"/children/{child['id']}/enroll-codes", headers=h).raise_for_status().json()["code"]


def prepare(data_dir: Path, port: int = 8770, reset: bool = False) -> DemoEnv:
    data_dir = Path(data_dir)
    if reset and data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    sec = _secrets(data_dir)
    server, thread = _start_server(data_dir, port, sec)
    base_url = f"http://127.0.0.1:{port}"
    try:
        settings = AgentSettings(data=data_dir, server_url=base_url)
        store = open_store(settings)
        if store.get("child_id") is None:  # bước 4: ghép đôi (lần chạy sau dùng lại)
            from ogk.agent.winsys import machine_fingerprint
            server_client(settings, store).enroll(_create_family(base_url), machine_fingerprint())
        store.set("server_url", base_url)
        agent = build_agent(settings, lock=lambda: None)
        agent.apps._kill = lambda pid: print(f">>> CHẶN ỨNG DỤNG (demo): pid {pid} — không tắt thật", flush=True)
        agent._lock = _fake_lock(agent)
    except Exception:
        server.should_exit = True
        thread.join(timeout=10)
        raise
    return DemoEnv(data_dir, base_url, server, thread, agent, settings, int(store.get("child_id")))


def _fake_lock(agent: Agent):
    last = [float("-inf")]

    def lock() -> None:  # agent gọi mỗi 3 s khi bị khóa: in + báo tray tối đa 1 lần/phút
        if time.monotonic() - last[0] < 60:
            return
        last[0] = time.monotonic()
        print(">>> KHÓA MÁY (demo) — máy thật sẽ bị khóa ở đây", flush=True)
        if agent.ipc is not None:
            agent.ipc.push_notice("locked", "KHÓA MÁY (demo)", "Máy thật sẽ bị khóa lúc này. Demo không khóa.")
    return lock


def _launch_tray(env: DemoEnv) -> subprocess.Popen:
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "tray", "--from-agent"]
    else:
        pyw = Path(sys.executable).with_name("pythonw.exe")
        cmd = [str(pyw if pyw.exists() else sys.executable), "-m", "ogk", "tray", "--from-agent"]
    child_env = {**os.environ, "OGK_AGENT_DATA": str(env.data_dir), "OGK_IPC_PORT": str(env.ipc_port)}
    return subprocess.Popen(cmd, env=child_env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _guide(env: DemoEnv) -> str:
    return f"""
================ OGK — CHẾ ĐỘ DEMO ================
TLS: tắt (chế độ demo, HTTP cục bộ). Cách bật TLS: xem packaging\\README-TEST.md.
Dữ liệu demo: {env.data_dir}
Dashboard phụ huynh: {env.base_url}/web/login
  Đăng nhập: {EMAIL} / {PASSWORD}
Trẻ "Bé An": quota {QUOTA_MIN} phút/ngày, lịch cho phép cả ngày.

Thử:
  1. Biểu tượng OGK ở khay hệ thống: rê chuột xem thời gian còn lại; menu "Hôm nay em đã dùng gì".
  2. Lọc DNS (chỉ proxy thử, DNS hệ thống KHÔNG bị đổi):
       nslookup facebook.com 127.0.0.1 -port={env.dns_port}     → 0.0.0.0 (mạng xã hội bị chặn)
       nslookup khanacademy.org 127.0.0.1 -port={env.dns_port}  → địa chỉ thật
  3. Dashboard: cộng giờ / khóa / mở khóa từ xa, sửa luật, xem nhật ký thay đổi.
  4. Dùng máy ~{QUOTA_MIN} phút: cảnh báo, 60 giây ân hạn, rồi dòng "KHÓA MÁY (demo)" (không khóa thật).
  Xem trạng thái agent ở cửa sổ khác:  set OGK_AGENT_DATA={env.data_dir}  rồi  OGK.exe agent status

Dừng: Ctrl+C (tắt server, agent, proxy DNS và tray).
===================================================
"""


def _status_line(agent: Agent) -> str:
    d = agent.decision
    return (f"Chính sách v{agent.cache.version}, trạng thái {d.state if d else '?'}, "
            f"còn {(d.remaining_sec if d else 0) // 60} phút, đồng bộ lần cuối {agent.store.get('last_sync')}")


def run(env: DemoEnv, open_browser: bool = True, tray: bool = True, once: bool = False) -> None:
    agent = env.agent
    ipc_srv = IpcServer(agent.ipc, ensure_tray_token(env.data_dir), port=env.ipc_port)
    ipc_srv.start()
    env._cleanup.append(ipc_srv.stop)
    proxies = start_dns(agent, env.dns_port, redirect=False)  # chỉ 127.0.0.1/::1, không đổi DNS hệ thống
    env._cleanup.append(lambda: stop_dns(agent, proxies))

    agent.ipc.trust_any_peer = not tray
    if tray:
        proc = _launch_tray(env)
        agent.ipc.set_tray(proc.pid)
        env._cleanup.append(lambda: proc.poll() is None and proc.terminate())
    if open_browser:
        webbrowser.open(f"{env.base_url}/web/login")
    print(_guide(env), flush=True)

    if once:  # kiểm tra nhanh rồi thoát
        agent.sync()
        for _ in range(3):
            agent.tick()
            time.sleep(1)
        agent.sync()
        from dnslib import DNSRecord
        reply = DNSRecord.parse(DNSRecord.question("facebook.com").send("127.0.0.1", env.dns_port, timeout=5))
        print("DNS facebook.com →", ", ".join(str(r.rdata) for r in reply.rr) or "(trống)")
        print(_status_line(agent), flush=True)
        return

    stop = threading.Event()

    def report():
        while not stop.wait(30):
            print(_status_line(agent), flush=True)

    threading.Thread(target=report, daemon=True).start()
    try:
        agent.run_forever(stop)
    except KeyboardInterrupt:
        print("\nĐang dừng demo…", flush=True)
    finally:
        stop.set()


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="ogk demo", description="Thử nhanh OGK trên máy này (an toàn, không khóa máy thật)")
    ap.add_argument("--reset", action="store_true", help=f"xóa và tạo lại {default_dir()}")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--no-tray", action="store_true")
    ap.add_argument("--once", action="store_true", help="chạy vài nhịp + một lần đồng bộ, in trạng thái rồi thoát")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # bớt log mỗi request để hướng dẫn dễ đọc
    env = prepare(default_dir(), reset=a.reset)
    try:
        run(env, open_browser=not a.no_browser, tray=not a.no_tray, once=a.once)
    finally:
        env.close()
    return 0
