"""Kiểm thử logic thuần và bộ điều khiển tray UI (không mở tkinter/pystray thật)."""
import json

import httpx

from ogk.tray.app import (
    BLOCK_COOLDOWN_SEC,
    STARTUP_NOTICE_TEXT,
    IpcClient,
    TrayController,
    classify_notice,
    format_block_details,
    format_rule_log,
    format_today_summary,
    format_tooltip,
)


def test_startup_notice_text():
    assert STARTUP_NOTICE_TEXT == "OGK đang hỗ trợ con dùng máy..."


def test_format_tooltip():
    assert format_tooltip({"state": "ok", "remaining_sec": 2700}) == "OGK — Còn 45 phút"
    assert format_tooltip({"state": "ok", "remaining_sec": 30}) == "OGK — Còn 30 giây"
    assert format_tooltip({"state": "locked", "remaining_sec": 0}) == "OGK — Đã khóa"
    assert format_tooltip({"state": "grace", "remaining_sec": 0}) == "OGK — Ân hạn lưu bài"


def test_classify_notice():
    assert classify_notice({"kind": "started"}) == "toast"
    assert classify_notice({"kind": "warning"}) == "toast"
    assert classify_notice({"kind": "locked"}) == "toast"
    assert classify_notice({"kind": "request_answered"}) == "toast"
    assert classify_notice({"kind": "grace"}) == "grace_window"
    assert classify_notice({"kind": "blocked_app"}) == "block_window"
    assert classify_notice({"kind": "blocked_domain"}) == "block_window"
    assert classify_notice({"kind": "something_else"}) == "ignore"


def test_format_block_details():
    details = format_block_details({
        "kind": "blocked_domain",
        "title": "Trang web tạm thời bị chặn",
        "message": "Thuộc nhóm mạng xã hội theo quy định của ba mẹ",
        "subject": "social.ogk-test.example",
        "rule_by": "Ba",
        "can_request": True,
    })
    assert details["title"] == "Trang web tạm thời bị chặn"
    assert details["subject"] == "social.ogk-test.example"
    assert "mạng xã hội" in details["reason"]
    assert details["rule_by"] == "Ba"
    assert details["can_request"] is True
    assert details["buttons"] == ["Xin thêm giờ", "Con nghĩ trang này bị chặn nhầm"]


def test_format_block_details_app_and_no_request():
    # D4: .exe dùng nhãn ứng dụng
    app_details = format_block_details({
        "kind": "blocked_app",
        "subject": "Game.EXE",
        "message": "Đã hết giờ chơi",
        "rule_by": "Mẹ",
        "can_request": True,
    })
    assert app_details["buttons"] == ["Xin thêm giờ", "Con nghĩ ứng dụng này bị chặn nhầm"]

    # D4: can_request=False thì buttons rỗng
    locked_details = format_block_details({
        "kind": "blocked_domain",
        "subject": "social.ogk-test.example",
        "message": "Nhóm nội dung bị chặn cố định",
        "rule_by": "Mẹ",
        "can_request": False,
    })
    assert locked_details["can_request"] is False
    assert locked_details["buttons"] == []


def test_format_today_summary():
    report = {
        "daily": [{"day": "2026-11-27", "minutes": 45}],
        "top_apps": [{"name": "notepad.exe", "minutes": 25}],
        "top_domains": [{"domain": "khanacademy.org", "count": 6}],
        "blocked": {"apps": 1, "domains": 2},
        "pending_requests": 1,
    }
    status = {"state": "ok", "used_sec": 2700, "remaining_sec": 2700, "child_name": "Bé An"}
    summary = format_today_summary(report, status)

    assert summary["progress_pct"] == 50
    assert summary["progress_bar"]
    assert "45" in summary["headline"]
    assert "notepad.exe" in summary["text"]
    assert "khanacademy.org" in summary["text"]
    assert "1" in summary["blocked_summary"] and "2" in summary["blocked_summary"]

    empty = format_today_summary({})
    assert empty["progress_pct"] == 0
    assert empty["progress_bar"]


