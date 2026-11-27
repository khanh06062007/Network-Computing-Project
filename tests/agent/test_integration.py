"""Kiểm thử tích hợp end-to-end cho Agent + Server thật + DNS Proxy + AppController + IPC + WebSocket."""
import socket
import threading
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest
import uvicorn
from conftest import login, make_child, new_code
from dnslib import QTYPE, RCODE, DNSRecord
from sqlalchemy import select

from ogk.agent.appcontrol import AppController, sha256_file
from ogk.agent.budgets import CategoryBudgets
from ogk.agent.clock import TrustedClock
from ogk.agent.dnsfilter import CategoryDB
from ogk.agent.dnsproxy import DnsProxy
from ogk.agent.ipc import IpcServer, IpcState
from ogk.agent.limiter import Limiter
from ogk.agent.policy_cache import PolicyCache
from ogk.agent.runner import Agent
from ogk.agent.store import LocalStore
from ogk.agent.sync import ServerClient, Syncer
from ogk.agent.wsclient import WsCommandClient, to_ws_url
from ogk.common.policy import AppRule, Policy, default_policy_body
from ogk.server.models import Device, Event

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
T0 = datetime(2026, 11, 27, 3, 0, tzinfo=timezone.utc)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _setup_agent_with_server(app, client, tmp_path, *, policy_overrides=None, procs_fn=None, fake_mono=None):
    csrf = login(client)
    cid = make_child(client, csrf, name="Bé Minh")
    body = {
        **default_policy_body().model_dump(),
        "schedule": ["1" * 48] * 7,
        **(policy_overrides or {}),
    }
    assert client.put(f"/children/{cid}/policy", json=body, headers={"X-CSRF-Token": csrf}).status_code == 200

    from fastapi.testclient import TestClient

    m = fake_mono or [0.0]
    store = LocalStore(tmp_path / "agent.db")
    sc = ServerClient(TestClient(app, base_url="https://testserver"), store)
    enroll_res = sc.enroll(new_code(client, csrf, cid), "PC-INT")
    clock = TrustedClock(store, mono=lambda: m[0])
    cache = PolicyCache(store, app.state.signing_key.public_key(), cid)
    ipc = IpcState(mono=lambda: m[0])
    cats = CategoryDB({"facebook.com": "social", "khanacademy.org": "education", "chess.com": "games"})
    budgets = CategoryBudgets(store)
    killed: list[int] = []
    lock_calls: list[float] = []

    agent = Agent(
        store, cache, clock, Limiter(store), Syncer(sc, store, cache, clock),
        tz=TZ,
        is_locked=lambda: False,
        idle_seconds=lambda: 0.0,
        lock=lambda: lock_calls.append(m[0]),
        mono=lambda: m[0],
        ipc=ipc,
        budgets=budgets,
        cats=cats,
        child_name="Bé Minh",
        parent_email="ba@example.com",
    )
    if procs_fn is not None:
        agent.apps = AppController(
            policy=lambda: cache.effective(clock.now()),
            exhausted=lambda: agent.exhausted,
            on_event=lambda t, s, dur: agent._event(t, s, dur, policy_id=cache.version),
            on_block=agent.notify_app_block,
            list_procs=procs_fn,
            session_of=lambda pid: 1,
            kill=killed.append,
            mono=lambda: m[0],
        )
    agent.sync()
    return {
        "csrf": csrf,
        "cid": cid,
        "device_id": enroll_res["device_id"],
        "agent": agent,
        "store": store,
        "ipc": ipc,
        "killed": killed,
        "lock_calls": lock_calls,
        "mono": m,
    }


