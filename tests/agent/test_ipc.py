"""Kiểm thử IPC cục bộ giữa agent và tray UI (TDD)."""
import os
import queue
import threading

import httpx
import pytest

from ogk.agent.ipc import IpcServer, IpcState, NOTICE_KINDS, ensure_tray_token, load_tray_token


def test_ensure_and_load_tray_token(tmp_path):
    token_file = tmp_path / "tray" / "token"
    with pytest.raises(FileNotFoundError):
        load_tray_token(tmp_path)

    tok1 = ensure_tray_token(tmp_path)
    assert tok1
    assert token_file.exists()
    assert load_tray_token(tmp_path) == tok1

    # D6: mỗi lần agent khởi động tạo token mới và ghi đè token cũ
    tok2 = ensure_tray_token(tmp_path)
    assert tok2 and tok2 != tok1
    assert load_tray_token(tmp_path) == tok2

    # File rỗng sẽ báo lỗi khi đọc qua load_tray_token
    token_file.write_text("   \n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_tray_token(tmp_path)


def test_ipc_state_status_defaults_and_provider():
    state = IpcState()
    assert state.boot_id
    s = state.status()
    assert set(s.keys()) == {
        "state", "remaining_sec", "reason", "used_sec", "policy_version", "online", "child_name", "boot_id",
    }
    assert s["boot_id"] == state.boot_id

    state.update_status(state="grace", remaining_sec=45, child_name="Bé An")
    s2 = state.status()
    assert s2["state"] == "grace"
    assert s2["remaining_sec"] == 45
    assert s2["child_name"] == "Bé An"
    assert s2["boot_id"] == state.boot_id
    assert set(s2.keys()) == {
        "state", "remaining_sec", "reason", "used_sec", "policy_version", "online", "child_name", "boot_id",
    }

    state.status_provider = lambda: {"state": "locked", "reason": "quota"}
    s3 = state.status()
    assert s3["state"] == "locked"
    assert s3["reason"] == "quota"
    assert s3["boot_id"] == state.boot_id
    assert set(s3.keys()) == {
        "state", "remaining_sec", "reason", "used_sec", "policy_version", "online", "child_name", "boot_id",
    }


def test_ipc_state_boot_id_unique_per_instance():
    s1 = IpcState()
    s2 = IpcState()
    assert s1.boot_id != s2.boot_id
    assert s1.status()["boot_id"] != s2.status()["boot_id"]


def test_ipc_state_notices_ring_and_validation():
    assert NOTICE_KINDS == frozenset({
        "started", "warning", "grace", "locked", "blocked_app", "blocked_domain", "request_answered",
    })
    state = IpcState()
    with pytest.raises(ValueError):
        state.push_notice("invalid_kind", "t", "m")

    ids = []
    for i in range(120):
        n = state.push_notice(
            "warning", f"Cảnh báo {i}", f"Còn {i} phút",
            subject="quota", rule_by="Phụ huynh", can_request=(i % 2 == 0),
        )
        ids.append(n["id"])
    assert ids == list(range(1, 121))

    all_kept = state.notices(after=0)
    assert len(all_kept) == 100
    assert all_kept[0]["id"] == 21
    assert all_kept[-1]["id"] == 120

    recent = state.notices(after=115)
    assert [n["id"] for n in recent] == [116, 117, 118, 119, 120]


def test_ipc_state_tray_seen_and_requests_queue():
    now = [100.0]
    state = IpcState(mono=lambda: now[0])
    assert state.last_tray_seen == float("-inf")
    assert state.idle_sec is None

    state.tray_seen(12.5)
    assert state.idle_sec == 12.5
    assert state.last_tray_seen == 100.0

    # Hàng đợi hỗ trợ cả API queue.Queue lẫn len/lặp
    assert state.requests.empty()
    assert len(state.requests) == 0
    state.requests.put({"kind": "more_time", "subject": "", "note": "Con làm nốt bài"})
    assert not state.requests.empty()
    assert state.requests.qsize() == 1
    assert len(state.requests) == 1
    assert list(state.requests) == [{"kind": "more_time", "subject": "", "note": "Con làm nốt bài"}]
    item = state.requests.get_nowait()
    assert item["kind"] == "more_time"
    assert state.requests.empty()
    with pytest.raises(queue.Empty):
        state.requests.get_nowait()


def test_ipc_state_requests_queue_bounded_20():
    state = IpcState()
    for i in range(20):
        state.requests.put({"kind": "more_time", "subject": "", "note": str(i)})
    assert len(state.requests) == 20
    with pytest.raises(queue.Full):
        state.requests.put({"kind": "more_time", "subject": "", "note": "overflow"})


def test_ipc_state_thread_safety():
    state = IpcState()
    errors: list[Exception] = []

    def worker(idx: int):
        try:
            for j in range(30):
                state.push_notice("warning", f"T{idx}", f"M{j}")
                state.update_status(used_sec=j)
                state.tray_seen(float(j))
                try:
                    state.requests.put({"kind": "more_time", "subject": "", "note": str(j)})
                except queue.Full:
                    pass
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(state.notices(0)) == 100
    assert len(state.requests) == 20


@pytest.fixture
def ipc_server():
    now = [50.0]
    state = IpcState(mono=lambda: now[0])
    state.update_status(state="ok", remaining_sec=2700, used_sec=300, policy_version=3, child_name="Bé An")
    state.set_tray(os.getpid())  # G2: tiến trình test đóng vai tray (tra PID thật qua psutil)
    server = IpcServer(state, token="secret-token-123", port=0)
    server.start()
    try:
        yield server, state, now
    finally:
        server.stop()


def test_ipc_server_requires_valid_token(ipc_server):
    server, _, _ = ipc_server
    base = f"http://127.0.0.1:{server.port}"
    with httpx.Client(base_url=base, timeout=3.0) as client:
        for method, path in [
            ("GET", "/status"),
            ("GET", "/notices"),
            ("POST", "/heartbeat"),
            ("POST", "/requests"),
            ("GET", "/report"),
            ("GET", "/rule-log"),
        ]:
            assert client.request(method, path).status_code == 401
            assert client.request(method, path, headers={"X-OGK-Token": "wrong"}).status_code == 401


def test_ipc_server_endpoints(ipc_server):
    server, state, now = ipc_server
    state.push_notice("started", "OGK", "Bắt đầu")
    state.push_notice("blocked_domain", "Chặn web", "Mạng xã hội", subject="social.example", rule_by="Mẹ", can_request=True)

    base = f"http://127.0.0.1:{server.port}"
    headers = {"X-OGK-Token": "secret-token-123"}
    with httpx.Client(base_url=base, headers=headers, timeout=3.0) as client:
        # GET /status
        r = client.get("/status")
        assert r.status_code == 200
        data = r.json()
        assert data["state"] == "ok"
        assert data["remaining_sec"] == 2700
        assert data["child_name"] == "Bé An"
        assert data["boot_id"] == state.boot_id

        # GET /notices?after=1
        r = client.get("/notices", params={"after": 1})
        assert r.status_code == 200
        notices = r.json()
        assert len(notices) == 1
        assert notices[0]["id"] == 2
        assert notices[0]["subject"] == "social.example"

        # POST /heartbeat
        now[0] = 77.0
        r = client.post("/heartbeat", json={"idle_sec": 4.2})
        assert r.status_code == 200
        assert r.json() == {"ok": True}
        assert state.idle_sec == 4.2
        assert state.last_tray_seen == 77.0

        # POST /requests hợp lệ + lỗi kiểm tra
        r = client.post("/requests", json={"kind": "more_time", "subject": "", "note": "Con làm nốt toán"})
        assert r.status_code == 201
        assert r.json() == {"queued": True}
        assert len(state.requests) == 1
        assert state.requests.get_nowait()["note"] == "Con làm nốt toán"

        r = client.post("/requests", json={"kind": "unblock", "subject": "edu.example", "note": "Trang học"})
        assert r.status_code == 201
        assert state.requests.get_nowait()["kind"] == "unblock"

        assert client.post("/requests", json={"kind": "unknown"}).status_code == 422
        assert client.post("/requests", json={"kind": "more_time", "note": "x" * 501}).status_code == 422
        assert client.post("/requests", json={"kind": "unblock", "subject": "a" * 254}).status_code == 422

        # GET /report mặc định và có provider
        r = client.get("/report")
        assert r.status_code == 200
        assert r.json() == {
            "daily": [], "top_apps": [], "top_domains": [],
            "blocked": {"apps": 0, "domains": 0}, "pending_requests": 0,
        }
        state.report_provider = lambda: {
            "daily": [{"day": "2026-11-27", "minutes": 40}],
            "top_apps": [{"name": "code.exe", "minutes": 30}],
            "top_domains": [{"domain": "khanacademy.org", "count": 5}],
            "blocked": {"apps": 1, "domains": 2},
            "pending_requests": 1,
        }
        assert client.get("/report").json()["blocked"] == {"apps": 1, "domains": 2}

        # GET /rule-log mặc định và có provider
        assert client.get("/rule-log").json() == []
        state.audit_provider = lambda: [{"action": "policy_updated", "actor": "parent", "ts": "2026-11-27T10:00:00Z"}]
        assert len(client.get("/rule-log").json()) == 1


def test_ipc_server_requests_full_returns_429(ipc_server):
    server, state, _ = ipc_server
    base = f"http://127.0.0.1:{server.port}"
    headers = {"X-OGK-Token": "secret-token-123"}
    with httpx.Client(base_url=base, headers=headers, timeout=3.0) as client:
        for i in range(20):
            r = client.post("/requests", json={"kind": "more_time", "subject": "", "note": str(i)})
            assert r.status_code == 201
        r = client.post("/requests", json={"kind": "more_time", "subject": "", "note": "extra"})
        assert r.status_code == 429
        assert "đầy" in r.json()["error"].lower()


def test_g2_heartbeat_only_from_tray_pid_or_child(ipc_server):
    server, state, now = ipc_server
    spoofs = []
    state.on_spoof = lambda: spoofs.append(1)
    headers = {"X-OGK-Token": "secret-token-123"}
    base = f"http://127.0.0.1:{server.port}"

    # Peer là tiến trình khác (không phải tray, không phải con của tray) → bỏ qua idle_sec
    state.create_time = lambda pid: 1.0
    state.set_tray(4242)
    state.parent_pids = lambda pid: [1, 2]
    now[0] = 90.0
    with httpx.Client(base_url=base, headers=headers, timeout=3.0) as client:
        r = client.post("/heartbeat", json={"idle_sec": 99999})
        assert r.status_code == 200
        assert state.idle_sec is None and state.last_tray_seen == float("-inf")
        assert spoofs == [1]

        # Peer là con của tray (pythonw của venv sinh pythonw gốc) → chấp nhận
        state.parent_pids = lambda pid: [4242, 1]
        client.post("/heartbeat", json={"idle_sec": 3})
        assert state.idle_sec == 3 and state.last_tray_seen == 90.0
        assert spoofs == [1]

        # Chưa biết PID tray → từ chối; trust_any_peer (console --no-tray) → nhận mọi peer
        state.tray_pid = None
        client.post("/heartbeat", json={"idle_sec": 5})
        assert state.idle_sec == 3 and spoofs == [1, 1]
        state.trust_any_peer = True
        client.post("/heartbeat", json={"idle_sec": 6})
        assert state.idle_sec == 6


def test_tray_pid_reuse_rejected():
    state = IpcState()
    ctimes = {4242: 100.0}
    state.create_time = lambda pid: ctimes.get(pid)
    state.peer_pid = lambda peer_port, server_port: 4242
    state.parent_pids = lambda pid: []
    state.set_tray(4242)
    assert state.tray_pid == 4242 and state.is_tray_peer(1, 2)
    ctimes[4242] = 200.0  # tray đã chết, Windows cấp lại PID 4242 cho tiến trình khác
    assert not state.is_tray_peer(1, 2)
    state.create_time = lambda pid: None  # không tra được create_time → không tin
    state.set_tray(4242)
    assert not state.is_tray_peer(1, 2)
