"""
Outreach people: the follow-up rule, fill-only-empty, the migration from
Application.outreach, and /api/people. See issues/12-outreach/prd.md and
docs/adr/0006-outreach-people-table-filled-from-many-writers.md.
"""

import logging
import re
import threading
import unicodedata
from collections.abc import Callable
from datetime import date, datetime, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from .db import SessionDep
from .tables import Application, Person

log = logging.getLogger(__name__)

FOLLOW_UP_DAYS = 7  # after a note or the longer message; also from the follow-up to the auto-stop


def name_key(name: str) -> str:
    """"  Renée  Laborde (CTO) " -> "renee laborde"."""
    folded = unicodedata.normalize("NFKD", re.sub(r"\([^)]*\)", " ", name).lower())
    return " ".join("".join(c for c in folded if not unicodedata.combining(c)).split())


def _days(n: int, what: str) -> str:
    return f"{n} day{'' if n == 1 else 's'} {what}"


def state(p: Person, today: date) -> dict:
    """A person's state on `today`, from their dates alone (GLOSSARY.md: Due, Stopped).

    Due 7 days after sent; on the accepted date until the longer message goes;
    7 days after the longer message; nothing after the follow-up, and stopped
    (no_reply) 7 days after it. A stored follow_up_due wins over the computed date
    (recording an accept clears it, see accept), but nothing is due after the follow-up.
    Replied, stopped and never-sent people are never due."""
    out = {"due": None, "is_due": False, "overdue": 0, "why_lead": "", "why_tail": "", "draft": None,
           "stopped_reason": p.stopped_reason}
    sent = "Email sent" if p.channel == "email" else "Note sent"
    longer = p.accepted_on is not None and p.messaged_on is None
    if p.stopped_on:
        return {**out, "status": "stopped",
                "status_text": "Stopped, no reply" if p.stopped_reason == "no_reply" else "Stopped"}
    if p.replied_on:
        return {**out, "status": "replied", "status_text": "Replied"}
    if not p.sent_on:
        return {**out, "status": "not_sent", "status_text": "Not sent"}
    if p.followed_up_on:
        # Nothing after the one follow-up, whatever due date is stored.
        if today >= p.followed_up_on + timedelta(FOLLOW_UP_DAYS):
            return {**out, "status": "stopped", "stopped_reason": "no_reply", "status_text": "Stopped, no reply"}
        return {**out, "status": "followed_up",
                "status_text": f"{'Accepted' if p.accepted_on else sent}, followed up"}
    if p.messaged_on:
        status, text, due = "messaged", "Longer message sent", p.messaged_on + timedelta(FOLLOW_UP_DAYS)
    elif longer:
        # Due the day they accept. A stored date here was picked after the accept.
        status, text, due = "accepted", "Accepted", p.accepted_on
    else:
        status, text, due = "sent", sent, p.sent_on + timedelta(FOLLOW_UP_DAYS)
    if p.follow_up_due:
        due = p.follow_up_due
    out.update(status=status, status_text=text, due=due)
    if due is None or due > today:
        return out
    overdue = (today - due).days
    if longer:
        ago = (today - p.accepted_on).days
        lead, tail, draft = ("Accepted today" if ago == 0 else f"Accepted {_days(ago, 'ago')}",
                             "send the longer message", "message")
    else:
        lead, tail, draft = ("Due today" if overdue == 0 else _days(overdue, "overdue"),
                             "one gentle follow-up", "follow-up")
    return {**out, "is_due": True, "overdue": overdue, "why_lead": lead, "why_tail": tail, "draft": draft}


def _empty(value) -> bool:
    return value is None or value == "" or value == []


def fill(p: Person, incoming: dict) -> dict:
    """The fields of `incoming` to set on `p`: only those empty on `p`. Messages
    count as one field, so they are added only to a person with none. The one
    field it empties: a new accept drops the due date stored for the note (accept)."""
    changes = {k: v for k, v in incoming.items() if not _empty(v) and _empty(getattr(p, k))}
    if "accepted_on" in changes and p.follow_up_due and p.messaged_on is None:
        changes["follow_up_due"] = None
    return changes


def accept(p: Person, day: date) -> None:
    """An accept marked by hand. The first one drops the due date stored for the
    note, so the longer message is due that day; a date picked later stays."""
    if p.accepted_on is None and p.messaged_on is None:
        p.follow_up_due = None
    p.accepted_on = day


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value[:10]) if value else None


