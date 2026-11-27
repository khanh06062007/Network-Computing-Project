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
$tray = Join-Path $data "tray"
$svc = Join-Path $root "ogk\agent\service.py"

if ($Uninstall) {
    & sc.exe stop OGKAgent | Out-Null
    & $py $svc remove
    & $py -c "from ogk.agent.netconfig import set_browser_doh_policy; set_browser_doh_policy(False)"
    & $py -c "import json; from ogk.agent.config import AgentSettings; from ogk.agent.store import LocalStore; from ogk.agent.netconfig import current_dns, restore_dns; db = AgentSettings().data / 'agent.db'; raw = LocalStore(db).get('saved_dns') if db.exists() else None; saved = json.loads(raw) if raw else {k: [] for k in current_dns()}; restore_dns(saved)"
    if ($Purge) { Remove-Item -Recurse -Force $data }
    Write-Host "Đã gỡ OGK Agent."
    return
}

# 1. Thư mục dữ liệu: chỉ SYSTEM và Administrators được ghi; thư mục tray cho Users quyền đọc token IPC
New-Item -ItemType Directory -Force $data | Out-Null
& icacls $data /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null
New-Item -ItemType Directory -Force $tray | Out-Null
& icacls $tray /grant "*S-1-5-32-545:(OI)(CI)RX" | Out-Null

# 2. Tắt DNS-over-HTTPS trên trình duyệt (enabled=True là bật policy chặn DoH)
& $py -c "from ogk.agent.netconfig import set_browser_doh_policy; set_browser_doh_policy(True)"

# 3. Đăng ký service (host là python.exe của venv), tự khởi động cùng Windows
& $py $svc --startup auto install

# 4. Recovery Options của SCM: bị dừng bất thường thì khởi động lại
& sc.exe failure OGKAgent reset= 86400 actions= restart/5000/restart/5000/restart/30000 | Out-Null

& sc.exe start OGKAgent | Out-Null
& sc.exe query OGKAgent
& icacls $data
