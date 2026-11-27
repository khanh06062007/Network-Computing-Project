"""Kiểm thử cho ogk.agent.netconfig (dùng run và reg giả, không sửa hệ thống thật)."""
from types import SimpleNamespace

from ogk.agent.netconfig import (
    current_dns,
    point_dns_to_localhost,
    restore_dns,
    set_browser_doh_policy,
)

SAMPLE_NETSH = """
Configuration for interface "Wi-Fi"
    Statically Configured DNS Servers:    8.8.8.8
                                          1.1.1.1
    Register with which suffix:           Primary only

Configuration for interface "Ethernet"
    DNS servers configured through DHCP:  192.168.1.1
    Register with which suffix:           Primary only

Configuration for interface "Loopback Pseudo-Interface 1"
    Statically Configured DNS Servers:    None
    Register with which suffix:           None
"""


def test_current_dns_parses_and_skips_loopback():
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(stdout=SAMPLE_NETSH, returncode=0)

    res = current_dns(run=fake_run)
    assert res == {
        "Wi-Fi": ["8.8.8.8", "1.1.1.1"],
        "Ethernet": [],
    }
    assert "Loopback Pseudo-Interface 1" not in res
    assert calls[0][:4] == ["netsh", "interface", "ip", "show"]


def test_point_dns_to_localhost_and_restore():
    cmds = []

    def fake_run(cmd, **kw):
        cmds.append(cmd)
        if "show" in cmd:
            return SimpleNamespace(stdout=SAMPLE_NETSH, returncode=0)
        return SimpleNamespace(stdout="", returncode=0)

    saved = point_dns_to_localhost(run=fake_run)
    assert saved == {"Wi-Fi": ["8.8.8.8", "1.1.1.1"], "Ethernet": []}
    set_cmds = [c for c in cmds if "set" in c]
    assert len(set_cmds) == 2
    assert any("name=Wi-Fi" in c and "127.0.0.1" in c for c in set_cmds)
    assert any("name=Ethernet" in c and "127.0.0.1" in c for c in set_cmds)

    restore_cmds = []
    restore_dns(saved, run=lambda cmd, **kw: restore_cmds.append(cmd) or SimpleNamespace(stdout="", returncode=0))
    assert any("name=Wi-Fi" in c and "static" in c and "8.8.8.8" in c for c in restore_cmds)
    assert any("add" in c and "name=Wi-Fi" in c and "1.1.1.1" in c and "index=2" in c for c in restore_cmds)
    assert any("name=Ethernet" in c and "dhcp" in c for c in restore_cmds)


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
    # Xóa khi chưa tồn tại phải bỏ qua không lỗi
    set_browser_doh_policy(False, reg=reg)

    set_browser_doh_policy(True, reg=reg)
    assert reg.data[r"SOFTWARE\Policies\Google\Chrome"]["DnsOverHttpsMode"] == (reg.REG_SZ, "off")
    assert reg.data[r"SOFTWARE\Policies\Microsoft\Edge"]["DnsOverHttpsMode"] == (reg.REG_SZ, "off")
    assert reg.data[r"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS"]["Enabled"] == (reg.REG_DWORD, 0)

    set_browser_doh_policy(False, reg=reg)
    assert "DnsOverHttpsMode" not in reg.data[r"SOFTWARE\Policies\Google\Chrome"]
    assert "DnsOverHttpsMode" not in reg.data[r"SOFTWARE\Policies\Microsoft\Edge"]
    assert "Enabled" not in reg.data[r"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS"]
