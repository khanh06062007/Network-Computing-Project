import re
import uuid
from datetime import datetime, timedelta, timezone

from conftest import PASSWORD, as_parent, dev_headers, enroll_device, login, make_child

from ogk.common.policy import DomainRule, default_policy_body, verify_policy
from ogk.server.models import AuditLog, ChildRequest, Command, DailyUsage, Device, Event

HB = {"policy_version": 1, "quota_used_sec": 0, "status": "active"}


def _extract_csrf(html: str) -> str:
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert m, "Không tìm thấy csrf_token trong HTML"
    return m.group(1)


def _web_login(client, email="ba@example.com", password=PASSWORD) -> str:
    client.post("/auth/register", json={"email": email, "password": password})
    r = client.post("/web/login", data={"email": email, "password": password}, follow_redirects=False)
    assert r.status_code == 303, r.text
    r_list = client.get("/web/children")
    assert r_list.status_code == 200
    return _extract_csrf(r_list.text)


def test_static_htmx_and_no_cdn(client):
    r = client.get("/static/htmx.min.js")
    assert r.status_code == 200
    assert len(r.content) > 10000

    for path in ("/web/login", "/web/register", "/web/child-login"):
        page = client.get(path)
        assert page.status_code == 200
        assert "/static/htmx.min.js" in page.text
        assert "http://" not in page.text
        assert "https://" not in page.text
        assert 'name="viewport"' in page.text


def test_root_redirects_by_role(client):
    r0 = client.get("/", follow_redirects=False)
    assert r0.status_code == 303 and r0.headers["location"] == "/web/login"

    csrf = _web_login(client)
    r_parent = client.get("/", follow_redirects=False)
    assert r_parent.status_code == 303 and r_parent.headers["location"] == "/web/children"

    cid = make_child(client, csrf, name="Bé An")
    client.post(f"/children/{cid}/child-access", json={"password": "matkhau-tre"},
                headers={"X-CSRF-Token": csrf})
    client.cookies.clear()
    r_cl = client.post("/web/child-login", data={"child_id": cid, "password": "matkhau-tre"},
                       follow_redirects=False)
    assert r_cl.status_code == 303 and r_cl.headers["location"] == f"/web/child/{cid}"

    r_child = client.get("/", follow_redirects=False)
    assert r_child.status_code == 303 and r_child.headers["location"] == f"/web/child/{cid}"


def test_web_register_login_logout_and_errors(client):
    r_short = client.post("/web/register", data={"email": "new@example.com", "password": "short"},
                          follow_redirects=False)
    assert r_short.status_code == 422

    r_ok = client.post("/web/register", data={"email": "new@example.com", "password": PASSWORD},
                       follow_redirects=False)
    assert r_ok.status_code == 303 and "/web/login" in r_ok.headers["location"]

    r_dup = client.post("/web/register", data={"email": "new@example.com", "password": PASSWORD},
                        follow_redirects=False)
    assert r_dup.status_code == 409

    r_bad = client.post("/web/login", data={"email": "new@example.com", "password": "wrong-password"},
                        follow_redirects=False)
    assert r_bad.status_code == 401

    r_in = client.post("/web/login", data={"email": "new@example.com", "password": PASSWORD},
                       follow_redirects=False)
    assert r_in.status_code == 303 and r_in.headers["location"] == "/web/children"
    csrf = _extract_csrf(client.get("/web/children").text)

    # Logout thiếu CSRF bị chặn 403
    assert client.post("/web/logout", follow_redirects=False).status_code == 403
    r_out = client.post("/web/logout", data={"csrf_token": csrf}, follow_redirects=False)
    assert r_out.status_code == 303 and r_out.headers["location"] == "/web/login"
    assert client.get("/auth/me").status_code == 401