def test_integration_a_social_domain_blocked_event_and_notice(app, client, tmp_path):
    """(a) Miền mạng xã hội bị chặn qua DnsProxy cổng ngẫu nhiên -> blocked_domain về server + notice."""
    ctx = _setup_agent_with_server(app, client, tmp_path)
    agent, ipc = ctx["agent"], ctx["ipc"]

    proxy = DnsProxy("127.0.0.1", 0, ("127.0.0.1", 53), agent.decide_dns, agent.on_dns_query)
    proxy.start()
    try:
        q = DNSRecord.question("facebook.com", "A")
        reply = DNSRecord.parse(q.send("127.0.0.1", proxy.port, timeout=3.0))
        assert reply.header.rcode == RCODE.NOERROR
        assert str(reply.rr[0].rdata) == "0.0.0.0"
        assert QTYPE[reply.rr[0].rtype] == "A"
    finally:
        proxy.stop()

    notices = [n for n in ipc.notices(0) if n["kind"] == "blocked_domain"]
    assert len(notices) == 1
    assert notices[0]["subject"] == "facebook.com"

    agent.sync()
    with app.state.sessionmaker() as db:
        events = list(db.scalars(select(Event).where(Event.child_id == ctx["cid"])))
    assert any(e.type == "blocked_domain" and e.subject == "facebook.com" for e in events)


def test_integration_b_renamed_exe_blocked_by_hash(app, client, tmp_path):
    """(b) App bị chặn bằng SHA-256 khi đổi tên -> blocked_app về server + notice."""
    renamed_exe = tmp_path / "calc.exe"
    renamed_exe.write_bytes(b"real-game-binary-bytes")
    bad_hash = sha256_file(renamed_exe)

    procs = [{"pid": 3001, "name": "calc.exe", "exe": str(renamed_exe), "create_time": 100.0}]
    ctx = _setup_agent_with_server(
        app, client, tmp_path,
        policy_overrides={"app_rules": [AppRule(name="secretgame.exe", sha256=bad_hash, action="block", category="games").model_dump()]},
        procs_fn=lambda: list(procs),
    )
    agent, ipc, m = ctx["agent"], ctx["ipc"], ctx["mono"]

    m[0] += 1.0
    agent.tick()
    assert ctx["killed"] == [3001]
    notices = [n for n in ipc.notices(0) if n["kind"] == "blocked_app"]
    assert len(notices) == 1 and notices[0]["subject"] == "calc.exe"

    agent.sync()
    with app.state.sessionmaker() as db:
        events = list(db.scalars(select(Event).where(Event.child_id == ctx["cid"])))
    assert any(e.type == "blocked_app" and e.subject == "calc.exe" for e in events)


def test_integration_c_category_budget_exhausted_blocks_games_only(app, client, tmp_path):
    """(c) Hết ngân sách games -> app nhóm games bị chặn, app nhóm education vẫn chạy."""
    game_exe = tmp_path / "minecraft.exe"
    study_exe = tmp_path / "anki.exe"
    game_exe.write_bytes(b"game")
    study_exe.write_bytes(b"study")

    procs = [
        {"pid": 101, "name": "minecraft.exe", "exe": str(game_exe), "create_time": 1.0},
        {"pid": 102, "name": "anki.exe", "exe": str(study_exe), "create_time": 1.0},
    ]
    ctx = _setup_agent_with_server(
        app, client, tmp_path,
        policy_overrides={
            "app_rules": [
                AppRule(name="minecraft.exe", action="allow", category="games").model_dump(),
                AppRule(name="anki.exe", action="allow", category="education").model_dump(),
            ],
            "category_budgets_min": {"games": 1, "entertainment": 60},
        },
        procs_fn=lambda: list(procs),
    )
    agent, m = ctx["agent"], ctx["mono"]

    # Chạy 62 giây (2s/tick hoặc 1s/tick) để cạn ngân sách games (1 phút)
    for _ in range(62):
        m[0] += 1.0
        agent.tick()
    assert "games" in agent.exhausted
    # Tick kế tiếp khi app_scan chạy -> chặn minecraft.exe (pid 101), giữ anki.exe (pid 102)
    m[0] += 2.0
    agent.tick()
    assert 101 in ctx["killed"]
    assert 102 not in ctx["killed"]


