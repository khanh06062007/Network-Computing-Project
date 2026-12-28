# Build dist\OGK-PhuHuynh.exe (đưa cho phụ huynh): powershell -ExecutionPolicy Bypass -File packaging\build.ps1
# Thứ tự: OGK (thư mục, chạy trên máy con) → ogk-payload.zip → CaiDat-OGK.exe → OGK-PhuHuynh.exe (chứa sẵn bộ cài)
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
function Build-Spec($name) {
    & $py -m PyInstaller --noconfirm --distpath "$root\dist" --workpath "$env:TEMP\ogk-pyinstaller" "$PSScriptRoot\$name.spec"
    if ($LASTEXITCODE -ne 0) { throw "Build $name lỗi" }
}
Build-Spec "OGK"
& $py -c "import shutil, sys; shutil.make_archive(sys.argv[1], 'zip', sys.argv[2], 'OGK')" "$root\dist\ogk-payload" "$root\dist"
if ($LASTEXITCODE -ne 0) { throw "Nén ogk-payload.zip lỗi" }
Build-Spec "CaiDat-OGK"
Build-Spec "OGK-PhuHuynh"
Get-FileHash "$root\dist\OGK-PhuHuynh.exe", "$root\dist\CaiDat-OGK.exe" | Format-List Path, Hash
