"""Kiểm soát ứng dụng: băm SHA-256 có cache, áp luật theo hash/tên/nhóm và quét tiến trình."""
from collections.abc import Callable, Iterable
from dataclasses import dataclass
import hashlib
from pathlib import Path
import time
from typing import Literal

import psutil
import win32ts

from ogk.common.policy import PROTECTED_PROCESSES, Policy, PolicyBody

_CHUNK_SIZE = 65536


def sha256_file(path: str | Path) -> str:
    """Tính SHA-256 của tệp theo từng khối 64 KB, trả về hex chữ thường."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK_SIZE):
            h.update(chunk)
    return h.hexdigest()


class HashCache:
    """Bộ nhớ đệm SHA-256 theo (đường dẫn, kích thước, mtime)."""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, int, float], str] = {}

    def get(self, path: str | Path) -> str:
        p = Path(path)
        st = p.stat()
        key = (str(p), st.st_size, st.st_mtime)
        digest = self._cache.get(key)
        if digest is None:
            digest = sha256_file(p)
            self._cache[key] = digest
        return digest

    def __call__(self, path: str | Path) -> str:
        return self.get(path)


@dataclass
class AppDecision:
    action: Literal["allow", "block"]
    reason: str
    category: str | None = None


def decide_app(
    name: str,
    sha256: str | None,
    policy: Policy | PolicyBody,
    exhausted: set[str],
) -> AppDecision:
    """Quyết định cho phép hay chặn tiến trình dựa trên danh sách bảo vệ, luật và ngân sách nhóm."""
    norm_name = Path(name).name.lower()
    norm_sha = sha256.lower() if sha256 else None

    if norm_name in PROTECTED_PROCESSES:
        return AppDecision("allow", "protected", None)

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


def _extract_proc(item) -> tuple[int | None, str | None, str | None]:
    if isinstance(item, dict):
        info = item["info"] if "pid" not in item and isinstance(item.get("info"), dict) else item
        return info.get("pid"), info.get("name"), info.get("exe")
    if hasattr(item, "info") and isinstance(item.info, dict):
        return item.info.get("pid"), item.info.get("name"), item.info.get("exe")
    return getattr(item, "pid", None), getattr(item, "name", None), getattr(item, "exe", None)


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
    ) -> None:
        self._policy = policy
        self._exhausted = exhausted
        self._on_event = on_event
        self._on_block = on_block
        self._list_procs = list_procs
        self._session_of = session_of
        self._kill = kill
        self._mono = mono
        self._hashes = HashCache()
        self._running: dict[int, tuple[str, str | None, float]] = {}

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

        current: dict[int, tuple[str, str | None]] = {}
        for item in self._list_procs():
            pid, name, exe = _extract_proc(item)
            if pid is None or not name:
                continue
            if self._session_of(pid) == 0:
                continue
            current[pid] = (name, exe)

        # Phát sự kiện dừng cho các tiến trình không còn chạy
        for pid in list(self._running):
            if pid not in current:
                old_name, _sha, start_mono = self._running.pop(pid)
                dur = max(0, int(self._mono() - start_mono))
                self._on_event("app_stop", old_name, dur)

        active: set[str] = set()
        for pid, (name, exe) in current.items():
            if pid not in self._running:
                sha = self._hash_exe(exe)
                decision = decide_app(name, sha, policy, exhausted)
                if decision.action == "block":
                    self._kill(pid)
                    self._on_event("blocked_app", name, 0)
                    self._on_block(name, decision)
                else:
                    self._running[pid] = (name, sha, self._mono())
                    self._on_event("app_start", name, 0)
                    if decision.category is not None:
                        active.add(decision.category)
            else:
                _old_name, sha, start_mono = self._running[pid]
                decision = decide_app(name, sha, policy, exhausted)
                if decision.action == "block":
                    dur = max(0, int(self._mono() - start_mono))
                    self._kill(pid)
                    self._on_event("app_stop", name, dur)
                    self._on_event("blocked_app", name, 0)
                    self._on_block(name, decision)
                    del self._running[pid]
                elif decision.category is not None:
                    active.add(decision.category)

        return active
