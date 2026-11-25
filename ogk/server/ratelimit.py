import time
from collections import defaultdict, deque


class RateLimiter:
    """Cửa sổ trượt theo key (thường là IP)."""

    # ponytail: bộ nhớ một tiến trình, chuyển sang Redis nếu chạy nhiều worker
    def __init__(self, max_hits: int, window_sec: int):
        self.max_hits = max_hits
        self.window = window_sec
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def hit(self, key: str) -> bool:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.max_hits:
            return False
        q.append(now)
        return True
