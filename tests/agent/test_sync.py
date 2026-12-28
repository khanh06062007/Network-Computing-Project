import functools
import json
from datetime import datetime, timezone

import httpx
import pytest
from conftest import login, make_child, new_code
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_find_server import (  # noqa: F401
    certs, dead_url, generate, https_server, loopback, no_broadcast, port_of, udp_responder)

from ogk.agent import discovery
from ogk.agent.clock import TrustedClock
from ogk.agent.config import AgentSettings
from ogk.agent.policy_cache import PolicyCache
from ogk.agent.runner import server_client
from ogk.agent.store import LocalStore
from ogk.agent.sync import DeviceRevoked, ServerClient, Syncer
from ogk.common.pairing import discovery_reply
from ogk.common.policy import default_policy_body
from ogk.server.models import Event

NOW = datetime(2026, 11, 27, 1, 0, tzinfo=timezone.utc)


class Agent:
    """Phụ huynh (client fixture) + một thiết bị đã ghép, dùng TestClient riêng (không cookie phụ huynh)."""

    def __init__(self, app, client, tmp_path, http=None):
        self.app, self.parent = app, client
        self.csrf = login(client)
        self.child_id = make_child(client, self.csrf)
        self.store = LocalStore(tmp_path / "agent.db")
        self.client = ServerClient(http or TestClient(app, base_url="https://testserver"), self.store)
        self.enrolled = self.client.enroll(new_code(client, self.csrf, self.child_id), "PC-1")
        self.cache = PolicyCache(self.store, app.state.signing_key.public_key(), int(self.store.get("child_id")))
        self.syncer = Syncer(self.client, self.store, self.cache, TrustedClock(self.store))

    def parent_call(self, method, path, **kw):
        r = self.parent.request(method, path, headers={"X-CSRF-Token": self.csrf}, **kw)
        assert r.status_code < 300, r.text
        return r

    def server_events(self) -> int:
        with self.app.state.sessionmaker() as db:
            return db.scalar(select(func.count()).select_from(Event))

    def add_events(self, n):
        for i in range(n):
            self.store.add_event("quota_warning", f"quota_{i}m", NOW)


@pytest.fixture
def agent(app, client, tmp_path):
    return Agent(app, client, tmp_path)


def test_enroll_and_first_sync(agent):
    assert agent.enrolled["child_id"] == agent.child_id
    assert agent.store.get("device_id") == str(agent.enrolled["device_id"])
    assert agent.store.get("refresh_token") and agent.store.get("access_token")
    assert agent.syncer.sync_once("active", 0) == []
    assert agent.cache.version == 1
    assert agent.store.get("last_sync") is not None


def test_policy_update_pulled(agent):
    agent.syncer.sync_once("active", 0)
    body = {**default_policy_body().model_dump(mode="json"), "weekday_quota_min": 3}
    agent.parent_call("PUT", f"/children/{agent.child_id}/policy", json=body)
    agent.syncer.sync_once("active", 0)
    assert agent.cache.version == 2
    assert agent.cache.current.weekday_quota_min == 3


def test_commands_returned(agent):
    dev = agent.enrolled["device_id"]
    agent.parent_call("POST", f"/devices/{dev}/commands", json={"kind": "add_time", "arg": 15})
    cmds = agent.syncer.sync_once("locked", 100)
    assert len(cmds) == 1 and cmds[0]["kind"] == "add_time" and cmds[0]["arg"] == 15 and "id" in cmds[0]
    assert agent.syncer.sync_once("active", 100) == []  # đã giao thì không giao lại


def test_events_flushed_once(agent):
    agent.add_events(3)
    agent.syncer.sync_once("active", 0)
    assert agent.server_events() == 3
    assert agent.store.pending_events() == []
    agent.syncer.sync_once("active", 0)
    assert agent.server_events() == 3


def test_events_sent_in_batches_of_500(agent):
    agent.add_events(501)
    agent.syncer.sync_once("active", 0)
    assert agent.server_events() == 501
    assert agent.store.pending_events() == []


def test_auto_refresh_on_401(app, client, tmp_path, frozen_clock):
    a = Agent(app, client, tmp_path)
    old_access, old_refresh = a.store.get("access_token"), a.store.get("refresh_token")
    a.add_events(2)
    frozen_clock.advance(minutes=16)  # access token hết hạn giữa chừng
    a.syncer.sync_once("active", 0)
    assert a.cache.version == 1
    assert a.store.get("access_token") != old_access and a.store.get("refresh_token") != old_refresh
    assert a.server_events() == 2 and a.store.pending_events() == []


def test_offline_keeps_events(app, client, tmp_path):
    def down(request):
        raise httpx.ConnectError("down")

    a = Agent(app, client, tmp_path)
    a.add_events(3)
    a.client.http = httpx.Client(base_url="https://x", transport=httpx.MockTransport(down))
    assert a.syncer.sync_once("active", 0) == []
    assert len(a.store.pending_events()) == 3


class LoseEventsResponse(TestClient):
    """Server nhận lô /events nhưng phản hồi bị mất trên đường về (một lần)."""
    drop = True

    def send(self, request, **kw):
        r = super().send(request, **kw)
        if request.url.path == "/events" and self.drop:
            self.drop = False
            raise httpx.ReadError("connection reset")
        return r


