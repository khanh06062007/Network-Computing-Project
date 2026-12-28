"""Kiểm thử cho ogk.agent.wsclient (TDD)."""
import json
import ssl
import threading
import time

import pytest
from test_find_server import certs  # noqa: F401
from websockets.sync.server import serve

from ogk.agent.tls import make_ssl_context
from ogk.agent.wsclient import WsCommandClient, to_ws_url


def test_to_ws_url():
    assert to_ws_url("http://localhost:8000") == "ws://localhost:8000/ws/device"
    assert to_ws_url("http://localhost:8000/") == "ws://localhost:8000/ws/device"
    assert to_ws_url("https://ogk.example.com") == "wss://ogk.example.com/ws/device"
    assert to_ws_url("https://ogk.example.com/") == "wss://ogk.example.com/ws/device"
    assert to_ws_url("ws://127.0.0.1:9000/ws/device") == "ws://127.0.0.1:9000/ws/device"
    assert to_ws_url("wss://ogk.example.com/ws/device") == "wss://ogk.example.com/ws/device"
    assert to_ws_url("ws://127.0.0.1:9000") == "ws://127.0.0.1:9000/ws/device"


def test_wsclient_connects_with_bearer_and_delivers_commands():
    received_headers: list[str | None] = []
    commands: list[dict] = []
    got_cmd = threading.Event()
    refresh_calls = 0

    def handler(ws):
        received_headers.append(ws.request.headers.get("Authorization"))
        ws.send(json.dumps({"type": "ping"}))
        ws.send(json.dumps({"type": "command", "id": 7, "kind": "add_time", "arg": 15}))
        while not stop.is_set():
            time.sleep(0.05)

    stop = threading.Event()
    with serve(handler, "127.0.0.1", 0) as srv:
        port = srv.socket.getsockname()[1]
        t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
        t_srv.start()

        def refresh():
            nonlocal refresh_calls
            refresh_calls += 1

        def on_cmd(msg: dict):
            commands.append(msg)
            got_cmd.set()

        client = WsCommandClient(
            f"ws://127.0.0.1:{port}/ws/device",
            token_provider=lambda: f"tok-{refresh_calls}",
            on_command=on_cmd,
            stop=stop,
            refresh_auth=refresh,
            min_backoff=0.1,
            max_backoff=1.0,
        )
        t_cli = client.start()
        assert got_cmd.wait(timeout=3.0)
        stop.set()
        srv.shutdown()
        t_cli.join(timeout=3.0)

    assert refresh_calls >= 1
    assert received_headers == ["Bearer tok-1"]
    assert commands == [{"type": "command", "id": 7, "kind": "add_time", "arg": 15}]


@pytest.mark.parametrize("alive_sec, expected", [
    (31.0, [2.0, 4.0, 6.0, 2.0, 4.0]),  # sống >= 30 s rồi mới mất → reset backoff
    (1.0, [2.0, 4.0, 6.0, 6.0, 6.0]),   # nối được nhưng rớt ngay → không reset (G12)
])
def test_wsclient_backoff_reset_only_after_30s_alive(alive_sec, expected):
    waits: list[float] = []
    stop_flag = False
    clock = [0.0]

    class FakeStop:
        def is_set(self) -> bool:
            return stop_flag

        def set(self) -> None:
            nonlocal stop_flag
            stop_flag = True

        def wait(self, timeout: float | None = None) -> bool:
            if timeout is not None:
                waits.append(timeout)
            return stop_flag

    attempts = 0
    cmds: list[dict] = []

    class FakeWs:
        def __init__(self, msgs):
            self._msgs = list(msgs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def recv(self, timeout=None):
            if self._msgs:
                return self._msgs.pop(0)
            clock[0] += alive_sec
            raise RuntimeError("disconnected")

    def fake_connect(url, additional_headers=None):
        nonlocal attempts
        attempts += 1
        assert additional_headers == {"Authorization": "Bearer abc"}
        if attempts <= 3:
            raise ConnectionError("offline")
        if attempts == 4:
            return FakeWs([json.dumps({"type": "command", "id": 1, "kind": "lock", "arg": 0})])
        if attempts == 5:
            raise ConnectionError("offline again")
        nonlocal stop_flag
        stop_flag = True
        return FakeWs([])

    client = WsCommandClient(
        "ws://127.0.0.1:9999/ws/device",
        token_provider=lambda: "abc",
        on_command=cmds.append,
        stop=FakeStop(),  # type: ignore[arg-type]
        connect_fn=fake_connect,
        min_backoff=2.0,
        max_backoff=6.0,
        mono=lambda: clock[0],
    )
    client.run_forever()

    assert waits == expected
    assert cmds == [{"type": "command", "id": 1, "kind": "lock", "arg": 0}]


def test_tls_name_and_url_reread_on_each_connect(certs):  # noqa: F811
    """Chứng chỉ không có IP vẫn nối được nhờ tls_name; địa chỉ mới được dùng ở lần nối kế tiếp."""
    d, _ = certs
    srv_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv_ctx.load_cert_chain(d / "server.pem", d / "server.key")
    got, stop = threading.Event(), threading.Event()

    def handler(ws):
        ws.send(json.dumps({"type": "command", "id": 1, "kind": "lock"}))
        stop.wait(5)

    with serve(handler, "127.0.0.1", 0, ssl=srv_ctx) as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        urls = ["wss://127.0.0.1:1/ws/device", f"wss://127.0.0.1:{srv.socket.getsockname()[1]}/ws/device"]
        t = WsCommandClient(lambda: urls.pop(0) if len(urls) > 1 else urls[0], token_provider=lambda: "t",
                            on_command=lambda c: got.set(), stop=stop, ssl_context=make_ssl_context(d / "ca.pem"),
                            tls_name="ogk-server", min_backoff=0.05).start()
        ok = got.wait(6)
        stop.set()
        t.join(3)
    assert ok
