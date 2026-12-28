"""Điểm vào CaiDat-OGK.exe / Go-OGK.exe: không tham số = cài; --uninstall = gỡ; --smoke-out = tự kiểm bản đóng gói."""
import argparse
import ctypes
import os
import sys
from pathlib import Path

from ogk.childsetup.app import App
from ogk.childsetup.installer import Installer, delete_on_reboot
from ogk.common.pairing import BUNDLE_FILE


def payload_zip() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "payload" / "ogk.zip"
    return Path(__file__).resolve().parents[2] / "dist" / "ogk-payload.zip"


def _is_admin() -> bool:
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def _message(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, "OGK", 0x30)


def _first_instance() -> bool:
    """Chỉ một bộ cài/gỡ chạy cùng lúc; mutex tự nhả khi tiến trình kết thúc."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    return bool(k32.CreateMutexW(None, False, "Global\\OGK-CaiDat")) and ctypes.get_last_error() != 183


def _smoke(installer: Installer, out: Path) -> int:
    try:
        installer.check_payload()
        App(installer).close()
        App(installer, uninstall=True).close()
    except Exception as exc:
        out.write_text(f"LỖI: {type(exc).__name__}: {exc}", encoding="utf-8")
        return 1
    out.write_text("OK", encoding="utf-8")
    return 0


def main(argv=None) -> int:
    for name in ("stdout", "stderr"):  # bản đóng gói không có console: tránh lỗi khi thư viện in ra
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    ap = argparse.ArgumentParser(prog="CaiDat-OGK")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--smoke-out", type=Path)
    a = ap.parse_args(argv)

    exe = Path(sys.executable)
    installer = Installer(exe.parent / BUNDLE_FILE, payload_zip())
    if a.smoke_out:
        return _smoke(installer, a.smoke_out)
    if not _is_admin():
        _message("Cần quyền quản trị để cài hoặc gỡ OGK.\n\n"
                 "Hãy mở lại, và chọn “Yes” (Có) khi Windows hỏi.")
        return 1
    try:
        if a.uninstall and installer.relocate():
            return 0
    except OSError:
        _message("Chưa mở được bộ gỡ. Hãy khởi động lại máy rồi thử lại.")
        return 1
    if not _first_instance():
        _message("Bộ cài OGK đang mở rồi. Hãy tìm cửa sổ đó trên màn hình.")
        return 1
    try:
        return 0 if App(installer, uninstall=a.uninstall).run() else 1
    finally:
        if a.uninstall and getattr(sys, "frozen", False):
            delete_on_reboot(exe)


if __name__ == "__main__":
    sys.exit(main())
