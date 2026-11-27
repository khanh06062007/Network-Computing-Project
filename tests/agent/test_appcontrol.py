import hashlib
import os
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from ogk.agent.appcontrol import AppController, AppDecision, HashCache, decide_app, sha256_file
from ogk.common.policy import AppRule, Policy, default_policy_body


def make_policy(**overrides) -> Policy:
    return Policy(
        child_id=1,
        version=1,
        issued_at=datetime(2026, 11, 27, tzinfo=timezone.utc),
        **{**default_policy_body().model_dump(), **overrides},
    )


def test_sha256_file_large_chunked(tmp_path):
    data = b"ogk-test-chunk-" * 12000  # > 64 KB
    p = tmp_path / "app.exe"
    p.write_bytes(data)
    got = sha256_file(p)
    assert got == hashlib.sha256(data).hexdigest()
    assert len(got) == 64 and got == got.lower()


def test_hash_cache_reuses_and_invalidates(tmp_path, monkeypatch):
    import ogk.agent.appcontrol as mod

    calls = 0
    real_sha = mod.sha256_file

    def counted_sha(path):
        nonlocal calls
        calls += 1
        return real_sha(path)

    monkeypatch.setattr(mod, "sha256_file", counted_sha)

    p = tmp_path / "prog.exe"
    p.write_bytes(b"v1-data")
    cache = HashCache()

    h1 = cache.get(p)
    h2 = cache(str(p))
    assert h1 == h2
    assert calls == 1

    # Đổi nội dung cùng kích thước và cập nhật mtime -> phải băm lại
    p.write_bytes(b"v2-data")
    st = p.stat()
    os.utime(p, (st.st_atime, st.st_mtime + 5))
    h3 = cache.get(p)
    assert h3 != h1
    assert calls == 2

    # Đổi kích thước -> phải băm lại
    p.write_bytes(b"v3-longer-data")
    h4 = cache.get(p)
    assert h4 != h3
    assert calls == 3


def test_decide_app_protected_always_allowed():
    p = make_policy(app_rules=[
        AppRule(name="explorer.exe", action="block", category="games"),
        AppRule(name="ogk.exe", action="block", category="social"),
    ])
    assert decide_app(r"C:\Windows\Explorer.EXE", "a" * 64, p, {"games"}) == AppDecision("allow", "protected", None)
    assert decide_app("OGK.exe", None, p, {"social"}) == AppDecision("allow", "protected", None)


def test_decide_app_sha256_beats_name_rule():
    bad_hash = "b" * 64
    p = make_policy(app_rules=[
        AppRule(name="calc.exe", action="allow", category="education"),
        AppRule(name="realgame.exe", sha256=bad_hash, action="block", category="games"),
    ])
    # Đổi tên realgame.exe -> calc.exe nhưng hash vẫn khớp luật chặn
    d = decide_app("calc.exe", bad_hash.upper(), p, set())
    assert d == AppDecision("block", "parent_rule", "games")


def test_decide_app_rule_and_category_variants():
    p = make_policy(app_rules=[
        AppRule(name="blocked_by_parent.exe", action="block", category="entertainment"),
        AppRule(name="plain_allow.exe", action="allow", category=None),
        AppRule(name="social_app.exe", action="allow", category="social"),
        AppRule(name="game_app.exe", action="allow", category="games"),
    ])
    assert decide_app("unknown.exe", None, p, set()) == AppDecision("allow", "allowed", None)
    assert decide_app("blocked_by_parent.exe", None, p, set()) == AppDecision("block", "parent_rule", "entertainment")
    assert decide_app("plain_allow.exe", None, p, set()) == AppDecision("allow", "parent_rule", None)
    assert decide_app("social_app.exe", None, p, set()) == AppDecision("block", "category", "social")
    assert decide_app("game_app.exe", None, p, set()) == AppDecision("allow", "allowed", "games")
    assert decide_app("game_app.exe", None, p, {"games"}) == AppDecision("block", "category_budget", "games")


def test_controller_ignores_session_zero(tmp_path):
    exe = tmp_path / "game.exe"
    exe.write_bytes(b"game")
    p = make_policy(app_rules=[AppRule(name="game.exe", action="block", category="games")])
    killed, events, blocks = [], [], []
    ctrl = AppController(
        lambda: p,
        set,
        lambda t, s, d: events.append((t, s, d)),
        lambda n, dec: blocks.append((n, dec)),
        list_procs=lambda: [{"pid": 100, "name": "game.exe", "exe": str(exe)}],
        session_of=lambda pid: 0,
        kill=killed.append,
    )
    assert ctrl.scan() == set()
    assert killed == [] and events == [] and blocks == []


