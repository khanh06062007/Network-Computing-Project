from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, or_
from sqlalchemy.orm import Session

from ogk.server.models import AuditLog, ChildRequest, Command, DailyUsage, EnrollCode, Event, WebSession

RETENTION_DAYS = 90
_VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def purge(db: Session, now: datetime) -> dict:
    """Xóa dữ liệu cũ hơn 90 ngày (sự kiện, yêu cầu, sử dụng ngày, nhật ký, lệnh) và phiên/mã ghép nối hết hạn."""
    cutoff = now - timedelta(days=RETENTION_DAYS)
    cutoff_day = (now.astimezone(_VN_TZ).date() - timedelta(days=RETENTION_DAYS)).isoformat()

    events = db.execute(delete(Event).where(Event.ts < cutoff)).rowcount or 0
    child_requests = db.execute(delete(ChildRequest).where(ChildRequest.created_at < cutoff)).rowcount or 0
    daily_usage = db.execute(delete(DailyUsage).where(DailyUsage.day < cutoff_day)).rowcount or 0
    audit_log = db.execute(delete(AuditLog).where(AuditLog.ts < cutoff)).rowcount or 0
    commands = db.execute(delete(Command).where(or_(
        Command.created_at < cutoff, Command.delivered_at < now - timedelta(days=7)))).rowcount or 0
    web_sessions = db.execute(delete(WebSession).where(WebSession.expires_at < now)).rowcount or 0
    enroll_codes = db.execute(delete(EnrollCode).where(EnrollCode.expires_at < now - timedelta(days=1))).rowcount or 0
    db.commit()
    return {
        "commands": commands,
        "web_sessions": web_sessions,
        "enroll_codes": enroll_codes,
        "events": events,
        "child_requests": child_requests,
        "daily_usage": daily_usage,
        "audit_log": audit_log,
    }