def _contact(contact: dict, app: Application) -> dict:
    """A JSON contact (outreach.Contact) as person fields. The old status maps
    to dates: sent from the first note or email sent, the longer message and the
    follow-up from theirs, replied from their newest message; otherwise (accepted,
    stopped) the contact's created date, never before the first send."""
    status = contact.get("status", "drafted")
    messages = contact.get("messages") or []
    def sent(*kinds: str, exclude: bool = False) -> list[date]:
        return sorted(d for m in messages if m.get("sent_at") and not m.get("from_them")
                      and (m.get("kind") in kinds) != exclude and (d := _day(m["sent_at"])))

    mine = sent("follow_up", exclude=True)
    theirs = [d for m in messages if m.get("sent_at") and m.get("from_them") and (d := _day(m["sent_at"]))]
    created = _day(contact.get("created_at"))
    since = max(d for d in (created, mine[0] if mine else None) if d) if (created or mine) else None
    return {
        "company": app.company, "title": contact.get("title", ""), "channel": contact.get("channel", "linkedin"),
        "link": contact.get("link", ""), "application_id": app.id, "notes": contact.get("notes", ""),
        "messages": messages, "legacy_id": contact.get("id") or None,
        "sent_on": mine[0] if mine else (created if status != "drafted" else None),
        "accepted_on": since if status == "accepted" else None,
        "messaged_on": next(iter(sent("message")), None),
        "followed_up_on": (sent("follow_up") or [None])[-1],
        "replied_on": (max(theirs, default=None) or since) if status == "replied" else None,
        "stopped_on": since if status in ("closed", "no_reply") else None,
        "stopped_reason": {"closed": "by_hand", "no_reply": "no_reply"}.get(status),
        # An accepted contact's date was stored for the note, so it is dropped, as in accept.
        "follow_up_due": None if status == "accepted" else _day(contact.get("follow_up_on")),
    }


def _new(contact: dict, k: str) -> Person:
    made = contact.get("created_at")
    return Person(name=contact["name"].strip(), key=k, channel=contact.get("channel", "linkedin"),
                  **({"created_at": datetime.fromisoformat(made).replace(tzinfo=None)} if made else {}))


def migrate(session: Session) -> int:
    """Upserts every contact in Application.outreach by name key, through fill,
    so a rerun changes nothing. Application.outreach is only read. Returns how
    many people were created.

    Runs once: once any person carries a legacy id the copy is done, and the
    panel and cli.py own those people. A rerun would bring back a person
    deleted there, duplicate one renamed, and refill a field cleared. ponytail:
    goes with Application.outreach at the contract step (docs/adr/0006)."""
    if session.exec(select(Person.id).where(Person.legacy_id != None)).first():  # noqa: E711
        return 0
    found = {p.key: p for p in session.exec(select(Person))}
    created = 0
    for app in session.exec(select(Application).where(Application.outreach != [])):
        for contact in app.outreach:
            k = name_key(contact.get("name", ""))
            if not k:
                continue
            p = found.get(k)
            if p is None:
                p = found[k] = _new(contact, k)
                created += 1
            changes = fill(p, _contact(contact, app))
            if changes or p.id is None:
                for f, v in changes.items():
                    setattr(p, f, v)
                session.add(p)
    session.commit()
    return created


def migrate_safely(engine: Engine) -> None:
    """For startup: a failure is logged, never raised."""
    try:
        with Session(engine) as session:
            migrate(session)
    except Exception as error:
        log.warning("Outreach migration failed: %s", type(error).__name__)


# ponytail: global lock; orders the panel's writes and the Sent and Stop steps
# in this process only. cli.py and mail fill-only-empty can still race them on
# one field; re-check inside the commit if that ever shows up.
_lock = threading.Lock()


router = APIRouter()


STEPS = ("sent_on", "accepted_on", "messaged_on", "followed_up_on", "replied_on", "stopped_on")


def _card(p: Person, day: date, rejected: frozenset[int] | set[int] = frozenset()) -> dict:
    steps = {f: getattr(p, f) for f in STEPS}
    card = state(p, day)
    if card["status"] == "stopped" and p.application_id in rejected:
        card["status_text"] = "Stopped, application rejected"
    return {"id": p.id, "name": p.name, "company": p.company, "title": p.title, "channel": p.channel,
            "link": p.link, "application_id": p.application_id, "notes": p.notes, "messages": p.messages,
            "last_touch": max((d for d in steps.values() if d), default=None), "follow_up_due": p.follow_up_due,
            **steps, **card}


WAITING_ORDER = {"not_sent": 1, "replied": 2, "stopped": 3}  # in flight first


