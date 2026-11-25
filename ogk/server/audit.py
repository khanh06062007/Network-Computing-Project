from sqlalchemy.orm import Session

from ogk.common.policy import canonical_json
from ogk.server.models import AuditLog


def record(db: Session, *, action: str, ip: str, actor: str = "parent", parent_id: int | None = None,
           child_id: int | None = None, old: dict | None = None, new: dict | None = None) -> None:
    """Ghi một dòng nhật ký kiểm toán. Không commit — người gọi commit cùng thay đổi."""
    db.add(AuditLog(
        action=action, ip=ip, actor=actor, parent_id=parent_id, child_id=child_id,
        old_json=canonical_json(old).decode() if old is not None else None,
        new_json=canonical_json(new).decode() if new is not None else None,
    ))
