"""Điểm vào `python -m ogk.tray`: biểu tượng khay hệ thống luôn hiển thị cho trẻ."""
import ctypes
import logging
import os
import sys
import threading
from ctypes import wintypes

import pystray
from PIL import Image, ImageDraw

from ogk.agent import winsys
from ogk.agent.config import AgentSettings
from ogk.agent.ipc import load_tray_token
from ogk.tray.app import STARTUP_NOTICE_TEXT, IpcClient, TrayController, format_tooltip
from ogk.tray.windows import TrayWindows

log = logging.getLogger("ogk.tray")

TRAY_MUTEX = "Local\\OGK-Tray"
_ERROR_ALREADY_EXISTS = 183


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    return k


def acquire_single_instance(name: str = TRAY_MUTEX) -> int | None:
    """Giữ mutex có tên; trả None nếu đã có tray khác giữ (watchdog khởi chạy lại không sinh 2 biểu tượng)."""
    k = _kernel32()
    h = k.CreateMutexW(None, False, name)
    if not h:
        return None
    if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
        k.CloseHandle(h)
        return None
    return h


def release_single_instance(handle: int) -> None:
    _kernel32().CloseHandle(handle)


def build_tray_icon(size: int = 64) -> Image.Image:
    """Vẽ biểu tượng lá chắn xanh đơn giản cho khay hệ thống."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = size // 8
    draw.ellipse((pad, pad, size - pad, size - pad), fill=(37, 99, 235, 255))
    inner = size // 4
    draw.ellipse((inner, inner, size - inner, size - inner), fill=(255, 255, 255, 255))
    center = size // 2
    draw.line((center, center - size // 6, center, center), fill=(37, 99, 235, 255), width=max(2, size // 16))
    draw.line((center, center, center + size // 7, center + size // 12), fill=(37, 99, 235, 255), width=max(2, size // 16))
    return img


def should_run(argv: list[str], mutex_existed: bool) -> bool:
    """Tray agent khởi chạy (--from-agent) luôn chạy; chạy tay thì chỉ một phiên."""
    return "--from-agent" in argv or not mutex_existed


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    mutex = acquire_single_instance()  # giữ handle suốt đời tiến trình
    if not should_run(argv, mutex is None):
        return  # đã có tray đang chạy: thoát lặng lẽ, mã 0
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = AgentSettings()
    port = int(os.environ.get("OGK_IPC_PORT", "47800"))
    token = load_tray_token(settings.data)
    client = IpcClient(f"http://127.0.0.1:{port}", token)
    stop = threading.Event()

    windows = TrayWindows(
        fetch_summary=lambda: (client.get_report(), ctrl.last_status),
        fetch_rule_log=client.get_rule_log,
        submit_request=lambda k, s, n: ctrl.submit_request(k, subject=s, note=n),
    )

    icon: pystray.Icon | None = None

    def on_status(status: dict) -> None:
        if icon is not None:
            icon.title = format_tooltip(status)

    def on_toast(notice: dict) -> None:
        if icon is not None:
            icon.notify(notice.get("message", ""), notice.get("title", "OGK"))

    ctrl = TrayController(
        client,
        on_status=on_status,
        on_toast=on_toast,
        on_grace=windows.show_grace,
        on_block=windows.show_block,
        idle_fn=winsys.user_idle_seconds,
        is_block_open=windows.is_block_open,
        poll_interval=1.0,
        heartbeat_interval=5.0,
        on_rejected=lambda: icon.stop() if icon is not None else None,  # không phải tray của agent
    )

    menu = pystray.Menu(
        pystray.MenuItem("Hôm nay em đã dùng gì", lambda *_: windows.show_today_summary()),
        pystray.MenuItem("Nhật ký thay đổi luật", lambda *_: windows.show_rule_log()),
        pystray.MenuItem("Xin thêm giờ", lambda *_: windows.show_request_dialog("more_time", "")),
    )
    icon = pystray.Icon("OGK", build_tray_icon(), title="OGK", menu=menu)

    def setup(ic: pystray.Icon) -> None:
        ic.visible = True
        windows.start()
        ic.notify(STARTUP_NOTICE_TEXT, "OGK")
        threading.Thread(target=ctrl.run_loop, args=(stop,), name="ogk-tray-ipc", daemon=True).start()

    try:
        icon.run(setup=setup)
    finally:
        stop.set()
        windows.stop()
        client.close()


if __name__ == "__main__":
    main()
