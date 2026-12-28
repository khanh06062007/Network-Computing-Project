"""Bộ cài máy của con: mọi tác động hệ thống đi qua máy Windows giả, không đụng service/registry/DNS thật."""
import json
import sqlite3
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from ogk.childsetup import installer as mod
from ogk.childsetup.installer import SVC_KEY, UNINSTALL_KEY, EnrollError, Installer, InstallError
from ogk.common.pairing import Bundle

CODE = "ABCD2345"
GUID = "{11111111-1111-1111-1111-111111111111}"
V4 = rf"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\{GUID}"
V6 = rf"SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters\Interfaces\{GUID}"
CHROME = r"SOFTWARE\Policies\Google\Chrome"
MANUAL = r'"C:\OGK\OGK.exe" service-run'


class FakeReg:
    HKEY_LOCAL_MACHINE = object()
    KEY_SET_VALUE, KEY_READ, REG_SZ, REG_DWORD = 2, 0x20019, 1, 4

    def __init__(self, log):
        self.data, self.log = {}, log

    def CreateKeyEx(self, hive, subkey, reserved=0, access=0):
        self.data.setdefault(subkey, {})
        if subkey in (UNINSTALL_KEY, CHROME):
            self.log.append("uninstall key" if subkey == UNINSTALL_KEY else "doh on")
        return _Key(subkey)

    def OpenKey(self, hive, subkey, reserved=0, access=0):
        if subkey not in self.data and not any(k.startswith(subkey + "\\") for k in self.data):
            raise FileNotFoundError(subkey)
        return _Key(subkey)

    def EnumKey(self, key, index):
        names = [k[len(key.path) + 1:] for k in self.data if k.startswith(key.path + "\\")]
        try:
            return names[index]
        except IndexError:
            raise OSError(259, "hết") from None

    def SetValueEx(self, key, name, reserved, kind, value):
        self.data[key.path][name] = value

    def QueryValueEx(self, key, name):
        try:
            return self.data[key.path][name], 1
        except KeyError:
            raise FileNotFoundError(name) from None

    def DeleteValue(self, key, name):
        if self.data[key.path].pop(name, None) is None:
            raise FileNotFoundError(name)

    def DeleteKey(self, hive, subkey):
        if self.data.pop(subkey, None) is None:
            raise FileNotFoundError(subkey)


class _Key:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeProc:
    def __init__(self, pid, exe):
        self.info, self.killed = {"pid": pid, "exe": exe}, False

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        pass


