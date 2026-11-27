"""Theo dõi ngân sách thời gian sử dụng theo từng nhóm ứng dụng/tên miền trong ngày."""
from ogk.agent.store import LocalStore
from ogk.common.policy import Policy, PolicyBody


class CategoryBudgets:
    """Bộ đếm thời gian theo nhóm lưu bền vững trong LocalStore."""

    def __init__(self, store: LocalStore) -> None:
        self._store = store

    def step(self, day: str, elapsed: float, counting: bool, active: set[str]) -> None:
        """Cộng thêm giây sử dụng cho các nhóm đang hoạt động khi đang tính giờ."""
        if not (counting and elapsed > 0):
            return
        for cat in active:
            key = f"cat:{day}:{cat}"
            cur = float(self._store.get(key) or 0.0)
            self._store.set(key, str(cur + elapsed))

    def used(self, day: str) -> dict[str, int]:
        """Trả về số giây (nguyên) đã dùng theo từng nhóm trong ngày."""
        prefix = f"cat:{day}:"
        rows = self._store._q("SELECT key, value FROM kv WHERE key LIKE ?", (f"{prefix}%",))
        return {k[len(prefix):]: int(float(v)) for k, v in rows if k.startswith(prefix)}

    def exhausted(self, policy: Policy | PolicyBody, day: str) -> set[str]:
        """Trả về tập các nhóm có hành động 'limit' đã dùng hết ngân sách ngày."""
        used_map = self.used(day)
        return {
            cat
            for cat, budget_min in policy.category_budgets_min.items()
            if policy.category_actions.get(cat) == "limit"
            and used_map.get(cat, 0) >= budget_min * 60
        }
