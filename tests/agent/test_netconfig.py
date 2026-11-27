"""Kiểm thử cho ogk.agent.netconfig (dùng run và reg giả, không sửa hệ thống thật)."""
import json
from types import SimpleNamespace

import pytest

from ogk.agent.netconfig import (
    current_dns,
    point_dns_to_localhost,
    restore_dns,
    set_browser_doh_policy,
    upstream_from,
)

SAMPLE_PS_JSON = json.dumps([
    {"InterfaceAlias": "Wi-Fi", "AddressFamily": 2, "ServerAddresses": ["8.8.8.8", "1.1.1.1"]},
    {"InterfaceAlias": "Wi-Fi", "AddressFamily": 23, "ServerAddresses": ["2001:4860:4860::8888"]},
    {"InterfaceAlias": "Ethernet", "AddressFamily": 2, "ServerAddresses": []},
    {"InterfaceAlias": "Loopback Pseudo-Interface 1", "AddressFamily": 2, "ServerAddresses": ["127.0.0.1"]},
    {"InterfaceAlias": "isatap.{1234}", "AddressFamily": 23, "ServerAddresses": ["fec0:0:0:ffff::1"]},
    {"InterfaceAlias": "Teredo Tunneling", "AddressFamily": 23, "ServerAddresses": []},
])


def test_current_dns_parses_and_skips_loopback():
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(stdout=SAMPLE_PS_JSON, returncode=0)

    res = current_dns(run=fake_run)
    assert res == {
        "Wi-Fi": ["8.8.8.8", "1.1.1.1", "2001:4860:4860::8888"],
        "Ethernet": [],
    }
    assert "Loopback Pseudo-Interface 1" not in res
    assert calls[0][0] == "powershell"


def test_current_dns_filters_special_ips_and_zones():
    payload = json.dumps({
        "InterfaceAlias": "LAN",
        "AddressFamily": 23,
        "ServerAddresses": [
            "127.0.0.1",
            "::1",
            "0.0.0.0",
            "::",
            "fe80::1%12",
            "fec0:0:0:ffff::1",
            "fec0:0:0:ffff::2%1",
            "9.9.9.9",
            "2620:fe::fe%4",
        ],
    })
    res = current_dns(run=lambda cmd, **kw: SimpleNamespace(stdout=payload, returncode=0))
    assert res == {"LAN": ["9.9.9.9", "2620:fe::fe"]}

    only_loopback = json.dumps([
        {"InterfaceAlias": "Wi-Fi", "AddressFamily": 2, "ServerAddresses": ["127.0.0.1", "::1"]},
    ])
    assert current_dns(run=lambda cmd, **kw: SimpleNamespace(stdout=only_loopback, returncode=0)) == {"Wi-Fi": []}


@pytest.mark.parametrize(
    "ret,stdout",
    [
        (1, SAMPLE_PS_JSON),
        (0, ""),
        (0, "null"),
        (0, json.dumps([{"InterfaceAlias": "Loopback Pseudo-Interface 1", "AddressFamily": 2, "ServerAddresses": []}])),
    ],
)
def test_current_dns_raises_on_error_or_no_adapters(ret, stdout):
    with pytest.raises(RuntimeError):
        current_dns(run=lambda cmd, **kw: SimpleNamespace(stdout=stdout, returncode=ret))


def test_upstream_from_prefers_ipv4_then_ipv6_then_fallback():
    assert upstream_from({"Wi-Fi": ["2001:4860:4860::8888"], "LAN": ["8.8.4.4", "1.1.1.1"]}) == ("8.8.4.4", 53)
    assert upstream_from({"Wi-Fi": ["127.0.0.1", "fe80::1%5", "2001:4860:4860::8888"]}) == ("2001:4860:4860::8888", 53)
    assert upstream_from({"Wi-Fi": ["127.0.0.1", "::1"], "Ethernet": []}) == ("1.1.1.1", 53)


def test_point_dns_to_localhost_and_restore():
    cmds = []

    def fake_run(cmd, **kw):
        cmds.append(cmd)
        if cmd[0] == "powershell":
            return SimpleNamespace(stdout=SAMPLE_PS_JSON, returncode=0)
        return SimpleNamespace(stdout="", returncode=0)

    saved = point_dns_to_localhost(run=fake_run)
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

    def flaky_run(cmd, **kw):
        cmds.append(cmd)
        if cmd[0] == "powershell":
            return SimpleNamespace(stdout=SAMPLE_PS_JSON, returncode=0)
        if "ipv6" in cmd:
            return SimpleNamespace(stdout="err", returncode=1)
        if "Ethernet" in " ".join(cmd):
            raise OSError("adapter disconnected")
        return SimpleNamespace(stdout="", returncode=0)

    saved = point_dns_to_localhost(run=flaky_run)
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

    def DeleteValue(self, key, name):
        bucket = key.store[key.path]
        if name not in bucket:
            raise FileNotFoundError(name)
        del bucket[name]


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
