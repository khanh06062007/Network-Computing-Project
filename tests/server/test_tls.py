import socket
import ssl
import threading
import time
from ipaddress import ip_address

import httpx
import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.x509.oid import ExtendedKeyUsageOID

from ogk.server.__main__ import make_config
from scripts.gen_tls import generate


def test_gen_tls_chain(tmp_path):
    fp = generate(tmp_path, ["localhost", "127.0.0.1", "192.168.1.10"])
    ca = x509.load_pem_x509_certificate((tmp_path / "ca.pem").read_bytes())
    srv = x509.load_pem_x509_certificate((tmp_path / "server.pem").read_bytes())
    srv.verify_directly_issued_by(ca)
    assert ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    san = srv.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert san.get_values_for_type(x509.DNSName) == ["localhost"]
    assert san.get_values_for_type(x509.IPAddress) == [ip_address("127.0.0.1"), ip_address("192.168.1.10")]
    assert ExtendedKeyUsageOID.SERVER_AUTH in srv.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert (srv.not_valid_after_utc - srv.not_valid_before_utc).days == 825
    assert fp == srv.fingerprint(hashes.SHA256()).hex()
    assert (tmp_path / "ca.key").exists() and (tmp_path / "server.key").exists()


@pytest.fixture
def tls_server(app, tmp_path):
    certs = tmp_path / "certs"
    generate(certs, ["localhost", "127.0.0.1"])
    server = uvicorn.Server(make_config(app, "127.0.0.1", 0, str(certs)))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert t.is_alive() and time.monotonic() < deadline, "server không khởi động"
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield server, port, certs / "ca.pem"
    server.should_exit = True
    t.join(timeout=15)
    assert not t.is_alive()


def _handshake(port, ca, min_v, max_v):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(ca)
    ctx.minimum_version, ctx.maximum_version = min_v, max_v
    ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        with ctx.wrap_socket(sock, server_hostname="127.0.0.1") as tls:
            return tls.version()


def test_tls_server(tls_server):
    server, port, ca = tls_server
    url = f"https://127.0.0.1:{port}/health"
    assert server.config.ssl.minimum_version == ssl.TLSVersion.TLSv1_2
    # (a) tin CA lab -> 200
    assert httpx.get(url, verify=ssl.create_default_context(cafile=str(ca))).status_code == 200
    # (b) kho tin cậy mặc định không biết CA tự ký
    with pytest.raises(httpx.ConnectError):
        httpx.get(url)
    # (c) TLS 1.2 được nhận, TLS ≤ 1.1 bị từ chối
    assert _handshake(port, ca, ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_2) == "TLSv1.2"
    with pytest.raises(ssl.SSLError):
        _handshake(port, ca, ssl.TLSVersion.TLSv1, ssl.TLSVersion.TLSv1_1)
