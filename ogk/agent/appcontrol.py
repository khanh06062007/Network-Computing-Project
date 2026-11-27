"""Kiểm soát ứng dụng: băm SHA-256 có cache LRU, kiểm tra vị trí bảo vệ và quét tiến trình."""
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import time
from typing import Literal

import psutil
import win32ts

from ogk.common.policy import PROTECTED_PROCESSES, Policy, PolicyBody

_CHUNK_SIZE = 65536
_RETRY_KILL_SEC = 10.0


def sha256_file(path: str | Path) -> str:
    """Tính SHA-256 của tệp theo từng khối 64 KB, trả về hex chữ thường."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK_SIZE):
            h.update(chunk)
    return h.hexdigest()


class HashCache:
    """Bộ nhớ đệm LRU SHA-256 theo (đường dẫn, kích thước, mtime)."""

    def __init__(self, max_size: int = 2048) -> None:
        self._max_size = max_size
        self._cache: OrderedDict[tuple[str, int, float], str] = OrderedDict()

    def get(self, path: str | Path) -> str:
        p = Path(path)
        st = p.stat()
        key = (str(p), st.st_size, st.st_mtime)
        digest = self._cache.get(key)
        if digest is not None:
            self._cache.move_to_end(key)
            return digest
        digest = sha256_file(p)
        if self._max_size > 0:
            self._cache[key] = digest
            if len(self._cache) > self._max_size:
                self._cache.popitem(last=False)
        return digest

    def __call__(self, path: str | Path) -> str:
        return self.get(path)


@dataclass
class AppDecision:
    action: Literal["allow", "block"]
    reason: str
    category: str | None = None


AgentDirs = str | Path | Iterable[str | Path] | None


def _in_dir(exe_path: str | Path, root: str | Path) -> bool:
    if not root:
        return False
    exe_abs = os.path.normcase(os.path.abspath(os.fspath(exe_path)))
    root_abs = os.path.normcase(os.path.abspath(os.fspath(root))).rstrip("\\/") + os.sep
    return exe_abs.startswith(root_abs)


def _iter_agent_dirs(agent_dir: AgentDirs) -> Iterable[str | Path]:
    if agent_dir is None:
        return ()
    if isinstance(agent_dir, (str, os.PathLike)):
        return (agent_dir,)
    return agent_dir


def _is_protected(norm_name: str, exe_path: str | None, agent_dir: AgentDirs = None) -> bool:
    if norm_name not in PROTECTED_PROCESSES or not exe_path:
        return False
    sys_root = os.environ.get("SystemRoot", r"C:\Windows")
    if _in_dir(exe_path, os.path.join(sys_root, "System32")) or _in_dir(
        exe_path, os.path.join(sys_root, "SysWOW64")
    ):
        return True
    exe_abs = os.path.normcase(os.path.abspath(os.fspath(exe_path)))
    explorer_abs = os.path.normcase(os.path.abspath(os.path.join(sys_root, "explorer.exe")))
    if exe_abs == explorer_abs:
        return True
    return any(_in_dir(exe_path, d) for d in _iter_agent_dirs(agent_dir))


def decide_app(
    name: str,
    sha256: str | None,
    policy: Policy | PolicyBody,
    exhausted: set[str],
    exe_path: str | None = None,
    *,
    agent_dir: AgentDirs = None,
) -> AppDecision:
    """Quyết định cho phép hay chặn tiến trình theo thứ tự: vị trí bảo vệ, SHA-256, tên và ngân sách nhóm."""
    if exe_path is None and ("\\" in name or "/" in name):
        exe_path = name

    norm_name = Path(name).name.lower()
    if _is_protected(norm_name, exe_path, agent_dir):
        return AppDecision("allow", "protected", None)

    norm_sha = sha256.lower() if sha256 else None
    rule = None
    if norm_sha:
        rule = next((r for r in policy.app_rules if r.sha256 and r.sha256.lower() == norm_sha), None)
    if rule is None:
        rule = next((r for r in policy.app_rules if r.name.lower() == norm_name), None)

    if rule is None:
        return AppDecision("allow", "allowed", None)

    if rule.action == "block":
        return AppDecision("block", "parent_rule", rule.category)

    if rule.category is not None:
        cat_act = policy.category_actions.get(rule.category, "allow")
        if cat_act == "block":
            return AppDecision("block", "category", rule.category)
        if cat_act == "limit" and rule.category in exhausted:
            return AppDecision("block", "category_budget", rule.category)
        return AppDecision("allow", "allowed", rule.category)

    return AppDecision("allow", "parent_rule", None)


def _default_list_procs() -> Iterable:
    return psutil.process_iter(["pid", "name", "exe", "create_time"])


def _default_session_of(pid: int) -> int:
    try:
        return win32ts.ProcessIdToSessionId(pid)
    except Exception:
        return 0


def _default_kill(pid: int) -> None:
    try:
        psutil.Process(pid).terminate()
    except psutil.Error:
        pass


def _extract_proc(item) -> tuple[int | None, str | None, str | None, float]:
    if isinstance(item, dict):
        info = item["info"] if "pid" not in item and isinstance(item.get("info"), dict) else item
        ct = info.get("create_time")
        return info.get("pid"), info.get("name"), info.get("exe"), float(ct) if ct is not None else 0.0
    if hasattr(item, "info") and isinstance(item.info, dict):
        ct = item.info.get("create_time")
        return item.info.get("pid"), item.info.get("name"), item.info.get("exe"), float(ct) if ct is not None else 0.0
    ct = getattr(item, "create_time", None)
    return (
        getattr(item, "pid", None),
        getattr(item, "name", None),
        getattr(item, "exe", None),
        float(ct) if ct is not None else 0.0,
    )


class AppController:
    """Quét tiến trình người dùng định kỳ, chặn ứng dụng vi phạm và báo sự kiện."""

    def __init__(
        self,
        policy: Callable[[], Policy | PolicyBody],
        exhausted: Callable[[], set[str]],
        on_event: Callable[[str, str, int], None],
        on_block: Callable[[str, AppDecision], None],
        *,
        list_procs: Callable[[], Iterable] = _default_list_procs,
        session_of: Callable[[int], int] = _default_session_of,
        kill: Callable[[int], None] = _default_kill,
        mono: Callable[[], float] = time.monotonic,
        agent_dir: AgentDirs = None,
    ) -> None:
        self._policy = policy
        self._exhausted = exhausted
        self._on_event = on_event
        self._on_block = on_block
        self._list_procs = list_procs
        self._session_of = session_of
        self._kill = kill
        self._mono = mono
        self._agent_dir = agent_dir
        self._hashes = HashCache()
        self._running: dict[tuple[int, float], tuple[str, str | None, float]] = {}
        self._blocked: dict[tuple[int, float], tuple[str, str | None, float]] = {}

    def _hash_exe(self, exe: str | None) -> str | None:
        if not exe:
            return None
        try:
            return self._hashes.get(exe)
        except OSError:
            return None

    def scan(self) -> set[str]:
        """Quét một lượt các tiến trình phiên người dùng; trả về các nhóm ứng dụng đang chạy."""
        policy = self._policy()
        exhausted = self._exhausted()

        current: dict[tuple[int, float], tuple[str, str | None]] = {}
        for item in self._list_procs():
            pid, name, exe, create_time = _extract_proc(item)
            if pid is None or not name:
                continue
            if self._session_of(pid) == 0:
                continue
            current[(pid, create_time)] = (name, exe)

        # Phát sự kiện dừng cho các tiến trình đã thoát và dọn trạng thái đã chặn
        for key in list(self._running):
            if key not in current:
                old_name, _sha, start_mono = self._running.pop(key)
                dur = max(0, int(self._mono() - start_mono))
                self._on_event("app_stop", old_name, dur)
        for key in list(self._blocked):
            if key not in current:
                del self._blocked[key]

        active: set[str] = set()
        for key, (name, exe) in current.items():
            pid = key[0]
            if key in self._blocked:
                _old_name, sha, last_kill = self._blocked[key]
                decision = decide_app(
                    name, sha, policy, exhausted, exe_path=exe, agent_dir=self._agent_dir
                )
                if decision.action == "block":
                    now = self._mono()
                    if now - last_kill >= _RETRY_KILL_SEC:
                        self._kill(pid)
                        self._blocked[key] = (name, sha, now)
                else:
                    del self._blocked[key]
                    self._running[key] = (name, sha, self._mono())
                    self._on_event("app_start", name, 0)
                    if decision.category is not None:
                        active.add(decision.category)
            elif key in self._running:
                _old_name, sha, start_mono = self._running[key]
                decision = decide_app(
                    name, sha, policy, exhausted, exe_path=exe, agent_dir=self._agent_dir
                )
                if decision.action == "block":
                    now = self._mono()
                    dur = max(0, int(now - start_mono))
                    self._kill(pid)
                    self._on_event("app_stop", name, dur)
                    self._on_event("blocked_app", name, 0)
                    self._on_block(name, decision)
                    del self._running[key]
                    self._blocked[key] = (name, sha, now)
                elif decision.category is not None:
                    active.add(decision.category)
            else:
                sha = self._hash_exe(exe)
                decision = decide_app(
                    name, sha, policy, exhausted, exe_path=exe, agent_dir=self._agent_dir
                )
                if decision.action == "block":
                    now = self._mono()
                    self._kill(pid)
                    self._on_event("blocked_app", name, 0)
                    self._on_block(name, decision)
                    self._blocked[key] = (name, sha, now)
                else:
                    self._running[key] = (name, sha, self._mono())
                    self._on_event("app_start", name, 0)
                    if decision.category is not None:
                        active.add(decision.category)

        return active