def test_integration_d_websocket_delivers_command_under_5s(app, client, tmp_path):
    """(d) Lệnh từ server qua WebSocket thật tới agent trong < 5 giây."""
    csrf = login(client)
    cid = make_child(client, csrf, name="Bé WS")
    enroll = client.post("/enroll", json={"code": new_code(client, csrf, cid), "fingerprint": "PC-WS"}).json()
    dev_id = enroll["device_id"]

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    t_srv = threading.Thread(target=server.run, daemon=True)
    t_srv.start()
    try:
        # Đợi server lắng nghe
        deadline = time.monotonic() + 5.0
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started

        store = LocalStore(tmp_path / "ws_agent.db")
        store.set("device_id", str(dev_id))
        store.set("child_id", str(cid))
        store.set("access_token", enroll["access_token"])
        store.set("refresh_token", enroll["refresh_token"])

        clock = TrustedClock(store)
        cache = PolicyCache(store, app.state.signing_key.public_key(), cid)
        sc = ServerClient(httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5), store)
        lock_calls: list[float] = []
        agent = Agent(
            store, cache, clock, Limiter(store), Syncer(sc, store, cache, clock),
            tz=TZ, is_locked=lambda: False, idle_seconds=lambda: 0.0,
            lock=lambda: lock_calls.append(time.monotonic()),
        )

        stop = threading.Event()
        got_cmd = threading.Event()
        ws_client = WsCommandClient(
            to_ws_url(f"http://127.0.0.1:{port}"),
            token_provider=lambda: store.get("access_token") or "",
            on_command=lambda cmd: (agent.commands.put(cmd), got_cmd.set()),
            stop=stop,
            refresh_auth=lambda: sc.request("GET", "/devices/me").raise_for_status(),
        )
        t_ws = ws_client.start()
        try:
            t0 = time.monotonic()
            r = client.post(f"/devices/{dev_id}/commands", json={"kind": "lock"}, headers={"X-CSRF-Token": csrf})
            assert r.status_code == 201
            assert got_cmd.wait(timeout=5.0)
            assert (time.monotonic() - t0) < 5.0
            agent.tick()
            assert agent.decision is not None and agent.decision.state == "locked"
            assert lock_calls
        finally:
            stop.set()
            t_ws.join(timeout=3.0)
            sc.http.close()
    finally:
        server.should_exit = True
        t_srv.join(timeout=5.0)


def test_integration_e_child_request_via_ipc_approved_by_parent(app, client, tmp_path):
    """(e) Yêu cầu xin thêm giờ từ IPC -> server -> phụ huynh duyệt -> agent nhận add_time + notice request_answered."""
    ctx = _setup_agent_with_server(app, client, tmp_path, policy_overrides={"weekday_quota_min": 0, "weekend_quota_min": 0})
    agent, ipc, m = ctx["agent"], ctx["ipc"], ctx["mono"]

    m[0] += 1.0
    agent.tick()
    assert agent.decision.state == "locked"

    ipc_srv = IpcServer(ipc, token="tok-e", port=0)
    ipc_srv.start()
    try:
        r = httpx.post(
            f"http://127.0.0.1:{ipc_srv.port}/requests",
            headers={"X-OGK-Token": "tok-e"},
            json={"kind": "more_time", "subject": "", "note": "Con làm nốt bài tập"},
            timeout=3.0,
        )
        assert r.status_code == 201
    finally:
        ipc_srv.stop()

    # Sync lần 1: đẩy yêu cầu lên server và ghi nhận trạng thái pending
    agent.sync()
    reqs = client.get(f"/children/{ctx['cid']}/requests", params={"status": "pending"}).json()
    assert len(reqs) == 1
    req_id = reqs[0]["id"]

    # Phụ huynh duyệt +15 phút
    dec = client.post(
        f"/requests/{req_id}/decide",
        json={"approve": True, "response": "Làm xong nghỉ nhé", "minutes": 15},
        headers={"X-CSRF-Token": ctx["csrf"]},
    )
    assert dec.status_code == 200

    # Sync lần 2: nhận lệnh add_time và phát hiện request_answered
    agent.sync()
    m[0] += 1.0
    agent.tick()
    assert agent.decision.state == "ok"
    assert agent.limiter._bonus == 15 * 60
    answered = [n for n in ipc.notices(0) if n["kind"] == "request_answered"]
    assert len(answered) == 1
    assert "Làm xong nghỉ nhé" in answered[0]["message"]