def test_web_children_create_detail_enroll_device_commands_and_csrf(client, app):
    csrf = _web_login(client)

    # Tạo trẻ thiếu CSRF -> 403
    assert client.post("/web/children", data={"name": "Bé An", "birth_year": "2017"},
                       follow_redirects=False).status_code == 403

    r_create = client.post("/web/children", data={"name": "Bé An", "birth_year": "2017", "csrf_token": csrf},
                           follow_redirects=False)
    assert r_create.status_code == 303
    cid = int(r_create.headers["location"].rsplit("/", 1)[-1])

    list_html = client.get("/web/children").text
    assert "Bé An" in list_html

    # Tạo mã ghép 8 ký tự qua HTMX
    r_code = client.post(f"/web/children/{cid}/enroll-codes",
                         headers={"X-CSRF-Token": csrf, "HX-Request": "true"})
    assert r_code.status_code == 200
    m = re.search(r"\b([A-HJ-NP-Z2-9]{8})\b", r_code.text)
    assert m, f"Không thấy mã ghép 8 ký tự trong: {r_code.text}"
    enroll_code = m.group(1)

    # Ghép thiết bị dùng mã vừa tạo
    r_enr = client.post("/enroll", json={"code": enroll_code, "fingerprint": "PC-WEB"})
    assert r_enr.status_code == 201
    dev_id = r_enr.json()["device_id"]

    detail_html = client.get(f"/web/children/{cid}").text
    assert f"#{dev_id}" in detail_html or str(dev_id) in detail_html

    # Điều khiển từng thiết bị qua HTMX: Khóa, Mở, +15 phút
    for kind, arg in (("lock", 0), ("unlock", 0), ("add_time", 15)):
        r_cmd = client.post(f"/web/devices/{dev_id}/command",
                            data={"kind": kind, "arg": str(arg)},
                            headers={"X-CSRF-Token": csrf, "HX-Request": "true"})
        assert r_cmd.status_code == 200

    # Điều khiển tất cả thiết bị
    r_all = client.post(f"/web/children/{cid}/command-all",
                        data={"kind": "add_time", "arg": "15"},
                        headers={"X-CSRF-Token": csrf, "HX-Request": "true"})
    assert r_all.status_code == 200

    with app.state.sessionmaker() as s:
        cmds = s.query(Command).filter_by(device_id=dev_id).order_by(Command.id).all()
        assert [(c.kind, c.arg) for c in cmds] == [
            ("lock", 0), ("unlock", 0), ("add_time", 15), ("add_time", 15)
        ]

    # Gỡ thiết bị
    r_rev = client.post(f"/web/devices/{dev_id}/revoke",
                        headers={"X-CSRF-Token": csrf, "HX-Request": "true"})
    assert r_rev.status_code == 200
    assert "Đã gỡ" in r_rev.text
    with app.state.sessionmaker() as s:
        assert s.get(Device, dev_id).revoked_at is not None


def test_web_idor_prevention(client):
    csrf_a = _web_login(client, email="a@example.com")
    cid = make_child(client, csrf_a, name="Bé A")
    dev = enroll_device(client, csrf_a, cid)
    req_id = client.post("/device/requests", json={"kind": "more_time"}, headers=dev_headers(dev)).json()["id"]

    client.cookies.clear()
    csrf_b = _web_login(client, email="b@example.com")

    for url in (
        f"/web/children/{cid}",
        f"/web/children/{cid}/policy",
        f"/web/children/{cid}/requests",
        f"/web/children/{cid}/report",
        f"/web/children/{cid}/audit",
        f"/web/child/{cid}",
    ):
        assert client.get(url).status_code == 404

    assert client.post(f"/web/children/{cid}/enroll-codes",
                       headers={"X-CSRF-Token": csrf_b}).status_code == 404
    assert client.post(f"/web/children/{cid}/delete-data",
                       headers={"X-CSRF-Token": csrf_b}).status_code == 404
    assert client.post(f"/web/devices/{dev['device_id']}/command",
                       data={"kind": "lock"}, headers={"X-CSRF-Token": csrf_b}).status_code == 404
    assert client.post(f"/web/requests/{req_id}/decide",
                       data={"approve": "true"}, headers={"X-CSRF-Token": csrf_b}).status_code == 404


