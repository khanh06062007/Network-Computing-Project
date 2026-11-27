"""Kiểm thử cho ogk.agent.netconfig (dùng run và reg giả, không sửa hệ thống thật)."""
import json
from types import SimpleNamespace

import pytest

from ogk.agent.netconfig import (
    current_dhcp_dns,
    current_dns,
    point_dns_to_localhost,
    restore_dns,
    set_browser_doh_policy,
    upstream_from,
)

_GUID_WIFI = "{11111111-1111-1111-1111-111111111111}"
_GUID_ETH = "{22222222-2222-2222-2222-222222222222}"

SAMPLE_PS_JSON = json.dumps([
    {"Name": "Wi-Fi", "InterfaceGuid": _GUID_WIFI},
    {"Name": "Ethernet", "InterfaceGuid": _GUID_ETH},
    {"Name": "Loopback Pseudo-Interface 1", "InterfaceGuid": "{33333333-3333-3333-3333-333333333333}"},
    {"Name": "isatap.{1234}", "InterfaceGuid": "{44444444-4444-4444-4444-444444444444}"},
    {"Name": "Teredo Tunneling", "InterfaceGuid": "{55555555-5555-5555-5555-555555555555}"},
])


class _FakeKey:
    def __init__(self, store: dict, path: str):
        self.store = store
        self.path = path

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeReg:
    HKEY_LOCAL_MACHINE = object()
    KEY_SET_VALUE = 0x0002
    KEY_READ = 0x20019
    REG_SZ = 1
    REG_DWORD = 4

    def __init__(self):
        self.data: dict[str, dict[str, tuple[int, object]]] = {}

    def CreateKeyEx(self, hive, subkey, reserved=0, access=0):
        assert hive is self.HKEY_LOCAL_MACHINE
        self.data.setdefault(subkey, {})
        return _FakeKey(self.data, subkey)

    def OpenKey(self, hive, subkey, reserved=0, access=0):
        assert hive is self.HKEY_LOCAL_MACHINE
        if subkey not in self.data:
            raise FileNotFoundError(subkey)
        return _FakeKey(self.data, subkey)

    def SetValueEx(self, key, name, reserved, val_type, value):
        key.store[key.path][name] = (val_type, value)

    def QueryValueEx(self, key, name):
        bucket = key.store[key.path]
        if name not in bucket:
            raise FileNotFoundError(name)
        val_type, value = bucket[name]
        return value, val_type

    def DeleteValue(self, key, name):
        bucket = key.store[key.path]
        if name not in bucket:
            raise FileNotFoundError(name)
        del bucket[name]


def _seed_iface_dns(
    reg: _FakeReg,
    guid: str,
    v4: str | None = None,
    v6: str | None = None,
    *,
    dhcp_v4: str | None = None,
    dhcp_v6: str | None = None,
) -> None:
    if v4 is not None or dhcp_v4 is not None:
        v4_key = rf"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\{guid}"
        bucket = reg.data.setdefault(v4_key, {})
        if v4 is not None:
            bucket["NameServer"] = (reg.REG_SZ, v4)
        if dhcp_v4 is not None:
            bucket["DhcpNameServer"] = (reg.REG_SZ, dhcp_v4)
    if v6 is not None or dhcp_v6 is not None:
        v6_key = rf"SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters\Interfaces\{guid}"
        bucket = reg.data.setdefault(v6_key, {})
        if v6 is not None:
            bucket["NameServer"] = (reg.REG_SZ, v6)
        if dhcp_v6 is not None:
            bucket["DhcpNameServer"] = (reg.REG_SZ, dhcp_v6)


def test_current_dns_parses_and_skips_loopback():
    calls = []
    reg = _FakeReg()
    _seed_iface_dns(reg, _GUID_WIFI, v4="8.8.8.8,1.1.1.1", v6="2001:4860:4860::8888")

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(stdout=SAMPLE_PS_JSON, returncode=0)

    res = current_dns(run=fake_run, reg=reg)
    assert res == {
        "Wi-Fi": ["8.8.8.8", "1.1.1.1", "2001:4860:4860::8888"],
        "Ethernet": [],
    }
    assert "Loopback Pseudo-Interface 1" not in res
    assert calls[0][0] == "powershell"


