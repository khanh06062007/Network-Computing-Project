"""Tạo hoặc nâng quyền tài khoản quản trị (admin) trên CSDL OGK."""
import argparse
import os
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from ogk.server.db import Base, make_engine
from ogk.server.models import Parent
from ogk.server.security import hash_password


def create_admin(db_url: str, email: str, password: str) -> int:
    if len(password) < 10:
        raise ValueError("Mật khẩu phải có ít nhất 10 ký tự")
    norm = email.strip().lower()
    engine = make_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as s:
            p = s.scalar(select(Parent).where(Parent.email == norm))
            if p is None:
                p = Parent(email=norm, password_hash=hash_password(password), role="admin")
                s.add(p)
            else:
                p.role = "admin"
                p.password_hash = hash_password(password)
                p.failed_logins = 0
                p.locked_until = None
            s.commit()
            return p.id
    finally:
        engine.dispose()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Tạo tài khoản admin cho OGK Server")
    ap.add_argument("--email", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--db-url", default=os.environ.get("OGK_DB_URL", "sqlite:///./ogk.db"))
    args = ap.parse_args()
    admin_id = create_admin(args.db_url, args.email, args.password)
    print(f"Đã tạo/cập nhật admin id={admin_id} ({args.email.strip().lower()})")


if __name__ == "__main__":
    main()
