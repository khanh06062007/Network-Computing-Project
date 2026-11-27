import uuid
from datetime import datetime, timedelta, timezone

from conftest import as_parent, dev_headers, enroll_device, login, make_child

from ogk.server.models import ChildRequest, Command, DailyUsage, Device, Event

HB = {"policy_version": 1, "quota_used_sec": 0, "status": "active"}


def _setup(client):
    csrf = login(client)
    cid = make_child(client, csrf)
    dev = enroll_device(client, csrf, cid)
    return csrf, cid, dev


def test_heartbeat_upserts_daily_usage_in_vn_tz(app, client, frozen_clock):
    # 18:00 UTC ngày 25/11 == 01:00 ngày 26/11 giờ Việt Nam (+07:00)
    frozen_clock.value = datetime(2026, 11, 25, 18, 0, tzinfo=timezone.utc)
    _, cid, dev = _setup(client)
    assert client.post("/heartbeat", json={**HB, "quota_used_sec": 600}, headers=dev_headers(dev)).status_code == 200
    assert client.post("/heartbeat", json={**HB, "quota_used_sec": 1200}, headers=dev_headers(dev)).status_code == 200

    with app.state.sessionmaker() as s:
        rows = s.query(DailyUsage).filter_by(device_id=dev["device_id"]).all()
        assert len(rows) == 1
        assert rows[0].day == "2026-11-26"
        assert rows[0].used_sec == 1200
        assert rows[0].child_id == cid


def test_reports_for_parent_and_device(app, client, frozen_clock):
    csrf, cid, dev = _setup(client)
    now = frozen_clock.value  # 2026-11-25 01:00 UTC == 08:00 VN

    client.post("/heartbeat", json={**HB, "quota_used_sec": 1800}, headers=dev_headers(dev))
    with app.state.sessionmaker() as s:
        s.add(DailyUsage(child_id=cid, device_id=dev["device_id"], day="2026-11-24", used_sec=600))
        s.add_all([
            Event(event_id=str(uuid.uuid4()), ts=now, device_id=dev["device_id"], child_id=cid,
                  type="app_stop", subject="code.exe", duration_sec=600),
            Event(event_id=str(uuid.uuid4()), ts=now, device_id=dev["device_id"], child_id=cid,
                  type="app_stop", subject="notepad.exe", duration_sec=180),
            Event(event_id=str(uuid.uuid4()), ts=now, device_id=dev["device_id"], child_id=cid,
                  type="domain_query", subject="khanacademy.org"),
            Event(event_id=str(uuid.uuid4()), ts=now, device_id=dev["device_id"], child_id=cid,
                  type="domain_query", subject="khanacademy.org"),
            Event(event_id=str(uuid.uuid4()), ts=now, device_id=dev["device_id"], child_id=cid,
                  type="domain_query", subject="wikipedia.org"),
            Event(event_id=str(uuid.uuid4()), ts=now, device_id=dev["device_id"], child_id=cid,
                  type="blocked_app", subject="game.exe"),
            Event(event_id=str(uuid.uuid4()), ts=now, device_id=dev["device_id"], child_id=cid,
                  type="blocked_domain", subject="social.ogk-test.example"),
            Event(event_id=str(uuid.uuid4()), ts=now - timedelta(days=10), device_id=dev["device_id"], child_id=cid,
                  type="blocked_domain", subject="old.example"),
        ])
        s.commit()

    client.post("/device/requests", json={"kind": "more_time"}, headers=dev_headers(dev))

    parent_rep = client.get(f"/children/{cid}/report?days=7").json()
    dev_rep = client.get("/device/report?days=7", headers=dev_headers(dev)).json()
    assert parent_rep == dev_rep
    assert len(parent_rep["daily"]) == 7
    assert parent_rep["daily"][-1] == {"day": "2026-11-25", "minutes": 30}
    assert parent_rep["daily"][-2] == {"day": "2026-11-24", "minutes": 10}
    assert parent_rep["top_apps"] == [{"name": "code.exe", "minutes": 10}, {"name": "notepad.exe", "minutes": 3}]
    assert parent_rep["top_domains"] == [{"domain": "khanacademy.org", "count": 2},
                                         {"domain": "wikipedia.org", "count": 1}]
    assert parent_rep["blocked"] == {"apps": 1, "domains": 1}
    assert parent_rep["pending_requests"] == 1

    assert client.get("/device/report?days=8", headers=dev_headers(dev)).status_code == 422
    assert client.get(f"/children/{cid}/report?days=91").status_code == 422
    as_parent(client, "b@example.com")
    assert client.get(f"/children/{cid}/report").status_code == 404