def test_lost_events_response_resent_without_double_count(app, client, tmp_path):
    a = Agent(app, client, tmp_path, http=LoseEventsResponse(app, base_url="https://testserver"))
    a.add_events(3)
    dev = a.enrolled["device_id"]
    a.parent_call("POST", f"/devices/{dev}/commands", json={"kind": "lock"})
    cmds = a.syncer.sync_once("active", 0)
    assert [c["kind"] for c in cmds] == ["lock"]  # heartbeat thành công thì lệnh không bị mất
    assert a.server_events() == 3 and len(a.store.pending_events()) == 3
    a.syncer.sync_once("active", 0)
    assert a.server_events() == 3 and a.store.pending_events() == []


def test_revoked_raises(agent):
    agent.parent_call("DELETE", f"/devices/{agent.enrolled['device_id']}")
    with pytest.raises(DeviceRevoked):
        agent.syncer.sync_once("active", 0)


def test_stolen_refresh_does_not_stop_agent(agent):
    """Trẻ chép refresh token và xoay nó trước: agent không được dừng (fail-open), chỉ coi như mất kết nối."""
    agent.parent.post("/token/refresh", json={"device_id": int(agent.store.get("device_id")),
                                              "refresh_token": agent.store.get("refresh_token")})
    agent.store.set("access_token", "het-han")
    assert agent.syncer.sync_once("active", 0) == []


def test_commands_kept_when_policy_step_crashes(agent, monkeypatch):
    agent.parent_call("PUT", f"/children/{agent.child_id}/policy", json=default_policy_body().model_dump())
    agent.parent_call("POST", f"/devices/{agent.enrolled['device_id']}/commands", json={"kind": "lock"})

    def boom(*a, **k):
        raise ValueError("chính sách hỏng")

    monkeypatch.setattr(agent.cache, "accept", boom)
    assert [c["kind"] for c in agent.syncer.sync_once("active", 0)] == ["lock"]


def _paired(tmp_path, certs, url, *, name="ogk-server", server_urls=()):  # noqa: F811
    """Syncer đã ghép với server ở `url` (chứng chỉ không chứa IP)."""
    store = LocalStore(tmp_path / "moved.db")
    kv = {"tls_pin": certs[1], "server_url": url, "server_urls": json.dumps(list(server_urls)),
          "access_token": "bi-mat", "refresh_token": "r", "device_id": "5"}
    for k, v in {**kv, **({"tls_name": name} if name else {})}.items():
        store.set(k, v)
    sc = server_client(AgentSettings(data=tmp_path, server_url=url, ca_path=certs[0] / "ca.pem"), store)
    cache = PolicyCache(store, Ed25519PrivateKey.generate().public_key(), child_id=1)
    return Syncer(sc, store, cache, TrustedClock(store)), store


def test_server_moved_found_by_udp_and_saved(certs, tmp_path, loopback, monkeypatch):  # noqa: F811
    with https_server(certs[0]) as srv, \
            udp_responder(lambda q: [discovery_reply(q, certs[1], port_of(srv.url))]) as port:
        monkeypatch.setattr(discovery, "find_server", functools.partial(discovery.find_server, port=port))
        syncer, store = _paired(tmp_path, certs, dead_url())
        assert [c["kind"] for c in syncer.sync_once("active", 0)] == ["lock"]  # heartbeat lại ngay
        assert store.get("server_url") == srv.url and str(syncer.client.http.base_url).rstrip("/") == srv.url
        assert srv.seen == [("/health", None), ("/heartbeat", "Bearer bi-mat")]


def test_server_moved_found_in_saved_urls(certs, tmp_path):  # noqa: F811
    with https_server(certs[0]) as srv:
        syncer, store = _paired(tmp_path, certs, dead_url(), server_urls=[srv.url])
        assert syncer.sync_once("active", 0)
        assert store.get("server_url") == srv.url


def test_impostor_never_gets_token(certs, tmp_path):  # noqa: F811
    generate(tmp_path / "other", ["ogk-server"])
    old = dead_url()
    with https_server(tmp_path / "other") as evil:
        syncer, store = _paired(tmp_path, certs, old, server_urls=[evil.url])
        assert syncer.sync_once("active", 0) == []
        assert evil.seen == [] and store.get("server_url") == old


def test_search_at_most_once_per_30s_and_only_with_tls_name(certs, tmp_path, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(discovery, "find_server", lambda *a, **k: calls.append(a))
    syncer, _ = _paired(tmp_path, certs, dead_url())
    now = [1000.0]
    syncer.mono = lambda: now[0]
    for t, expected in [(1000.0, 1), (1029.0, 1), (1030.0, 2)]:
        now[0] = t
        assert syncer.sync_once("active", 0) == []
        assert len(calls) == expected
    legacy, _ = _paired(tmp_path / "cu", certs, dead_url(), name=None)
    assert legacy.sync_once("active", 0) == [] and len(calls) == 2


def test_pin_mismatch_triggers_search_and_still_logs_event(certs, tmp_path, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(discovery, "find_server", lambda *a, **k: calls.append(a))
    with https_server(certs[0]) as srv:
        syncer, store = _paired(tmp_path, (certs[0], "00" * 32), srv.url)
        assert syncer.sync_once("active", 0) == [] and len(calls) == 1 and srv.seen == []
    assert [e["subject"] for e in store.pending_events()] == ["tls_pin_mismatch"]
