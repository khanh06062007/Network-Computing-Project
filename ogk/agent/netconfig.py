"""Cấu hình DNS của hệ điều hành và chính sách tắt DoH trên trình duyệt (Windows)."""
from __future__ import annotations

import ipaddress
import json
import logging
import subprocess
import winreg

log = logging.getLogger("ogk.agent")

_PS_GET_DNS_CMD = [
    "powershell",
    "-NoProfile",
    "-NonInteractive",
    "-Command",
    "Get-DnsClientServerAddress | Select-Object InterfaceAlias,AddressFamily,ServerAddresses | ConvertTo-Json -Compress",
]
_SKIP_ADAPTERS = ("loopback", "isatap", "teredo")
_WIN_SITE_LOCAL_DNS = ipaddress.IPv6Network("fec0:0:0:ffff::/64")


def _parse_usable_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    clean = raw.split("%", 1)[0].strip()
    if not clean:
        return None
    try:
        ip = ipaddress.ip_address(clean)
    except ValueError:
        return None
    if ip.is_loopback or ip.is_unspecified or ip.is_link_local:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip in _WIN_SITE_LOCAL_DNS:
        return None
    return ip


def current_dns(run=subprocess.run) -> dict[str, list[str]]:
    """Đọc DNS hiện tại của từng adapter qua PowerShell (bỏ qua loopback/link-local/ảo)."""
    res = run(_PS_GET_DNS_CMD, capture_output=True, text=True, check=False)
    stdout = (res.stdout or "").strip()
    if res.returncode != 0 or not stdout or stdout.lower() == "null":
        raise RuntimeError("Không đọc được cấu hình DNS hiện tại")

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Dữ liệu DNS JSON không hợp lệ: {exc}") from exc

    rows = [data] if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise RuntimeError("Định dạng danh sách adapter không hợp lệ")

    result: dict[str, list[str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        alias = str(row.get("InterfaceAlias") or "").strip()
        if not alias or any(skip in alias.lower() for skip in _SKIP_ADAPTERS):
            continue
        bucket = result.setdefault(alias, [])
        addrs = row.get("ServerAddresses") or []
        if isinstance(addrs, str):
            addrs = [addrs]
        for raw in addrs:
            ip = _parse_usable_ip(str(raw))
            if ip is not None:
                s = str(ip)
                if s not in bucket:
                    bucket.append(s)

    if not result:
        raise RuntimeError("Không tìm thấy adapter mạng nào")
    return result


def upstream_from(saved: dict[str, list[str]]) -> tuple[str, int]:
    """Chọn DNS upstream đầu tiên hợp lệ từ saved (ưu tiên IPv4, mặc định 1.1.1.1)."""
    for family in (4, 6):
        for ips in saved.values():
            for raw in ips:
                ip = _parse_usable_ip(str(raw))
                if ip is not None and ip.version == family:
                    return str(ip), 53
    return "1.1.1.1", 53


def _run_netsh(run, cmd: list[str]) -> None:
    try:
        res = run(cmd, capture_output=True, text=True, check=False)
    except Exception as exc:
        log.warning("Lỗi chạy lệnh netsh %s: %s", cmd, exc)
        return
    if res.returncode != 0:
        detail = (getattr(res, "stderr", "") or getattr(res, "stdout", "") or "").strip()
        log.warning("Lệnh netsh thất bại (%s) %s: %s", res.returncode, cmd, detail)


def point_dns_to_localhost(run=subprocess.run) -> dict[str, list[str]]:
    """Lưu DNS hiện tại rồi trỏ IPv4/IPv6 của mọi adapter về 127.0.0.1 / ::1."""
    saved = current_dns(run=run)
    for iface in saved:
        _run_netsh(run, ["netsh", "interface", "ipv4", "set", "dnsservers", f"name={iface}", "static", "127.0.0.1", "primary"])
        _run_netsh(run, ["netsh", "interface", "ipv6", "set", "dnsservers", f"name={iface}", "static", "::1", "primary"])
    return saved


def restore_dns(saved: dict[str, list[str]], run=subprocess.run) -> None:
    """Khôi phục cấu hình DNS IPv4 và IPv6 cho từng adapter từ bản lưu trước đó."""
    for iface, ips in saved.items():
        v4: list[str] = []
        v6: list[str] = []
        for raw in ips:
            clean = str(raw).split("%", 1)[0].strip()
            try:
                ip = ipaddress.ip_address(clean)
            except ValueError:
                continue
            if ip.is_loopback:
                continue
            if ip.version == 4:
                v4.append(str(ip))
            else:
                v6.append(str(ip))

        for family, addrs in (("ipv4", v4), ("ipv6", v6)):
            if not addrs:
                _run_netsh(run, ["netsh", "interface", family, "set", "dnsservers", f"name={iface}", "source=dhcp"])
            else:
                _run_netsh(run, ["netsh", "interface", family, "set", "dnsservers", f"name={iface}", "static", addrs[0], "primary"])
                for idx, ip in enumerate(addrs[1:], start=2):
                    _run_netsh(run, ["netsh", "interface", family, "add", "dnsservers", f"name={iface}", ip, f"index={idx}"])


def set_browser_doh_policy(enabled: bool, *, reg=winreg) -> None:
    """Bật/tắt policy tắt DNS-over-HTTPS cho Chrome, Edge và Firefox trong HKLM."""
    policies = (
        (r"SOFTWARE\Policies\Google\Chrome", "DnsOverHttpsMode", reg.REG_SZ, "off"),
        (r"SOFTWARE\Policies\Microsoft\Edge", "DnsOverHttpsMode", reg.REG_SZ, "off"),
        (r"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS", "Enabled", reg.REG_DWORD, 0),
    )
    for subkey, val_name, val_type, val_data in policies:
        if enabled:
            with reg.CreateKeyEx(reg.HKEY_LOCAL_MACHINE, subkey, 0, reg.KEY_SET_VALUE) as key:
                reg.SetValueEx(key, val_name, 0, val_type, val_data)
        else:
            try:
                with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, subkey, 0, reg.KEY_SET_VALUE) as key:
                    reg.DeleteValue(key, val_name)
            except FileNotFoundError:
                pass