def test_current_dns_filters_special_ips_and_zones():
    guid_lan = "{AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}"
    payload = json.dumps({"Name": "LAN", "InterfaceGuid": guid_lan})
    reg = _FakeReg()
    _seed_iface_dns(
        reg,
        guid_lan,
        v4="127.0.0.1,0.0.0.0,9.9.9.9",
        v6="::1 :: fe80::1%12 fec0:0:0:ffff::1 fec0:0:0:ffff::2%1 2620:fe::fe%4",
    )
    res = current_dns(run=lambda cmd, **kw: SimpleNamespace(stdout=payload, returncode=0), reg=reg)
    assert res == {"LAN": ["9.9.9.9", "2620:fe::fe"]}

    reg_lb = _FakeReg()
    _seed_iface_dns(reg_lb, _GUID_WIFI, v4="127.0.0.1", v6="::1")
    only_loopback = json.dumps([{"Name": "Wi-Fi", "InterfaceGuid": _GUID_WIFI}])
    assert current_dns(run=lambda cmd, **kw: SimpleNamespace(stdout=only_loopback, returncode=0), reg=reg_lb) == {"Wi-Fi": []}


@pytest.mark.parametrize(
    "ret,stdout",
    [
        (1, SAMPLE_PS_JSON),
        (0, ""),
        (0, "null"),
        (0, "{bad json"),
        (0, json.dumps([{"Name": "Loopback Pseudo-Interface 1", "InterfaceGuid": "{33333333-3333-3333-3333-333333333333}"}])),
    ],
)
def test_current_dns_raises_on_error_or_no_adapters(ret, stdout):
    with pytest.raises(RuntimeError):
        current_dns(run=lambda cmd, **kw: SimpleNamespace(stdout=stdout, returncode=ret), reg=_FakeReg())


def test_upstream_from_prefers_ipv4_then_ipv6_then_fallback():
    assert upstream_from({"Wi-Fi": ["2001:4860:4860::8888"], "LAN": ["8.8.4.4", "1.1.1.1"]}) == ("8.8.4.4", 53)
    assert upstream_from({"Wi-Fi": ["127.0.0.1", "fe80::1%5", "2001:4860:4860::8888"]}) == ("2001:4860:4860::8888", 53)
    assert upstream_from({"Wi-Fi": ["127.0.0.1", "::1"], "Ethernet": []}) == ("1.1.1.1", 53)


def test_point_dns_to_localhost_and_restore():
    cmds = []
    reg = _FakeReg()
    _seed_iface_dns(reg, _GUID_WIFI, v4="8.8.8.8 1.1.1.1", v6="2001:4860:4860::8888")

    def fake_run(cmd, **kw):
        cmds.append(cmd)
        if cmd[0] == "powershell":
            return SimpleNamespace(stdout=SAMPLE_PS_JSON, returncode=0)
        return SimpleNamespace(stdout="", returncode=0)

    saved = point_dns_to_localhost(run=fake_run, reg=reg)
    assert saved == {
        "Wi-Fi": ["8.8.8.8", "1.1.1.1", "2001:4860:4860::8888"],
        "Ethernet": [],
    }
    netsh_cmds = [c for c in cmds if c[0] == "netsh"]
    assert ["netsh", "interface", "ipv4", "set", "dnsservers", "name=Wi-Fi", "static", "127.0.0.1", "primary"] in netsh_cmds
    assert ["netsh", "interface", "ipv6", "set", "dnsservers", "name=Wi-Fi", "static", "::1", "primary"] in netsh_cmds
    assert ["netsh", "interface", "ipv4", "set", "dnsservers", "name=Ethernet", "static", "127.0.0.1", "primary"] in netsh_cmds
    assert ["netsh", "interface", "ipv6", "set", "dnsservers", "name=Ethernet", "static", "::1", "primary"] in netsh_cmds

    restore_cmds = []
    restore_dns(saved, run=lambda cmd, **kw: restore_cmds.append(cmd) or SimpleNamespace(stdout="", returncode=0))
    assert ["netsh", "interface", "ipv4", "set", "dnsservers", "name=Wi-Fi", "static", "8.8.8.8", "primary"] in restore_cmds
    assert ["netsh", "interface", "ipv4", "add", "dnsservers", "name=Wi-Fi", "1.1.1.1", "index=2"] in restore_cmds
    assert ["netsh", "interface", "ipv6", "set", "dnsservers", "name=Wi-Fi", "static", "2001:4860:4860::8888", "primary"] in restore_cmds
    assert ["netsh", "interface", "ipv4", "set", "dnsservers", "name=Ethernet", "source=dhcp"] in restore_cmds
    assert ["netsh", "interface", "ipv6", "set", "dnsservers", "name=Ethernet", "source=dhcp"] in restore_cmds