def test_controller_blocks_new_process_and_emits_events(tmp_path):
    exe = tmp_path / "chat.exe"
    exe.write_bytes(b"chat")
    p = make_policy(app_rules=[AppRule(name="chat.exe", action="allow", category="social")])
    killed, events, blocks = [], [], []
    ctrl = AppController(
        lambda: p,
        set,
        lambda t, s, d: events.append((t, s, d)),
        lambda n, dec: blocks.append((n, dec)),
        list_procs=lambda: [SimpleNamespace(pid=201, name="chat.exe", exe=str(exe))],
        session_of=lambda pid: 1,
        kill=killed.append,
    )
    assert ctrl.scan() == set()
    assert killed == [201]
    assert events == [("blocked_app", "chat.exe", 0)]
    assert blocks == [("chat.exe", AppDecision("block", "category", "social"))]


def test_controller_tracks_lifecycle_and_stops_on_exit(tmp_path):
    exe1 = tmp_path / "game.exe"
    exe2 = tmp_path / "study.exe"
    exe1.write_bytes(b"g")
    exe2.write_bytes(b"s")
    p = make_policy(app_rules=[
        AppRule(name="game.exe", action="allow", category="games"),
        AppRule(name="study.exe", action="allow", category="education"),
    ])
    now = 100.0
    procs = [
        SimpleNamespace(pid=10, name="game.exe", exe=str(exe1)),
        {"pid": 20, "name": "study.exe", "exe": str(exe2)},
    ]
    events, blocks, killed = [], [], []
    ctrl = AppController(
        lambda: p,
        set,
        lambda t, s, d: events.append((t, s, d)),
        lambda n, dec: blocks.append((n, dec)),
        list_procs=lambda: list(procs),
        session_of=lambda pid: 1,
        kill=killed.append,
        mono=lambda: now,
    )

    assert ctrl.scan() == {"games", "education"}
    assert events == [("app_start", "game.exe", 0), ("app_start", "study.exe", 0)]

    now = 112.7
    procs.pop(0)  # game.exe thoát
    events.clear()
    assert ctrl.scan() == {"education"}
    assert events == [("app_stop", "game.exe", 12)]
    assert killed == [] and blocks == []


def test_controller_kills_running_when_budget_exhausted(tmp_path):
    exe = tmp_path / "game.exe"
    exe.write_bytes(b"game")
    p = make_policy(app_rules=[AppRule(name="game.exe", action="allow", category="games")])
    now = 50.0
    exhausted = set()
    procs = [{"info": {"pid": 300, "name": "game.exe", "exe": str(exe)}}]
    killed, events, blocks = [], [], []
    ctrl = AppController(
        lambda: p,
        lambda: set(exhausted),
        lambda t, s, d: events.append((t, s, d)),
        lambda n, dec: blocks.append((n, dec)),
        list_procs=lambda: list(procs),
        session_of=lambda pid: 1,
        kill=killed.append,
        mono=lambda: now,
    )

    assert ctrl.scan() == {"games"}
    assert events == [("app_start", "game.exe", 0)]

    now = 80.0
    exhausted.add("games")
    events.clear()
    assert ctrl.scan() == set()
    assert killed == [300]
    assert events == [("app_stop", "game.exe", 30), ("blocked_app", "game.exe", 0)]
    assert blocks == [("game.exe", AppDecision("block", "category_budget", "games"))]

    # Lần quét sau tiến trình biến mất không phát thêm app_stop
    procs.clear()
    events.clear()
    assert ctrl.scan() == set()
    assert events == []


def test_controller_missing_exe_falls_back_gracefully(tmp_path):
    p = make_policy(app_rules=[AppRule(name="ghost.exe", action="allow", category="education")])
    events, blocks, killed = [], [], []
    ctrl = AppController(
        lambda: p,
        set,
        lambda t, s, d: events.append((t, s, d)),
        lambda n, dec: blocks.append((n, dec)),
        list_procs=lambda: [{"pid": 400, "name": "ghost.exe", "exe": str(tmp_path / "missing.exe")}],
        session_of=lambda pid: 2,
        kill=killed.append,
    )
    assert ctrl.scan() == {"education"}
    assert killed == [] and blocks == []
    assert events == [("app_start", "ghost.exe", 0)]
