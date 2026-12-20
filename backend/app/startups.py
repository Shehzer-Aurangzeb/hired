"""
Startups, boards and /api/jobs/startups. See issues/10-startups-boards/prd.md.

The startup scout adds startups and `looked` rows through cli.py; Hired no
longer reads the scout files or the source registry (docs/adr/0008). Looked at
hides nothing; a `skipped` company never comes back.
"""

import re
import threading
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlmodel import Session, select

from . import runs
from .db import SessionDep
from .jobs import OptText, Text, company_key, has_host
from .tables import BOARD_STATUSES, Application, Board, Person, Startup, StartupSeen, local, now, stamp

# One lock around each check-then-write, as in jobs.py.
_lock = threading.Lock()

URL = re.compile(r"https?://[^\s)]+")


def seen_reason(session: Session, company: str) -> str | None:
    """Why the scout must not add this company, or None: skipped, then looked at,
    then already in Outreach (a Person at it), then already applied to, then
    already a startup, so check-startup-seen and add-startup agree."""
    key = company_key(company)
    rows = session.exec(select(StartupSeen).where(StartupSeen.company_key == key)).all()
    for kind, label in (("skipped", "skipped"), ("looked", "looked at")):
        if row := next((r for r in rows if r.kind == kind), None):
            return f"{label}: {row.company}"
    # ponytail: scans every Person with a company, add a company_key column if Outreach grows large
    for name, person_company in session.exec(select(Person.name, Person.company).where(Person.company != "")):
        if key and company_key(person_company) == key:  # an empty key would match every keyless company
            return f"already in Outreach: {name}"
    # ponytail: same full scan as Outreach above, fine at a few hundred applications
    for applied_company, role in session.exec(select(Application.company, Application.role)):
        if key and company_key(applied_company) == key:
            return f"already applied: {applied_company} ({role})"
    if existing := session.exec(select(Startup).where(Startup.company_key == key)).first():
        return f"already a startup (#{existing.id}): {existing.name}"
    return None


def mark_looked(session: Session, names: list[str]) -> int:
    """Records each company the scout considered as looked at (cli.py
    startup-looked); a key already looked at, or repeated, is skipped. Returns
    how many were added. Looked at hides no startup (docs/adr/0004)."""
    with _lock:
        seen = set(session.exec(select(StartupSeen.company_key).where(StartupSeen.kind == "looked")))
        added = 0
        for name in filter(None, map(str.strip, names)):
            if (key := company_key(name)) and key not in seen:  # an empty key would block every keyless name
                seen.add(key)
                session.add(StartupSeen(company_key=key, company=name, kind="looked"))
                added += 1
        session.commit()
        return added


def skip(session: Session, startup_id: int) -> bool:
    """Records a skipped startup and deletes it; False when it is already gone.
    Inside the lock, so an add-startup never re-adds it."""
    with _lock:
        if (startup := session.get(Startup, startup_id)) is None:
            return False
        if session.exec(select(StartupSeen).where(StartupSeen.kind == "skipped",
                                                  StartupSeen.company_key == startup.company_key)).first() is None:
            session.add(StartupSeen(company_key=startup.company_key, company=startup.name, kind="skipped"))
        session.delete(startup)
        session.commit()
        return True


class StartupIn(BaseModel):
    """A startup from the startup scout (cli.py add-startup). An unknown field is refused."""
    model_config = ConfigDict(extra="forbid")

    name: Text
    what: Text
    rank: int
    city: OptText = None
    team_size: OptText = None
    raised: OptText = None
    fit: OptText = None
    contribution: OptText = None
    person: OptText = None
    jobs_page: OptText = None
    open_source: OptText = None
    found: date = Field(default_factory=date.today)


def add_startup(session: Session, startup: StartupIn) -> int:
    """Adds a startup unless its company is seen or already a startup (raises
    ValueError with the reason). Returns the new startup id."""
    key = company_key(startup.name)
    with _lock:
        if reason := seen_reason(session, startup.name):
            raise ValueError(reason)
        link = URL.search(startup.raised) if startup.raised else None
        row = Startup(company_key=key, raised_link=link and link.group(0), **startup.model_dump())
        session.add(row)
        session.commit()
        return row.id


def open_count(session: Session) -> int:
    """Startups not reached out (skipped ones are deleted): the badge and the Today row."""
    return session.exec(select(func.count()).select_from(Startup).where(Startup.reached_out_at.is_(None))).one()


router = APIRouter()


@router.get("/jobs/startups")
def get_startups(session: SessionDep) -> dict:
    """Open startups, newest round first then rank; then reached out, newest first."""
    rows = list(session.exec(select(Startup)))
    open_ = sorted((s for s in rows if not s.reached_out_at), key=lambda s: (-s.found.toordinal(), s.rank))
    reached = sorted((s for s in rows if s.reached_out_at), key=lambda s: s.reached_out_at, reverse=True)
    run = runs.last_done(session, "startup-scout")
    return {"header": {"open": len(open_), "reached_out": len(reached), "last_scout": run and local(run).date()},
            "startups": [s.model_dump(exclude={"created_at", "company_key"}) | {"reached_out_at": stamp(s.reached_out_at)}
                         for s in open_ + reached]}


