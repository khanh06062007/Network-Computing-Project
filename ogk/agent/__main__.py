"""CLI agent: `python -m ogk.agent enroll|run|status`."""
import argparse
import logging
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ogk.agent.config import AgentSettings
from ogk.agent.ipc import IpcServer, ensure_tray_token
from ogk.agent.runner import build_agent, open_store, server_client, start_dns, stop_dns
from ogk.agent.tls import PinMismatch, normalize_pin

log = logging.getLogger("ogk.agent")


def _launch_tray() -> subprocess.Popen | None:
    py_dir = Path(sys.executable).parent
    pythonw = py_dir / "pythonw.exe"
    exe = str(pythonw if pythonw.exists() else sys.executable)
    try:
        return subprocess.Popen([exe, "-m", "ogk.tray", "--from-agent"], shell=False)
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
    e.add_argument("--ca", help="chứng chỉ CA của server (certs/ca.pem), chép vào thư mục dữ liệu")
    e.add_argument("--pin", help="vân tay SHA-256 (hex) chứng chỉ server, in ra bởi scripts/gen_tls.py")
    r = sub.add_parser("run", help="chạy agent ở chế độ console")
    r.add_argument("--no-lock", action="store_true", help="thử nghiệm: chỉ in thông báo, không khóa màn hình thật")
    r.add_argument("--dns", action="store_true", help="đổi DNS hệ thống về 127.0.0.1 / ::1 (cần quyền Admin)")
    r.add_argument("--dns-port", type=int, help="thử nghiệm: bật proxy DNS ở cổng này, không đổi DNS hệ thống")
    r.add_argument("--no-tray", action="store_true", help="không tự khởi chạy tray UI")
    sub.add_parser("status", help="xem trạng thái")
    a = ap.parse_args(argv)

    settings = AgentSettings(**({"server_url": a.server} if getattr(a, "server", None) else {}))
    store = open_store(settings)

    if a.cmd == "enroll":
        from ogk.agent.winsys import machine_fingerprint
        if a.pubkey:
            shutil.copyfile(a.pubkey, settings.pubkey)
        if a.ca:
            shutil.copyfile(a.ca, settings.ca)
        if settings.server_url.lower().startswith("https://") and not settings.ca.exists():
            print(f"Server dùng https:// nhưng chưa có chứng chỉ CA ({settings.ca}). "
                  "Chép certs\\ca.pem từ máy server rồi thêm --ca certs\\ca.pem vào lệnh enroll.")
            return 2
        if a.pin:
            store.set("tls_pin", normalize_pin(a.pin))
        else:
            store.delete("tls_pin")  # không có --pin: ghim lần đầu (TOFU) ở kết nối enroll
        try:
            d = server_client(settings, store).enroll(a.code, machine_fingerprint())
        except PinMismatch as exc:
            print(f"Từ chối kết nối: {exc}")
            return 2
        store.set("server_url", settings.server_url)
        print(f"Đã ghép đôi: thiết bị {d['device_id']}, trẻ {d['child_id']}")
        if store.get("tls_pin"):
            print(f"Vân tay chứng chỉ server (SHA-256): {store.get('tls_pin')}")
            print("Hãy so với vân tay do scripts/gen_tls.py in ra trên máy server.")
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
    if tray_proc is not None:
        agent.ipc.set_tray(tray_proc.pid)  # G2: chỉ heartbeat từ tray này mới được tin
    agent.ipc.trust_any_peer = a.no_tray  # chỉ để thử: không có tray nên nhận mọi peer

    proxies = []
    if a.dns or a.dns_port is not None:  # không yêu cầu DNS → không bind cổng 53
        try:
            proxies = start_dns(agent, a.dns_port or 53, redirect=a.dns)
        except Exception:
            ipc_srv.stop()
            if tray_proc is not None and tray_proc.poll() is None:
                tray_proc.terminate()
            stop_dns(agent, [])
            raise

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
        stop_dns(agent, proxies)  # khôi phục DNS gốc nếu cờ dns_redirected còn
        ipc_srv.stop()
        if tray_proc is not None and tray_proc.poll() is None:
            tray_proc.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