def test_web_policy_edit_signs_and_audits(client, app):
    csrf = _web_login(client)
    cid = make_child(client, csrf, name="Bé An")

    page = client.get(f"/web/children/{cid}/policy")
    assert page.status_code == 200
    assert 'name="schedule_0"' in page.text
    assert 'name="schedule_6"' in page.text

    day_custom = "0" * 16 + "1" * 24 + "0" * 8
    form_data = {
        "csrf_token": csrf,
        "weekday_quota_min": "75",
        "weekend_quota_min": "150",
        "offline_grace_days": "5",
        "safesearch": "on",
        "schedule_0": day_custom,
        "schedule_1": day_custom,
        "schedule_2": day_custom,
        "schedule_3": day_custom,
        "schedule_4": day_custom,
        "schedule_5": "0" * 14 + "1" * 28 + "0" * 6,
        "schedule_6": "0" * 14 + "1" * 28 + "0" * 6,
        "cat_action_education": "allow",
        "cat_budget_education": "",
        "cat_action_entertainment": "limit",
        "cat_budget_entertainment": "45",
        "cat_action_social": "block",
        "cat_budget_social": "",
        "cat_action_games": "limit",
        "cat_budget_games": "30",
        "cat_action_inappropriate": "block",
        "cat_budget_inappropriate": "",
        "cat_action_uncategorized": "allow",
        "cat_budget_uncategorized": "",
        "school_domains": "moet.gov.vn\nhcmus.edu.vn\n",
        "app_name": ["roblox.exe", "notepad.exe"],
        "app_sha256": ["", ""],
        "app_action": ["block", "allow"],
        "app_category": ["games", "education"],
        "domain_name": ["sim-blocked-01.ogk-test.example"],
        "domain_action": ["block"],
    }
    r_save = client.post(f"/web/children/{cid}/policy", data=form_data, follow_redirects=False)
    assert r_save.status_code == 303

    pol_resp = client.get(f"/children/{cid}/policy").json()
    pol = pol_resp["policy"]
    assert pol["version"] == 2
    assert pol["weekday_quota_min"] == 75
    assert pol["weekend_quota_min"] == 150
    assert pol["offline_grace_days"] == 5
    assert pol["safesearch"] is True
    assert pol["schedule"][0] == day_custom
    assert pol["category_budgets_min"]["games"] == 30
    assert pol["school_domains"] == ["moet.gov.vn", "hcmus.edu.vn"]
    assert any(r["name"] == "roblox.exe" and r["action"] == "block" and r["category"] == "games"
               for r in pol["app_rules"])
    assert any(r["domain"] == "sim-blocked-01.ogk-test.example" and r["action"] == "block"
               for r in pol["domain_rules"])
    assert verify_policy(pol, pol_resp["signature"], app.state.signing_key.public_key())

    actions = [a["action"] for a in client.get(f"/children/{cid}/audit").json()]
    assert "policy_updated" in actions


def test_web_requests_approve_and_deny_via_htmx(client, app):
    csrf = _web_login(client)
    cid = make_child(client, csrf)
    dev = enroll_device(client, csrf, cid)

    body = default_policy_body()
    body.domain_rules = [DomainRule(domain="khanacademy.org", action="block")]
    client.put(f"/children/{cid}/policy", json=body.model_dump(), headers={"X-CSRF-Token": csrf})

    r_time = client.post("/device/requests", json={"kind": "more_time", "note": "Con làm nốt bài"},
                         headers=dev_headers(dev)).json()["id"]
    r_unblock = client.post("/device/requests", json={"kind": "unblock", "subject": "khanacademy.org"},
                            headers=dev_headers(dev)).json()["id"]

    html = client.get(f"/web/children/{cid}/requests").text
    assert "Con làm nốt bài" in html
    assert "khanacademy.org" in html

    # Duyệt xin thêm giờ (+20 phút)
    res1 = client.post(f"/web/requests/{r_time}/decide",
                       data={"approve": "true", "minutes": "20", "response": "Đồng ý 20 phút"},
                       headers={"X-CSRF-Token": csrf, "HX-Request": "true"})
    assert res1.status_code == 200
    assert "Đã duyệt" in res1.text

    # Từ chối mở chặn
    res2 = client.post(f"/web/requests/{r_unblock}/decide",
                       data={"approve": "false", "response": "Để tối nhé"},
                       headers={"X-CSRF-Token": csrf, "HX-Request": "true"})
    assert res2.status_code == 200
    assert "Từ chối" in res2.text

    cmds = client.post("/heartbeat", json=HB, headers=dev_headers(dev)).json()["commands"]
    assert any(c["kind"] == "add_time" and c["arg"] == 20 for c in cmds)

    actions = [a["action"] for a in client.get(f"/children/{cid}/audit").json()]
    assert "request_decided" in actions


