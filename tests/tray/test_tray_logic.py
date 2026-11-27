"""Kiểm thử logic thuần và bộ điều khiển tray UI (không mở tkinter/pystray thật)."""
import json

import httpx

from ogk.tray.app import (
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
    lines = format_rule_log([
        {"action": "policy_updated", "actor": "parent", "ts": "2026-11-27T08:30:00Z"},
        {"action": "add_time", "actor": "parent", "ts": "2026-11-27T09:00:00Z", "new": {"minutes": 15}},
        {"action": "request_decided", "actor": "parent", "ts": "2026-11-27T09:10:00Z"},
    ])
    assert len(lines) == 3
    assert any("quy tắc" in ln.lower() for ln in lines)
    assert any("15" in ln for ln in lines)


def test_ipc_client_and_tray_controller():
    seen_requests: list[tuple[str, str, str | None, dict | None]] = []
    notices_batch = [
        [
            {"id": 1, "kind": "started", "title": "OGK", "message": STARTUP_NOTICE_TEXT},
            {"id": 2, "kind": "grace", "title": "Ân hạn", "message": "Còn 60 giây để lưu bài"},
            {"id": 3, "kind": "blocked_app", "title": "Chặn", "message": "Đã hết giờ game", "subject": "game.exe", "rule_by": "Mẹ", "can_request": True},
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

    ctrl.poll_once()
    assert len(statuses) == 1
    assert statuses[0]["remaining_sec"] == 1800
    assert [n["id"] for n in toasts] == [1]
    assert [n["id"] for n in graces] == [2]
    assert [n["id"] for n in blocks] == [3]
    assert ctrl.last_id == 3

    # Lần poll tiếp theo phải gửi after=3
    ctrl.poll_once()
    notice_queries = [q for m, p, q, _ in seen_requests if p == "/notices"]
    assert notice_queries == ["after=0", "after=3"]

    res = ctrl.submit_request("unblock", subject="edu.ogk-test.example", note="Trang học")
    assert res == {"queued": True}
    hb_bodies = [b for m, p, _, b in seen_requests if p == "/heartbeat"]
    assert hb_bodies == [{"idle_sec": 7.5}]
    req_bodies = [b for m, p, _, b in seen_requests if p == "/requests"]
    assert req_bodies == [{"kind": "unblock", "subject": "edu.ogk-test.example", "note": "Trang học"}]
