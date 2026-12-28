# Bộ cài máy của con: một file, xin quyền Admin. Cần dist/ogk-payload.zip (packaging/build.ps1 tạo trước).
import sys
from pathlib import Path

root = Path(SPECPATH).parent
sys.path.insert(0, SPECPATH)
import common

payload = Path(workpath) / "ogk.zip"
payload.parent.mkdir(parents=True, exist_ok=True)
payload.write_bytes((root / "dist" / "ogk-payload.zip").read_bytes())

a = Analysis(
    [str(root / "packaging" / "run_childsetup.py")],
    pathex=[str(root)],
    datas=[(str(payload), "payload")],
    excludes=["pytest", "tkinter.test", "numpy", "fastapi", "uvicorn", "sqlalchemy", "ogk.server", "ogk.parent"],
)
EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, name="CaiDat-OGK", console=False, uac_admin=True, upx=False,
    icon=common.icon(workpath), version=common.version("OGK - Cài đặt cho máy của con", "CaiDat-OGK.exe"))
