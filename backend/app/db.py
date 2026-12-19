"""Database engine, request session dependency, and SQLite pragmas."""

import functools
import os
import subprocess
import sys
from collections.abc import Callable, Generator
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
    # One backup per startup, taken before the first change: a second one in
    # the same second would overwrite it (tools/backup.py names by second).
    backup = functools.cache(lambda: _backup())
    _add_columns(backup)
    _watch_list_to_projects(backup)
    _seen_accepts_dropped(backup)


def _backup() -> None:
    """A file database is backed up with the same tool `hired backup` runs; a
    failure raises, so the change that called it doesn't happen."""
    if sqlite and not memory:
        backend = Path(__file__).resolve().parents[1]
        subprocess.run(
            [sys.executable, str(backend / "tools/backup.py")],
            cwd=backend,
            env={**os.environ, "HIRED_DATABASE_URL": settings.database_url},
            check=True,
        )


def _add_columns(backup: Callable[[], None]) -> None:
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
    backup()
    with engine.begin() as connection:
        for table, name, kind in missing:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


def _watch_list_to_projects(backup: Callable[[], None]) -> None:
    """
    The old oss_watch table becomes watched `suggested` OSS projects (a repo
    already a project gets its watched flag on and keeps the rest), then goes
    (docs/adr/0008). Backed up first; once the table is gone this does nothing.
    """
    if not inspect(engine).has_table("oss_watch"):
        return
    backup()
    with engine.begin() as connection:
        if not inspect(connection).has_table("oss_watch"):
            return  # the server or a CLI call starting alongside already did it
        connection.exec_driver_sql(
            "UPDATE oss_project SET watched = TRUE, updated_at = CURRENT_TIMESTAMP "
            "WHERE NOT watched AND repo IN (SELECT repo FROM oss_watch)"
        )
        connection.exec_driver_sql(
            "INSERT INTO oss_project (repo, status, watched, notes, added, updated_at) "
            "SELECT repo, 'suggested', TRUE, '', added, added FROM oss_watch "
            "WHERE repo NOT IN (SELECT repo FROM oss_project) ORDER BY id"
        )
        connection.exec_driver_sql("DROP TABLE IF EXISTS oss_watch")


def _seen_accepts_dropped(backup: Callable[[], None]) -> None:
    """
    SQLite can't widen a CHECK in place, so a seen table made before dropped
    roles (docs/adr/0009) is rebuilt: a new table, every row copied, then
    swapped in. Backed up first; once the CHECK has dropped this does nothing.
    """
    def old(connection) -> bool:
        sql = connection.exec_driver_sql("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'seen'").scalar()
        return bool(sql) and "'dropped'" not in sql

    if not sqlite:
        return
    with engine.connect() as connection:
        if not old(connection):
            return
    backup()
    with engine.connect() as connection:
        # pysqlite runs DDL outside any transaction, so open one by hand: the
        # swap is all or nothing, and a second startup waits here.
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        if not old(connection):
            return  # the server or a CLI call starting alongside already did it
        connection.exec_driver_sql("ALTER TABLE seen RENAME TO seen_old")
        tables.Seen.__table__.create(connection)
        columns = ", ".join(c.name for c in tables.Seen.__table__.columns)
        connection.exec_driver_sql(f"INSERT INTO seen ({columns}) SELECT {columns} FROM seen_old")
        connection.exec_driver_sql("DROP TABLE seen_old")
        connection.commit()


def get_session() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]
