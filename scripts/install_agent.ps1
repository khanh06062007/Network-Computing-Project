# Cài OGK Agent thành Windows Service. Chạy trong PowerShell "Run as Administrator":
#   powershell -ExecutionPolicy Bypass -File scripts\install_agent.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\install_agent.ps1 -Uninstall [-Purge]
# Trước đó: ghép đôi bằng  .venv\Scripts\python -m ogk.agent enroll --server URL --code MA8KYTU --pubkey certs\policy_signing.pub.pem
param([switch]$Uninstall, [switch]$Purge)
$ErrorActionPreference = "Stop"

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Cần chạy PowerShell bằng quyền Administrator."
}

$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
$data = Join-Path $env:ProgramData "OGK"
$svc = Join-Path $root "ogk\agent\service.py"

if ($Uninstall) {
    & sc.exe stop OGKAgent | Out-Null
    & $py $svc remove
    if ($Purge) { Remove-Item -Recurse -Force $data }
    Write-Host "Đã gỡ OGK Agent."
    return
}

# 1. Thư mục dữ liệu: chỉ SYSTEM và Administrators được ghi, Users không có quyền — kho chứa token thiết bị (F5 — Đặc quyền cục bộ)
New-Item -ItemType Directory -Force $data | Out-Null
& icacls $data /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null

# 2. Đăng ký service (host là python.exe của venv), tự khởi động cùng Windows
& $py $svc --startup auto install

# 3. Recovery Options của SCM: bị dừng bất thường thì khởi động lại
& sc.exe failure OGKAgent reset= 86400 actions= restart/5000/restart/5000/restart/30000 | Out-Null

& sc.exe start OGKAgent | Out-Null
& sc.exe query OGKAgent
& icacls $data