@router.get("/people")
def get_people(session: SessionDep) -> dict:
    """Header counts, Due now (most overdue first) and Waiting (in flight by due date, then not sent,
    replied, stopped)."""
    from . import today

    day = today.local_day()
    rows = list(session.exec(select(Person).order_by(Person.id)))
    rejected = set(session.exec(select(Application.id).where(Application.status == "rejected")))
    cards = [_card(p, day, rejected) for p in rows]
    return {
        "counts": {"people": len(rows), "accepted": sum(p.accepted_on is not None for p in rows),
                   "replied": sum(p.replied_on is not None for p in rows)},
        "due": sorted((c for c in cards if c["is_due"]), key=lambda c: -c["overdue"]),
        "waiting": sorted((c for c in cards if not c["is_due"]),
                          key=lambda c: (WAITING_ORDER.get(c["status"], 0), c["due"] or date.max)),
    }


def record_sent(p: Person, day: date) -> str:
    """Sent: the next step on `day`. The note if nothing was sent, else the longer
    message if accepted and not yet messaged, else the follow-up. Returns the field set.
    Refused (ValueError) once nothing is left to send: stopped, replied or followed up."""
    if p.stopped_on or p.replied_on or p.followed_up_on:
        raise ValueError(f"{p.name} has nothing left to send.")
    step = ("sent_on" if p.sent_on is None else
            "messaged_on" if p.accepted_on and p.messaged_on is None else "followed_up_on")
    setattr(p, step, day)
    # A stored due date beats the computed one (state), so the new date is stored, not cleared. state ignores it after the follow-up.
    # Except a note recorded after its accept: the longer message is due already.
    p.follow_up_due = None if step == "sent_on" and p.accepted_on else day + timedelta(FOLLOW_UP_DAYS)
    return step


def stop_rejected(session: Session, day: date) -> int:
    """Stops everyone on a rejected application who hasn't replied or been stopped,
    so nobody is chased for a role that is gone. Recorded as by_hand: the page says
    "application rejected" from the application's status (_card). Not committed.
    Run when an application is marked rejected and at startup, for people linked later."""
    rows = session.exec(select(Person).join(Application, Person.application_id == Application.id).where(
        Application.status == "rejected", Person.stopped_on.is_(None), Person.replied_on.is_(None)))
    stopped = 0
    for p in rows:
        p.stopped_on, p.stopped_reason = day, "by_hand"
        session.add(p)
        stopped += 1
    return stopped


def stop_rejected_safely(engine: Engine) -> None:
    from . import today

    try:
        with Session(engine) as session:
            stop_rejected(session, today.local_day())
            session.commit()
    except Exception as error:
        log.warning("Stopping people on rejected applications failed: %s", type(error).__name__)


def record_stop(p: Person, day: date) -> None:
    if p.stopped_on:
        raise ValueError(f"{p.name} is already stopped.")
    p.stopped_on, p.stopped_reason = day, "by_hand"


def remind(p: Person, on: date, day: date) -> None:
    """Hides the person from Today and Due until `on` (state and today.outreach read it)."""
    if on <= day:
        raise ValueError("Pick a day after today.")
    p.follow_up_due = on


Step = Callable[[Person, date], object]


def apply_step(session: Session, person_id: int, step: Step, day: date) -> Person | None:
    """Runs `step` on the person and commits; None when there is no such person.
    The step's ValueError (nothing left to do) passes through. For the routes and cli.py."""
    p = session.get(Person, person_id)
    if p is None:
        return None
    step(p, day)
    session.add(p)
    session.commit()
    return p


def _step(session: Session, person_id: int, step: Step) -> dict:
    from . import today

    day = today.local_day()
    with _lock:
        try:
            p = apply_step(session, person_id, step, day)
        except ValueError as error:
            raise HTTPException(409, str(error))
    if p is None:
        raise HTTPException(404, f"No person {person_id}.")
    return _card(p, day)


@router.post("/people/{person_id}/sent")
def post_sent(person_id: int, session: SessionDep) -> dict:
    """Records the next step today and returns the person's card."""
    return _step(session, person_id, record_sent)


@router.post("/people/{person_id}/stop")
def post_stop(person_id: int, session: SessionDep) -> dict:
    """Stops the person by hand today and returns the card."""
    return _step(session, person_id, record_stop)


class RemindIn(BaseModel):
    on: date


@router.post("/people/{person_id}/remind")
def post_remind(person_id: int, body: RemindIn, session: SessionDep) -> dict:
    """Remind me on a date: the person is not due before it. Returns the card."""
    return _step(session, person_id, lambda p, day: remind(p, body.on, day))
