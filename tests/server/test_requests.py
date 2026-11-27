import pytest
from conftest import as_parent, dev_headers, enroll_device, login, make_child

from ogk.common.policy import AppRule, DomainRule, default_policy_body
from ogk.server.models import ChildRequest

HB = {"policy_version": 1, "quota_used_sec": 0, "status": "active"}


def _setup(client):
    csrf = login(client)
    cid = make_child(client, csrf)
    dev = enroll_device(client, csrf, cid)
    return csrf, cid, dev


def test_device_create_and_list_requests(client):
    csrf, cid, dev = _setup(client)
    r1 = client.post("/device/requests", json={"kind": "more_time", "note": "Con xin thêm giờ làm bài"},
                     headers=dev_headers(dev))
    assert r1.status_code == 201
    assert "id" in r1.json()

    r2 = client.post("/device/requests", json={"kind": "unblock", "subject": "khanacademy.org", "note": "Học toán"},
                     headers=dev_headers(dev))
    assert r2.status_code == 201

    items = client.get("/device/requests", headers=dev_headers(dev)).json()
    assert [i["id"] for i in items] == [r2.json()["id"], r1.json()["id"]]
    assert items[0]["status"] == "pending" and items[0]["subject"] == "khanacademy.org"

    actions = [a["action"] for a in client.get(f"/children/{cid}/audit").json()]
    assert "child_request" in actions


def test_device_request_validation(client):
    _, _, dev = _setup(client)
    h = dev_headers(dev)
    assert client.post("/device/requests", json={"kind": "unblock", "subject": ""}, headers=h).status_code == 422
    assert client.post("/device/requests", json={"kind": "unblock", "subject": "https://a.com/x"},
                       headers=h).status_code == 422
    assert client.post("/device/requests", json={"kind": "more_time", "note": "a" * 501}, headers=h).status_code == 422
    assert client.post("/device/requests", json={"kind": "more_time"}).status_code == 401


def test_parent_list_and_filter_requests(client):
    csrf, cid, dev = _setup(client)
    r1 = client.post("/device/requests", json={"kind": "more_time"}, headers=dev_headers(dev)).json()["id"]
    r2 = client.post("/device/requests", json={"kind": "unblock", "subject": "bbc.com"},
                     headers=dev_headers(dev)).json()["id"]
    client.post(f"/requests/{r1}/decide", json={"approve": False, "response": "Không"},
                headers={"X-CSRF-Token": csrf})

    all_reqs = client.get(f"/children/{cid}/requests").json()
    assert len(all_reqs) == 2
    assert [x["id"] for x in client.get(f"/children/{cid}/requests?status=pending").json()] == [r2]
    assert [x["id"] for x in client.get(f"/children/{cid}/requests?status=denied").json()] == [r1]
    assert len(client.get(f"/children/{cid}/requests?status=").json()) == 2

    as_parent(client, "other@example.com")
    assert client.get(f"/children/{cid}/requests").status_code == 404


def test_decide_more_time_approve_and_deny(client):
    csrf, cid, dev = _setup(client)
    req_id = client.post("/device/requests", json={"kind": "more_time"}, headers=dev_headers(dev)).json()["id"]
    res = client.post(f"/requests/{req_id}/decide",
                      json={"approve": True, "response": "Thêm 20 phút", "minutes": 20},
                      headers={"X-CSRF-Token": csrf})
    assert res.status_code == 200
    assert res.json() == {"id": req_id, "status": "approved", "response": "Thêm 20 phút"}

    cmds = client.post("/heartbeat", json=HB, headers=dev_headers(dev)).json()["commands"]
    assert len(cmds) == 1 and cmds[0]["kind"] == "add_time" and cmds[0]["arg"] == 20

    actions = [a["action"] for a in client.get(f"/children/{cid}/audit").json()]
    assert "request_decided" in actions


def test_decide_unblock_updates_policy(client):
    csrf, cid, dev = _setup(client)
    body = default_policy_body()
    body.domain_rules = [DomainRule(domain="youtube.com", action="block")]
    body.app_rules = [AppRule(name="roblox.exe", action="block")]
    client.put(f"/children/{cid}/policy", json=body.model_dump(), headers={"X-CSRF-Token": csrf})

    r_dom = client.post("/device/requests", json={"kind": "unblock", "subject": "youtube.com"},
                        headers=dev_headers(dev)).json()["id"]
    assert client.post(f"/requests/{r_dom}/decide", json={"approve": True, "response": "OK"},
                       headers={"X-CSRF-Token": csrf}).status_code == 200

    r_app = client.post("/device/requests", json={"kind": "unblock", "subject": "roblox.exe"},
                        headers=dev_headers(dev)).json()["id"]
    assert client.post(f"/requests/{r_app}/decide", json={"approve": True, "response": "OK"},
                       headers={"X-CSRF-Token": csrf}).status_code == 200

    pol = client.get(f"/children/{cid}/policy").json()["policy"]
    assert pol["version"] == 4
    dom_rules = [r for r in pol["domain_rules"] if r["domain"] == "youtube.com"]
    app_rules = [r for r in pol["app_rules"] if r["name"] == "roblox.exe"]
    assert dom_rules == [{"domain": "youtube.com", "action": "allow"}]
    assert len(app_rules) == 1 and app_rules[0]["action"] == "allow"


