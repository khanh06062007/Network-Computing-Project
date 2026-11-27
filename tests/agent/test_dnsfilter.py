"""Kiểm thử cho ogk.agent.dnsfilter."""
from datetime import datetime, timezone

import pytest

from ogk.agent.dnsfilter import (
    DOH_DOMAINS,
    CategoryDB,
    DomainDecision,
    decide_domain,
    registered_domain,
)
from ogk.common.policy import DomainRule, Policy, default_policy_body


def _policy(**overrides) -> Policy:
    return Policy(
        child_id=1,
        version=1,
        issued_at=datetime(2026, 11, 27, tzinfo=timezone.utc),
        **{**default_policy_body().model_dump(), **overrides},
    )


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("example.com", "example.com"),
        ("m.youtube.com", "youtube.com"),
        ("  WWW.Google.COM. ", "google.com"),
        ("www.hcmus.edu.vn", "hcmus.edu.vn"),
        ("portal.gov.vn", "portal.gov.vn"),
        ("sub.mail.com.vn.", "mail.com.vn"),
        ("a.b.co.uk", "b.co.uk"),
        ("uni.ac.jp", "uni.ac.jp"),
        ("shop.com.au", "shop.com.au"),
        ("dept.edu.sg", "dept.edu.sg"),
        ("news.com.br", "news.com.br"),
        ("localhost", "localhost"),
        ("", ""),
    ],
)
def test_registered_domain(raw, expected):
    assert registered_domain(raw) == expected


def test_category_db_lookup_and_specificity(tmp_path):
    csv_path = tmp_path / "categories.csv"
    csv_path.write_text(
        "domain,category\n\n"
        "google.com,uncategorized\n"
        "classroom.google.com,education\n"
        "youtube.com,entertainment\n"
        "facebook.com,social\n",
        encoding="utf-8",
    )
    db = CategoryDB.load(csv_path)
    assert db.lookup("classroom.google.com") == "education"
    assert db.lookup("sub.classroom.google.com") == "education"
    assert db.lookup("www.google.com") == "uncategorized"
    assert db.lookup("M.YOUTUBE.COM.") == "entertainment"
    assert db.lookup("notyoutube.com") is None
    assert db.lookup("unknown.example") is None


def test_doh_domains_contains_major_providers():
    for d in ("dns.google", "cloudflare-dns.com", "mozilla.cloudflare-dns.com", "dns.quad9.net", "doh.opendns.com"):
        assert d in DOH_DOMAINS


def test_decide_domain_safe_priority():
    cats = CategoryDB({"moet.gov.vn": "inappropriate", "portal.truong.edu.vn": "social"})
    p = _policy(
        school_domains=["portal.truong.edu.vn"],
        domain_rules=[DomainRule(domain="moet.gov.vn", action="block")],
    )
    d1 = decide_domain("sub.moet.gov.vn", p, cats, set())
    assert d1 == DomainDecision("allow", "safe", "inappropriate", None)

    d2 = decide_domain("lms.portal.truong.edu.vn", p, cats, set())
    assert d2 == DomainDecision("allow", "safe", "social", None)

    d3 = decide_domain("forcesafesearch.google.com", p, cats, set())
    assert d3.action == "allow" and d3.reason == "safe"


def test_decide_domain_parent_rules_most_specific_wins():
    cats = CategoryDB({"youtube.com": "entertainment"})
    p = _policy(
        domain_rules=[
            DomainRule(domain="youtube.com", action="block"),
            DomainRule(domain="kids.youtube.com", action="allow"),
        ]
    )
    assert decide_domain("www.youtube.com", p, cats, set()) == DomainDecision(
        "block", "parent_rule", "entertainment", None
    )
    assert decide_domain("kids.youtube.com", p, cats, set()) == DomainDecision(
        "allow", "parent_rule", "entertainment", None
    )
    assert decide_domain("myyoutube.com", p, cats, set()) == DomainDecision(
        "allow", "allowed", None, None
    )


def test_decide_domain_doh_and_categories_and_budget():
    cats = CategoryDB({
        "facebook.com": "social",
        "youtube.com": "entertainment",
        "sim-blocked-01.ogk-test.example": "inappropriate",
    })
    p = _policy()

    assert decide_domain("dns.google", p, cats, set()) == DomainDecision("block", "doh", None, None)
    assert decide_domain("sub.cloudflare-dns.com", p, cats, set()) == DomainDecision("block", "doh", None, None)

    assert decide_domain("m.facebook.com", p, cats, set()) == DomainDecision("block", "category", "social", None)
    assert decide_domain("sim-blocked-01.ogk-test.example", p, cats, set()) == DomainDecision(
        "block", "category", "inappropriate", None
    )

    # Khi entertainment chưa hết ngân sách -> youtube.com áp SafeSearch
    assert decide_domain("www.youtube.com", p, cats, set()) == DomainDecision(
        "safesearch", "safesearch", "entertainment", "restrict.youtube.com"
    )
    # Khi entertainment đã hết ngân sách -> bị chặn do category_budget trước SafeSearch
    assert decide_domain("www.youtube.com", p, cats, {"entertainment"}) == DomainDecision(
        "block", "category_budget", "entertainment", None
    )


def test_decide_domain_safesearch_variants_and_disabled():
    cats = CategoryDB()
    p_on = _policy(safesearch=True)
    assert decide_domain("google.com", p_on, cats, set()).cname == "forcesafesearch.google.com"
    assert decide_domain("www.google.com.vn", p_on, cats, set()).cname == "forcesafesearch.google.com"
    assert decide_domain("google.co.uk", p_on, cats, set()).cname == "forcesafesearch.google.com"
    assert decide_domain("classroom.google.com", p_on, cats, set()).action == "allow"
    assert decide_domain("www.bing.com", p_on, cats, set()).cname == "strict.bing.com"
    assert decide_domain("m.youtube.com", p_on, cats, set()).cname == "restrict.youtube.com"
    assert decide_domain("duckduckgo.com", p_on, cats, set()).cname == "safe.duckduckgo.com"

    p_off = _policy(safesearch=False)
    assert decide_domain("www.google.com", p_off, cats, set()) == DomainDecision("allow", "allowed", None, None)
    assert decide_domain("example.org", default_policy_body(), cats, set()) == DomainDecision(
        "allow", "allowed", None, None
    )


def test_safesearch_excludes_non_search_google_tlds():
    cats = CategoryDB()
    p = _policy(safesearch=True)
    for d in ("google.org", "www.google.org", "google.dev", "google.net"):
        assert decide_domain(d, p, cats, set()) == DomainDecision("allow", "allowed", None, None)
    for d in ("google.com", "google.vn", "www.google.com.vn", "google.co.uk"):
        dec = decide_domain(d, p, cats, set())
        assert dec.action == "safesearch" and dec.cname == "forcesafesearch.google.com"


def test_safesearch_includes_youtube_nocookie_and_googleapis():
    cats = CategoryDB()
    p = _policy(safesearch=True)
    for d in (
        "youtube-nocookie.com",
        "www.youtube-nocookie.com",
        "youtubei.googleapis.com",
        "youtube.googleapis.com",
    ):
        dec = decide_domain(d, p, cats, set())
        assert dec == DomainDecision("safesearch", "safesearch", None, "restrict.youtube.com")

