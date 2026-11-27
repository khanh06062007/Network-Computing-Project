"""Bộ lọc tên miền: chuẩn hóa tên miền, tra cứu danh mục, chặn DoH và áp SafeSearch."""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ogk.common.policy import ALWAYS_ALLOWED_DOMAINS, Policy, PolicyBody

# Hậu tố công cộng 2 cấp phổ biến để rút gọn tên miền cấp hai
_PUBLIC_SUFFIX_2 = frozenset({
    "com.vn", "edu.vn", "gov.vn", "net.vn", "org.vn", "ac.vn",
    "int.vn", "biz.vn", "info.vn", "pro.vn", "name.vn", "health.vn",
    "co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk", "net.uk",
    "com.au", "edu.au", "gov.au", "org.au", "net.au",
    "co.jp", "ac.jp", "ne.jp", "or.jp", "go.jp",
    "co.nz", "org.nz", "ac.nz", "govt.nz",
    "co.kr", "or.kr", "ac.kr", "go.kr",
    "com.sg", "edu.sg", "gov.sg", "org.sg",
    "com.br", "org.br", "gov.br", "edu.br",
    "com.tw", "edu.tw", "org.tw", "gov.tw",
    "com.hk", "edu.hk", "org.hk", "gov.hk",
    "com.cn", "edu.cn", "gov.cn", "org.cn",
    "co.in", "org.in", "ac.in", "gov.in", "edu.in",
    "co.id", "ac.id", "go.id", "or.id",
    "co.th", "ac.th", "go.th", "or.th",
    "com.my", "edu.my", "gov.my", "org.my",
    "com.ph", "edu.ph", "gov.ph", "org.ph",
})

# Điểm cuối DNS-over-HTTPS cần chặn để tránh lách bộ lọc DNS cục bộ
DOH_DOMAINS: frozenset[str] = frozenset({
    "dns.google",
    "dns.google.com",
    "8888.google",
    "cloudflare-dns.com",
    "mozilla.cloudflare-dns.com",
    "one.one.one.one",
    "1dot1dot1dot1.cloudflare-dns.com",
    "dns.quad9.net",
    "dns9.quad9.net",
    "dns10.quad9.net",
    "dns11.quad9.net",
    "doh.opendns.com",
    "doh.familyshield.opendns.com",
    "doh.umbrella.com",
    "dns.adguard.com",
    "dns.adguard-dns.com",
    "doh.cleanbrowsing.org",
    "dns.nextdns.io",
    "doh.dns.sb",
    "dns.alidns.com",
    "doh.pub",
    "doh.mullvad.net",
})

_SAFESEARCH_TARGETS = frozenset({
    "forcesafesearch.google.com",
    "strict.bing.com",
    "restrict.youtube.com",
    "safe.duckduckgo.com",
})

_GOOGLE_SEARCH_RE = re.compile(r"^(?:www\.)?google\.(?:com|[a-z]{2}|(?:com|co)\.[a-z]{2})$")
_SAFESEARCH_EXACT = {
    "bing.com": "strict.bing.com",
    "www.bing.com": "strict.bing.com",
    "youtube.com": "restrict.youtube.com",
    "www.youtube.com": "restrict.youtube.com",
    "m.youtube.com": "restrict.youtube.com",
    "youtube-nocookie.com": "restrict.youtube.com",
    "www.youtube-nocookie.com": "restrict.youtube.com",
    "youtubei.googleapis.com": "restrict.youtube.com",
    "youtube.googleapis.com": "restrict.youtube.com",
    "duckduckgo.com": "safe.duckduckgo.com",
    "www.duckduckgo.com": "safe.duckduckgo.com",
}


def _norm(name: str) -> str:
    return name.strip().rstrip(".").lower()


def _matches_suffix(name: str, pattern: str) -> bool:
    return name == pattern or name.endswith("." + pattern)


