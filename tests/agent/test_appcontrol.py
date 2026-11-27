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


def test_decide_app_protected_always_allowed(tmp_path):
    p = make_policy(app_rules=[
        AppRule(name="explorer.exe", action="block", category="games"),
        AppRule(name="ogk.exe", action="block", category="social"),
    ])
    assert decide_app(r"C:\Windows\Explorer.EXE", "a" * 64, p, {"games"}) == AppDecision("allow", "protected", None)
    agent_exe = tmp_path / "agent" / "OGK.exe"
    assert decide_app(
        "OGK.exe", None, p, {"social"}, exe_path=str(agent_exe), agent_dir=tmp_path / "agent"
    ) == AppDecision("allow", "protected", None)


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


def test_b1_renamed_protected_process_outside_system_root_is_blocked(tmp_path, monkeypatch):
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    game_hash = "c" * 64
    p = make_policy(app_rules=[
        AppRule(name="mygame.exe", sha256=game_hash, action="block", category="games"),
        AppRule(name="python.exe", action="block", category="games"),
    ])
    agent_dir = tmp_path / "ogk_bin"

    # svchost.exe thật trong SystemRoot (hash hợp lệ, không khớp luật chặn) -> protected
    assert decide_app("svchost.exe", "d" * 64, p, set(), exe_path=r"C:\Windows\System32\svchost.exe") == AppDecision(
        "allow", "protected", None
    )
    # ogk.exe trong agent_dir -> protected
    assert decide_app(
        "ogk.exe", None, p, set(), exe_path=str(agent_dir / "ogk.exe"), agent_dir=agent_dir
    ) == AppDecision("allow", "protected", None)

    # Giả danh svchost.exe ở thư mục người dùng hoặc C:\WindowsFake -> bị chặn theo SHA-256
    assert decide_app(
        "svchost.exe", game_hash, p, set(), exe_path=str(tmp_path / "svchost.exe"), agent_dir=agent_dir
    ) == AppDecision("block", "parent_rule", "games")
    assert decide_app(
        "svchost.exe", game_hash, p, set(), exe_path=r"C:\WindowsFake\svchost.exe", agent_dir=agent_dir
    ) == AppDecision("block", "parent_rule", "games")

    # Giả danh python.exe không rõ đường dẫn hoặc ngoài SystemRoot -> bị chặn theo luật tên
    assert decide_app("python.exe", None, p, set()) == AppDecision("block", "parent_rule", "games")
    assert decide_app(
        "taskmgr.exe", game_hash, p, set(), exe_path=r"D:\Games\taskmgr.exe"
    ) == AppDecision("block", "parent_rule", "games")

    # Kiểm tra AppController truyền exe_path và agent_dir xuống decide_app
    fake_game = tmp_path / "svchost.exe"
    fake_game.write_bytes(b"fake-game")
    real_hash = sha256_file(fake_game)
    p2 = make_policy(app_rules=[AppRule(name="game.exe", sha256=real_hash, action="block", category="games")])
    killed, events, blocks = [], [], []
    ctrl = AppController(
        lambda: p2,
        set,
        lambda t, s, d: events.append((t, s, d)),
        lambda n, dec: blocks.append((n, dec)),
        list_procs=lambda: [
            {"pid": 1, "name": "svchost.exe", "exe": str(fake_game), "create_time": 10.0},
            {"pid": 2, "name": "ogk.exe", "exe": str(agent_dir / "ogk.exe"), "create_time": 11.0},
        ],
        session_of=lambda pid: 1,
        kill=killed.append,
        agent_dir=agent_dir,
    )
    assert ctrl.scan() == set()
    assert killed == [1]
    assert events == [("blocked_app", "svchost.exe", 0), ("app_start", "ogk.exe", 0)]
    assert blocks == [("svchost.exe", AppDecision("block", "parent_rule", "games"))]


def test_b2_blocked_process_not_reemitted_and_retried_every_10s(tmp_path):
    exe = tmp_path / "stubborn.exe"
    exe.write_bytes(b"stubborn")
    p = make_policy(app_rules=[AppRule(name="stubborn.exe", action="block", category="games")])
    now = 100.0
    procs = [{"pid": 55, "name": "stubborn.exe", "exe": str(exe), "create_time": 12.0}]
    killed, events, blocks = [], [], []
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

    # Lần đầu: kill + phát sự kiện 1 lần
    ctrl.scan()
    assert killed == [55]
    assert events == [("blocked_app", "stubborn.exe", 0)]
    assert len(blocks) == 1

    # Chưa đủ 10s (t=105, t=109.9): không kill lại, không phát lại sự kiện
    for now in (105.0, 109.9):
        ctrl.scan()
        assert killed == [55]
        assert len(events) == 1
        assert len(blocks) == 1

    # Đủ 10s (t=110.0): thử kill lại nhưng không phát thêm blocked_app/on_block
    now = 110.0
    ctrl.scan()
    assert killed == [55, 55]
    assert len(events) == 1
    assert len(blocks) == 1

    # Thoát tiến trình rồi chạy lại cùng PID+create_time mới -> xóa trạng thái chặn cũ
    procs.clear()
    ctrl.scan()
    now = 112.0
    procs.append({"pid": 55, "name": "stubborn.exe", "exe": str(exe), "create_time": 20.0})
    ctrl.scan()
    assert killed == [55, 55, 55]
    assert len(events) == 2
    assert len(blocks) == 2


