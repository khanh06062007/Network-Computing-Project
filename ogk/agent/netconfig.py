"""Cấu hình DNS của hệ điều hành và chính sách tắt DoH trên trình duyệt (Windows)."""
from __future__ import annotations

import ipaddress
import re
import subprocess
import winreg

_IFACE_RE = re.compile(r'Configuration for interface "(.+)"', re.IGNORECASE)


def _is_valid_ip(token: str) -> bool:
    try:
        ipaddress.ip_address(token)
        return True
    except ValueError:
        return False


def current_dns(run=subprocess.run) -> dict[str, list[str]]:
    """Đọc DNS tĩnh hiện tại của từng adapter (bỏ qua Loopback; DHCP trả danh sách rỗng)."""
    res = run(["netsh", "interface", "ip", "show", "dnsservers"], capture_output=True, text=True, check=True)
    result: dict[str, list[str]] = {}
    cur_iface: str | None = None
    in_static = False

    for raw_line in res.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            in_static = False
            continue
        m = _IFACE_RE.match(line)
        if m:
            iface = m.group(1)
            in_static = False
            if "loopback" in iface.lower():
                cur_iface = None
            else:
                cur_iface = iface
                result[cur_iface] = []
            continue
        if cur_iface is None:
            continue
        if ":" in line:
            label, val = line.split(":", 1)
            if "statically configured dns" in label.lower():
                in_static = True
                token = val.strip()
                if _is_valid_ip(token):
                    result[cur_iface].append(token)
            else:
                in_static = False
        elif in_static and _is_valid_ip(line):
            result[cur_iface].append(line)

    return result


def point_dns_to_localhost(run=subprocess.run) -> dict[str, list[str]]:
    """Lưu DNS hiện tại rồi trỏ toàn bộ adapter (trừ Loopback) về 127.0.0.1."""
    saved = current_dns(run=run)
    for iface in saved:
        run(["netsh", "interface", "ip", "set", "dns", f"name={iface}", "static", "127.0.0.1"],
            capture_output=True, text=True, check=True)
    return saved


def restore_dns(saved: dict[str, list[str]], run=subprocess.run) -> None:
    """Khôi phục cấu hình DNS từ bản lưu trước đó."""
    for iface, ips in saved.items():
        if not ips:
            run(["netsh", "interface", "ip", "set", "dns", f"name={iface}", "dhcp"],
                capture_output=True, text=True, check=True)
        else:
            run(["netsh", "interface", "ip", "set", "dns", f"name={iface}", "static", ips[0]],
                capture_output=True, text=True, check=True)
            for idx, ip in enumerate(ips[1:], start=2):
                run(["netsh", "interface", "ip", "add", "dns", f"name={iface}", ip, f"index={idx}"],
                    capture_output=True, text=True, check=True)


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