def test_point_dns_sets_ipv4_and_ipv6_and_ignores_failures():
    cmds = []
    reg = _FakeReg()
    _seed_iface_dns(reg, _GUID_WIFI, v4="8.8.8.8")

    def flaky_run(cmd, **kw):
        cmds.append(cmd)
        if cmd[0] == "powershell":
            return SimpleNamespace(stdout=SAMPLE_PS_JSON, returncode=0)
        if "ipv6" in cmd:
            return SimpleNamespace(stdout="err", returncode=1)
        if "Ethernet" in " ".join(cmd):
            raise OSError("adapter disconnected")
        return SimpleNamespace(stdout="", returncode=0)

    saved = point_dns_to_localhost(run=flaky_run, reg=reg)
    assert set(saved.keys()) == {"Wi-Fi", "Ethernet"}
    assert len([c for c in cmds if c[0] == "netsh"]) == 4


def test_restore_dns_ipv4_ipv6_and_continues_on_error():
    cmds = []

    def flaky_restore(cmd, **kw):
        cmds.append(cmd)
        if "Wi-Fi" in " ".join(cmd):
            return SimpleNamespace(stdout="err", returncode=1)
        return SimpleNamespace(stdout="", returncode=0)

    restore_dns(
        {"Wi-Fi": ["127.0.0.1", "8.8.8.8"], "Ethernet": []},
        run=flaky_restore,
    )
    # 127.0.0.1 bị bỏ qua nên Wi-Fi dùng static 8.8.8.8 + ipv6 dhcp, và Ethernet vẫn được khôi phục
    assert ["netsh", "interface", "ipv4", "set", "dnsservers", "name=Wi-Fi", "static", "8.8.8.8", "primary"] in cmds
    assert ["netsh", "interface", "ipv4", "set", "dnsservers", "name=Ethernet", "source=dhcp"] in cmds
    assert ["netsh", "interface", "ipv6", "set", "dnsservers", "name=Ethernet", "source=dhcp"] in cmds


def test_set_browser_doh_policy_enable_and_disable():
    reg = _FakeReg()
    set_browser_doh_policy(False, reg=reg)

    set_browser_doh_policy(True, reg=reg)
    assert reg.data[r"SOFTWARE\Policies\Google\Chrome"]["DnsOverHttpsMode"] == (reg.REG_SZ, "off")
    assert reg.data[r"SOFTWARE\Policies\Microsoft\Edge"]["DnsOverHttpsMode"] == (reg.REG_SZ, "off")
    assert reg.data[r"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS"]["Enabled"] == (reg.REG_DWORD, 0)

    set_browser_doh_policy(False, reg=reg)
    assert "DnsOverHttpsMode" not in reg.data[r"SOFTWARE\Policies\Google\Chrome"]
    assert "DnsOverHttpsMode" not in reg.data[r"SOFTWARE\Policies\Microsoft\Edge"]
    assert "Enabled" not in reg.data[r"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS"]


def test_a7_dhcp_adapter_ignores_dhcp_nameserver_and_restores_dhcp():
    reg = _FakeReg()
    _seed_iface_dns(reg, _GUID_WIFI, v4="", dhcp_v4="192.168.1.1 1.1.1.1")
    payload = json.dumps([{"Name": "Wi-Fi", "InterfaceGuid": _GUID_WIFI}])

    saved = current_dns(run=lambda cmd, **kw: SimpleNamespace(stdout=payload, returncode=0), reg=reg)
    assert saved == {"Wi-Fi": []}

    restore_cmds = []
    restore_dns(saved, run=lambda cmd, **kw: restore_cmds.append(cmd) or SimpleNamespace(stdout="", returncode=0))
    assert restore_cmds == [
        ["netsh", "interface", "ipv4", "set", "dnsservers", "name=Wi-Fi", "source=dhcp"],
        ["netsh", "interface", "ipv6", "set", "dnsservers", "name=Wi-Fi", "source=dhcp"],
    ]


def test_a7_static_ipv4_ipv6_reads_nameserver_with_unbraced_guid_and_restores_static():
    reg = _FakeReg()
    raw_guid = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    _seed_iface_dns(reg, f"{{{raw_guid.upper()}}}", v4="8.8.8.8, 1.1.1.1", v6="2001:4860:4860::8888 2606:4700:4700::1111")
    payload = json.dumps([{"Name": "LAN", "InterfaceGuid": raw_guid}])

    saved = current_dns(run=lambda cmd, **kw: SimpleNamespace(stdout=payload, returncode=0), reg=reg)
    assert saved == {"LAN": ["8.8.8.8", "1.1.1.1", "2001:4860:4860::8888", "2606:4700:4700::1111"]}

    restore_cmds = []
    restore_dns(saved, run=lambda cmd, **kw: restore_cmds.append(cmd) or SimpleNamespace(stdout="", returncode=0))
    assert ["netsh", "interface", "ipv4", "set", "dnsservers", "name=LAN", "static", "8.8.8.8", "primary"] in restore_cmds
    assert ["netsh", "interface", "ipv4", "add", "dnsservers", "name=LAN", "1.1.1.1", "index=2"] in restore_cmds
    assert ["netsh", "interface", "ipv6", "set", "dnsservers", "name=LAN", "static", "2001:4860:4860::8888", "primary"] in restore_cmds
    assert ["netsh", "interface", "ipv6", "add", "dnsservers", "name=LAN", "2606:4700:4700::1111", "index=2"] in restore_cmds


