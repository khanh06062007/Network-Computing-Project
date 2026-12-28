# PyInstaller one-folder: dist/OGK/OGK.exe (console). Build: packaging\build.ps1
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

root = Path(SPECPATH).parent
sys.path.insert(0, SPECPATH)
import common

# Đường dẫn dữ liệu giữ nguyên cấu trúc thư mục nguồn: code dùng Path(__file__) nên khi đóng gói
# nó tự trỏ vào sys._MEIPASS (dist/OGK/_internal/...).
datas = [
    (str(root / "data" / "categories.csv"), "data"),
    (str(root / "ogk" / "server" / "templates"), "ogk/server/templates"),
    (str(root / "ogk" / "server" / "web" / "static"), "ogk/server/web/static"),
    *collect_data_files("tzdata"),
]

hiddenimports = [
    *collect_submodules("ogk"),
    *collect_submodules("uvicorn"),  # loop/protocol/lifespan nạp động theo tên
    *collect_submodules("websockets"),
    *collect_submodules("passlib.handlers"),
    "argon2",
    "pystray._win32",
    "win32timezone",
    "win32serviceutil",
    "servicemanager",
]

a = Analysis(
    [str(root / "ogk" / "__main__.py")],
    pathex=[str(root)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["pytest", "tkinter.test"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="OGK", console=True, upx=False,
          icon=common.icon(workpath), version=common.version("OGK - Hỗ trợ sử dụng máy tính", "OGK.exe"))
coll = COLLECT(exe, a.binaries, a.datas, name="OGK", upx=False)
