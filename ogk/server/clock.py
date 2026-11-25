from datetime import datetime, timezone


def now() -> datetime:
    """Giờ UTC hiện tại. Mọi mã server gọi `clock.now()` để test giả lập được thời gian."""
    return datetime.now(timezone.utc)