def test_decide_errors(client):
    csrf, cid, dev = _setup(client)
    req_id = client.post("/device/requests", json={"kind": "more_time"}, headers=dev_headers(dev)).json()["id"]
    assert client.post(f"/requests/{req_id}/decide", json={"approve": True}).status_code == 403

    csrf_b = as_parent(client, "b@example.com")
    assert client.post(f"/requests/{req_id}/decide", json={"approve": True},
                       headers={"X-CSRF-Token": csrf_b}).status_code == 404

    csrf_a = as_parent(client, "ba@example.com")
    assert client.post(f"/requests/{req_id}/decide", json={"approve": True, "minutes": 0},
                       headers={"X-CSRF-Token": csrf_a}).status_code == 422
    assert client.post(f"/requests/{req_id}/decide", json={"approve": True},
                       headers={"X-CSRF-Token": csrf_a}).status_code == 200
    assert client.post(f"/requests/{req_id}/decide", json={"approve": False},
                       headers={"X-CSRF-Token": csrf_a}).status_code == 409


def test_decide_unblock_removes_duplicate_rules_and_sha256_blocks(client):
    csrf, cid, dev = _setup(client)
    sha1 = "a" * 64
    body = default_policy_body()
    body.domain_rules = [
        DomainRule(domain="youtube.com", action="block"),
        DomainRule(domain="youtube.com", action="block"),
    ]
    body.app_rules = [
        AppRule(name="game.exe", sha256=sha1, action="block", category="games"),
        AppRule(name="renamed.exe", sha256=sha1, action="block", category="games"),
        AppRule(name="game.exe", action="block", category="games"),
    ]
    client.put(f"/children/{cid}/policy", json=body.model_dump(), headers={"X-CSRF-Token": csrf})

    r_dom = client.post("/device/requests", json={"kind": "unblock", "subject": "youtube.com"},
                        headers=dev_headers(dev)).json()["id"]
    assert client.post(f"/requests/{r_dom}/decide", json={"approve": True},
                       headers={"X-CSRF-Token": csrf}).status_code == 200

    r_app = client.post("/device/requests", json={"kind": "unblock", "subject": "game.exe"},
                        headers=dev_headers(dev)).json()["id"]
    assert client.post(f"/requests/{r_app}/decide", json={"approve": True},
                       headers={"X-CSRF-Token": csrf}).status_code == 200

    pol = client.get(f"/children/{cid}/policy").json()["policy"]
    assert [r for r in pol["domain_rules"] if r["domain"] == "youtube.com"] == [
        {"domain": "youtube.com", "action": "allow"}
    ]
    assert not any(r["action"] == "block" and (r["name"] == "game.exe" or r["sha256"] == sha1)
                   for r in pol["app_rules"])
    matching_allow = [r for r in pol["app_rules"] if r["name"] == "game.exe" and r["action"] == "allow"]
    assert any(r["sha256"] == sha1 and r["category"] is None for r in matching_allow)
    assert any(r["sha256"] is None and r["category"] is None for r in matching_allow)


@pytest.mark.parametrize("bad_subject", ["invalid", ".exe", "-bad.com", "a..b", "bad-.com", "foo."])
def test_request_unblock_rejects_invalid_subject_format(client, bad_subject):
    _, _, dev = _setup(client)
    r = client.post("/device/requests", json={"kind": "unblock", "subject": bad_subject},
                    headers=dev_headers(dev))
    assert r.status_code == 422


def test_decide_unblock_bad_legacy_subject_returns_422(app, client):
    csrf, cid, dev = _setup(client)
    with app.state.sessionmaker() as s:
        req = ChildRequest(child_id=cid, device_id=dev["device_id"], kind="unblock", subject="invalid")
        s.add(req)
        s.commit()
        req_id = req.id
    r = client.post(f"/requests/{req_id}/decide", json={"approve": True}, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 422

