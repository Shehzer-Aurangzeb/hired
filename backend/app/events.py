"""
Events: hackathons, meetups and volunteering leads, and /api/events. See issues/08-events/prd.md.

The hackathons and volunteer-search skills write the event table through
cli.py, keyed on the normalised name; the CLI and the page own every field.
The tracker import is gone (docs/adr/0008-switched-skills-end-their-import.md).
"""

import re
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException
from sqlmodel import Session, col, select

from .db import SessionDep
from .tables import Event, Lesson


def key(name: str) -> str:
    """"Agent Stack 48 (lablab)" -> "agent stack 48"."""
    return " ".join(re.sub(r"\([^)]*\)", " ", name).lower().split())


MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
RANGE = re.compile(r"([a-z]{3})[a-z]*\s+(\d{1,2})(?:\s*[–-]\s*(?:([a-z]{3})[a-z]*\s+)?(\d{1,2}))?")


def parse_dates(text: str) -> tuple[date | None, date | None, date | None]:
    """(start, end, deadline) from free text. Lenient: the first range only, with
    day ranges ("Jan 30–31"), cross-month ranges, times and the year at the end.
    "until X" sets only the deadline. Anything else is all None."""
    raw = re.sub(r"\([^)]*\)", " ", text).lower()
    first = raw.split(" or ")[0]
    # The year closes the range, so it belongs to the end; "or" options share one.
    years = [int(y) for y in re.findall(r"\b(\d{4})\b", first) or re.findall(r"\b(\d{4})\b", raw)]
    first = re.sub(r"\b\d{1,2}:\d{2}\b|\b\d{4}\b|,", " ", first)
    until = first.strip().startswith("until")
    found = RANGE.fullmatch(" ".join(first.replace("until", "").split()))
    if not years or not found or found[1] not in MONTHS or (found[3] and found[3] not in MONTHS):
        return None, None, None
    try:
        end = date(years[-1], MONTHS[found[3] or found[1]], int(found[4] or found[2]))
        start = date(years[-1], MONTHS[found[1]], int(found[2]))
        if len(years) > 1:  # "Dec 28, 2026 – Jan 3, 2027"
            start = start.replace(year=years[0])
        elif start > end:  # "Dec 28 – Jan 3, 2027": the start is the year before
            start = start.replace(year=start.year - 1)
    except ValueError:  # Feb 30
        return None, None, None
    return (None, None, end) if until else (start, end, None)


DAY = re.compile(r"\b(" + "|".join(MONTHS) + r")[a-z]*\.?\s+(\d{1,2})\b", re.I)


def _nearest(text: str, checked: date) -> date | None:
    """A "Dec 10" with no year: the year that puts it nearest the checked day.
    None when there's no such day (Feb 30)."""
    found = DAY.search(text)
    try:
        return found and min((date(y, MONTHS[found[1].lower()[:3]], int(found[2]))
                              for y in (checked.year - 1, checked.year, checked.year + 1)),
                             key=lambda d: abs(d - checked))
    except ValueError:
        return None


def event_dates(text: str, kind: str, today: date) -> dict:
    """start, end and deadline from a dates text: parse_dates, or for a meetup
    with no year, the year nearest today."""
    start, end, deadline = parse_dates(text)
    if kind == "meetup" and not (start or end or deadline):
        start = end = _nearest(text, today)
    return {"start": start, "end": end, "deadline": deadline}


router = APIRouter()


def _span(row: Event) -> str:
    """"1 day", "18 days", "deadline" (only a deadline), "" (no date)."""
    if row.start:
        days = ((row.end or row.start) - row.start).days + 1
        return f"{days} day{'s' if days > 1 else ''}"
    return "deadline" if row.deadline else ""


@router.get("/events")
def get_events(session: SessionDep) -> dict:
    """Upcoming events by month in date order, "No date yet" last. Hidden:
    can't-enter, dead, skipped and past (the end, else deadline, else start, before today)."""
    from . import today as queue  # here, not at the top, as oss.py does

    today = queue.local_day()
    shown = []
    for row in session.exec(select(Event).where(Event.kind != "volunteering")):
        last_day = row.end or row.deadline or row.start
        if row.status in HIDDEN or row.decision == "skipped" or (last_day and last_day < today):
            continue
        shown.append(row)
    shown.sort(key=lambda r: (r.start or r.deadline or date.max, r.name.lower()))
    months: list[dict] = []
    for row in shown:
        first = row.start or row.deadline
        name = first.strftime("%B %Y") if first else "No date yet"
        if not months or months[-1]["name"] != name:
            months.append({"name": name, "events": []})
        months[-1]["events"].append(_event(row))
    return {"months": months, "volunteering": _volunteering(session)}