def test_a8_vietnamese_adapter_name_and_utf8_encoding():
    reg = _FakeReg()
    _seed_iface_dns(reg, _GUID_WIFI, v4="8.8.8.8")
    payload = json.dumps([{"Name": "Mạng Wi-Fi 1", "InterfaceGuid": _GUID_WIFI}], ensure_ascii=False)
    seen: list[tuple[list[str], dict]] = []

    def fake_run(cmd, **kw):
        seen.append((cmd, kw))
        return SimpleNamespace(stdout=payload, returncode=0)

    res = current_dns(run=fake_run, reg=reg)
    assert res == {"Mạng Wi-Fi 1": ["8.8.8.8"]}
    cmd, kw = seen[0]
    assert cmd[0] == "powershell"
    assert cmd[-1].startswith("[Console]::OutputEncoding=[Text.Encoding]::UTF8;")
    assert "Get-NetAdapter" in cmd[-1]
    assert kw.get("encoding") == "utf-8"


def test_a9_upstream_from_uses_dhcp_ipv4_while_saved_stays_empty():
    reg = _FakeReg()
    _seed_iface_dns(
        reg,
        _GUID_WIFI,
        v4="",
        dhcp_v4="127.0.0.1 192.168.1.1 8.8.8.8",
        dhcp_v6="::1 fe80::1%3 fec0:0:0:ffff::1 2001:4860:4860::8888",
    )
    payload = json.dumps([{"Name": "Wi-Fi", "InterfaceGuid": _GUID_WIFI}])
    seen: list[tuple[list[str], dict]] = []

    def fake_run(cmd, **kw):
        seen.append((cmd, kw))
        return SimpleNamespace(stdout=payload, returncode=0)

    saved = current_dns(run=fake_run, reg=reg)
    assert saved == {"Wi-Fi": []}

    dhcp = current_dhcp_dns(run=fake_run, reg=reg)
    assert dhcp == {"Wi-Fi": ["192.168.1.1", "8.8.8.8", "2001:4860:4860::8888"]}
    assert seen[-1][0][-1].startswith("[Console]::OutputEncoding=[Text.Encoding]::UTF8;")
    assert seen[-1][1].get("encoding") == "utf-8"

    # DHCP IPv4 được chọn cả khi truyền dhcp tường minh lẫn qua run/reg
    assert upstream_from(saved, dhcp) == ("192.168.1.1", 53)
    assert upstream_from(saved, run=fake_run, reg=reg) == ("192.168.1.1", 53)

    # Thứ tự ưu tiên: static IPv4 > DHCP IPv4 > static IPv6 > DHCP IPv6 > fallback
    assert upstream_from({"Wi-Fi": ["9.9.9.9"]}, {"Wi-Fi": ["192.168.1.1"]}) == ("9.9.9.9", 53)
    assert upstream_from({"Wi-Fi": ["2001:4860:4860::8844"]}, {"Wi-Fi": ["192.168.1.1"]}) == ("192.168.1.1", 53)
    assert upstream_from({"Wi-Fi": ["2001:4860:4860::8844"]}, {"Wi-Fi": ["2001:4860:4860::8888"]}) == ("2001:4860:4860::8844", 53)
    assert upstream_from({"Wi-Fi": []}, {"Wi-Fi": ["127.0.0.1", "fe80::1", "2001:4860:4860::8888"]}) == ("2001:4860:4860::8888", 53)
    assert upstream_from({"Wi-Fi": []}, {"Wi-Fi": ["127.0.0.1", "::1"]}) == ("1.1.1.1", 53)

    # Lỗi đọc DHCP trong upstream_from fallback an toàn về 1.1.1.1
    assert upstream_from(
        {"Wi-Fi": []},
        run=lambda cmd, **kw: SimpleNamespace(stdout="", returncode=1),
        reg=reg,
    ) == ("1.1.1.1", 53)


def test_a10_firefox_doh_policy_sets_and_deletes_locked():
    reg = _FakeReg()
    ff_key = r"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS"

    set_browser_doh_policy(True, reg=reg)
    assert reg.data[ff_key]["Enabled"] == (reg.REG_DWORD, 0)
    assert reg.data[ff_key]["Locked"] == (reg.REG_DWORD, 1)

    set_browser_doh_policy(False, reg=reg)
    assert "Enabled" not in reg.data[ff_key]
    assert "Locked" not in reg.data[ff_key]
