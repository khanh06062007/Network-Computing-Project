"""Phần lõi app phụ huynh: khóa, server hai cổng, bộ cài, tường lửa, tự chạy (không đụng hệ thống thật)."""
import hashlib
import json
import socket
import ssl
from types import SimpleNamespace

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives.serialization import load_pem_private_key, load_pem_public_key

from ogk.common.pairing import SERVER_NAME, Bundle, discovery_query, parse_discovery_reply
from ogk.parent import core


def _snapshot(d):
    return {p.relative_to(d): p.read_bytes() for p in d.rglob("*") if p.is_file()}


# --- khóa và bí mật ---

def test_data_dir_env(monkeypatch, tmp_path):
    monkeypatch.setenv("OGK_PARENT_DATA", str(tmp_path / "x"))
    assert core.data_dir() == tmp_path / "x"
    monkeypatch.delenv("OGK_PARENT_DATA")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert core.data_dir() == tmp_path / "OGK-PhuHuynh"


def test_prepare_idempotent_and_consistent(tmp_path):
    p = core.prepare(tmp_path / "d")
    before = _snapshot(tmp_path / "d")
    assert core.prepare(tmp_path / "d") == p
    assert _snapshot(tmp_path / "d") == before

    cert = x509.load_pem_x509_certificate(p.server_cert.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert san.get_values_for_type(x509.DNSName) == [SERVER_NAME, "localhost"]
    assert [str(i) for i in san.get_values_for_type(x509.IPAddress)] == ["127.0.0.1"]
    cert.verify_directly_issued_by(x509.load_pem_x509_certificate(p.ca_cert.read_bytes()))
    assert load_pem_private_key(p.signing_key.read_bytes(), None).public_key() == \
        load_pem_public_key(p.signing_pub.read_bytes())


def test_secrets_are_protected_and_stable(tmp_path):
    p = core.prepare(tmp_path)
    sec = core.load_secrets(p)
    assert len(sec["jwt_secret"]) >= 32 and sec["data_key"]
    assert core.load_secrets(core.prepare(tmp_path)) == sec
    raw = b"".join(_snapshot(tmp_path).values())
    assert sec["jwt_secret"].encode() not in raw and sec["data_key"].encode() not in raw


def test_prepare_resumes_after_interruption(tmp_path, monkeypatch):
    real = core.tlsgen.generate

    def dies_halfway(out, hosts):
        real(out, hosts)
        (out / "server.pem").unlink()
        raise OSError("mất điện")

    monkeypatch.setattr(core.tlsgen, "generate", dies_halfway)
    with pytest.raises(OSError):
        core.prepare(tmp_path)
    key = (tmp_path / "policy_signing.pem").read_bytes()
    monkeypatch.setattr(core.tlsgen, "generate", real)
    p = core.prepare(tmp_path)
    assert p.signing_key.read_bytes() == key  # không ghi đè khóa đã có
    assert p.server_cert.exists() and p.server_key.exists() and p.ca_cert.exists()


def test_prepare_refuses_new_secrets_when_database_exists(tmp_path):
    p = core.prepare(tmp_path)
    p.db.write_bytes(b"x")
    p.secrets.unlink()
    with pytest.raises(core.DataError):  # tạo khóa mới thì mất dữ liệu cũ
        core.prepare(tmp_path)


def test_prepare_reports_broken_certificates(tmp_path):
    p = core.prepare(tmp_path)
    p.server_key.unlink()
    with pytest.raises(core.DataError):
        core.prepare(tmp_path)


# --- server ---

@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("OGK_COOKIE_SECURE=false\nOGK_DB_URL=sqlite:///./sai.db\n")
    s = core.ParentServer(tmp_path / "d", port=0, web_port=0, discovery_port=0, host="127.0.0.1")
    s.start()
    yield s
    s.stop()


def test_server_two_listeners(server, tmp_path, monkeypatch):
    p = core.prepare(tmp_path / "d")
    ctx = ssl.create_default_context(cafile=str(p.ca_cert))
    with httpx.Client(verify=ctx) as c:  # máy của con: kiểm CA + tên cố định dù nối bằng IP
        r = c.get(f"https://127.0.0.1:{server.port}/health", extensions={"sni_hostname": SERVER_NAME})
        assert r.json() == {"status": "ok"}
    assert httpx.get(f"http://127.0.0.1:{server.web_port}/health").json() == {"status": "ok"}
    assert server.dashboard_url == f"http://localhost:{server.web_port}/web/login"
    assert httpx.get(server.dashboard_url).status_code == 200
    assert not (tmp_path / "sai.db").exists()  # không đọc .env ở thư mục hiện tại


def test_web_listener_is_loopback_only(server):
    hosts = {s.getsockname()[0] for s in server.web_sockets}
    assert "127.0.0.1" in hosts and hosts <= {"127.0.0.1", "::1"}


def test_login_cookie_stays_secure(server):
    base = f"http://127.0.0.1:{server.web_port}"
    cred = {"email": "me@example.com", "password": "matkhau-du-dai"}
    assert httpx.post(f"{base}/auth/register", json=cred).status_code == 201
    assert "secure" in httpx.post(f"{base}/auth/login", json=cred).headers["set-cookie"].lower()


def test_server_answers_discovery(server, tmp_path):
    pin = core.server_pin(core.prepare(tmp_path / "d"))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(5)
        s.sendto(discovery_query(pin), ("127.0.0.1", server.discovery_port))
        assert parse_discovery_reply(s.recvfrom(1024)[0], pin) == server.port


def test_server_restarts_on_same_port_and_keeps_data(server, tmp_path):
    cred = {"email": "me@example.com", "password": "matkhau-du-dai"}
    base = f"http://127.0.0.1:{server.web_port}"
    httpx.post(f"{base}/auth/register", json=cred).raise_for_status()
    server.stop()
    with pytest.raises(httpx.TransportError):
        httpx.get(f"{base}/health", timeout=2)
    server.start()
    assert httpx.post(f"{base}/auth/login", json=cred).status_code == 200


@pytest.mark.parametrize("which", ["port", "web_port", "discovery_port"])
def test_busy_port(tmp_path, which):
    kind = socket.SOCK_DGRAM if which == "discovery_port" else socket.SOCK_STREAM
    with socket.socket(socket.AF_INET, kind) as busy:
        busy.bind(("127.0.0.1", 0))
        if kind == socket.SOCK_STREAM:
            busy.listen()
        n = busy.getsockname()[1]
        s = core.ParentServer(tmp_path, **{"port": 0, "web_port": 0, "discovery_port": 0, which: n}, host="127.0.0.1")
        with pytest.raises(core.PortBusy) as e:
            s.start()
        assert e.value.port == n
        assert not s.running
    s.start()  # bấm "Thử lại" sau khi cổng rảnh
    assert s.running
    s.stop()


# --- địa chỉ trong mạng nhà ---

def test_lan_urls(monkeypatch):
    def v4(ip):
        return SimpleNamespace(family=socket.AF_INET, address=ip)

    monkeypatch.setattr(core.psutil, "net_if_addrs", lambda: {
        "lo": [v4("127.0.0.1")], "ảo": [v4("172.20.0.1")], "wifi": [v4("192.168.1.7")],
        "tự cấp": [v4("169.254.3.4")], "rút dây": [v4("10.0.0.9")],
        "v6": [SimpleNamespace(family=socket.AF_INET6, address="fe80::1")]})
    monkeypatch.setattr(core.psutil, "net_if_stats", lambda: {
        n: SimpleNamespace(isup=n != "rút dây") for n in ("lo", "ảo", "wifi", "tự cấp", "rút dây", "v6")})
    monkeypatch.setattr(core, "_default_ip", lambda: "192.168.1.7")
    assert core.lan_urls(8443) == ["https://192.168.1.7:8443", "https://172.20.0.1:8443"]
    monkeypatch.setattr(core, "_default_ip", lambda: None)
    assert core.lan_urls(8443) == ["https://172.20.0.1:8443", "https://192.168.1.7:8443"]


# --- bộ cài cho máy của con ---

def test_make_child_kit(tmp_path):
    paths = core.prepare(tmp_path / "d")
    exe = tmp_path / "CaiDat-OGK.exe"
    exe.write_bytes(b"MZ1")
    dest = core.make_child_kit(tmp_path / "usb" / "bộ cài", paths, exe, ["https://192.168.1.7:8443"])
    assert sorted(p.name for p in dest.iterdir()) == ["CaiDat-OGK.exe", "HUONG-DAN.txt", "ghep-doi.json"]
    b = Bundle.load(dest / "ghep-doi.json")
    der = ssl.PEM_cert_to_DER_cert(paths.server_cert.read_text())
    assert b.pin == hashlib.sha256(der).hexdigest() == core.server_pin(paths)
    assert b.urls == ["https://192.168.1.7:8443"] and b.tls_name == SERVER_NAME
    assert b.ca_pem == paths.ca_cert.read_text() and b.pubkey_pem == paths.signing_pub.read_text()

    guide = (dest / "HUONG-DAN.txt").read_bytes()
    assert guide.startswith(b"\xef\xbb\xbf")
    text = guide.decode("utf-8-sig")
    for must in ("10 phút", "Standard", "CaiDat-OGK.exe", "nói với con", "chữ ký số"):
        assert must in text

    exe.write_bytes(b"MZ2")  # tạo lại: ghi đè bộ cũ
    core.make_child_kit(dest, paths, exe, ["https://10.0.0.2:8443"])
    assert (dest / "CaiDat-OGK.exe").read_bytes() == b"MZ2"
    assert Bundle.load(dest / "ghep-doi.json").urls == ["https://10.0.0.2:8443"]


def test_child_kit_has_no_secret(tmp_path):
    paths = core.prepare(tmp_path / "d")
    exe = tmp_path / "CaiDat-OGK.exe"
    exe.write_bytes(b"MZ")
    dest = core.make_child_kit(tmp_path / "kit", paths, exe, ["https://10.0.0.2:8443"])
    blob = b"".join(_snapshot(dest).values())
    sec = core.load_secrets(paths)
    assert b"PRIVATE KEY" not in blob
    assert sec["jwt_secret"].encode() not in blob and sec["data_key"].encode() not in blob
    paths.signing_pub.write_bytes(paths.signing_key.read_bytes())  # lỡ trỏ nhầm khóa bí mật
    with pytest.raises(ValueError):
        core.make_child_kit(tmp_path / "kit2", paths, exe, ["https://10.0.0.2:8443"])
    assert not (tmp_path / "kit2").exists()


def test_child_kit_clear_errors(tmp_path):
    paths = core.prepare(tmp_path / "d")
    exe = tmp_path / "CaiDat-OGK.exe"
    with pytest.raises(core.DataError, match="CaiDat-OGK.exe"):
        core.make_child_kit(tmp_path / "kit", paths, exe, ["https://10.0.0.2:8443"])
    exe.write_bytes(b"MZ")
    with pytest.raises(core.DataError, match="mạng"):
        core.make_child_kit(tmp_path / "kit", paths, exe, [])


def test_installer_path(monkeypatch, tmp_path):
    assert core.installer_path().parts[-2:] == ("dist", "CaiDat-OGK.exe")
    monkeypatch.setattr(core.sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(core.sys, "frozen", True, raising=False)
    assert core.installer_path() == tmp_path / "child" / "CaiDat-OGK.exe"


# --- tường lửa ---

TCP = "v2.33|Action=Allow|Active=TRUE|Dir=In|Protocol=6|LPort=8443|RA4=LocalSubnet|RA6=LocalSubnet|Name=OGK Phu huynh|"
UDP = "v2.33|Action=Allow|Active=TRUE|Dir=In|Protocol=17|LPort=8444|RA4=LocalSubnet|RA6=LocalSubnet|Name=OGK Phu huynh|"
BLOCK = "v2.10|Action=Block|Active=TRUE|Dir=In|Protocol=6|Profile=Public|App=C:\\Tải về\\ogk-phuhuynh.exe|Name=OGK|"


def test_firewall_command_is_local_subnet_only():
    adds = [c for c in core.firewall_command() if "add" in c]
    assert len(adds) == 2
    for c in adds:
        assert {"dir=in", "action=allow", "remoteip=localsubnet", "profile=any", "name=OGK Phu huynh"} <= set(c)
    assert {"protocol=TCP", "localport=8443"} <= set(adds[0])
    assert {"protocol=UDP", "localport=8444"} <= set(adds[1])
    assert all(c[0].lower().endswith("\\system32\\netsh.exe") for c in core.firewall_command())


def test_firewall_ok():
    assert core.firewall_ok([TCP, UDP], exe="C:\\x.exe")
    assert not core.firewall_ok([TCP], exe="C:\\x.exe")
    assert not core.firewall_ok([TCP, UDP.replace("Active=TRUE", "Active=FALSE")], exe="C:\\x.exe")
    assert not core.firewall_ok([], exe="C:\\x.exe")
    # người dùng từng bấm Cancel ở bảng hỏi của Windows: luật chặn theo exe thắng luật cho phép
    assert not core.firewall_ok([TCP, UDP, BLOCK], exe="C:\\Tải về\\OGK-PhuHuynh.exe")


def test_apply_firewall_runs_commands():
    ran = []

    def run(cmd, **_):
        ran.append(cmd)
        return SimpleNamespace(returncode=1 if "delete" in cmd else 0)

    assert core.apply_firewall(run=run)  # xóa luật chưa có trả 1: bỏ qua
    assert ran == core.firewall_command()
    assert not core.apply_firewall(run=lambda cmd, **_: SimpleNamespace(returncode=1))


def test_request_firewall_elevates_self():
    calls = []

    def shell(verb, exe, params):
        calls.append((verb, exe, params))
        return 42

    assert core.request_firewall(shell=shell, ok=lambda: True, timeout=1)
    assert calls[0][0] == "runas" and calls[0][2].endswith("--firewall")
    assert not core.request_firewall(shell=lambda *a: 5, ok=lambda: True)  # bấm No ở UAC
    assert not core.request_firewall(shell=shell, ok=lambda: False, timeout=0.1)


# --- tự chạy khi đăng nhập ---

class FakeReg:
    HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_SZ = "HKCU", 1, 2, 1

    def __init__(self):
        self.values = {}

    def CreateKeyEx(self, root, path, _r=0, _a=0):
        assert root == "HKCU" and path.endswith("CurrentVersion\\Run")
        import contextlib
        return contextlib.nullcontext(path)

    def QueryValueEx(self, _k, name):
        try:
            return self.values[name], 1
        except KeyError:
            raise FileNotFoundError(name) from None

    def SetValueEx(self, _k, name, _r, _t, value):
        self.values[name] = value

    def DeleteValue(self, _k, name):
        if self.values.pop(name, None) is None:
            raise FileNotFoundError(name)


def test_autostart(monkeypatch):
    reg = FakeReg()
    monkeypatch.setattr(core.sys, "frozen", True, raising=False)
    monkeypatch.setattr(core.sys, "executable", "C:\\Tải về\\OGK-PhuHuynh.exe")
    assert not core.autostart_enabled(reg=reg)
    core.set_autostart(True, reg=reg)
    assert list(reg.values.values()) == ['"C:\\Tải về\\OGK-PhuHuynh.exe" --minimized']
    assert core.autostart_enabled(reg=reg)
    monkeypatch.setattr(core.sys, "executable", "D:\\OGK-PhuHuynh.exe")  # exe đã chuyển chỗ: phải bật lại
    assert not core.autostart_enabled(reg=reg)
    core.set_autostart(False, reg=reg)
    core.set_autostart(False, reg=reg)  # tắt hai lần không lỗi
    assert not reg.values