def test_b2_blocked_process_transitions_to_allow_on_policy_change(tmp_path):
    exe = tmp_path / "app.exe"
    exe.write_bytes(b"app")
    blocked_p = make_policy(app_rules=[AppRule(name="app.exe", action="block", category="games")])
    allowed_p = make_policy(app_rules=[AppRule(name="app.exe", action="allow", category="education")])
    cur_policy = blocked_p
    now = 10.0
    procs = [{"pid": 77, "name": "app.exe", "exe": str(exe), "create_time": 5.0}]
    killed, events, blocks = [], [], []
    ctrl = AppController(
        lambda: cur_policy,
        set,
        lambda t, s, d: events.append((t, s, d)),
        lambda n, dec: blocks.append((n, dec)),
        list_procs=lambda: list(procs),
        session_of=lambda pid: 1,
        kill=killed.append,
        mono=lambda: now,
    )

    assert ctrl.scan() == set()
    assert killed == [77]
    assert events == [("blocked_app", "app.exe", 0)]

    # Chính sách đổi sang cho phép khi tiến trình vẫn đang tồn tại
    now = 12.0
    cur_policy = allowed_p
    assert ctrl.scan() == {"education"}
    assert killed == [77]
    assert events == [("blocked_app", "app.exe", 0), ("app_start", "app.exe", 0)]


def test_b3_pid_reuse_with_different_create_time(tmp_path):
    exe = tmp_path / "app.exe"
    exe.write_bytes(b"app")
    p = make_policy(app_rules=[AppRule(name="app.exe", action="allow", category="games")])
    now = 10.0
    procs = [{"pid": 900, "name": "app.exe", "exe": str(exe), "create_time": 1000.0}]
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

    assert ctrl.scan() == {"games"}
    assert events == [("app_start", "app.exe", 0)]

    # OS tái sử dụng PID 900 với create_time mới -> app cũ dừng, app mới bắt đầu
    now = 25.0
    procs[0] = {"pid": 900, "name": "app.exe", "exe": str(exe), "create_time": 2000.0}
    events.clear()
    assert ctrl.scan() == {"games"}
    assert events == [("app_stop", "app.exe", 15), ("app_start", "app.exe", 0)]


def test_b3_hash_cache_lru_eviction(tmp_path, monkeypatch):
    import ogk.agent.appcontrol as mod

    calls = []
    real_sha = mod.sha256_file

    def tracked_sha(path):
        calls.append(str(path))
        return real_sha(path)

    monkeypatch.setattr(mod, "sha256_file", tracked_sha)

    f1, f2, f3 = tmp_path / "1.exe", tmp_path / "2.exe", tmp_path / "3.exe"
    f1.write_bytes(b"one")
    f2.write_bytes(b"two")
    f3.write_bytes(b"three")

    cache = HashCache(max_size=2)
    cache.get(f1)
    cache.get(f2)
    # Truy cập lại f1 để f2 thành LRU
    cache.get(f1)
    # Thêm f3 -> phải loại f2, giữ f1
    cache.get(f3)
    assert len(calls) == 3

    cache.get(f1)  # vẫn còn trong cache
    assert len(calls) == 3

    cache.get(f2)  # đã bị loại nên phải băm lại
    assert len(calls) == 4



def test_b4_fake_svchost_in_windows_temp_blocked_by_sha256_and_name(monkeypatch):
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    bad_hash = "e" * 64
    p = make_policy(app_rules=[
        AppRule(name="game.exe", sha256=bad_hash, action="block", category="games"),
        AppRule(name="svchost.exe", action="block", category="games"),
    ])
    for fake_path in (r"C:\Windows\Temp\svchost.exe", r"C:\Windows\Tasks\svchost.exe"):
        assert decide_app("svchost.exe", bad_hash, p, set(), exe_path=fake_path) == AppDecision(
            "block", "parent_rule", "games"
        )
        assert decide_app("svchost.exe", "f" * 64, p, set(), exe_path=fake_path) == AppDecision(
            "block", "parent_rule", "games"
        )


