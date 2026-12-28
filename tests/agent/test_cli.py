import json
import os
import subprocess
import sys

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_find_server import certs, dead_url, https_server, no_broadcast  # noqa: F401

from ogk.agent.store import LocalStore


def _cli(tmp_path, *args):
    env = {**os.environ, "OGK_AGENT_DATA": str(tmp_path), "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, "-m", "ogk.agent", *args], capture_output=True, text=True,
                          encoding="utf-8", env=env, timeout=30)


def test_status_before_enroll(tmp_path):
    r = _cli(tmp_path, "status")
    assert r.returncode == 1 and "Chưa ghép đôi" in r.stdout


def test_status_after_store_written(tmp_path):
    s = LocalStore(tmp_path / "agent.db")
    s.set("device_id", "5")
    s.set("child_id", "2")
    r = _cli(tmp_path, "status")
    assert r.returncode == 0 and "thiết bị 5" in r.stdout and "Sự kiện chờ gửi: 0" in r.stdout


def test_enroll_https_without_ca_exits_2(tmp_path):
    r = _cli(tmp_path, "enroll", "--code", "ABCD1234", "--server", "https://127.0.0.1:9")
    assert r.returncode == 2, r.stderr
    assert "--ca" in r.stdout and "Traceback" not in r.stderr


PUB = Ed25519PrivateKey.generate().public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
OLD = {"device_id": "1", "child_id": "1", "access_token": "cu", "refresh_token": "cu", "tls_pin": "11" * 32,
       "server_url": "https://10.0.0.1:8443"}


def _enroll_bundle(tmp_path, monkeypatch, certs, url, **change):  # noqa: F811
    """Chạy `enroll --bundle` trên máy đang có ghép đôi cũ; trả (mã thoát, thư mục dữ liệu)."""
    from ogk.agent import __main__ as cli
    from ogk.agent import winsys
    data, bundle = tmp_path / "data", tmp_path / "ghep-doi.json"
    store = LocalStore(data / "agent.db")
    for k, v in OLD.items():
        store.set(k, v)
    (data / "ca.pem").write_text("CA CU")
    (data / "policy_signing.pub.pem").write_text("KHOA CU")
    bundle.write_text(json.dumps({"urls": [url], "pin": certs[1], "ca_pem": (certs[0] / "ca.pem").read_text(),
                                  "pubkey_pem": PUB, "tls_name": "ogk-server", **change}))
    monkeypatch.setenv("OGK_AGENT_DATA", str(data))
    monkeypatch.setattr(winsys, "machine_fingerprint", lambda: "PC-1")
    monkeypatch.setattr(cli, "FIND_TIMEOUT_SEC", 0.6)
    return cli.main(["enroll", "--code", "ABCD2345", "--bundle", str(bundle)]), data


def _assert_old_pairing_intact(data, capsys):
    assert len(capsys.readouterr().out.strip().splitlines()) == 1  # đúng một dòng thông báo
    store = LocalStore(data / "agent.db")
    assert {k: store.get(k) for k in OLD} == OLD and store.get("tls_name") is None
    assert (data / "ca.pem").read_text() == "CA CU"
    assert (data / "policy_signing.pub.pem").read_text() == "KHOA CU"
    assert not list(data.glob("*.new"))


def test_bundle_enroll_ok_saves_everything(certs, tmp_path, monkeypatch, capsys):  # noqa: F811
    dead = dead_url()
    with https_server(certs[0]) as srv:
        rc, data = _enroll_bundle(tmp_path, monkeypatch, certs, srv.url, urls=[dead, srv.url])
        assert rc == 0 and srv.seen == [("/health", None), ("/enroll", None)]
    store = LocalStore(data / "agent.db")
    assert (store.get("device_id"), store.get("child_id"), store.get("access_token")) == ("5", "2", "a")
    assert (store.get("tls_pin"), store.get("tls_name")) == (certs[1], "ogk-server")
    assert store.get("server_url") == srv.url and json.loads(store.get("server_urls")) == [dead, srv.url]
    assert (data / "ca.pem").read_text() == (certs[0] / "ca.pem").read_text()
    assert (data / "policy_signing.pub.pem").read_text() == PUB
    assert not list(data.glob("*.new")) and len(capsys.readouterr().out.strip().splitlines()) == 1


@pytest.mark.parametrize("status, rc", [(400, 4), (422, 4), (429, 5), (500, 3)])
def test_bundle_server_refuses_keeps_old_pairing(certs, tmp_path, monkeypatch, capsys, status, rc):  # noqa: F811
    with https_server(certs[0], enroll_status=status) as srv:
        got, data = _enroll_bundle(tmp_path, monkeypatch, certs, srv.url)
    assert got == rc
    _assert_old_pairing_intact(data, capsys)


@pytest.mark.parametrize("change", [
    {"pin": "xyz"}, {"ca_pem": "-----BEGIN CERTIFICATE----- hong"}, {"pubkey_pem": "-----BEGIN PUBLIC KEY----- hong"},
    {"urls": ["https://999.1.1.1:8443"]}, {"tls_name": ""}, {"tls_name": 5}])
def test_bundle_broken_exits_2(certs, tmp_path, monkeypatch, capsys, change):  # noqa: F811
    rc, data = _enroll_bundle(tmp_path, monkeypatch, certs, "https://127.0.0.1:1", **change)
    assert rc == 2
    _assert_old_pairing_intact(data, capsys)


def test_bundle_wrong_pin_exits_2_and_code_not_sent(certs, tmp_path, monkeypatch, capsys):  # noqa: F811
    with https_server(certs[0]) as srv:
        rc, data = _enroll_bundle(tmp_path, monkeypatch, certs, srv.url, pin="00" * 32)
        assert rc == 2 and srv.seen == []
    _assert_old_pairing_intact(data, capsys)


def test_bundle_server_not_found_exits_3(certs, tmp_path, monkeypatch, capsys):  # noqa: F811
    rc, data = _enroll_bundle(tmp_path, monkeypatch, certs, dead_url())
    assert rc == 3
    _assert_old_pairing_intact(data, capsys)


def test_bundle_file_missing_exits_2(tmp_path):
    r = _cli(tmp_path, "enroll", "--code", "ABCD2345", "--bundle", str(tmp_path / "khong-co.json"))
    assert r.returncode == 2 and "Traceback" not in r.stderr


def test_legacy_enroll_clears_tls_name(tmp_path):
    """Ghép kiểu cũ phải bỏ tên cố định của lần ghép bằng gói, nếu không sẽ kiểm sai tên."""
    s = LocalStore(tmp_path / "agent.db")
    s.set("tls_name", "ogk-server")
    s.set("server_urls", "[]")
    _cli(tmp_path, "enroll", "--code", "ABCD1234", "--server", dead_url().replace("https", "http"))
    assert s.get("tls_name") is None and s.get("server_urls") is None
