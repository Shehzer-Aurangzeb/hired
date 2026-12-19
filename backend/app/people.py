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
from pathlib import Path

from fastapi import APIRouter, HTTPException
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from . import runs
from .db import SessionDep
from .oss import _message, folder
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
    (no_reply) 7 days after it. A stored follow_up_due wins over the computed date,
    except that an accept is due that day and nothing is due after the follow-up.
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
        # Due the day they accept, even if a later date was stored for the note.
        status, text, due = "accepted", "Accepted", min(p.accepted_on, p.follow_up_due or p.accepted_on)
    else:
        status, text, due = "sent", sent, p.sent_on + timedelta(FOLLOW_UP_DAYS)
    if p.follow_up_due and not longer:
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
    count as one field, so they are added only to a person with none."""
    return {k: v for k, v in incoming.items() if not _empty(v) and _empty(getattr(p, k))}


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
        "follow_up_due": _day(contact.get("follow_up_on")),
    }


def _new(contact: dict, k: str) -> Person:
    made = contact.get("created_at")
    return Person(name=contact["name"].strip(), key=k, channel=contact.get("channel", "linkedin"),
                  **({"created_at": datetime.fromisoformat(made).replace(tzinfo=None)} if made else {}))


def _unmigrated(session: Session) -> dict[str, dict]:
    """JSON contacts by name key. A person with one of these keys and no
    application yet is waiting for the migration: until then the log gives it
    only dates, and the targets nothing, so the JSON's own fields and messages
    land first. ponytail: goes with Application.outreach (docs/adr/0006)."""
    return {name_key(c.get("name", "")): c for a in session.exec(select(Application).where(Application.outreach != []))
            for c in a.outreach if name_key(c.get("name", ""))}


DATES = ("sent_on", "accepted_on", "replied_on", "follow_up_due")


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


LOG = "outreach/outreach-log.md"
TARGETS = ("outreach/targets-A.md", "outreach/targets-B.md")
ISO = re.compile(r"\d{4}-\d{2}-\d{2}")


def _iso(cell: str) -> date | None:
    """An ISO date cell; "n/a" and free text are None."""
    try:
        return date.fromisoformat(cell.strip())
    except ValueError:
        return None


def _due(cell: str, year: int) -> date | None:
    """The Follow-up cell: ISO as is, "7 Dec" in the log's year, else None."""
    try:
        return _iso(cell) or datetime.strptime(f"{cell.strip()} {year}", "%d %b %Y").date()
    except ValueError:
        return None


def _rows(text: str) -> dict[str, list[dict]]:
    """The tracker table's people by row number, as person fields. One row can
    name two people, split by ";". A blank line inside the table is skipped."""
    # ponytail: one year for the whole log; a log running into January needs a per-row year.
    year = int(m.group()[:4]) if (m := ISO.search(text)) else date.today().year
    header, found = None, {}
    for line in text.splitlines():
        if not line.strip():
            continue
        if not line.startswith("|"):
            if header:
                break
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if header is None:
            if cells[0] == "#" and "Person" in cells:
                header = cells
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        row = dict(zip(header, cells))
        notes = row.get("Notes", "")
        app = re.search(r"Hired id (\d+)", notes)
        shared = {
            "company": row.get("Company", ""), "notes": notes,
            "channel": "email" if row.get("Channel", "").lower().startswith("email") else "linkedin",
            "application_id": int(app.group(1)) if app else None,
            "sent_on": _iso(row.get("Sent", "")), "accepted_on": _iso(row.get("Accepted", "")),
            "replied_on": _iso(row.get("Replied", "")), "follow_up_due": _due(row.get("Follow-up", ""), year),
        }
        for part in row.get("Person", "").split(";"):
            title = re.search(r"\(([^)]*)\)", part)
            # A parenthetical holding an address isn't a title.
            title = title.group(1).strip() if title and "@" not in title.group(1) else ""
            name = " ".join(re.sub(r"\([^)]*\)", " ", part).split())
            if name:
                found.setdefault(row.get("#", ""), []).append({"name": name, "title": title, **shared})
    if header is None:
        raise ValueError('no "| # | ... | Person |" table')
    return found


KINDS = {"connection note": "connection_note", "message": "message", "email": "email", "follow-up": "follow_up"}


def _kind(label: str) -> str:
    """The kind whose word comes first in the label ("Direct message SENT ... Follow-up 19 Dec" is a message)."""
    at = {kind: i for word, kind in KINDS.items() if (i := label.lower().find(word)) >= 0}
    return min(at, key=at.get, default="message")


def _sections(text: str) -> dict[str, list[tuple[str, list[dict]]]]:
    """The blockquotes under each "### N." heading, by row number N ("2a" is
    row 2), with the heading. Each quote's kind and sent date come from the
    bullet before it that ends with ":", else from the heading."""
    found: dict[str, list[tuple[str, list[dict]]]] = {}
    number = heading = label = None
    quote: list[str] = []

    def flush():
        if quote and number:
            sent = re.search(r"sent (\d{4}-\d{2}-\d{2})", label or heading, re.I)
            found[number][-1][1].append({"kind": _kind(label or heading), "text": "\n".join(quote).strip(),
                                         "sent_at": sent.group(1) if sent else None, "from_them": False})
        quote.clear()

    for line in text.splitlines() + [""]:
        if line.startswith(">"):
            quote.append(line[1:].removeprefix(" ").rstrip())
            continue
        flush()
        if line.startswith("#"):
            section = re.match(r"### (\d+)\w*\.\s*(.*)", line)
            number, heading, label = (section.group(1), section.group(2), None) if section else (None, None, None)
            if number:
                found.setdefault(number, []).append((heading, []))
        elif line.startswith("- "):
            label = line if line.rstrip().endswith(":") else None
    return found