def test_web_report_svg_audit_pagination_and_delete_data(client, app, frozen_clock):
    csrf = _web_login(client)
    cid = make_child(client, csrf)
    dev = enroll_device(client, csrf, cid)
    now = frozen_clock.value

    client.post("/heartbeat", json={**HB, "quota_used_sec": 1800}, headers=dev_headers(dev))
    with app.state.sessionmaker() as s:
        s.add(DailyUsage(child_id=cid, device_id=dev["device_id"], day="2026-11-24", used_sec=900))
        s.add_all([
            Event(event_id=str(uuid.uuid4()), ts=now, device_id=dev["device_id"], child_id=cid,
                  type="app_stop", subject="code.exe", duration_sec=600),
            Event(event_id=str(uuid.uuid4()), ts=now, device_id=dev["device_id"], child_id=cid,
                  type="domain_query", subject="wikipedia.org"),
            Event(event_id=str(uuid.uuid4()), ts=now, device_id=dev["device_id"], child_id=cid,
                  type="blocked_app", subject="game.exe"),
            Event(event_id=str(uuid.uuid4()), ts=now, device_id=dev["device_id"], child_id=cid,
                  type="blocked_domain", subject="sim-blocked-01.ogk-test.example"),
        ])
        s.commit()

    rep_week = client.get(f"/web/children/{cid}/report?days=7")
    assert rep_week.status_code == 200
    assert "<svg" in rep_week.text and "<rect" in rep_week.text
    assert "code.exe" in rep_week.text
    assert "wikipedia.org" in rep_week.text

    rep_day = client.get(f"/web/children/{cid}/report?days=1")
    assert rep_day.status_code == 200 and "<svg" in rep_day.text

    audit_page = client.get(f"/web/children/{cid}/audit?limit=1")
    assert audit_page.status_code == 200
    assert "before_id=" in audit_page.text

    # Xóa toàn bộ dữ liệu của con tôi
    r_del = client.post(f"/web/children/{cid}/delete-data", data={"csrf_token": csrf}, follow_redirects=False)
    assert r_del.status_code == 303

    with app.state.sessionmaker() as s:
        assert s.query(Event).filter_by(child_id=cid).count() == 0
        assert s.query(DailyUsage).filter_by(child_id=cid).count() == 0
        assert s.get(Device, dev["device_id"]).quota_used_sec == 0
        assert s.query(Command).filter_by(device_id=dev["device_id"], kind="wipe").count() == 1
        assert s.query(AuditLog).filter_by(child_id=cid, action="child_data_deleted").count() == 1


def test_web_child_view_and_access_control(client, app):
    csrf = _web_login(client)
    cid1 = make_child(client, csrf, name="Bé An")
    cid2 = make_child(client, csrf, name="Bé Bình")

    # Đặt mật khẩu child-view từ giao diện web
    r_set = client.post(f"/web/children/{cid1}/child-access",
                        data={"csrf_token": csrf, "password": "matkhau-tre"},
                        follow_redirects=False)
    assert r_set.status_code == 303

    # Phụ huynh sở hữu cũng xem được /web/child/{cid1}
    assert client.get(f"/web/child/{cid1}").status_code == 200

    # Đăng nhập child-view cho cid1
    client.cookies.clear()
    r_cl = client.post("/web/child-login", data={"child_id": cid1, "password": "matkhau-tre"},
                       follow_redirects=False)
    assert r_cl.status_code == 303 and r_cl.headers["location"] == f"/web/child/{cid1}"

    # Xem trang "Hôm nay em đã dùng gì" của chính mình
    cv = client.get(f"/web/child/{cid1}")
    assert cv.status_code == 200
    assert "Hôm nay em đã dùng gì" in cv.text
    assert "<svg" in cv.text

    # Xem audit của chính mình: phải ẩn IP
    cv_audit = client.get(f"/web/children/{cid1}/audit")
    assert cv_audit.status_code == 200
    assert "127.0.0.1" not in cv_audit.text and "testclient" not in cv_audit.text
    assert "Địa chỉ IP" not in cv_audit.text

    # Xem requests của chính mình (chỉ đọc, không có nút Duyệt)
    cv_req = client.get(f"/web/children/{cid1}/requests")
    assert cv_req.status_code == 200

    # Không xem được của trẻ khác
    assert client.get(f"/web/child/{cid2}").status_code == 403
    assert client.get(f"/web/children/{cid2}/audit").status_code == 403
    assert client.get(f"/web/children/{cid2}/requests").status_code == 403
    assert client.get(f"/web/children/{cid2}/report").status_code == 403

    # Truy cập bất kỳ trang quản lý phụ huynh nào đều chuyển hướng về trang của trẻ (303)
    for parent_path in (
        "/web/children",
        f"/web/children/{cid1}",
        f"/web/children/{cid1}/policy",
    ):
        r_redir = client.get(parent_path, follow_redirects=False)
        assert r_redir.status_code == 303
        assert r_redir.headers["location"] == f"/web/child/{cid1}"

    cv_csrf = _extract_csrf(cv.text)
    for post_path in (
        "/web/children",
        f"/web/children/{cid1}/enroll-codes",
        f"/web/children/{cid1}/child-access",
        f"/web/children/{cid1}/delete-data",
        f"/web/children/{cid1}/policy",
    ):
        assert client.post(post_path, data={"csrf_token": cv_csrf}).status_code == 403