def test_b4_real_system32_protected_even_with_name_rule_but_sha256_beats_protected(monkeypatch):
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    bad_hash = "e" * 64
    p = make_policy(app_rules=[
        AppRule(name="svchost.exe", action="block", category="games"),
        AppRule(name="explorer.exe", action="block", category="games"),
        AppRule(name="evil.exe", sha256=bad_hash, action="block", category="games"),
    ])
    assert decide_app("svchost.exe", "1" * 64, p, set(), exe_path=r"C:\Windows\System32\svchost.exe") == AppDecision(
        "allow", "protected", None
    )
    assert decide_app("svchost.exe", None, p, set(), exe_path=r"C:\Windows\SysWOW64\svchost.exe") == AppDecision(
        "allow", "protected", None
    )
    # B5: _is_protected kiểm trước cả luật sha256
    assert decide_app("svchost.exe", bad_hash, p, set(), exe_path=r"C:\Windows\System32\svchost.exe") == AppDecision(
        "allow", "protected", None
    )
    assert decide_app("svchost.exe", bad_hash, p, set(), exe_path=r"C:\Windows\SysWOW64\svchost.exe") == AppDecision(
        "allow", "protected", None
    )
    assert decide_app("explorer.exe", bad_hash, p, set(), exe_path=r"C:\Windows\explorer.exe") == AppDecision(
        "allow", "protected", None
    )


def test_b4_explorer_exact_path_protected_and_temp_explorer_blocked(monkeypatch):
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    p = make_policy(app_rules=[AppRule(name="explorer.exe", action="block", category="games")])

    assert decide_app("explorer.exe", None, p, set(), exe_path=r"C:\Windows\explorer.exe") == AppDecision(
        "allow", "protected", None
    )
    assert decide_app("explorer.exe", None, p, set(), exe_path=r"C:\Windows\Temp\explorer.exe") == AppDecision(
        "block", "parent_rule", "games"
    )


def test_b5_renamed_copy_outside_protected_still_blocked_and_multi_agent_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    bad_hash = "e" * 64
    p = make_policy(app_rules=[
        AppRule(name="python.exe", action="allow", category="education"),
        AppRule(name="pythonw.exe", action="block", category="games"),
        AppRule(name="evil.exe", sha256=bad_hash, action="block", category="games"),
    ])

    # Bản sao đổi tên ngoài vùng bảo vệ vẫn bị chặn (sha256 xét trước luật tên)
    assert decide_app(
        "svchost.exe", bad_hash, p, set(), exe_path=r"C:\Windows\Temp\svchost.exe"
    ) == AppDecision("block", "parent_rule", "games")
    assert decide_app(
        "python.exe", bad_hash, p, set(), exe_path=r"D:\Games\python.exe"
    ) == AppDecision("block", "parent_rule", "games")

    # agent_dir dạng tuple bảo vệ cả venv_dir và base_dir kể cả khi khớp sha256 block
    venv_dir = tmp_path / "venv" / "Scripts"
    base_dir = tmp_path / "python_base"
    agent_dirs = (venv_dir, base_dir)
    assert decide_app(
        "python.exe", bad_hash, p, set(), exe_path=str(venv_dir / "python.exe"), agent_dir=agent_dirs
    ) == AppDecision("allow", "protected", None)
    assert decide_app(
        "pythonw.exe", bad_hash, p, set(), exe_path=str(base_dir / "pythonw.exe"), agent_dir=agent_dirs
    ) == AppDecision("allow", "protected", None)
    assert decide_app(
        "python.exe", bad_hash, p, set(), exe_path=r"D:\Games\python.exe", agent_dir=agent_dirs
    ) == AppDecision("block", "parent_rule", "games")

    # AppController truyền tuple agent_dir xuống decide_app
    venv_dir.mkdir(parents=True)
    base_dir.mkdir(parents=True)
    games_dir = tmp_path / "games"
    games_dir.mkdir()
    venv_py = venv_dir / "python.exe"
    base_pyw = base_dir / "pythonw.exe"
    fake_py = games_dir / "python.exe"
    venv_py.write_bytes(b"venv-python")
    base_pyw.write_bytes(b"base-pythonw")
    fake_py.write_bytes(b"evil-game")
    evil_hash = sha256_file(fake_py)
    p2 = make_policy(app_rules=[
        AppRule(name="evil.exe", sha256=evil_hash, action="block", category="games"),
        AppRule(name="python.exe", action="block", category="games"),
        AppRule(name="pythonw.exe", action="block", category="games"),
    ])
    killed, events, blocks = [], [], []
    ctrl = AppController(
        lambda: p2,
        set,
        lambda t, s, d: events.append((t, s, d)),
        lambda n, dec: blocks.append((n, dec)),
        list_procs=lambda: [
            {"pid": 10, "name": "python.exe", "exe": str(venv_py), "create_time": 1.0},
            {"pid": 11, "name": "pythonw.exe", "exe": str(base_pyw), "create_time": 2.0},
            {"pid": 12, "name": "python.exe", "exe": str(fake_py), "create_time": 3.0},
        ],
        session_of=lambda pid: 1,
        kill=killed.append,
        agent_dir=agent_dirs,
    )
    assert ctrl.scan() == set()
    assert killed == [12]
    assert events == [
        ("app_start", "python.exe", 0),
        ("app_start", "pythonw.exe", 0),
        ("blocked_app", "python.exe", 0),
    ]
    assert blocks == [("python.exe", AppDecision("block", "parent_rule", "games"))]