def read_log(session: Session, root: Path, errors: list[dict]) -> dict:
    """Upserts every person in the log's tracker table by name key, through fill.
    A log that can't be read changes nothing."""
    try:
        text = (root / LOG).read_text(encoding="utf-8")
        rows, sections = _rows(text), _sections(text)
    except (OSError, UnicodeDecodeError, ValueError) as error:
        errors.append({"file": LOG, "message": _message(error)})
        return {}
    found = {p.key: p for p in session.exec(select(Person))}
    apps = set(session.exec(select(Application.id)))
    contacts = _unmigrated(session)
    counts = {"people": 0, "created": 0, "changed": 0}
    for number, persons in rows.items():
        for fields in persons:
            k = name_key(fields["name"])
            p = found.get(k)
            if p is None:
                p = found[k] = _new(contacts[k], k) if k in contacts else Person(
                    name=fields["name"], key=k, channel=fields["channel"])
                counts["created"] += 1
            if fields["application_id"] not in apps:
                fields["application_id"] = None
            # A section's messages go to the row's person its heading names.
            fields["messages"] = [m for heading, messages in sections.get(number, [])
                                  if re.search(rf"\b{re.escape(k)}\b", name_key(heading)) for m in messages]
            if k in contacts and p.application_id is None:
                fields = {f: fields[f] for f in DATES}
            changes = fill(p, {f: v for f, v in fields.items() if f != "name"})
            for f, v in changes.items():
                setattr(p, f, v)
            if changes or p.id is None:
                counts["changed"] += p.id is not None
                session.add(p)
            counts["people"] += 1
    return counts


URL = re.compile(r"https?://[^\s,;)]+")


def _targets(text: str) -> list[dict]:
    """Each "## " section's primary: name, title, the links in its bullet and
    the bullets under it, and the backups' names."""
    found, block = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            block = False
        elif primary := re.match(r"- \*\*Primary: (.+?)\*\*(.*)", line):
            name, _, title = primary.group(1).partition(",")  # "Name, Title" or "Name** - Title. Source: ..."
            title = title or primary.group(2).removeprefix(" - ").split(". ")[0]
            found.append({"name": name.strip(), "title": title.strip(), "links": [], "backups": []})
            block = True
        elif line.startswith("- "):
            block = False
            if found and line.startswith("- Backup") and (backup := re.search(r"\*\*(.+?)\*\*", line)):
                found[-1]["backups"].append(backup.group(1).split(",")[0].strip())
        if block:
            found[-1]["links"] += [u.rstrip(".") for u in URL.findall(line)]
    return found


def read_targets(session: Session, root: Path, errors: list[dict]) -> int:
    """Adds each matched primary's research to their notes once (skipped when
    the notes hold its first link), and the title when empty. Creates nobody."""
    contacts = _unmigrated(session)
    found = {p.key: p for p in session.exec(select(Person)) if p.key not in contacts or p.application_id}
    added = 0
    for name in TARGETS:
        try:
            targets = _targets((root / name).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as error:
            errors.append({"file": name, "message": _message(error)})
            continue
        for t in targets:
            p = found.get(name_key(t["name"]))
            if p is None:
                continue
            research = " ".join(filter(None, (
                f"Research ({Path(name).name}):", t["title"] and f"{t['title']}.",
                t["links"] and f"Sources: {', '.join(t['links'])}.",
                t["backups"] and f"Backups: {', '.join(t['backups'])}.")))
            changes = fill(p, {"title": t["title"]})
            if (t["links"] or [research])[0] not in p.notes:
                changes["notes"] = f"{p.notes}\n\n{research}".strip()
                added += 1
            for f, v in changes.items():
                setattr(p, f, v)
            if changes:
                session.add(p)
    return added


def import_trackers(session: Session, root: Path) -> dict:
    """The one import entry point: the log, then the targets' research. Files
    are only read. Returns the counts and each file that failed."""
    with _import_lock:
        errors: list[dict] = []
        try:
            counts = read_log(session, root, errors)
            if counts:  # a log that can't be read changes nothing
                counts["research"] = read_targets(session, root, errors)
            session.commit()
        except Exception as error:  # never stops the app
            session.rollback()
            counts = {}
            errors.append({"file": "outreach import", "message": _message(error)})
        return {"counts": counts, "errors": errors}


# ponytail: global lock, as in the sibling importers; imports are rare and short.
# It orders imports only: a mail write racing an import can lose fill-only-empty
# on the same field. Re-check inside the commit if that ever shows up.
_import_lock = threading.Lock()


def import_safely(engine: Engine) -> None:
    """For startup and after an outreach run: a failure is logged, never raised."""
    try:
        with Session(engine) as session:
            result = import_trackers(session, folder())
        for error in result["errors"]:
            log.warning("Outreach import: %s: %s", error["file"], error["message"])
    except Exception as error:
        log.warning("Outreach import failed: %s", type(error).__name__)


runs.AFTER_RUN["outreach"] = import_safely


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
    # A stored due date beats the computed one (state) and the log import refills an empty
    # one, so the new date is stored, not cleared. state ignores it after the follow-up.
    p.follow_up_due = day + timedelta(FOLLOW_UP_DAYS)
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
    with _import_lock:  # as interviews: never interleave with an import's fill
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
