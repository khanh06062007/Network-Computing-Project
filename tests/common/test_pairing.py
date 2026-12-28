import pytest

from ogk.common.pairing import Bundle, discovery_query, discovery_reply, parse_discovery_reply

PIN = "ab" * 32
OK = dict(urls=["https://192.168.1.5:8443"], pin=PIN, ca_pem="-----BEGIN CERTIFICATE-----",
          pubkey_pem="-----BEGIN PUBLIC KEY-----")


def test_bundle_roundtrip(tmp_path):
    b = Bundle(**OK)
    b.save(tmp_path / "g.json")
    assert Bundle.load(tmp_path / "g.json") == b


@pytest.mark.parametrize("bad", [
    {"urls": []}, {"urls": ["http://192.168.1.5:8443"]}, {"urls": ["https://evil.example:1"]}, {"pin": "xyz"},
    {"ca_pem": ""}, {"pubkey_pem": "-----BEGIN PUBLIC KEY----- PRIVATE KEY"}])
def test_bundle_rejects_bad(bad):
    with pytest.raises(ValueError):
        Bundle(**{**OK, **bad})


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"x": 1}'])
def test_load_broken_file(tmp_path, text):
    (tmp_path / "g.json").write_text(text)
    with pytest.raises(ValueError):
        Bundle.load(tmp_path / "g.json")


def test_discovery_only_answers_known_pin():
    r = discovery_reply(discovery_query(PIN), PIN, 8443)
    assert parse_discovery_reply(r, PIN) == 8443
    assert discovery_reply(discovery_query("cd" * 32), PIN, 8443) is None
    assert parse_discovery_reply(r, "cd" * 32) is None
    assert parse_discovery_reply(b"rac", PIN) is None and parse_discovery_reply(r + b"9999", PIN) is None