def registered_domain(name: str) -> str:
    """Chuẩn hóa và trả về tên miền cấp hai (có xử lý hậu tố công cộng 2 cấp)."""
    norm = _norm(name)
    if not norm:
        return ""
    labels = norm.split(".")
    if len(labels) >= 3 and f"{labels[-2]}.{labels[-1]}" in _PUBLIC_SUFFIX_2:
        return ".".join(labels[-3:])
    if len(labels) >= 2:
        return ".".join(labels[-2:])
    return norm


class CategoryDB:
    """Cơ sở dữ liệu ánh xạ tên miền -> danh mục theo khớp hậu tố cụ thể nhất."""

    def __init__(self, mapping: dict[str, str] | None = None):
        self._map: dict[str, str] = {}
        if mapping:
            for k, v in mapping.items():
                nk = _norm(k)
                if nk:
                    self._map[nk] = v.strip().lower()

    @classmethod
    def load(cls, path: str | Path) -> CategoryDB:
        mapping: dict[str, str] = {}
        with Path(path).open("r", encoding="utf-8", newline="") as f:
            for row in csv.reader(f):
                if not row or len(row) < 2:
                    continue
                domain, cat = _norm(row[0]), row[1].strip().lower()
                if not domain or domain == "domain":
                    continue
                mapping[domain] = cat
        return cls(mapping)

    def lookup(self, name: str) -> str | None:
        norm = _norm(name)
        if not norm:
            return None
        labels = norm.split(".")
        for i in range(len(labels)):
            cand = ".".join(labels[i:])
            if cand in self._map:
                return self._map[cand]
        return None


@dataclass
class DomainDecision:
    action: Literal["allow", "block", "safesearch"]
    reason: str
    category: str | None = None
    cname: str | None = None


def _safesearch_cname(norm: str) -> str | None:
    if norm in _SAFESEARCH_EXACT:
        return _SAFESEARCH_EXACT[norm]
    if _GOOGLE_SEARCH_RE.match(norm):
        return "forcesafesearch.google.com"
    return None


def decide_domain(
    name: str,
    policy: Policy | PolicyBody,
    cats: CategoryDB,
    exhausted: set[str],
) -> DomainDecision:
    """Quyết định cho phép, chặn hoặc chuyển hướng SafeSearch cho tên miền."""
    norm = _norm(name)
    cat = cats.lookup(norm)

    # 1. Miền luôn được phép (nhà nước, trường học, đích SafeSearch)
    safe_patterns = set(ALWAYS_ALLOWED_DOMAINS) | _SAFESEARCH_TARGETS
    for sd in policy.school_domains:
        nsd = _norm(sd)
        if nsd:
            safe_patterns.add(nsd)
    if any(_matches_suffix(norm, pat) for pat in safe_patterns):
        return DomainDecision("allow", "safe", cat, None)

    # 2. Luật riêng của phụ huynh (hậu tố cụ thể nhất thắng)
    matched_rules = []
    for rule in policy.domain_rules:
        pat = _norm(rule.domain)
        if pat and _matches_suffix(norm, pat):
            matched_rules.append(((pat.count(".") + 1, len(pat)), rule))
    if matched_rules:
        _, best = max(matched_rules, key=lambda item: item[0])
        return DomainDecision(best.action, "parent_rule", cat, None)

    # 3. Chặn điểm cuối DoH
    if any(_matches_suffix(norm, pat) for pat in DOH_DOMAINS):
        return DomainDecision("block", "doh", cat, None)

    # 4. Chặn theo danh mục hoặc hết ngân sách danh mục (trước SafeSearch)
    if cat is not None:
        cat_action = policy.category_actions.get(cat)
        if cat_action == "block":
            return DomainDecision("block", "category", cat, None)
        if cat_action == "limit" and cat in exhausted:
            return DomainDecision("block", "category_budget", cat, None)

    # 5. Áp đặt SafeSearch qua CNAME
    if policy.safesearch:
        cname = _safesearch_cname(norm)
        if cname is not None:
            return DomainDecision("safesearch", "safesearch", cat, cname)

    # 6. Mặc định cho phép
    return DomainDecision("allow", "allowed", cat, None)
