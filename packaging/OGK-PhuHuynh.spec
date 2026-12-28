# App phụ huynh: một file, nhấp đúp là chạy. Cần dist/CaiDat-OGK.exe (packaging/build.ps1 tạo trước).
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

root = Path(SPECPATH).parent
sys.path.insert(0, SPECPATH)
import common

a = Analysis(
    [str(root / "packaging" / "run_parent.py")],
    pathex=[str(root)],
    datas=[
        (str(root / "dist" / "CaiDat-OGK.exe"), "child"),
        (str(root / "ogk" / "server" / "templates"), "ogk/server/templates"),
        (str(root / "ogk" / "server" / "web" / "static"), "ogk/server/web/static"),
        *collect_data_files("tzdata"),
    ],
    hiddenimports=[*collect_submodules("ogk.server"), *collect_submodules("uvicorn"), *collect_submodules("websockets"),
                   *collect_submodules("passlib.handlers"), "argon2", "pystray._win32"],
    excludes=["pytest", "tkinter.test", "numpy"],
)
EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, name="OGK-PhuHuynh", console=False, upx=False,
    icon=common.icon(workpath), version=common.version("OGK - Quản lý máy của con", "OGK-PhuHuynh.exe"))