def _volunteering(session: Session) -> str | None:
    """The header line: the committed lead, else how many leads were acted on;
    none without volunteering rows."""
    leads = session.exec(select(Event).where(Event.kind == "volunteering").order_by(Event.name)).all()
    if not leads:
        return None
    # ponytail: the first committed lead by name, if Shehzar ever commits two.
    if covered := next((r for r in leads if r.committed), None):
        return f"Volunteering is covered: {covered.name}, {_role(covered)}"
    n = sum(r.status == "acted" for r in leads)
    return f"Volunteering: {n} lead{'' if n == 1 else 's'} in progress"


def _role(row: Event) -> str:
    """The note's first sentence after the name: "Website Lead (remote, 2-5
    h/week, 4 months, …)". The note is the whole bullet, a paragraph long."""
    text = re.sub(r"^\([^)]*\)\s*", "", row.note)
    text = text.removeprefix(row.name).lstrip(" ,:")
    return re.split(r"\.\s", text, maxsplit=1)[0].strip() or row.note


NOTE = re.compile(r"^\s*-\s+(?:\*\*(.+?):\*\*\s*)?(.*)$")


def _about(details: str) -> list[dict]:
    """The notes' bullets as [{label, text}]: "- **What it is:** ..." gives
    label "What it is"; an unlabelled bullet has label "". Other lines are kept
    on the bullet above."""
    out: list[dict] = []
    for line in details.splitlines():
        if m := NOTE.match(line):
            out.append({"label": m[1] or "", "text": m[2].strip()})
        elif line.strip() and out:
            out[-1]["text"] += " " + line.strip()
    return out


def _event(row: Event) -> dict:
    """One event as the page shows it: the chip says joined when joined; about
    is the write-up's notes, split into labelled bullets; log is its event
    log, MD, whole."""
    first = row.start or row.deadline
    return {**row.model_dump(exclude={"details", "updated_at", "committed"}),
            "status": "joined" if row.decision == "joined" else row.status,
            "day": first.day if first else None, "span": _span(row), "about": _about(row.details)}


def find(session: Session, target: str) -> Event:
    """An event by id or by name (its key); a ValueError names a missing one."""
    target = target.strip()
    # ponytail: a digits-only name that is also another event's id finds that id first.
    row = session.get(Event, int(target)) if target.isdigit() and len(target) < 19 else None
    row = row or session.exec(select(Event).where(Event.key == key(target))).first()
    if row is None:
        raise ValueError(f"No event {target}. Add it with event add.")
    return row


def all_events(session: Session) -> list[Event]:
    """By id."""
    return list(session.exec(select(Event).order_by(Event.id)))


def lessons(session: Session) -> list[Lesson]:
    """Newest first."""
    return list(session.exec(select(Lesson).order_by(col(Lesson.day).desc(), col(Lesson.id).desc())))


# Statuses never shown on the page or in This week.
HIDDEN = ("cant_enter", "skipped", "dead")

ACTIONS = {"join": "joined", "skip": "skipped", "clear": None}
# The statuses the CLI accepts: the hackathon statuses, open/acted for leads,
# and dead for a lead or meetup that's past or not worth it.
STATUSES = ("suggested", "confirm date", "unconfirmed", "watching", "building", "submitted",
            "skipped", "cant_enter", "open", "acted", "dead")


def mark(row: Event, action: str) -> None:
    """The decisions: join, skip or clear an event on the page; commit or
    uncommit a volunteering lead. The caller commits."""
    lead = row.kind == "volunteering"
    if action in ("commit", "uncommit"):
        if not lead:
            raise ValueError(f"{row.name} is a {row.kind}; only volunteering leads are committed.")
        row.committed = action == "commit"
    elif lead:
        raise ValueError(f"{row.name} is a volunteering lead; commit or uncommit it instead.")
    else:
        row.decision = ACTIONS[action]


@router.post("/events/{event_id}/{action}")
def decide(event_id: int, action: Literal["join", "skip", "clear"], session: SessionDep) -> dict:
    """Join, Skip or clear an event on the page."""
    row = session.get(Event, event_id)
    if row is None or row.kind == "volunteering":
        raise HTTPException(404, "No such event.")
    mark(row, action)
    session.add(row)
    session.commit()
    session.refresh(row)
    return _event(row)
