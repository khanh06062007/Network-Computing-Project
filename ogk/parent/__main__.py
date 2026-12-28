"""Điểm vào `python -m ogk.parent` / OGK-PhuHuynh.exe."""
import argparse
import json
import logging
import os
import socket
import ssl
import sys
import tempfile
import time
import traceback
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

import httpx

from ogk.common.pairing import BUNDLE_FILE, SERVER_NAME, Bundle, discovery_query, parse_discovery_reply
from ogk.parent import core
from ogk.tray.__main__ import acquire_single_instance

MUTEX = "Local\\OGK-PhuHuynh"


def _setup_log(d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(d / "ogk.log", maxBytes=512_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _open_running(timeout: float = 20) -> bool:
    """Bản thứ hai: chờ bản đang chạy sẵn sàng rồi mở trang quản lý."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{core.WEB_PORT}/health", timeout=2, trust_env=False).json() == {"status": "ok"}:
                webbrowser.open(core.ParentServer(core.data_dir()).dashboard_url)
                return True
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(0.5)
    return False


def _message(text: str) -> None:
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, text, "OGK", 0x30)  # MB_ICONWARNING


def _smoke(out: str | None) -> int:
    """Kiểm bản đóng gói đủ thư viện và tệp đi kèm; dùng cổng tạm, thư mục tạm, không đổi gì trên máy."""
    steps: list[str] = []
    error = None
    try:
        with tempfile.TemporaryDirectory(prefix="ogk-smoke-", ignore_cleanup_errors=True) as tmp:
            server = core.ParentServer(Path(tmp) / "data", port=0, web_port=0, discovery_port=0,
                                       host="127.0.0.1")
            server.start()
            try:
                steps.append("server")
                ctx = ssl.create_default_context(cafile=str(server.paths.ca_cert))
                with httpx.Client(verify=ctx, trust_env=False, timeout=10) as c:
                    c.get(f"https://127.0.0.1:{server.port}/health",
                          extensions={"sni_hostname": SERVER_NAME}).raise_for_status()
                    steps.append("https")
                    base = f"http://127.0.0.1:{server.web_port}"
                    c.get(f"{base}/health").raise_for_status()
                    c.get(f"{base}/web/login").raise_for_status()
                    c.get(f"{base}/static/app.css").raise_for_status()
                    c.post(f"{base}/auth/register",
                           json={"email": "smoke@example.com", "password": "matkhau-thu-123"}).raise_for_status()
                    steps.append("web")
                pin = core.server_pin(server.paths)
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.settimeout(5)
                    s.sendto(discovery_query(pin), ("127.0.0.1", server.discovery_port))
                    if parse_discovery_reply(s.recvfrom(1024)[0], pin) != server.port:
                        raise RuntimeError("trả lời tìm server sai")
                steps.append("discovery")
                kit = core.make_child_kit(Path(tmp) / "kit", server.paths, core.installer_path(),
                                          server.addresses() or ["https://192.168.1.2:8443"])
                Bundle.load(kit / BUNDLE_FILE)
                steps.append("kit")
                _smoke_window(server)
                steps.append("window")
            finally:
                server.stop()
    except Exception:
        error = traceback.format_exc()
    if out:
        Path(out).write_text(json.dumps({"ok": error is None, "steps": steps, "error": error}, ensure_ascii=False,
                                        indent=2), encoding="utf-8")
    return 0 if error is None else 1


def _smoke_window(server) -> None:
    import tkinter as tk

    import pystray

    from ogk.parent.app import ParentApp, build_tray_icon, enable_dpi
    enable_dpi()
    pystray.Icon("OGK-smoke", build_tray_icon())  # chỉ dựng, không hiện
    root = tk.Tk()
    root.withdraw()
    ParentApp(root, server)
    root.update_idletasks()
    root.destroy()


def main(argv: list[str] | None = None) -> int:
    for name in ("stdout", "stderr"):  # bản đóng gói không có console
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    p = argparse.ArgumentParser(prog="OGK-PhuHuynh")
    p.add_argument("--minimized", action="store_true", help="chạy ẩn cửa sổ, chỉ hiện biểu tượng khay")
    p.add_argument("--firewall", action="store_true", help="mở tường lửa cho mạng nhà (cần quyền quản trị)")
    p.add_argument("--smoke", action="store_true", help="tự kiểm tra rồi thoát")
    p.add_argument("--smoke-out", metavar="PATH", help="ghi kết quả tự kiểm tra ra tệp")
    a = p.parse_args(argv)
    if a.firewall:
        return 0 if core.apply_firewall() else 1
    if a.smoke or a.smoke_out:
        return _smoke(a.smoke_out)

    mutex = acquire_single_instance(MUTEX)  # giữ handle suốt đời tiến trình
    if mutex is None:
        if not a.minimized and not _open_running():
            _message("OGK đang chạy nhưng chưa sẵn sàng.\nHãy bấm biểu tượng OGK ở góc phải dưới màn hình để xem.")
        return 0
    try:
        _setup_log(core.data_dir())
        from ogk.parent.app import run
        run(minimized=a.minimized)
    except Exception:
        logging.getLogger("ogk.parent").exception("App dừng vì lỗi")
        _message("OGK gặp lỗi và phải dừng. Hãy mở lại ứng dụng.\n"
                 f"Nhật ký lỗi nằm trong thư mục:\n{core.data_dir()}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