def test_format_rule_log():
    assert format_rule_log([]) == []
    entries = [
        {
            "id": 1, "ts": "2026-11-27T08:30:00Z", "actor": "parent", "action": "policy_updated",
            "old_json": json.dumps({"version": 1}), "new_json": json.dumps({"version": 2}),
        },
        {
            "id": 2, "ts": "2026-11-27T09:00:00Z", "actor": "parent", "action": "command_add_time",
            "old_json": None, "new_json": json.dumps({"arg": 15}),
        },
        {
            "id": 3, "ts": "2026-11-27T09:05:00Z", "actor": "parent", "action": "command_lock",
            "old_json": None, "new_json": "{}",
        },
        {
            "id": 4, "ts": "2026-11-27T09:06:00Z", "actor": "parent", "action": "command_unlock",
            "old_json": None, "new_json": "{}",
        },
        {
            "id": 5, "ts": "2026-11-27T09:07:00Z", "actor": "parent", "action": "command_wipe",
            "old_json": None, "new_json": "{}",
        },
        {
            "id": 6, "ts": "2026-11-27T09:10:00Z", "actor": "parent", "action": "request_decided",
            "old_json": json.dumps({"status": "pending"}),
            "new_json": json.dumps({"status": "approved", "response": "Học xong rồi chơi nhé"}),
        },
        {
            "id": 7, "ts": "2026-11-27T09:15:00Z", "actor": "parent", "action": "request_decided",
            "old_json": json.dumps({"status": "pending"}),
            "new_json": json.dumps({"status": "denied", "response": "Đã trễ rồi"}),
        },
        {
            "id": 8, "ts": "2026-11-27T09:20:00Z", "actor": "child", "action": "child_request",
            "old_json": None, "new_json": json.dumps({"kind": "unblock", "subject": "edu.ogk-test.example"}),
        },
        {
            "id": 9, "ts": "2026-11-27T09:25:00Z", "actor": "parent", "action": "child_data_deleted",
            "old_json": None, "new_json": None,
        },
        {
            "id": 10, "ts": "2026-11-27T09:30:00Z", "actor": "device", "action": "device_enrolled",
            "old_json": None, "new_json": "{}",
        },
        {
            "id": 11, "ts": "2026-11-27T09:35:00Z", "actor": "parent", "action": "device_revoked",
            "old_json": None, "new_json": "{}",
        },
        {
            "id": 12, "ts": "2026-11-27T09:40:00Z", "actor": "parent", "action": "child_access_set",
            "old_json": None, "new_json": "{}",
        },
        {
            "id": 13, "ts": "2026-11-27T09:45:00Z", "actor": "parent", "action": "child_created",
            "old_json": None, "new_json": "{}",
        },
    ]
    lines = format_rule_log(entries)
    assert len(lines) == 13
    assert "quy tắc" in lines[0].lower()
    assert "+15 phút" in lines[1]
    assert "khóa" in lines[2].lower()
    assert "mở khóa" in lines[3].lower()
    assert "xóa" in lines[4].lower()
    assert "đồng ý" in lines[5].lower() and "Học xong rồi chơi nhé" in lines[5]
    assert "từ chối" in lines[6].lower() and "Đã trễ rồi" in lines[6]
    assert "yêu cầu" in lines[7].lower()
    assert "xóa" in lines[8].lower()
    assert "kết nối" in lines[9].lower()
    assert "gỡ" in lines[10].lower()
    assert "mật khẩu" in lines[11].lower()
    assert "hồ sơ" in lines[12].lower()


