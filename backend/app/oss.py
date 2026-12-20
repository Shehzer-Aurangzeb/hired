"""
Open source: picks, PRs and projects, and /api/oss. See issues/07-open-source/prd.md.

The oss skills write these tables through cli.py; the CLI and the page own
every field. The tracker import is gone (docs/adr/0008-switched-skills-end-their-import.md).
"""

import re
from datetime import date, timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException
from sqlmodel import Session, select

from . import runs
from .db import SessionDep
from .settings import get_settings
from .tables import PR_ENDED, OssPick, OssPr, OssProject, local, now, stamp


def folder() -> Path:
    return Path(get_settings().job_search_dir).expanduser()


def _bare(url: str) -> str:
    """A URL as match keys compare it: no query string, no trailing slash."""
    return url.split("?")[0].rstrip("/")


GITHUB_ITEM = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/(issues|pull)/(\d+)")


def github_item(url: str, kind: str) -> dict:
    """{url, repo, number} for a GitHub issue ("issues") or PR ("pull") URL, the
    URL bare (no #comment anchor either); anything else is a ValueError."""
    found = GITHUB_ITEM.fullmatch(_bare(url.strip().split("#")[0]))
    if not found or found[2] != kind:
        raise ValueError(f"Not a GitHub {'issue' if kind == 'issues' else 'pull request'} URL: {url}")
    return {"url": found[0], "repo": found[1], "number": int(found[3])}


class Refused(Exception):
    """A write Hired won't make. status is what the API answers with."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def check_open(row: OssPick | None) -> OssPick:
    """Start and Drop act only on picks not yet started or dropped."""
    if row is None:
        raise Refused("No such pick.", 404)
    if row.state != "picked":
        raise Refused(f"This pick is already {row.state}.")
    return row


def mark(row: OssPick | None, state: str) -> OssPick:
    """Start or drop an open pick: its state and that state's timestamp."""
    check_open(row)
    row.state = state
    setattr(row, f"{state}_at", now())
    return row


PICK_FIELDS = ("repo", "number", "title", "note", "minutes", "do_today")  # the skill's


def save_pick(session: Session, row: OssPick | None, item: dict) -> OssPick:
    """Upsert a pick's skill-written fields; its state is the page's and untouched."""
    row = row or OssPick(url=item["url"], repo=item["repo"], number=item["number"])
    for field in PICK_FIELDS:
        setattr(row, field, item[field])
    session.add(row)
    return row


def open_picks(session: Session) -> list[OssPick]:
    """Picks not started or dropped, by position."""
    return list(session.exec(select(OssPick).where(OssPick.state == "picked").order_by(OssPick.position, OssPick.id)))


def all_picks(session: Session) -> list[OssPick]:
    """Every pick: open by position, then started, then dropped."""
    rows = session.exec(select(OssPick).order_by(OssPick.position, OssPick.id)).all()
    return sorted(rows, key=lambda p: ("picked", "started", "dropped").index(p.state))


def all_prs(session: Session) -> list[OssPr]:
    """Every PR, oldest opened first; no opened date last."""
    rows = session.exec(select(OssPr)).all()
    return sorted(rows, key=lambda p: (p.opened is None, p.opened or date.min, p.id))


REPO = re.compile(r"github\.com/([^/\s]+/[^/\s]+)")


def _repo(url: str) -> str:
    found = REPO.search(url)
    return found[1] if found else ""


def _message(error: Exception) -> str:
    if isinstance(error, FileNotFoundError):
        return "not found"
    return str(error)[:200]


FIELDS = {"Problem": "problem", "Fix": "fix", "Tech": "tech", "Interview angle": "angle"}


def save_pr(session: Session, row: OssPr | None, item: dict) -> OssPr:
    """Upsert the PR fields item has. Merged and adapted are terminal: their
    state and ended date never change."""
    row = row or OssPr(url=item["url"], repo=_repo(item["url"]), number=item["number"])
    if row.state in PR_ENDED:
        item = {k: v for k, v in item.items() if k not in ("state", "ended")}
    for field in ("repo", "number", "issue", "title", "opened", "state", "ended", *FIELDS.values()):
        if field in item:
            setattr(row, field, item[field])
    session.add(row)
    return row


REPO_NAME = re.compile(r"[\w.-]+/[\w.-]+")


# OSS projects (GLOSSARY.md), written through cli.py oss-project.


def projects(session: Session) -> list[OssProject]:
    return list(session.exec(select(OssProject).order_by(OssProject.id)))


def project(session: Session, repo: str) -> OssProject:
    row = session.exec(select(OssProject).where(OssProject.repo == repo)).first()
    if row is None:
        raise Refused(f"No project {repo}. Add it first with oss-project add.", 404)
    return row


def add_project(session: Session, repo: str, **fields) -> OssProject:
    """A new project; refuses a repo not in owner/repo form or already there."""
    if not REPO_NAME.fullmatch(repo):
        raise ValueError(f"Give the repo as owner/repo, not {repo}.")
    if session.exec(select(OssProject).where(OssProject.repo == repo)).first():
        raise Refused(f"{repo} is already a project. Change it with oss-project set.")
    row = OssProject(repo=repo, **fields)
    session.add(row)
    return row


