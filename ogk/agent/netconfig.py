"""Cấu hình DNS của hệ điều hành và chính sách tắt DoH trên trình duyệt (Windows)."""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import subprocess
import winreg

log = logging.getLogger("ogk.agent")

_PS_GET_DNS_CMD = [
    "powershell",
    "-NoProfile",
    "-NonInteractive",
    "-Command",
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-NetAdapter | Select-Object Name,InterfaceGuid | ConvertTo-Json -Compress",
]
_SKIP_ADAPTERS = ("loopback", "isatap", "teredo")
_WIN_SITE_LOCAL_DNS = ipaddress.IPv6Network("fec0:0:0:ffff::/64")
_TCPIP_IFACE_PATHS = (
    r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces",
    r"SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters\Interfaces",
)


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


def _guid_candidates(raw_guid: str) -> list[str]:
    g = raw_guid.strip()
    inner = g.strip("{}")
    braced = f"{{{inner}}}"
    return list(dict.fromkeys([braced, braced.upper(), braced.lower(), g]))


def _read_nameservers(reg, base_path: str, guid: str, value_name: str) -> list[str]:
    """Đọc và lọc danh sách IP DNS hợp lệ từ giá trị registry của một interface."""
    for cand in _guid_candidates(guid):
        subkey = f"{base_path}\\{cand}"
        try:
            with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, subkey) as key:
                try:
                    raw_val, _ = reg.QueryValueEx(key, value_name)
                except (FileNotFoundError, OSError):
                    return []
        except (FileNotFoundError, OSError):
            continue

        ips: list[str] = []
        for token in re.split(r"[\s,]+", str(raw_val or "").strip()):
            ip = _parse_usable_ip(token)
            if ip is not None:
                s = str(ip)
                if s not in ips:
                    ips.append(s)
        return ips
    return []


def _list_adapters(run=subprocess.run) -> list[tuple[str, str]]:
    """Lấy danh sách (tên adapter, InterfaceGuid) qua PowerShell UTF-8."""
    res = run(_PS_GET_DNS_CMD, capture_output=True, text=True, encoding="utf-8", check=False)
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

    adapters: list[tuple[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("Name") or "").strip()
        guid = str(row.get("InterfaceGuid") or "").strip()
        if not name or not guid or any(skip in name.lower() for skip in _SKIP_ADAPTERS):
            continue
        adapters.append((name, guid))

    if not adapters:
        raise RuntimeError("Không tìm thấy adapter mạng nào")
    return adapters


def _read_adapter_dns(value_name: str, run=subprocess.run, *, reg=winreg) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for name, guid in _list_adapters(run=run):
        bucket = result.setdefault(name, [])
        for base_path in _TCPIP_IFACE_PATHS:
            for ip_str in _read_nameservers(reg, base_path, guid, value_name):
                if ip_str not in bucket:
                    bucket.append(ip_str)
    return result


def current_dns(run=subprocess.run, *, reg=winreg) -> dict[str, list[str]]:
    """Đọc DNS tĩnh hiện tại của từng adapter (PowerShell lấy adapter, registry đọc NameServer)."""
    return _read_adapter_dns("NameServer", run=run, reg=reg)


def current_dhcp_dns(run=subprocess.run, *, reg=winreg) -> dict[str, list[str]]:
    """Đọc DNS do DHCP cấp hiện tại của từng adapter từ giá trị DhcpNameServer."""
    return _read_adapter_dns("DhcpNameServer", run=run, reg=reg)


def _first_ip(source: dict[str, list[str]] | None, family: int) -> str | None:
    if not source:
        return None
    for ips in source.values():
        for raw in ips:
            ip = _parse_usable_ip(str(raw))
            if ip is not None and ip.version == family:
                return str(ip)
    return None


def upstream_from(
    saved: dict[str, list[str]],
    dhcp: dict[str, list[str]] | None = None,
    *,
    run=None,
    reg=None,
) -> tuple[str, int]:
    """Chọn DNS upstream hợp lệ: static IPv4 > DHCP IPv4 > static IPv6 > DHCP IPv6 > 1.1.1.1."""
    if dhcp is None and (run is not None or reg is not None):
        try:
            dhcp = current_dhcp_dns(run=run or subprocess.run, reg=reg or winreg)
        except Exception:
            dhcp = {}

    for source, family in ((saved, 4), (dhcp, 4), (saved, 6), (dhcp, 6)):
        ip = _first_ip(source, family)
        if ip is not None:
            return ip, 53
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


def point_dns_to_localhost(run=subprocess.run, *, reg=winreg) -> dict[str, list[str]]:
    """Lưu DNS hiện tại rồi trỏ IPv4/IPv6 của mọi adapter về 127.0.0.1 / ::1."""
    saved = current_dns(run=run, reg=reg)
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
        (r"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS", "Locked", reg.REG_DWORD, 1),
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
