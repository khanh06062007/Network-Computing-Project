from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import Engine, MetaData, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> Engine:
    engine = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    return engine


def add_missing_columns(engine: Engine, metadata: MetaData) -> None:
    """DB SQLite cũ: thêm cột mới (nullable hoặc có default hằng) bằng ALTER TABLE ADD COLUMN."""
    # ponytail: chỉ thêm cột; đổi kiểu/xóa cột thì cần công cụ migration thật (Alembic)
    with engine.begin() as conn:
        for table in metadata.sorted_tables:
            have = {r[1] for r in conn.exec_driver_sql(f'PRAGMA table_info("{table.name}")')}
            if not have:
                continue  # bảng mới: create_all đã tạo đủ
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(engine.dialect)}'
                default = col.default.arg if col.default is not None and col.default.is_scalar else None
                if default is not None:
                    lit = str(int(default)) if isinstance(default, (bool, int)) else "'" + str(default).replace("'", "''") + "'"
                    ddl += f" NOT NULL DEFAULT {lit}" if not col.nullable else f" DEFAULT {lit}"
                elif not col.nullable:
                    raise RuntimeError(f"Không tự thêm được cột {table.name}.{col.name} (NOT NULL, không có default)")
                conn.execute(text(ddl))


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.sessionmaker() as session:
        yield session