@router.get("/jobs/boards")
def get_boards(session: SessionDep) -> list[dict]:
    """Every board, enabled first, then by name."""
    rows = sorted(session.exec(select(Board)), key=lambda b: (not b.enabled, b.name.lower()))
    return [b.model_dump(exclude={"created_at"}) for b in rows]


def _http_url(url: str | None) -> str | None:
    if url is not None and not re.fullmatch(r"https?://\S+", url):
        raise ValueError("the url must start with http:// or https://")
    return url and has_host(url)


BoardUrl = Annotated[OptText, AfterValidator(_http_url)]  # blank is no URL (None)


class BoardIn(BaseModel):
    """A new board from the Boards tab. An unknown field is refused."""
    model_config = ConfigDict(extra="forbid")

    name: Text
    url: BoardUrl = None
    notes: str = ""


class BoardPatch(BaseModel):
    """Only the fields sent change; a null notes, status or enabled is a 422. The
    name is fixed after adding: the job-search skill names boards in
    board-searched and board set."""
    model_config = ConfigDict(extra="forbid")

    url: BoardUrl = None
    notes: str = None  # pyright: ignore[reportAssignmentType]
    status: Literal[BOARD_STATUSES] = None  # pyright: ignore[reportInvalidTypeForm, reportAssignmentType]
    enabled: bool = None  # pyright: ignore[reportAssignmentType]


def _save_board(session: Session, board: Board) -> dict:
    """Saves under the lock, so two adds in one process can't both take one
    name (a CLI add racing the server's isn't covered). A name another board
    has, ignoring case, is a 422."""
    with _lock:
        with session.no_autoflush:  # a patched name isn't flushed before the check
            taken = session.exec(select(Board).where(
                Board.id != board.id, func.lower(Board.name) == board.name.lower())).first()
        if taken:
            raise HTTPException(422, f"There is already a board named {taken.name}.")
        session.add(board)
        session.commit()
        session.refresh(board)
        return board.model_dump(exclude={"created_at"})


@router.post("/jobs/boards")
def add_board(body: BoardIn, session: SessionDep) -> dict:
    """A board added in Hired starts in use and enabled."""
    return _save_board(session, Board(**body.model_dump(), status="use", enabled=True))


def _patch(session: Session, board: Board, body: BoardPatch) -> dict:
    for field in body.model_fields_set:
        setattr(board, field, getattr(body, field))
    return _save_board(session, board)


@router.patch("/jobs/boards/{board_id}")
def patch_board(board_id: int, body: BoardPatch, session: SessionDep) -> dict:
    """Edits URL, notes, status and enabled. There is no delete: disable instead."""
    if (board := session.get(Board, board_id)) is None:
        raise HTTPException(404, "No such board.")
    return _patch(session, board, body)


def board_named(session: Session, name: str) -> Board | None:
    """The board with this name, ignoring case as uniqueness does."""
    return session.exec(select(Board).where(func.lower(Board.name) == name.strip().lower())).first()


def board_set(session: Session, name: str, body: BoardPatch) -> dict | None:
    """cli.py board set: patch_board by name; None when there is no such board."""
    return None if (board := board_named(session, name)) is None else _patch(session, board, body)


def board_searched(session: Session, name: str, day: date) -> Board | None:
    """Stamps last searched on the board with this name; None when there is none."""
    if (board := board_named(session, name)) is None:
        return None
    board.last_searched = day
    session.add(board)
    session.commit()
    session.refresh(board)
    return board


@router.post("/jobs/startups/{startup_id}/skip")
def skip_startup(startup_id: int, session: SessionDep) -> dict:
    """Skip: the startup goes and its company never comes back. Returns the id removed."""
    if not skip(session, startup_id):
        raise HTTPException(404, "No such startup.")
    return {"removed": [startup_id]}


def _reach_out(session: Session, startup_id: int, at: datetime | None) -> dict:
    """Inside the lock, as skip is, so a concurrent skip gives a 404, not a 500."""
    with _lock:
        if (startup := session.get(Startup, startup_id)) is None:
            raise HTTPException(404, "No such startup.")
        # A repeat Reach out keeps the first stamp, so a stale tab can't reorder the group.
        startup.reached_out_at = at and (startup.reached_out_at or at)
        session.add(startup)
        session.commit()
        return {"id": startup_id, "reached_out_at": stamp(startup.reached_out_at)}


@router.post("/jobs/startups/{startup_id}/reach-out")
def reach_out(startup_id: int, session: SessionDep) -> dict:
    """Reach out: stamps reached_out_at."""
    return _reach_out(session, startup_id, now())


@router.delete("/jobs/startups/{startup_id}/reach-out")
def undo_reach_out(startup_id: int, session: SessionDep) -> dict:
    """Undo: the startup is open again."""
    return _reach_out(session, startup_id, None)
