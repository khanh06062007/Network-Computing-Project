"""Phần chung cho các .spec: icon, thông tin phiên bản hiện trong Properties của file .exe."""
import sys
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo,
                                                 VarStruct, VSVersionInfo)

ROOT = Path(__file__).resolve().parents[1]
VERSION = (1, 0, 1, 0)


def icon(out_dir) -> str:
    sys.path.insert(0, str(ROOT))
    from ogk.tray.__main__ import build_tray_icon

    path = Path(out_dir) / "ogk.ico"
    path.parent.mkdir(parents=True, exist_ok=True)
    build_tray_icon(256).save(path, sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    return str(path)


def version(description: str, filename: str) -> VSVersionInfo:
    v = ".".join(map(str, VERSION[:3]))
    strings = {"CompanyName": "Nhóm đồ án OGK", "FileDescription": description, "FileVersion": v,
               "OriginalFilename": filename, "ProductName": "OGK", "ProductVersion": v}
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=VERSION, prodvers=VERSION),
        kids=[StringFileInfo([StringTable("042A04B0", [StringStruct(k, x) for k, x in strings.items()])]),
              VarFileInfo([VarStruct("Translation", [0x042A, 1200])])])
