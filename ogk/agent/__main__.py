"""CLI agent: `python -m ogk.agent enroll|run|status`."""
import argparse
import json
import logging
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ogk.agent import netconfig
from ogk.agent.config import AgentSettings
from ogk.agent.dnsproxy import DnsProxy
from ogk.agent.ipc import IpcServer, ensure_tray_token
from ogk.agent.runner import build_agent, open_store, server_client

log = logging.getLogger("ogk.agent")


def _launch_tray() -> subprocess.Popen | None:
    py_dir = Path(sys.executable).parent
    pythonw = py_dir / "pythonw.exe"
    exe = str(pythonw if pythonw.exists() else sys.executable)
    try:
        return subprocess.Popen([exe, "-m", "ogk.tray"], shell=False)
    except Exception as exc:
        log.warning("Không khởi chạy được tray UI: %s", exc)
        return None


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="ogk.agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enroll", help="ghép đôi máy này với tài khoản phụ huynh")
    e.add_argument("--code", required=True)
    e.add_argument("--server")
    e.add_argument("--pubkey", help="khóa công khai ký chính sách (policy_signing.pub.pem)")
    r = sub.add_parser("run", help="chạy agent ở chế độ console")
    r.add_argument("--no-lock", action="store_true", help="thử nghiệm: chỉ in thông báo, không khóa màn hình thật")
    r.add_argument("--dns", action="store_true", help="đổi DNS hệ thống về 127.0.0.1 / ::1 (cần quyền Admin)")
    r.add_argument("--dns-port", type=int, default=53, help="cổng proxy DNS cục bộ (mặc định 53)")
    r.add_argument("--no-tray", action="store_true", help="không tự khởi chạy tray UI")
    sub.add_parser("status", help="xem trạng thái")
    a = ap.parse_args(argv)

    settings = AgentSettings(**({"server_url": a.server} if getattr(a, "server", None) else {}))
    store = open_store(settings)

    if a.cmd == "enroll":
        from ogk.agent.winsys import machine_fingerprint
        if a.pubkey:
            shutil.copyfile(a.pubkey, settings.pubkey)
        d = server_client(settings, store).enroll(a.code, machine_fingerprint())
        store.set("server_url", settings.server_url)
        print(f"Đã ghép đôi: thiết bị {d['device_id']}, trẻ {d['child_id']}")
        return 0

    if store.get("child_id") is None:
        print("Chưa ghép đôi. Chạy: python -m ogk.agent enroll --server URL --code MÃ")
        return 1

    if a.cmd == "status":
        day = datetime.now(ZoneInfo(settings.tz)).date().isoformat()
        used, bonus = store.load_usage(day)
        print(f"Đã ghép đôi: thiết bị {store.get('device_id')}, trẻ {store.get('child_id')}")
        print(f"Hôm nay {day}: đã dùng {int(used) // 60} phút, cộng thêm {bonus // 60} phút")
        print(f"Đồng bộ lần cuối: {store.get('last_sync') or 'chưa'}")
        print(f"Sự kiện chờ gửi: {len(store.pending_events())}")
        return 0

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = AgentSettings(server_url=store.get("server_url") or settings.server_url)
    fake_lock = (lambda: print(">>> KHÓA MÁY (--no-lock: không khóa thật)", flush=True)) if a.no_lock else None
    agent = build_agent(settings, lock=fake_lock)
    stop = threading.Event()

    token = ensure_tray_token(settings.data)
    ipc_srv = IpcServer(agent.ipc, token)
    ipc_srv.start()

    tray_proc = None if a.no_tray else _launch_tray()

    saved_dns: dict[str, list[str]] | None = None
    upstream = ("1.1.1.1", 53)
    try:
        cur = netconfig.current_dns()
        upstream = netconfig.upstream_from(cur)
        if a.dns:
            saved_dns = cur
            agent.store.set("saved_dns", json.dumps(saved_dns, ensure_ascii=False))
    except Exception as exc:
        if a.dns:
            ipc_srv.stop()
            if tray_proc and tray_proc.poll() is None:
                tray_proc.terminate()
            raise RuntimeError(f"Không đọc được DNS hiện tại: {exc}") from exc

    dns_v4: DnsProxy | None = DnsProxy("127.0.0.1", a.dns_port, upstream, agent.decide_dns, agent.on_dns_query)
    dns_v6: DnsProxy | None = DnsProxy("::1", a.dns_port, upstream, agent.decide_dns, agent.on_dns_query)
    try:
        dns_v4.start()
    except OSError as exc:
        if a.dns or a.dns_port != 53:
            if tray_proc and tray_proc.poll() is None:
                tray_proc.terminate()
            ipc_srv.stop()
            raise
        log.warning("Không bật được proxy DNS trên cổng %d: %s", a.dns_port, exc)
        dns_v4 = None

    if dns_v4 is not None:
        try:
            dns_v6.start()
        except OSError as exc:
            log.warning("Không bật được proxy DNS IPv6 trên cổng %d: %s", a.dns_port, exc)
            dns_v6 = None
    else:
        dns_v6 = None

    dns_changed = False
    if a.dns:
        saved_dns = netconfig.point_dns_to_localhost()
        agent.store.set("saved_dns", json.dumps(saved_dns, ensure_ascii=False))
        dns_changed = True

    def report():
        while not stop.wait(10):
            d = agent.decision
            if d:
                print(f"[{d.state}] còn {d.remaining_sec // 60} phút {d.remaining_sec % 60} giây"
                      + (f" — lý do: {d.reason}" if d.reason else ""), flush=True)

    threading.Thread(target=report, daemon=True).start()
    try:
        agent.run_forever(stop)
    except KeyboardInterrupt:
        stop.set()
    finally:
        stop.set()
        if dns_changed and saved_dns is not None:
            try:
                netconfig.restore_dns(saved_dns)
            except Exception:
                log.exception("Khôi phục DNS lỗi")
        if dns_v6 is not None:
            dns_v6.stop()
        if dns_v4 is not None:
            dns_v4.stop()
        ipc_srv.stop()
        if tray_proc is not None and tray_proc.poll() is None:
            tray_proc.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