class FakeWindows:
    """sc.exe, icacls, netsh, powershell và OGK.exe giả; `log` là thứ tự việc đã làm."""

    def __init__(self, tmp):
        self.log, self.cmds, self.kwargs = [], [], []
        self.reg = FakeReg(self.log)
        self.reg.data[V4], self.reg.data[V6] = {"NameServer": ""}, {"NameServer": ""}
        self.state = None  # None = chưa có service; 1 = dừng; 4 = chạy
        self.enroll_codes, self.fail_start, self.stuck, self.dns_stuck = [0], False, False, False
        self.netsh_broken = False
        self.task = None  # tác vụ bật lại dịch vụ khi máy khởi động chậm
        self.on_enroll = lambda: None
        self.procs = []

    def service(self, image, state=4):
        self.state = state
        self.reg.data[SVC_KEY] = {"ImagePath": image}

    @property
    def image(self):
        return self.reg.data.get(SVC_KEY, {}).get("ImagePath")

    def redirect(self):
        self.reg.data[V4]["NameServer"], self.reg.data[V6]["NameServer"] = "127.0.0.1", "::1"

    def dns(self):
        return self.reg.data[V4]["NameServer"], self.reg.data[V6]["NameServer"]

    def __call__(self, cmd, **kw):
        assert isinstance(cmd, list) and not kw.get("shell")
        assert Path(cmd[0]).is_absolute(), cmd  # chống cướp tìm kiếm đường dẫn
        self.cmds.append(cmd)
        self.kwargs.append(kw)
        rc, out = getattr(self, "_" + Path(cmd[0]).stem.lower())(cmd[1:])
        return SimpleNamespace(returncode=rc, stdout=out, stderr="")

    def _sc(self, a):
        if a[0] != "query":
            self.log.append(f"sc {a[0]}")
        if self.state is None:
            return 1060, "[SC] lỗi 1060"
        if a[0] == "query":  # nhãn cố ý không phải tiếng Anh
            return 0, (f"\nDIENST: OGKAgent \n        TYP                : 10  X \n"
                       f"        ZUSTAND            : {self.state}  Y \n        CODE               : 0  (0x0)\n")
        if a[0] == "stop" and not self.stuck:
            if self.state == 4 and not self.dns_stuck:
                self.reg.data[V4]["NameServer"] = self.reg.data[V6]["NameServer"] = ""
            self.state = 1
        if a[0] == "start":
            if self.fail_start and "OGK.exe" in self.image and r"C:\OGK" not in self.image:
                self.redirect()  # tệ nhất: đổi DNS xong rồi chết
                return 0, ""
            self.state = 4
            self.redirect()
        if a[0] == "config" and "binPath=" in a:
            self.reg.data[SVC_KEY]["ImagePath"] = a[a.index("binPath=") + 1]
        if a[0] == "delete":
            self.state = None
            del self.reg.data[SVC_KEY]
        return 0, ""

    def _icacls(self, a):
        self.log.append(f"{'chủ' if '/setowner' in a else 'icacls'} {Path(a[0]).name}")
        return 0, ""

    def _schtasks(self, a):
        self.task = False
        return 0, ""

    def _powershell(self, a):
        if "Register-ScheduledTask" in a[-1]:
            self.task = self.state == 4  # chỉ tạo khi dịch vụ đã chạy
            return 0, ""
        return 0, json.dumps([{"Name": "Wi-Fi", "InterfaceGuid": GUID}])

    def _netsh(self, a):
        if self.netsh_broken:
            return 1, "lỗi"
        assert "name=Wi-Fi" in a
        key = V4 if a[1] == "ipv4" else V6
        self.reg.data[key]["NameServer"] = "" if "source=dhcp" in a else a[a.index("static") + 1]
        return 0, ""

    def _ogk(self, a):
        if a[0] == "agent":
            self.log.append("enroll")
            self.on_enroll()
            return self.enroll_codes.pop(0), f"đã nhận mã {a[a.index('--code') + 1]}"
        verb = a[-1]
        self.log.append(f"service {verb}")
        self.reg.data.setdefault(SVC_KEY, {})["ImagePath"] = f'"{self.cmds[-1][0]}" service-run'
        self.state = self.state or 1
        return 0, ""


@pytest.fixture
def pc(tmp_path):
    win = FakeWindows(tmp_path)
    win.target, win.data = tmp_path / "Program Files" / "OGK", tmp_path / "ProgramData" / "OGK"
    win.target.parent.mkdir()
    win.data.parent.mkdir()
    win.zip = tmp_path / "ogk.zip"
    write_zip(win.zip, {"OGK/OGK.exe": "bản mới", "OGK/_internal/a.dll": "x"})
    win.bundle = tmp_path / "ghep-doi.json"
    Bundle(["https://192.168.1.10:8443"], "a" * 64, "-----BEGIN CERTIFICATE-----", "-----BEGIN PUBLIC KEY-----").save(win.bundle)
    exe = tmp_path / "CaiDat-OGK.exe"
    exe.write_text("bộ cài", encoding="utf-8")
    win.setup = Installer(win.bundle, win.zip, target=win.target, data=win.data, run=win, reg=win.reg,
                          processes=lambda attrs: win.procs, sleep=lambda s: None, this_exe=exe)
    return win


def write_zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)


def install_old(pc, text="bản cũ"):
    pc.target.mkdir(parents=True)
    (pc.target / "OGK.exe").write_text(text, encoding="utf-8")


def leftovers(pc):
    return sorted(p.name for p in pc.target.parent.iterdir())


COMMON = ["chủ OGK", "icacls OGK", "chủ tray", "icacls tray", "enroll", "doh on"]


# --- cài ---

def test_restart_task_added_on_success_only_and_removed_on_uninstall(pc):
    pc.enroll_codes = [4, 0]
    with pytest.raises(EnrollError):
        pc.setup.install(CODE)
    assert pc.task is None
    pc.setup.install(CODE)
    assert pc.task is True
    pc.setup.uninstall()
    assert pc.task is False


