import base64
import sys

import pytest
from conftest import dev_headers, enroll_device, login, make_child
from cryptography.exceptions import InvalidTag
from sqlalchemy import text

from ogk.server import crypto
from ogk.server.models import Child, Parent


def _raw(app, sql, **params):
    with app.state.sessionmaker() as s:
        return s.execute(text(sql), params).scalar_one()


def _orm_child(app, name="An") -> int:
    with app.state.sessionmaker() as s:
        p = Parent(email="ba@example.com", password_hash="x", children=[Child(name=name, birth_year=2017)])
        s.add(p)
        s.commit()
        return p.children[0].id


def test_child_name_encrypted_at_rest_and_via_api(app, client):
    csrf = login(client)
    cid = make_child(client, csrf, name="Bé An")
    raw = _raw(app, "SELECT name FROM children WHERE id=:i", i=cid)
    assert raw.startswith("v1:") and "Bé An" not in raw
    assert client.get(f"/children/{cid}").json()["name"] == "Bé An"
    # nhật ký kiểm toán chứa tên trẻ cũng phải được mã hóa
    audit_raw = _raw(app, "SELECT new_json FROM audit_log WHERE action='child_created'")
    assert audit_raw.startswith("v1:") and "Bé An" not in audit_raw


def test_request_note_and_response_encrypted(app, client):
    csrf = login(client)
    dev = enroll_device(client, csrf, make_child(client, csrf))
    rid = client.post("/device/requests", json={"kind": "more_time", "note": "Con xin thêm giờ"},
                      headers=dev_headers(dev)).json()["id"]
    client.post(f"/requests/{rid}/decide", json={"approve": False, "response": "Mai nhé"},
                headers={"X-CSRF-Token": csrf})
    note = _raw(app, "SELECT note FROM child_requests WHERE id=:i", i=rid)
    resp = _raw(app, "SELECT response FROM child_requests WHERE id=:i", i=rid)
    assert note.startswith("v1:") and "Con xin" not in note
    assert resp.startswith("v1:") and "Mai" not in resp
    item = client.get("/device/requests", headers=dev_headers(dev)).json()[0]
    assert item["note"] == "Con xin thêm giờ" and item["response"] == "Mai nhé"


def test_orm_round_trip_and_legacy_plaintext(app):
    cid = _orm_child(app, "Bình")
    with app.state.sessionmaker() as s:
        assert s.get(Child, cid).name == "Bình"
        s.execute(text("UPDATE children SET name='Cũ' WHERE id=:i"), {"i": cid})
        s.commit()
    with app.state.sessionmaker() as s:
        assert s.get(Child, cid).name == "Cũ"


def test_tampered_ciphertext_raises(app):
    cid = _orm_child(app)
    blob = bytearray(base64.b64decode(_raw(app, "SELECT name FROM children WHERE id=:i", i=cid)[3:]))
    blob[-1] ^= 1
    with app.state.sessionmaker() as s:
        s.execute(text("UPDATE children SET name=:v WHERE id=:i"),
                  {"v": "v1:" + base64.b64encode(bytes(blob)).decode(), "i": cid})
        s.commit()
    with app.state.sessionmaker() as s, pytest.raises(InvalidTag):
        s.get(Child, cid)


def test_data_key_from_setting(settings):
    assert crypto.load_data_key(settings) == base64.b64decode(settings.data_key)
    with pytest.raises(ValueError):
        crypto.load_data_key(settings.model_copy(update={"data_key": base64.b64encode(b"ngan").decode()}))


def test_missing_key_off_windows_raises(settings, monkeypatch):
    monkeypatch.setattr(crypto, "_IS_WINDOWS", False)
    with pytest.raises(RuntimeError, match="OGK_DATA_KEY"):
        crypto.load_data_key(settings.model_copy(update={"data_key": None}))


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI chỉ có trên Windows")
def test_dpapi_key_created_once_and_reused(settings, tmp_path):
    s = settings.model_copy(update={"data_key": None})
    key = crypto.load_data_key(s)
    f = tmp_path / "data_key.dpapi"
    assert len(key) == 32 and f.exists() and key not in f.read_bytes()
    assert crypto.load_data_key(s) == key


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI chỉ có trên Windows")
def test_missing_key_with_encrypted_db_refuses_start(app, settings, tmp_path):
    from ogk.server.main import create_app
    _orm_child(app)  # DB đã có giá trị "v1:"
    with pytest.raises(RuntimeError, match="OGK_DATA_KEY"):
        create_app(settings.model_copy(update={"data_key": None}))
    assert not (tmp_path / "data_key.dpapi").exists()  # không tạo khóa mới đè lên dữ liệu cũ


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI chỉ có trên Windows")
def test_new_dpapi_key_on_fresh_db_logs_backup(settings, caplog):
    import logging

    from ogk.server.main import create_app
    with caplog.at_level(logging.WARNING, logger="ogk.server.crypto"):
        create_app(settings.model_copy(update={"data_key": None}))
    assert base64.b64encode(crypto._key).decode() in caplog.text and "OGK_DATA_KEY" in caplog.text