def set_project(session: Session, repo: str, **fields) -> OssProject:
    """Changes the fields given (status, watched, notes); notes are replaced."""
    row = project(session, repo)
    for name, value in fields.items():
        setattr(row, name, value)
    row.updated_at = now()
    session.add(row)
    return row


def note_project(session: Session, repo: str, text: str, day: date) -> OssProject:
    """Appends text under a `## <day>` heading, after the notes so far."""
    if not text.strip():
        raise ValueError("Nothing on stdin to note.")
    row = project(session, repo)
    entry = f"## {day.isoformat()}\n\n{text.strip()}"
    return set_project(session, repo, notes=f"{row.notes.rstrip()}\n\n{entry}" if row.notes.strip() else entry)


def _project(row: OssProject) -> dict:
    return {"repo": row.repo, "status": row.status, "watched": row.watched, "notes": row.notes}


router = APIRouter()
PING_DAYS = 21  # an open PR this old with no human review this recent is flagged


def _pr(row: OssPr) -> dict:
    return {**row.model_dump(exclude={"last_review"}), "last_review": stamp(row.last_review)}


def ping_since(row: OssPr, today: date) -> date | None:
    """The day an open PR became flagged: older than 21 days and no person
    reviewed it in the last 21. None while it isn't flagged (or has no opened
    date). The one 21-day rule: Waiting, Today's ping rows and the badge."""
    if row.state != "open" or not row.opened:
        return None
    start = max(row.opened, local(row.last_review).date() if row.last_review else row.opened)
    since = start + timedelta(days=PING_DAYS + 1)
    return since if since <= today else None


def needing_ping(session: Session, today: date) -> list[OssPr]:
    """Open PRs flagged today, oldest first."""
    prs = session.exec(select(OssPr).where(OssPr.state == "open").order_by(OssPr.opened, OssPr.id))
    return [p for p in prs if ping_since(p, today)]


def _waiting(row: OssPr, today: date) -> dict:
    """An open PR with its age in days (null with no opened date) and its 21-day flag."""
    age = (today - row.opened).days if row.opened else None
    return {**_pr(row), "age": age, "flagged": ping_since(row, today) is not None}


def _pick(row: OssPick) -> dict:
    return {**row.model_dump(exclude={"picked_at", "started_at", "dropped_at"}),
            "picked_at": stamp(row.picked_at), "started_at": stamp(row.started_at), "dropped_at": stamp(row.dropped_at)}


@router.get("/oss")
def get_oss(session: SessionDep) -> dict:
    """Open picks by position. Next is the first do-today one, else the first;
    picks are the others. Waiting: open PRs; shipped: merged and adapted (blocked
    and closed are kept, not listed)."""
    picks = open_picks(session)
    first = next((p for p in picks if p.do_today), picks[0] if picks else None)
    prs = session.exec(select(OssPr)).all()
    from . import today as queue  # here, not at the top: today.py imports this module

    today = queue.local_day()
    # Oldest first; no opened date sorts last. Shipped: newest ended first.
    waiting = sorted((p for p in prs if p.state == "open"), key=lambda p: (p.opened is None, p.opened or today, p.id))
    shipped = sorted((p for p in prs if p.state in PR_ENDED), key=lambda p: (p.ended or date.min, p.id), reverse=True)
    listed = projects(session)
    return {
        "header": {"picks": len(picks), "waiting": len(waiting),
                   "merged": sum(p.state == "merged" for p in shipped), "adapted": sum(p.state == "adapted" for p in shipped),
                   "watched": sum(p.watched for p in listed)},
        "next": _pick(first) if first else None,
        "picks": [_pick(p) for p in picks if p is not first],
        "waiting": [_waiting(p, today) for p in waiting],
        "shipped": [_pr(p) for p in shipped],
        "projects": [_project(p) for p in listed],
    }


def _open(session: Session, pick_id: int) -> OssPick:
    try:
        return check_open(session.get(OssPick, pick_id))
    except Refused as error:
        raise HTTPException(error.status, str(error))


@router.post("/oss/picks/{pick_id}/start", response_model=runs.RunOut)
def start_pick(pick_id: int, session: SessionDep):
    """Launches /oss-contribute <issue url>, then marks the pick started. A run
    that can't start (no skill, already running) leaves the pick as it was."""
    row = _open(session, pick_id)
    run = runs.launch(session, "oss-contribute", f"/oss-contribute {row.url}", row.url)
    session.add(mark(row, "started"))
    session.commit()
    return run


@router.post("/oss/check")
def check_github(session: SessionDep) -> dict:
    """Asks GitHub where every open pick and open PR stands; saves nothing
    (github.py). Off in demo mode, whose repos are invented."""
    from . import github

    if get_settings().demo:
        raise HTTPException(503, "GitHub checks are off in demo mode.")
    picks = [(p.id, p.repo, p.number) for p in open_picks(session)]
    prs = [(p.id, p.repo, p.number, p.url) for p in session.exec(select(OssPr).where(OssPr.state == "open"))]
    return github.check(picks, prs)


@router.post("/oss/picks/{pick_id}/drop")
def drop_pick(pick_id: int, session: SessionDep) -> dict:
    row = mark(_open(session, pick_id), "dropped")
    session.add(row)
    session.commit()
    session.refresh(row)
    return _pick(row)