def test_fresh_install_order_and_result(pc):
    steps = []
    pc.on_enroll = lambda: pc.log.append("có OGK.exe" if (pc.target / "OGK.exe").exists() else "thiếu")
    pc.setup.install(CODE, steps.append)
    assert pc.log == ["chủ OGK", "icacls OGK", "chủ tray", "icacls tray", "enroll", "có OGK.exe", "doh on",
                      "service install", "sc failure", "uninstall key", "sc start"]
    assert steps == list(range(len(mod.STEPS)))
    assert (pc.target / "OGK.exe").read_text(encoding="utf-8") == "bản mới"
    assert (pc.target / "Go-OGK.exe").exists()
    assert leftovers(pc) == ["OGK"] and pc.state == 4
    key = pc.reg.data[UNINSTALL_KEY]
    assert key["DisplayName"] == "OGK – Hỗ trợ sử dụng máy tính"
    assert key["UninstallString"] == f'"{pc.target / "Go-OGK.exe"}" --uninstall'


def test_exact_commands_match_install_script(pc):
    pc.setup.install(CODE)
    args = [c[1:] for c in pc.cmds]
    exe = str(pc.target / "OGK.exe")
    assert [str(pc.data), "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"] in args
    assert [str(pc.data / "tray"), "/grant", "*S-1-5-32-545:(OI)(CI)RX"] in args
    assert ["failure", "OGKAgent", "reset=", "86400", "actions=", "restart/5000/restart/5000/restart/30000"] in args
    assert [exe, "service", "--startup", "auto", "install"] in pc.cmds
    assert [exe, "agent", "enroll", "--bundle", str(pc.bundle), "--code", CODE] in pc.cmds
    for kw in pc.kwargs:
        assert kw["creationflags"] == subprocess.CREATE_NO_WINDOW
        assert kw["encoding"] == "utf-8" and kw["errors"] == "replace"


def test_reinstall_over_own_copy(pc):
    install_old(pc)
    pc.service(f'"{pc.target / "OGK.exe"}" service-run')
    pc.setup.install(CODE)
    assert pc.log == ["sc stop", *COMMON, "service update", "sc failure", "uninstall key", "sc start"]
    assert (pc.target / "OGK.exe").read_text(encoding="utf-8") == "bản mới"
    assert leftovers(pc) == ["OGK"]


def test_replaces_service_of_manual_install_and_leaves_its_folder(pc, tmp_path):
    manual = tmp_path / "C-OGK"
    manual.mkdir()
    (manual / "OGK.exe").write_text("cài tay", encoding="utf-8")
    pc.service(f'"{manual / "OGK.exe"}" service-run')
    pc.setup.install(CODE)
    assert pc.log == ["sc stop", *COMMON, "service update", "sc failure", "uninstall key", "sc start"]
    assert str(pc.target) in pc.image
    assert (manual / "OGK.exe").read_text(encoding="utf-8") == "cài tay"


def test_wrong_code_then_retry_does_not_extract_again(pc, monkeypatch):
    pc.enroll_codes = [4, 0]
    extracted = []
    real = zipfile.ZipFile.extractall
    monkeypatch.setattr(zipfile.ZipFile, "extractall", lambda *a, **k: (extracted.append(1), real(*a, **k)))
    with pytest.raises(EnrollError) as e:
        pc.setup.install(CODE)
    assert e.value.kind == "code"
    assert not pc.target.exists() and pc.state is None and UNINSTALL_KEY not in pc.reg.data
    pc.setup.install("WXYZ6789")
    assert extracted == [1] and pc.state == 4 and leftovers(pc) == ["OGK"]


@pytest.mark.parametrize(("rc", "kind"), [(2, "bundle"), (3, "server"), (4, "code"), (5, "too_many"), (1, "other")])
def test_enroll_exit_codes(pc, rc, kind):
    pc.enroll_codes = [rc]
    with pytest.raises(EnrollError) as e:
        pc.setup.install(CODE)
    assert e.value.kind == kind and str(e.value)


def test_wrong_code_restarts_old_service_with_old_files(pc):
    install_old(pc)
    old = f'"{pc.target / "OGK.exe"}" service-run'
    pc.service(old)
    pc.enroll_codes = [4]
    with pytest.raises(EnrollError):
        pc.setup.install(CODE)
    assert pc.state == 4 and pc.image == old
    assert (pc.target / "OGK.exe").read_text(encoding="utf-8") == "bản cũ"
    pc.setup.cleanup()  # người dùng bỏ cuộc: không để lại thư mục tạm
    assert leftovers(pc) == ["OGK"]


def test_failed_start_restores_manual_service(pc):
    pc.service(MANUAL)
    pc.fail_start = True
    with pytest.raises(InstallError):
        pc.setup.install(CODE)
    assert pc.image == MANUAL and pc.state == 4
    assert not pc.target.exists() and UNINSTALL_KEY not in pc.reg.data


