# Build dist\OGK\OGK.exe: powershell -ExecutionPolicy Bypass -File packaging\build.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$py = Join-Path $root ".venv\Scripts\python.exe"

& $py -c "import importlib.util, sys; sys.exit(importlib.util.find_spec('PyInstaller') is None)"
if ($LASTEXITCODE -ne 0) {
    & $py -m pip install pyinstaller
    if ($LASTEXITCODE -ne 0) { exit 1 }
}
# Thư mục trong OneDrive bị gắn thuộc tính chỉ đọc → PyInstaller xóa bản cũ lỗi "Access is denied".
# Bỏ thuộc tính rồi tự xóa dist\OGK; workpath để ngoài OneDrive.
$dist = Join-Path $root "dist\OGK"
if (Test-Path $dist) {
    attrib -R "$dist\*" /S /D | Out-Null
    Remove-Item -Recurse -Force $dist
}
& $py -m PyInstaller --noconfirm --clean --distpath "$root\dist" --workpath "$env:TEMP\ogk-pyinstaller" "$PSScriptRoot\OGK.spec"
exit $LASTEXITCODE