def test_device_audit_omits_ip(client):
    csrf, cid, dev = _setup(client)
    rows = client.get("/device/audit?limit=10", headers=dev_headers(dev)).json()
    assert len(rows) >= 1
    assert all("ip" not in r for r in rows)
    assert client.get("/device/audit?limit=201", headers=dev_headers(dev)).status_code == 422


def test_delete_child_data_and_wipe_command(app, client):
    csrf, cid, dev1 = _setup(client)
    dev2 = enroll_device(client, csrf, cid, fingerprint="PC-2")
    client.delete(f"/devices/{dev2['device_id']}", headers={"X-CSRF-Token": csrf})
    cid_other = make_child(client, csrf, name="Bé Bình")
    dev_other = enroll_device(client, csrf, cid_other, fingerprint="PC-3")

    client.post("/heartbeat", json={**HB, "quota_used_sec": 450}, headers=dev_headers(dev1))
    client.post("/heartbeat", json={**HB, "quota_used_sec": 300}, headers=dev_headers(dev_other))
    client.post("/device/requests", json={"kind": "more_time"}, headers=dev_headers(dev1))
    client.post("/events", json={"events": [{
        "event_id": str(uuid.uuid4()), "ts": "2026-11-25T08:00:00+07:00",
        "type": "app_stop", "subject": "notepad.exe", "duration_sec": 60,
    }]}, headers=dev_headers(dev1))

    with app.state.sessionmaker() as s:
        assert s.query(Event).filter_by(child_id=cid).count() == 1
        assert s.query(ChildRequest).filter_by(child_id=cid).count() == 1
        assert s.query(DailyUsage).filter_by(child_id=cid).count() == 1

    assert client.delete(f"/children/{cid}/data").status_code == 403
    r = client.delete(f"/children/{cid}/data", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200 and r.json() == {"deleted": True}

    with app.state.sessionmaker() as s:
        assert s.query(Event).filter_by(child_id=cid).count() == 0
        assert s.query(ChildRequest).filter_by(child_id=cid).count() == 0
        assert s.query(DailyUsage).filter_by(child_id=cid).count() == 0
        assert s.get(Device, dev1["device_id"]).quota_used_sec == 0
        assert s.query(Command).filter_by(device_id=dev1["device_id"], kind="wipe").count() == 1
        assert s.query(Command).filter_by(device_id=dev2["device_id"], kind="wipe").count() == 0
        assert s.query(DailyUsage).filter_by(child_id=cid_other).count() == 1

    actions = [a["action"] for a in client.get(f"/children/{cid}/audit").json()]
    assert "child_data_deleted" in actions

    cmds = client.post("/heartbeat", json=HB, headers=dev_headers(dev1)).json()["commands"]
    assert any(c["kind"] == "wipe" and c["arg"] == 0 for c in cmds)

    assert client.post(f"/devices/{dev1['device_id']}/commands", json={"kind": "wipe", "arg": 1},
                       headers={"X-CSRF-Token": csrf}).status_code == 422
    assert client.post(f"/devices/{dev1['device_id']}/commands", json={"kind": "wipe"},
                       headers={"X-CSRF-Token": csrf}).status_code == 201


def test_report_weekly_aggregate(app, client, frozen_clock):
    csrf, cid, dev = _setup(client)  # hôm nay: thứ Tư 2026-11-25 (tuần 2026-W48, thứ Hai 11-23)
    with app.state.sessionmaker() as s:
        s.add_all([DailyUsage(child_id=cid, device_id=dev["device_id"], day=d, used_sec=sec) for d, sec in (
            ("2026-11-10", 600),   # tuần W46 (11-09)
            ("2026-11-15", 1200),  # Chủ nhật, vẫn W46
            ("2026-11-16", 1800),  # W47 (11-16)
            ("2026-11-23", 600),   # W48
            ("2026-11-25", 1200),  # W48
        )])
        s.commit()

    wk = client.get(f"/children/{cid}/report?days=30").json()["weekly"]
    assert [w["week"] for w in wk] == ["2026-W44", "2026-W45", "2026-W46", "2026-W47", "2026-W48"]
    assert [w["start"] for w in wk][-3:] == ["2026-11-09", "2026-11-16", "2026-11-23"]
    assert [w["minutes"] for w in wk] == [0, 0, 30, 30, 30]

    # <= 7 ngày: chỉ tuần hiện tại, cộng cả ngày nằm trong tuần
    assert client.get(f"/children/{cid}/report?days=3").json()["weekly"] == [
        {"week": "2026-W48", "start": "2026-11-23", "minutes": 30}]