def test_failed_start_on_fresh_pc_leaves_nothing_and_dns_works(pc):
    pc.fail_start = True
    with pytest.raises(InstallError) as e:
        pc.setup.install(CODE)
    assert pc.state is None and pc.dns() == ("", "") and leftovers(pc) == []
    assert "DnsOverHttpsMode" not in pc.reg.data[CHROME]
    assert "tạo mã" in str(e.value)  # mã đã dùng rồi, phải tạo mã mới


def test_failed_start_restores_previous_installed_copy(pc):
    pc.setup.install(CODE)
    (pc.target / "OGK.exe").write_text("bản cũ", encoding="utf-8")
    pc.enroll_codes, starts = [0], []
    real = pc._sc

    def sc(a):  # chỉ lần start của bản mới hỏng
        if a[0] == "start":
            starts.append((pc.target / "OGK.exe").read_text(encoding="utf-8"))
            if starts[-1] == "bản mới":
                return 0, ""
        return real(a)
    pc._sc = sc
    with pytest.raises(InstallError):
        pc.setup.install(CODE)
    assert starts == ["bản mới", "bản cũ"] and pc.state == 4
    assert UNINSTALL_KEY in pc.reg.data


def test_service_that_dies_right_after_start_is_a_failure(pc):
    real, seen = pc._sc, []

    def sc(a):
        if a[0] == "query" and pc.state == 4:
            seen.append(1)
            if len(seen) > 1:
                pc.state = 1
        return real(a)
    pc._sc = sc
    with pytest.raises(InstallError):
        pc.setup.install(CODE)


def test_old_service_that_will_not_stop_aborts_untouched(pc):
    install_old(pc)
    pc.service(MANUAL)
    pc.redirect()
    pc.stuck = True
    with pytest.raises(InstallError):
        pc.setup.install(CODE)
    assert "enroll" not in pc.log and pc.state == 4 and pc.image == MANUAL
    assert pc.dns() == ("127.0.0.1", "::1")  # proxy của bản cũ vẫn chạy, không được đổi
    assert (pc.target / "OGK.exe").read_text(encoding="utf-8") == "bản cũ"


@pytest.mark.parametrize("name", ["../evil.exe", "OGK/../../evil.exe", "/evil.exe", "C:/evil.exe", "OGK/a:b",
                                  "OGK/..\\..\\evil.exe", "khac/OGK.exe"])
def test_zip_slip_rejected(pc, name):
    install_old(pc)
    write_zip(pc.zip, {"OGK/OGK.exe": "bản mới", name: "xấu"})
    with pytest.raises(InstallError):
        pc.setup.install(CODE)
    assert (pc.target / "OGK.exe").read_text(encoding="utf-8") == "bản cũ"
    assert "enroll" not in pc.log and leftovers(pc) == ["OGK"]
    assert not list(pc.zip.parent.rglob("evil.exe"))


def test_interrupted_swap_is_recovered(pc):
    """Mất điện giữa hai lần đổi tên: bản cũ còn ở OGK.cu."""
    install_old(pc)
    pc.target.rename(pc.target.with_name("OGK.cu"))
    (pc.target.with_name("OGK.moi") / "OGK").mkdir(parents=True)
    pc.enroll_codes = [4]
    with pytest.raises(EnrollError):
        pc.setup.install(CODE)
    assert (pc.target / "OGK.exe").read_text(encoding="utf-8") == "bản cũ"


def test_bad_or_missing_bundle_stops_before_touching_anything(pc):
    pc.service(MANUAL)
    pc.bundle.write_text("{}", encoding="utf-8")
    with pytest.raises(InstallError):
        pc.setup.install(CODE)
    pc.bundle.unlink()
    with pytest.raises(InstallError):
        pc.setup.install(CODE)
    assert pc.log == [] and pc.state == 4


def test_only_kills_processes_inside_target(pc, tmp_path):
    install_old(pc)
    mine = FakeProc(10, str(pc.target / "OGK.exe"))
    others = [FakeProc(11, r"C:\OGK\OGK.exe"), FakeProc(12, None),
              FakeProc(13, str(pc.target.with_name("OGK-khac") / "OGK.exe"))]
    pc.procs = [mine, *others]
    pc.setup.install(CODE)
    assert mine.killed and not any(p.killed for p in others)