def test_web_xss_autoescape(client, app):
    csrf = _web_login(client)
    xss_name = "<script>alert(1)</script>"
    cid = make_child(client, csrf, name=xss_name)
    dev = enroll_device(client, csrf, cid)
    client.post("/device/requests",
                json={"kind": "more_time", "note": "<img src=x onerror=alert(2)>"},
                headers=dev_headers(dev))

    for url in ("/web/children", f"/web/children/{cid}", f"/web/child/{cid}"):
        html = client.get(url).text
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html

    req_html = client.get(f"/web/children/{cid}/requests").text
    assert "<img src=x onerror=alert(2)>" not in req_html
    assert "&lt;img src=x onerror=alert(2)&gt;" in req_html


def test_web_e1_delete_confirm_safe_with_quotes_and_xss(client):
    csrf = _web_login(client)
    for name, expected_attr in (
        ("O'Neil", 'data-child-name="O&#39;Neil"'),
        ("a');alert(1)//", 'data-child-name="a&#39;);alert(1)//"'),
    ):
        cid = make_child(client, csrf, name=name)
        html = client.get(f"/web/children/{cid}").text
        assert "onsubmit=" not in html
        assert "confirm('" not in html
        assert expected_attr in html


def test_web_e2_all_times_displayed_in_vietnam_timezone(client, frozen_clock):
    from ogk.server.web.router import _vn_time

    assert _vn_time(datetime(2026, 11, 27, 1, 7)) == "27/11/2026 08:07"
    assert _vn_time(datetime(2026, 11, 27, 1, 7, tzinfo=timezone.utc)) == "27/11/2026 08:07"
    assert _vn_time("2026-11-27T01:07:00+00:00") == "27/11/2026 08:07"

    frozen_clock.value = datetime(2026, 11, 27, 1, 7, tzinfo=timezone.utc)
    csrf = _web_login(client)
    cid = make_child(client, csrf, name="Bé An")
    dev = enroll_device(client, csrf, cid)
    assert client.post("/heartbeat", json=HB, headers=dev_headers(dev)).status_code == 200
    assert client.post("/device/requests", json={"kind": "more_time", "note": "Xin thêm"},
                       headers=dev_headers(dev)).status_code == 201
    r_code = client.post(f"/web/children/{cid}/enroll-codes",
                         headers={"X-CSRF-Token": csrf, "HX-Request": "true"})
    assert r_code.status_code == 200

    for url in (f"/web/children/{cid}", f"/web/children/{cid}/audit", f"/web/children/{cid}/requests"):
        html = client.get(url).text
        assert "27/11/2026 08:07" in html, f"Thiếu giờ VN trong {url}"
        assert "01:07" not in html, f"Còn giờ UTC trong {url}"

    assert "27/11/2026 08:17" in r_code.text
    assert "01:17" not in r_code.text


def test_web_e3_schedule_grid_uses_pointer_events(client):
    csrf = _web_login(client)
    cid = make_child(client, csrf, name="Bé An")
    html = client.get(f"/web/children/{cid}/policy").text
    assert "pointerdown" in html
    assert "pointermove" in html
    assert "elementFromPoint" in html
    assert "pointerup" in html
    assert "touch-action: none" in html
    assert "mousedown" not in html
    assert "mouseover" not in html