def test_ipc_client_and_tray_controller():
    seen_requests: list[tuple[str, str, str | None, dict | None]] = []
    notices_batch = [
        [
            {"id": 1, "kind": "started", "title": "OGK", "message": STARTUP_NOTICE_TEXT},
            {"id": 2, "kind": "grace", "title": "Ân hạn", "message": "Còn 60 giây để lưu bài"},
        ],
        [
            {"id": 3, "kind": "blocked_app", "title": "Chặn", "message": "Đã hết giờ game", "subject": "game.exe", "rule_by": "Mẹ", "can_request": True},
            {"id": 4, "kind": "warning", "title": "Cảnh báo", "message": "Còn 5 phút"},
        ],
        [],
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-OGK-Token") == "tok-xyz"
        body = json.loads(request.content.decode()) if request.content else None
        seen_requests.append((request.method, request.url.path, request.url.query.decode(), body))

        if request.url.path == "/status":
            return httpx.Response(200, json={
                "state": "ok", "remaining_sec": 1800, "reason": None,
                "used_sec": 600, "policy_version": 2, "online": True, "child_name": "Bé An",
                "boot_id": "boot-a",
            })
        if request.url.path == "/notices":
            batch = notices_batch.pop(0) if notices_batch else []
            return httpx.Response(200, json=batch)
        if request.url.path == "/heartbeat":
            return httpx.Response(200, json={"ok": True})
        if request.url.path == "/requests":
            return httpx.Response(201, json={"queued": True})
        return httpx.Response(404)

    http_client = httpx.Client(base_url="http://127.0.0.1:47800", transport=httpx.MockTransport(handler))
    ipc = IpcClient("http://127.0.0.1:47800", "tok-xyz", client=http_client)

    statuses, toasts, graces, blocks = [], [], [], []
    ctrl = TrayController(
        ipc,
        on_status=statuses.append,
        on_toast=toasts.append,
        on_grace=graces.append,
        on_block=blocks.append,
        idle_fn=lambda: 7.5,
    )

    hb = ctrl.send_heartbeat()
    assert hb == {"ok": True}

    # D1: Lần poll đầu chỉ đồng bộ last_id/boot_id, không phát lại backlog
    ctrl.poll_once()
    assert len(statuses) == 1
    assert toasts == [] and graces == [] and blocks == []
    assert ctrl.last_id == 2
    assert ctrl.boot_id == "boot-a"

    # Lần poll 2 gửi after=2 và hiển thị notice mới
    ctrl.poll_once()
    assert [n["id"] for n in blocks] == [3]
    assert [n["id"] for n in toasts] == [4]
    assert ctrl.last_id == 4

    ctrl.poll_once()
    notice_queries = [q for m, p, q, _ in seen_requests if p == "/notices"]
    assert notice_queries == ["after=0", "after=2", "after=4"]

    res = ctrl.submit_request("unblock", subject="edu.ogk-test.example", note="Trang học")
    assert res == {"queued": True}
    hb_bodies = [b for m, p, _, b in seen_requests if p == "/heartbeat"]
    assert hb_bodies == [{"idle_sec": 7.5}]
    req_bodies = [b for m, p, _, b in seen_requests if p == "/requests"]
    assert req_bodies == [{"kind": "unblock", "subject": "edu.ogk-test.example", "note": "Trang học"}]


def test_tray_controller_skips_backlog_on_first_poll():
    """D1: khi tray khởi động lại, tối đa 100 notice cũ không được phát lại."""
    backlog = [
        {"id": i, "kind": "warning", "title": "Cũ", "message": f"Msg {i}"}
        for i in range(1, 51)
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/status":
            return httpx.Response(200, json={"state": "ok", "remaining_sec": 1200, "boot_id": "b1"})
        if request.url.path == "/notices":
            return httpx.Response(200, json=backlog if request.url.query == b"after=0" else [])
        return httpx.Response(404)

    ipc = IpcClient("http://127.0.0.1:47800", "tok", client=httpx.Client(
        base_url="http://127.0.0.1:47800", transport=httpx.MockTransport(handler),
    ))
    toasts, graces, blocks = [], [], []
    ctrl = TrayController(ipc, on_toast=toasts.append, on_grace=graces.append, on_block=blocks.append)

    ctrl.poll_once()
    assert ctrl.last_id == 50
    assert toasts == [] and graces == [] and blocks == []


def test_tray_controller_resets_last_id_on_boot_id_change():
    """D2: khi agent khởi động lại (boot_id đổi), last_id reset về 0 và nhận notice mới từ id=1."""
    phase = [1]
    queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/status":
            bid = "boot-1" if phase[0] == 1 else "boot-2"
            return httpx.Response(200, json={"state": "ok", "remaining_sec": 900, "boot_id": bid})
        if request.url.path == "/notices":
            queries.append(request.url.query.decode())
            if phase[0] == 1:
                return httpx.Response(200, json=[
                    {"id": 10, "kind": "warning", "title": "Cũ", "message": "Old"},
                ])
            return httpx.Response(200, json=[
                {"id": 1, "kind": "started", "title": "OGK", "message": STARTUP_NOTICE_TEXT},
            ])
        return httpx.Response(404)

    ipc = IpcClient("http://127.0.0.1:47800", "tok", client=httpx.Client(
        base_url="http://127.0.0.1:47800", transport=httpx.MockTransport(handler),
    ))
    toasts = []
    ctrl = TrayController(ipc, on_toast=toasts.append)

    ctrl.poll_once()
    assert ctrl.boot_id == "boot-1"
    assert ctrl.last_id == 10
    assert toasts == []

    # Agent khởi động lại -> boot_id đổi -> reset last_id về 0 trước khi gọi notices, và hiển thị notice id=1
    phase[0] = 2
    ctrl.poll_once()
    assert ctrl.boot_id == "boot-2"
    assert ctrl.last_id == 1
    assert [n["id"] for n in toasts] == [1]
    assert queries == ["after=0", "after=0"]


def test_tray_controller_block_dedup_and_cooldown():
    """D3: không mở lặp cửa sổ chặn khi đang mở hoặc trong vòng 60 s cooldown."""
    assert BLOCK_COOLDOWN_SEC == 60.0
    now = [100.0]
    open_subjects: set[str] = set()
    batches = [
        [],  # poll đầu
        [{"id": 1, "kind": "blocked_app", "title": "Chặn", "message": "1", "subject": "Game.exe"}],
        [{"id": 2, "kind": "blocked_app", "title": "Chặn", "message": "2", "subject": "game.exe"}],
        [{"id": 3, "kind": "blocked_app", "title": "Chặn", "message": "3", "subject": "game.exe"}],
        [{"id": 4, "kind": "blocked_app", "title": "Chặn", "message": "4", "subject": "game.exe"}],
        [{"id": 5, "kind": "blocked_domain", "title": "Chặn", "message": "5", "subject": "game.exe"}],
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/status":
            return httpx.Response(200, json={"state": "ok", "remaining_sec": 600, "boot_id": "b1"})
        if request.url.path == "/notices":
            return httpx.Response(200, json=batches.pop(0) if batches else [])
        return httpx.Response(404)

    ipc = IpcClient("http://127.0.0.1:47800", "tok", client=httpx.Client(
        base_url="http://127.0.0.1:47800", transport=httpx.MockTransport(handler),
    ))
    blocks = []
    ctrl = TrayController(
        ipc,
        on_block=blocks.append,
        mono=lambda: now[0],
        is_block_open=lambda s: s in open_subjects,
    )

    ctrl.poll_once()  # init

    # Mở lần 1 tại t=100
    ctrl.poll_once()
    assert [n["id"] for n in blocks] == [1]

    # Sau 10s (chưa hết cooldown 60s) -> bỏ qua
    now[0] = 110.0
    ctrl.poll_once()
    assert [n["id"] for n in blocks] == [1]

    # Sau 65s (hết cooldown) nhưng cửa sổ vẫn đang mở -> bỏ qua
    now[0] = 165.0
    open_subjects.add("game.exe")
    ctrl.poll_once()
    assert [n["id"] for n in blocks] == [1]

    # Đóng cửa sổ và hết cooldown -> cho phép mở lại
    open_subjects.clear()
    now[0] = 170.0
    ctrl.poll_once()
    assert [n["id"] for n in blocks] == [1, 4]

    # Khác kind ("blocked_domain" vs "blocked_app") cùng thời điểm -> rate_key khác nên mở được
    ctrl.poll_once()
    assert [n["id"] for n in blocks] == [1, 4, 5]


def test_d7_ipc_client_retries_once_on_401_with_reloaded_token():
    """D7: khi nhận 401, IpcClient gọi token_loader, cập nhật X-OGK-Token và thử lại đúng 1 lần."""
    seen_tokens: list[str | None] = []
    loader_calls = 0

    def loader() -> str:
        nonlocal loader_calls
        loader_calls += 1
        return "fresh-token"

    def handler(request: httpx.Request) -> httpx.Response:
        tok = request.headers.get("X-OGK-Token")
        seen_tokens.append(tok)
        if tok != "fresh-token":
            return httpx.Response(401, json={"error": "unauthorized"})
        if request.url.path == "/status":
            return httpx.Response(200, json={"state": "ok", "remaining_sec": 100})
        if request.url.path == "/notices":
            return httpx.Response(200, json=[])
        if request.url.path == "/heartbeat":
            return httpx.Response(200, json={"ok": True})
        if request.url.path == "/requests":
            return httpx.Response(201, json={"queued": True})
        if request.url.path == "/report":
            return httpx.Response(200, json={"daily": []})
        if request.url.path == "/rule-log":
            return httpx.Response(200, json=[{"id": 1}])
        return httpx.Response(404)

    http = httpx.Client(base_url="http://127.0.0.1:47800", transport=httpx.MockTransport(handler))
    ipc = IpcClient("http://127.0.0.1:47800", "stale-token", client=http, token_loader=loader)

    assert ipc.get_status()["state"] == "ok"
    assert loader_calls == 1
    assert seen_tokens == ["stale-token", "fresh-token"]

    # Các request tiếp theo dùng luôn token mới, không gọi lại loader
    assert ipc.get_notices(0) == []
    assert ipc.post_heartbeat(1.0) == {"ok": True}
    assert ipc.post_request("more_time", "", "xin thêm") == {"queued": True}
    assert ipc.get_report() == {"daily": []}
    assert ipc.get_rule_log() == [{"id": 1}]
    assert loader_calls == 1

    # Kiểm tra cả 6 method đều tự retry nếu token bị xoay lần nữa
    for call in (
        lambda: ipc.get_notices(0),
        lambda: ipc.post_heartbeat(2.0),
        lambda: ipc.post_request("more_time", "", "nữa"),
        lambda: ipc.get_report(),
        lambda: ipc.get_rule_log(),
    ):
        ipc._headers["X-OGK-Token"] = "stale-again"
        call()
    assert loader_calls == 6


def test_d7_ipc_client_401_raises_when_retry_fails_or_loader_errors():
    """D7: chỉ thử lại tối đa 1 lần; nếu token_loader lỗi/rỗng hoặc vẫn 401 thì ném HTTPStatusError."""
    import pytest

    attempts = 0

    def always_401(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(401, json={"error": "unauthorized"})

    http = httpx.Client(base_url="http://127.0.0.1:47800", transport=httpx.MockTransport(always_401))
    ipc = IpcClient("http://127.0.0.1:47800", "old", client=http, token_loader=lambda: "still-bad")
    with pytest.raises(httpx.HTTPStatusError) as exc:
        ipc.get_status()
    assert exc.value.response.status_code == 401
    assert attempts == 2

    attempts = 0
    for bad_loader in (lambda: "", lambda: (_ for _ in ()).throw(FileNotFoundError()), lambda: (_ for _ in ()).throw(ValueError())):
        attempts = 0
        ipc2 = IpcClient("http://127.0.0.1:47800", "old", client=http, token_loader=bad_loader)
        with pytest.raises(httpx.HTTPStatusError) as exc2:
            ipc2.get_report()
        assert exc2.value.response.status_code == 401
        assert attempts == 1


def test_d7_ipc_client_default_loader_reads_agent_data(tmp_path, monkeypatch):
    """D7: token_loader mặc định đọc lại từ data/tray/token của AgentSettings."""
    from ogk.agent.ipc import ensure_tray_token

    monkeypatch.setenv("OGK_AGENT_DATA", str(tmp_path))
    new_tok = ensure_tray_token(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("X-OGK-Token") == new_tok:
            return httpx.Response(200, json={"state": "ok"})
        return httpx.Response(401)

    http = httpx.Client(base_url="http://127.0.0.1:47800", transport=httpx.MockTransport(handler))
    ipc = IpcClient("http://127.0.0.1:47800", "old-token", client=http)
    assert ipc.get_status() == {"state": "ok"}
