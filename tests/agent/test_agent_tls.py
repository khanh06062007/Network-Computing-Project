"""F5: ghim chứng chỉ server (HTTPS + WSS) với CA riêng sinh tạm trong tmp_path."""
import ipaddress
import json
import ssl
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import NameOID
from test_find_server import certs, https_server  # noqa: F401
from websockets.sync.server import serve

from ogk.agent.clock import TrustedClock
from ogk.agent.config import AgentSettings
from ogk.agent.policy_cache import PolicyCache
from ogk.agent.runner import server_client
from ogk.agent.store import LocalStore
from ogk.agent.sync import Syncer
from ogk.agent.tls import PinMismatch, cert_fingerprint, check_pin, make_ssl_context
from ogk.agent.wsclient import WsCommandClient


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _cert(subject, issuer, pub, sign_key, ca):
    now = datetime.now(timezone.utc)
    b = (x509.CertificateBuilder().subject_name(_name(subject)).issuer_name(_name(issuer)).public_key(pub)
         .serial_number(x509.random_serial_number())
         .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if not ca:
        b = b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                            critical=False)
    return b.sign(sign_key, hashes.SHA256())


def _make_pki(d, tag):
    """CA + chứng chỉ server cho 127.0.0.1; trả (ca.pem, server.pem, server.key, DER của server)."""
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = _cert(f"CA {tag}", f"CA {tag}", ca_key.public_key(), ca_key, True)
    key = ec.generate_private_key(ec.SECP256R1())
    leaf = _cert("127.0.0.1", f"CA {tag}", key.public_key(), ca_key, False)
    pem = serialization.Encoding.PEM
    (d / f"ca_{tag}.pem").write_bytes(ca.public_bytes(pem))
    (d / f"srv_{tag}.pem").write_bytes(leaf.public_bytes(pem))
    (d / f"srv_{tag}.key").write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                                          serialization.NoEncryption()))
    return d / f"ca_{tag}.pem", d / f"srv_{tag}.pem", d / f"srv_{tag}.key", leaf.public_bytes(serialization.Encoding.DER)