def test_web_e4_paused_device_shows_red_warning(client):
    csrf = _web_login(client)
    cid = make_child(client, csrf, name="Bé An")
    dev = enroll_device(client, csrf, cid)

    html0 = client.get(f"/web/children/{cid}").text
    assert "Tray bị tắt" not in html0
    assert "tạm dừng áp luật" not in html0

    r_pause = client.post("/heartbeat",
                          json={"policy_version": 1, "quota_used_sec": 0, "status": "paused"},
                          headers=dev_headers(dev))
    assert r_pause.status_code == 200, r_pause.text

    html1 = client.get(f"/web/children/{cid}").text
    assert "Tray bị tắt" in html1
    assert "tạm dừng áp luật" in html1
    assert "alert-err" in html1
    assert "badge-danger" in html1

    r_act = client.post("/heartbeat", json=HB, headers=dev_headers(dev))
    assert r_act.status_code == 200

    html2 = client.get(f"/web/children/{cid}").text
    assert "Tray bị tắt" not in html2
    assert "tạm dừng áp luật" not in html2


def test_web_e1_delete_confirm_safe_with_quotes_and_xss(client):
    csrf = _web_login(client)
    cid1 = make_child(client, csrf, name="O'Neil")
    cid2 = make_child(client, csrf, name="a');alert(1)//")

    for cid, expected in (
        (cid1, 'data-child-name="O&#39;Neil"'),
        (cid2, 'data-child-name="a&#39;);alert(1)//"'),
    ):
        html = client.get(f"/web/children/{cid}").text
        assert "onsubmit=" not in html
        assert "confirm('" not in html
        assert expected in html


def test_web_e2_all_times_displayed_in_vietnam_timezone(client, frozen_clock):
    from ogk.server.web.router import _vn_time

    assert _vn_time(datetime(2026, 11, 27, 1, 7)) == "27/11/2026 08:07"
    assert _vn_time(datetime(2026, 11, 27, 1, 7, tzinfo=timezone.utc)) == "27/11/2026 08:07"
    assert _vn_time("2026-11-27T01:07:00+00:00") == "27/11/2026 08:07"
    assert _vn_time(None) == "—"

    frozen_clock.value = datetime(2026, 11, 27, 1, 7, tzinfo=timezone.utc)
    csrf = _web_login(client)
    cid = make_child(client, csrf, name="Bé An")
    dev = enroll_device(client, csrf, cid)

    assert client.post("/heartbeat", json=HB, headers=dev_headers(dev)).status_code == 200
    assert client.post(
        "/device/requests",
        json={"kind": "more_time", "note": "Xin thêm"},
        headers=dev_headers(dev),
    ).status_code == 201

    r_code = client.post(
        f"/web/children/{cid}/enroll-codes",
        headers={"X-CSRF-Token": csrf, "HX-Request": "true"},
    )
    assert r_code.status_code == 200
    assert "27/11/2026 08:17" in r_code.text
    assert "01:17" not in r_code.text

    for url in (
        f"/web/children/{cid}",
        f"/web/children/{cid}/audit",
        f"/web/children/{cid}/requests",
    ):
        html = client.get(url).text
        assert "27/11/2026 08:07" in html
        assert "01:07" not in html


def test_web_e3_schedule_grid_uses_pointer_events(client):
    csrf = _web_login(client)
    cid = make_child(client, csrf, name="Bé An")
    html = client.get(f"/web/children/{cid}/policy").text
    for token in ("pointerdown", "pointermove", "elementFromPoint", "pointerup", "touch-action: none"):
        assert token in html
    assert "mousedown" not in html
    assert "mouseover" not in html


def test_web_e4_paused_device_shows_red_warning(client):
    csrf = _web_login(client)
    cid = make_child(client, csrf, name="Bé An")
    dev = enroll_device(client, csrf, cid)

    html_before = client.get(f"/web/children/{cid}").text
    assert "Tray bị tắt" not in html_before
    assert "tạm dừng áp luật" not in html_before

    r_paused = client.post("/heartbeat", json={**HB, "status": "paused"}, headers=dev_headers(dev))
    assert r_paused.status_code == 200, r_paused.text
    html_paused = client.get(f"/web/children/{cid}").text
    assert "Tray bị tắt" in html_paused
    assert "tạm dừng áp luật" in html_paused
    assert "alert-err" in html_paused
    assert "badge-danger" in html_paused

    r_active = client.post("/heartbeat", json={**HB, "status": "active"}, headers=dev_headers(dev))
    assert r_active.status_code == 200
    html_active = client.get(f"/web/children/{cid}").text
    assert "Tray bị tắt" not in html_active
    assert "tạm dừng áp luật" not in html_active
