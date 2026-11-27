from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete
from sqlalchemy.orm import Session

from ogk.server.models import AuditLog, ChildRequest, DailyUsage, Event

RETENTION_DAYS = 90
_VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def purge(db: Session, now: datetime) -> dict:
    """Xóa dữ liệu cũ hơn 90 ngày trên các bảng sự kiện, yêu cầu, sử dụng ngày và nhật ký."""
    cutoff = now - timedelta(days=RETENTION_DAYS)
    cutoff_day = (now.astimezone(_VN_TZ).date() - timedelta(days=RETENTION_DAYS)).isoformat()

    events = db.execute(delete(Event).where(Event.ts < cutoff)).rowcount or 0
    child_requests = db.execute(delete(ChildRequest).where(ChildRequest.created_at < cutoff)).rowcount or 0
    daily_usage = db.execute(delete(DailyUsage).where(DailyUsage.day < cutoff_day)).rowcount or 0
    audit_log = db.execute(delete(AuditLog).where(AuditLog.ts < cutoff)).rowcount or 0
    db.commit()
    return {
        "events": events,
        "child_requests": child_requests,
        "daily_usage": daily_usage,
        "audit_log": audit_log,
    }
