"""Database engine, request session dependency, and SQLite pragmas."""

import os
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends
from sqlalchemy import event, inspect
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from .settings import get_settings
from . import tables  # noqa: F401  -- imported so create_all sees the tables

settings = get_settings()
sqlite = settings.database_url.startswith("sqlite")

# An in-memory database belongs to its connection, so a pool would hand each
# request a different, empty one. StaticPool keeps everyone on the same one.
memory = settings.database_url in ("sqlite://", "sqlite:///:memory:")

engine = create_engine(
    settings.database_url,
    # SQLite ties a connection to its thread; FastAPI runs sync routes on a
    # threadpool. Postgres needs neither argument.
    connect_args={"check_same_thread": False} if sqlite else {},
    **({"poolclass": StaticPool} if memory else {}),
)


if sqlite:

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(connection: Any, _record: Any) -> None:
        # WAL lets reads and writes overlap instead of "database is locked".
        connection.execute("PRAGMA journal_mode=WAL")
        # SQLite ignores CHECK and FOREIGN KEY constraints unless asked.
        connection.execute("PRAGMA foreign_keys=ON")


def init_db() -> None:
    """create_all for new tables, then any columns added since the file was made."""
    SQLModel.metadata.create_all(engine)
    _add_columns()


def _add_columns() -> None:
    """
    ALTER TABLE for each column in tables.ADDED_COLUMNS the database lacks.
    A file database is backed up first, with the same tool `hired backup` runs,
    and a failed backup stops the change.
    """
    existing = inspect(engine)
    missing = [
        (table, name, kind)
        for table, columns in tables.ADDED_COLUMNS.items()
        if existing.has_table(table)
        for name, kind in columns.items()
        if name not in {c["name"] for c in existing.get_columns(table)}
    ]
    if not missing:
        return
    if sqlite and not memory:
        backend = Path(__file__).resolve().parents[1]
        subprocess.run(
            [sys.executable, str(backend / "tools/backup.py")],
            cwd=backend,
            env={**os.environ, "HIRED_DATABASE_URL": settings.database_url},
            check=True,
        )
    with engine.begin() as connection:
        for table, name, kind in missing:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


def get_session() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]
