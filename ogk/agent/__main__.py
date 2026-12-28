"""CLI agent: `python -m ogk.agent enroll|run|status`."""
import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from ogk.agent import discovery
from ogk.agent.config import AgentSettings
from ogk.agent.ipc import IpcServer, ensure_tray_token
from ogk.agent.runner import build_agent, open_store, server_client, start_dns, stop_dns
from ogk.agent.store import LocalStore
from ogk.agent.tls import PinMismatch, normalize_pin
from ogk.common.pairing import Bundle

log = logging.getLogger("ogk.agent")

FIND_TIMEOUT_SEC = 4.0


def _launch_tray() -> subprocess.Popen | None:
    py_dir = Path(sys.executable).parent
    pythonw = py_dir / "pythonw.exe"
    exe = str(pythonw if pythonw.exists() else sys.executable)
    try:
        return subprocess.Popen([exe, "-m", "ogk.tray", "--from-agent"], shell=False)
    except Exception as exc:
        log.warning("Không khởi chạy được tray UI: %s", exc)
        return None


def _enroll_bundle(code: str, path: str, settings: AgentSettings, store: LocalStore) -> int:
    """Ghép đôi bằng ghep-doi.json. Mã thoát: 0 xong, 2 gói hỏng/sai vân tay, 3 không thấy server, 4 mã sai, 5 quá nhiều lần.

    Trạng thái mới nằm trong RAM + tệp .new, chỉ thay ghép đôi cũ khi server đã nhận mã.
    """
    from ogk.agent.winsys import machine_fingerprint
    ca_new, pub_new = (p.with_name(p.name + ".new") for p in (settings.ca, settings.pubkey))
    new = LocalStore(Path(":memory:"))
    try:
        try:
            bundle = Bundle.load(path)
            if not (isinstance(bundle.tls_name, str) and bundle.tls_name):
                raise ValueError("thiếu tên server")
            if not isinstance(load_pem_public_key(bundle.pubkey_pem.encode()), Ed25519PublicKey):
                raise ValueError("khóa công khai sai loại")
            ca_new.write_text(bundle.ca_pem, encoding="utf-8")
            pub_new.write_text(bundle.pubkey_pem, encoding="utf-8")
            new.set("tls_pin", bundle.pin)
            new.set("tls_name", bundle.tls_name)
            client = server_client(AgentSettings(data=settings.data, server_url=bundle.urls[0], ca_path=ca_new), new)
        except (OSError, ValueError, httpx.InvalidURL):
            log.debug("Gói ghép đôi lỗi", exc_info=True)
            print("Tệp ghép đôi bị thiếu hoặc hỏng. Hãy tạo lại bộ cài trên máy của phụ huynh.")
            return 2
        errors: list[Exception] = []
        url = discovery.find_server(client.ssl_context, bundle.pin, bundle.tls_name, bundle.urls,
                                    timeout=FIND_TIMEOUT_SEC, errors=errors)
        try:
            if url is None:
                raise next((e for e in errors if isinstance(e, PinMismatch)), httpx.ConnectError("không tìm thấy"))
            client.http.base_url = url
            d = client.enroll(code, machine_fingerprint())
        except PinMismatch:
            print("Bộ cài này không khớp với máy của phụ huynh. Hãy tạo lại bộ cài trên máy của phụ huynh.")
            return 2
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status in (400, 422):
                print("Mã ghép sai hoặc đã hết hạn. Hãy tạo mã mới trên trang quản lý của phụ huynh.")
                return 4
            if status == 429:
                print("Đã thử quá nhiều lần. Hãy đợi 1 phút rồi thử lại.")
                return 5
            print(f"Máy của phụ huynh đang báo lỗi ({status}). Hãy mở lại ứng dụng OGK trên máy đó rồi thử lại.")
            return 3
        except httpx.TransportError:
            print("Không tìm thấy máy của phụ huynh. Kiểm tra: hai máy cùng mạng, ứng dụng OGK đang mở và đã được "
                  "cho phép kết nối; nếu vừa cài lại ứng dụng thì tạo lại bộ cài.")
            return 3
        os.replace(ca_new, settings.ca)
        os.replace(pub_new, settings.pubkey)
        for k in ("device_id", "child_id", "access_token", "refresh_token", "tls_pin", "tls_name"):
            store.set(k, new.get(k))
        store.set("server_urls", json.dumps(bundle.urls))
        store.set("server_url", url)
        print(f"Đã ghép đôi: thiết bị {d['device_id']}, trẻ {d['child_id']}")
        return 0
    finally:
        ca_new.unlink(missing_ok=True)
        pub_new.unlink(missing_ok=True)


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
    e.add_argument("--bundle", help="tệp ghep-doi.json từ bộ cài (thay cho --server, --pubkey, --ca, --pin)")
    r = sub.add_parser("run", help="chạy agent ở chế độ console")
    r.add_argument("--no-lock", action="store_true", help="thử nghiệm: chỉ in thông báo, không khóa màn hình thật")
    r.add_argument("--dns", action="store_true", help="đổi DNS hệ thống về 127.0.0.1 / ::1 (cần quyền Admin)")
    r.add_argument("--dns-port", type=int, help="thử nghiệm: bật proxy DNS ở cổng này, không đổi DNS hệ thống")
    r.add_argument("--no-tray", action="store_true", help="không tự khởi chạy tray UI")
    sub.add_parser("status", help="xem trạng thái")
    a = ap.parse_args(argv)

    settings = AgentSettings(**({"server_url": a.server} if getattr(a, "server", None) else {}))
    store = open_store(settings)

    if a.cmd == "enroll" and a.bundle:
        return _enroll_bundle(a.code, a.bundle, settings, store)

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
        store.delete("tls_name")  # ghép kiểu này kiểm chứng chỉ theo địa chỉ trong URL
        store.delete("server_urls")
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