def test_integration_f_missing_tray_heartbeat_pauses_enforcement(app, client, tmp_path):
    """(f) Tray không heartbeat -> watchdog khởi chạy 3 lần -> tạm dừng áp luật (không khóa/kill, DNS cho qua)."""
    from test_dnsproxy import _MockUpstreamResolver, _start_upstream, _stop_server

    game_exe = tmp_path / "blocked.exe"
    game_exe.write_bytes(b"game")
    procs = [{"pid": 500, "name": "blocked.exe", "exe": str(game_exe), "create_time": 1.0}]

    ctx = _setup_agent_with_server(
        app, client, tmp_path,
        policy_overrides={
            "weekday_quota_min": 0,
            "weekend_quota_min": 0,
            "app_rules": [AppRule(name="blocked.exe", action="block", category="games").model_dump()],
        },
        procs_fn=lambda: list(procs),
    )
    agent, ipc, m = ctx["agent"], ctx["ipc"], ctx["mono"]
    launches = []
    agent._watchdog_launch = lambda: launches.append(m[0]) or 1234

    up_port, up_udp, _ = _start_upstream(_MockUpstreamResolver())
    proxy = DnsProxy("127.0.0.1", 0, ("127.0.0.1", up_port), agent.decide_dns, agent.on_dns_query)
    proxy.start()

    def ask(name):
        raw = DNSRecord.question(name, "A").send("127.0.0.1", proxy.port, timeout=3.0)
        return str(DNSRecord.parse(raw).rr[0].rdata)

    try:
        assert ask("facebook.com") == "0.0.0.0"  # đang áp luật: bị chặn
        # 3 lần không thấy tray heartbeat (cách nhau > 60s)
        for step_m in (61.0, 122.0, 183.0, 244.0):
            m[0] = step_m
            agent.tick()

        assert agent.paused is True
        assert len(launches) == 4  # G1: vẫn khởi chạy lại tray khi đã tạm dừng

        # Trong lúc paused: proxy chuyển truy vấn lên upstream và trả IP thật
        assert ask("facebook.com") == "93.184.216.34"

        locks_before = len(ctx["lock_calls"])
        kills_before = len(ctx["killed"])
        m[0] = 248.0
        agent.tick()
        assert len(ctx["lock_calls"]) == locks_before
        assert len(ctx["killed"]) == kills_before

        # G1: heartbeat gửi status "paused" lên server
        agent.sync()
        with app.state.sessionmaker() as db:
            assert db.get(Device, ctx["device_id"]).last_status == "paused"
    finally:
        proxy.stop()
        _stop_server(up_udp)


def test_integration_g10_identity_from_server(app, client, tmp_path):
    """G10: tên trẻ và email phụ huynh lấy từ GET /devices/me."""
    ctx = _setup_agent_with_server(app, client, tmp_path)
    agent = ctx["agent"]
    agent.child_name = agent.parent_email = ""
    agent.sync()
    assert agent.child_name == "Bé Minh" and agent.parent_email == "ba@example.com"
    assert ctx["store"].get("parent_email") == "ba@example.com"
    assert ctx["ipc"].status()["child_name"] == "Bé Minh"