class _Handler(BaseHTTPRequestHandler):
    def _reply(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        body = json.dumps({"server_time": datetime.now(timezone.utc).isoformat(), "policy_version": 0,
                           "commands": [{"id": 1, "kind": "lock"}],
                           "device_id": 5, "child_id": 2, "access_token": "a", "refresh_token": "r"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _reply

    def log_message(self, *a):
        pass


@pytest.fixture
def pki(tmp_path):
    ca, crt, key, der = _make_pki(tmp_path, "a")
    srv_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv_ctx.load_cert_chain(crt, key)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.socket = srv_ctx.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield {"ca": ca, "der": der, "srv_ctx": srv_ctx, "url": f"https://127.0.0.1:{httpd.server_address[1]}",
           "tmp": tmp_path}
    httpd.shutdown()
    httpd.server_close()


def _client(pki, ca=None, pin=None):
    store = LocalStore(pki["tmp"] / "agent.db")
    if pin is not None:
        store.set("tls_pin", pin)
    settings = AgentSettings(data=pki["tmp"], server_url=pki["url"], ca_path=ca or pki["ca"])
    return server_client(settings, store), store


def _syncer(sc, store):
    cache = PolicyCache(store, Ed25519PrivateKey.generate().public_key(), child_id=1)
    return Syncer(sc, store, cache, TrustedClock(store))


def test_fingerprint_and_context(pki):
    assert len(cert_fingerprint(pki["der"])) == 64
    ctx = make_ssl_context(pki["ca"])
    assert ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2


def test_correct_pin_request_ok(pki):
    sc, store = _client(pki, pin=cert_fingerprint(pki["der"]))
    assert sc.request("POST", "/heartbeat", json={}).status_code == 200
    assert [c["kind"] for c in _syncer(sc, store).sync_once("active", 0)] == ["lock"]


def test_tofu_stores_fingerprint(pki):
    sc, store = _client(pki)
    sc.request("GET", "/x").raise_for_status()
    assert store.get("tls_pin") == cert_fingerprint(pki["der"])


def test_wrong_pin_raises_and_syncer_applies_nothing(pki):
    sc, store = _client(pki, pin="00" * 32)
    with pytest.raises(PinMismatch):
        sc.request("POST", "/heartbeat", json={})
    syncer = _syncer(sc, store)
    assert syncer.sync_once("active", 0) == []
    assert syncer.sync_once("active", 0) == []
    assert store.get("last_sync") is None  # không áp heartbeat
    ev = [e for e in store.pending_events() if e["subject"] == "tls_pin_mismatch"]
    assert len(ev) == 1 and ev[0]["type"] == "unlock_request"  # tối đa 1 lần/giờ


def test_other_ca_tls_failure(pki):
    other_ca, *_ = _make_pki(pki["tmp"], "b")
    sc, store = _client(pki, ca=other_ca)
    with pytest.raises(httpx.ConnectError):
        sc.request("GET", "/x")
    assert _syncer(sc, store).sync_once("active", 0) == []
    assert store.get("tls_pin") is None


def test_check_pin_tofu_then_mismatch(tmp_path):
    store = LocalStore(tmp_path / "a.db")
    check_pin(store, b"cert-1")
    check_pin(store, b"cert-1")
    with pytest.raises(PinMismatch):
        check_pin(store, b"cert-2")


def _enroll(pki, monkeypatch, *extra):
    from ogk.agent import __main__ as cli
    from ogk.agent import winsys
    data = pki["tmp"] / "data"
    monkeypatch.setenv("OGK_AGENT_DATA", str(data))
    monkeypatch.setattr(winsys, "machine_fingerprint", lambda: "PC-1")
    rc = cli.main(["enroll", "--code", "C", "--server", pki["url"], "--ca", str(pki["ca"]), *extra])
    return rc, data, LocalStore(data / "agent.db")


def test_enroll_tofu_copies_ca_and_prints_pin(pki, monkeypatch, capsys):
    rc, data, store = _enroll(pki, monkeypatch)
    fp = cert_fingerprint(pki["der"])
    assert rc == 0 and (data / "ca.pem").read_bytes() == pki["ca"].read_bytes()
    assert store.get("tls_pin") == fp and fp in capsys.readouterr().out


def test_enroll_wrong_pin_refused(pki, monkeypatch):
    rc, _, store = _enroll(pki, monkeypatch, "--pin", "AB:" * 31 + "AB")
    assert rc != 0 and store.get("device_id") is None


def _ws_run(pki, pin):
    store = LocalStore(pki["tmp"] / "ws.db")
    store.set("tls_pin", pin)
    got, stop = [], threading.Event()

    def handler(ws):
        ws.send(json.dumps({"type": "command", "id": 9, "kind": "lock"}))
        while not stop.is_set():
            time.sleep(0.05)

    with serve(handler, "127.0.0.1", 0, ssl=pki["srv_ctx"]) as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        client = WsCommandClient(f"wss://127.0.0.1:{srv.socket.getsockname()[1]}/ws/device",
                                 token_provider=lambda: "t", on_command=got.append, stop=stop,
                                 ssl_context=make_ssl_context(pki["ca"]),
                                 check_peer=lambda der: check_pin(store, der), min_backoff=0.1)
        t = client.start()
        deadline = time.monotonic() + 2.0
        while not got and time.monotonic() < deadline:
            time.sleep(0.05)
        stop.set()
        t.join(3)
    return got


def test_ws_correct_pin_delivers(pki):
    assert [c["kind"] for c in _ws_run(pki, cert_fingerprint(pki["der"]))] == ["lock"]


def test_ws_wrong_pin_closes(pki):
    assert _ws_run(pki, "00" * 32) == []


# --- tls_name: danh tính theo tên cố định, không theo IP ---

def _named(tmp_path, certs, url, pin, name="ogk-server"):  # noqa: F811
    store = LocalStore(tmp_path / f"{name}.db")
    store.set("tls_pin", pin)
    store.set("access_token", "bi-mat")
    if name:
        store.set("tls_name", name)
    settings = AgentSettings(data=tmp_path, server_url=url, ca_path=certs[0] / "ca.pem")
    return server_client(settings, store)


def test_tls_name_connects_when_ip_not_in_cert(certs, tmp_path):  # noqa: F811
    with https_server(certs[0]) as srv:
        sc = _named(tmp_path, certs, srv.url, certs[1])
        assert sc.request("POST", "/heartbeat", json={}).status_code == 200
        assert sc.http.post("/token/refresh", json={}).status_code == 200  # mọi request, không chỉ request()
        assert sc.ssl_context.check_hostname and sc.ssl_context.verify_mode == ssl.CERT_REQUIRED
        with pytest.raises(httpx.ConnectError):  # thiết bị cũ: vẫn kiểm theo địa chỉ như trước
            _named(tmp_path, certs, srv.url, certs[1], name=None).request("GET", "/x")


def test_tls_name_wrong_pin_sends_no_token(certs, tmp_path):  # noqa: F811
    with https_server(certs[0]) as srv:
        with pytest.raises(PinMismatch):
            _named(tmp_path, certs, srv.url, "00" * 32).request("POST", "/heartbeat", json={})
        assert srv.seen == []  # vân tay kiểm ngay sau bắt tay TLS, trước byte HTTP đầu tiên


@pytest.mark.parametrize("right_pin", [True, False])
def test_tls_name_websocket_token_only_after_pin(certs, tmp_path, right_pin):  # noqa: F811
    stop = threading.Event()
    with https_server(certs[0]) as srv:
        sc = _named(tmp_path, certs, srv.url, certs[1] if right_pin else "00" * 32)
        t = WsCommandClient(srv.url.replace("https", "wss") + "/ws/device", token_provider=lambda: "bi-mat",
                            on_command=print, stop=stop, ssl_context=sc.ssl_context, tls_name="ogk-server").start()
        time.sleep(1)
        stop.set()
        t.join(3)
        assert srv.seen == ([("/ws/device", "Bearer bi-mat")] if right_pin else [])