def test_code_never_reaches_log(pc):
    pc.enroll_codes = [4]
    with pytest.raises(EnrollError):
        pc.setup.install(CODE)

    def timeout():
        raise subprocess.TimeoutExpired(["OGK.exe", "--code", CODE], 1)
    pc.on_enroll = timeout
    with pytest.raises(EnrollError):
        pc.setup.install(CODE)
    text = (pc.data / "install.log").read_text(encoding="utf-8")
    assert "TimeoutExpired" in text and CODE not in text


# --- gỡ ---

def test_uninstall_removes_everything_twice(pc):
    pc.setup.install(CODE)
    pc.log.clear()
    pc.setup.uninstall()
    assert pc.log == ["sc stop", "sc delete"]
    assert pc.state is None and pc.dns() == ("", "")
    assert not pc.target.exists() and not pc.data.exists()
    assert UNINSTALL_KEY not in pc.reg.data and "DnsOverHttpsMode" not in pc.reg.data[CHROME]
    pc.setup.uninstall()
    assert not pc.data.exists()


def test_uninstall_can_keep_data(pc):
    pc.setup.install(CODE)
    pc.setup.uninstall(purge=False)
    assert pc.data.exists() and not pc.target.exists()


def save_dns(pc, value):
    pc.data.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(pc.data / "agent.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.execute("INSERT INTO kv VALUES('saved_dns', ?)", (json.dumps(value),))
    db.commit()
    db.close()


def test_uninstall_restores_stuck_dns_from_saved(pc):
    pc.setup.install(CODE)
    save_dns(pc, {"Wi-Fi": ["9.9.9.9"]})
    pc.dns_stuck = True
    pc.setup.uninstall()
    assert pc.dns() == ("9.9.9.9", "") and not pc.data.exists()


@pytest.mark.parametrize("broken", [False, True])
def test_stuck_dns_without_saved_copy_goes_back_to_automatic(pc, broken):
    """Không có bản lưu, kể cả khi netsh hỏng: vẫn không để máy trỏ về 127.0.0.1."""
    pc.redirect()
    pc.netsh_broken = broken
    pc.setup.uninstall()
    assert pc.dns() == ("", "")


def test_uninstall_leaves_healthy_dns_alone(pc):
    pc.reg.data[V4]["NameServer"] = "8.8.8.8"
    pc.setup.uninstall()
    assert pc.dns() == ("8.8.8.8", "") and not any("netsh" in c[0] for c in pc.cmds)


def test_uninstall_forces_hung_service(pc):
    pc.setup.install(CODE)
    pc.stuck = True
    proc = FakeProc(10, str(pc.target / "OGK.exe"))
    proc.kill = lambda: (setattr(pc, "state", 1), pc.procs.clear())
    pc.procs = [proc]
    pc.setup.uninstall()
    assert pc.state is None and pc.dns() == ("", "") and not pc.target.exists()


def test_uninstall_gives_up_safely_when_service_cannot_stop(pc):
    pc.setup.install(CODE)
    pc.stuck = True
    with pytest.raises(InstallError):
        pc.setup.uninstall()
    assert pc.state == 4 and pc.dns() == ("127.0.0.1", "::1")  # bộ lọc còn chạy nên mạng còn dùng được
    assert UNINSTALL_KEY in pc.reg.data and pc.target.exists()


def test_relocate_only_when_running_from_target(pc):
    started = []
    assert pc.setup.relocate(started.append) is False
    pc.setup.install(CODE)
    pc.setup.this_exe = pc.target / "Go-OGK.exe"
    assert pc.setup.relocate(started.append) is True
    copy = pc.target.with_name("OGK.go") / "Go-OGK.exe"
    assert started == [[str(copy), "--uninstall"]] and copy.exists()


def test_planted_junction_is_not_followed(pc, tmp_path):
    """Con tạo sẵn C:\\ProgramData\\OGK trỏ sang nơi khác: bộ cài không được ghi hay đổi quyền ở đó."""
    import _winapi
    victim = tmp_path / "noi-khac"
    victim.mkdir()
    (victim / "quan-trong.txt").write_text("x", encoding="utf-8")
    _winapi.CreateJunction(str(victim), str(pc.data))
    pc.setup.install(CODE)
    assert [p.name for p in victim.iterdir()] == ["quan-trong.txt"]
    pc.setup.uninstall()
    assert (victim / "quan-trong.txt").exists() and not pc.data.exists()
