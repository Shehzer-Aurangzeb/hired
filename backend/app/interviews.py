"""
Interviews: the interview tracker import and /api/interviews. See issues/11-interviews/prd.md.

The import copies interview/tracker.md (read only, never written) into the
interview_process table, keyed on the normalised company, writing only the
fields the tracker owns (docs/adr/0002, "Interview processes").
"""

import logging
import re
import threading
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from . import mail, runs
from .db import SessionDep
from .oss import _message, folder
from .tables import (Application, AnswerSheet, AskedQuestion, InterviewPlatform, InterviewProcess, Mail, PrepItem,
                     Story, now, stamp)

log = logging.getLogger(__name__)

TRACKER = "interview/tracker.md"
# The last import in this process, for GET /api/interviews.
last: dict = {"imported_at": None, "errors": [], "notes": []}


def key(company: str) -> str:
    """"Pivot Operations (Canada) Inc." -> "pivot operations inc"."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"\([^)]*\)", " ", company).lower()).split())


ISO = re.compile(r"\d{4}-\d{2}-\d{2}")


def _closed(stage: str, next_text: str) -> str | None:
    """The reason, when the Stage starts REJECTED or WITHDRAWN or Next starts
    "Closed": the Stage without its dates, up to the first period or
    parenthesis, its leading keyword lower-cased."""
    if not re.match(r"(REJECTED|WITHDRAWN)\b", stage) and not next_text.startswith("Closed"):
        return None
    reason = " ".join(ISO.sub(" ", re.split(r"[.(]", stage, maxsplit=1)[0]).split())
    first, _, rest = reason.partition(" ")
    return " ".join((first.lower(), rest)).strip() or "closed"


def _first_date(text: str) -> date | None:
    for found in ISO.findall(text):
        try:
            return date.fromisoformat(found)
        except ValueError:  # 2026-02-30
            continue
    return None


def _tracker(text: str) -> list[dict]:
    """Rows of the table whose header starts "| Company |"."""
    items, inside = [], False
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not line.startswith("|"):
            if inside:
                break
            continue
        if cells[0] == "Company":
            inside = True
        elif inside and len(cells) >= 4 and not set(cells[0]) <= set("-: "):
            company, role, stage, next_text = cells[:4]
            items.append({"company": company, "role": role, "stage_text": stage, "next_text": next_text})
    if not inside:
        raise ValueError('no "| Company |" table')
    return items


def _application(k: str, apps: list[Application]) -> Application | None:
    """The newest application whose normalised company equals the key, starts
    with it, or is its start ("Pivot" <-> "Pivot Operations"), on word boundaries."""
    # ponytail: loose on purpose (prd); the import reports each process it couldn't link.
    found = [a for a in apps if (ak := key(a.company)) and (ak == k or ak.startswith(k + " ") or k.startswith(ak + " "))]
    return max(found, key=lambda a: (a.created_at, a.id), default=None)


def _owned(session: Session, row: InterviewProcess) -> bool:
    """Has Hired-owned data: stages, a date or "time pending", prep items, or logged questions."""
    return bool(row.stages or row.next_date or row.next_label != "not booked" or session.exec(
        select(PrepItem.id).where(PrepItem.process_id == row.id)).first() or session.exec(
        select(AskedQuestion.id).where(AskedQuestion.process_id == row.id, AskedQuestion.logged)).first())


def read_tracker(session: Session, root: Path, errors: list[dict], notes: list[str]) -> dict:
    """Upserts every tracker row. A process the tracker no longer lists is
    deleted with its sheet and questions, unless it has Hired-owned data.
    A tracker that can't be read changes nothing."""
    from . import today  # here, not at the top, as events.py does

    try:
        items = {key(i["company"]): i for i in _tracker((root / TRACKER).read_text(encoding="utf-8"))}
    except (OSError, UnicodeDecodeError, ValueError) as error:
        errors.append({"file": TRACKER, "message": _message(error)})
        return {}
    rows = {r.key: r for r in session.exec(select(InterviewProcess))}
    kept = 0
    for k, row in rows.items():
        if k in items:
            continue
        if _owned(session, row):
            notes.append(f"{row.company} is gone from the tracker but has Hired data, so it stays.")
            kept += 1
            continue
        # The test and sqlite engines may lack PRAGMA foreign_keys, so no cascade is relied on.
        for child in (AnswerSheet, AskedQuestion):
            for c in session.exec(select(child).where(child.process_id == row.id)):
                session.delete(c)
        session.delete(row)
    apps = list(session.exec(select(Application)))
    day = today.local_day()
    closed = 0
    for k, item in items.items():
        row = rows.get(k) or InterviewProcess(key=k, company=item["company"])
        app = _application(k, apps)
        reason = _closed(item["stage_text"], item["next_text"])
        fields = {
            "company": item["company"], "stage_text": item["stage_text"], "next_text": item["next_text"],
            "role": app.role if app else item["role"], "application_id": app.id if app else None,
            "closed_on": (_first_date(item["stage_text"]) or row.closed_on or day) if reason else None,
            "closed_reason": reason,
        }
        if row.id is None or any(getattr(row, f) != v for f, v in fields.items()):
            for f, v in fields.items():
                setattr(row, f, v)
            row.updated_at = now()  # only on a real change, so a rerun writes nothing
            session.add(row)
        closed += reason is not None
        if not app:
            notes.append(f"{item['company']} has no application.")
    notes.sort()
    return {"processes": len(items) + kept,
            "active": len(items) - closed, "closed": closed}


def _read(root: Path, name: str, errors: list[dict]) -> str | None:
    """The file's text; "" when it's missing (nothing to import), None when
    it can't be read (reported, and its rows are kept)."""
    try:
        return (root / name).read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError) as error:
        errors.append({"file": name, "message": _message(error)})
        return None


def _sections(text: str) -> list[tuple[str, str]]:
    """(heading, body) per "## " section; the text before the first is dropped.
    The body loses its surrounding blank lines and trailing "---" separators."""
    found = []
    for part in re.split(r"^## ", text, flags=re.M)[1:]:
        heading, _, body = part.partition("\n")
        lines = body.splitlines()
        while lines and lines[-1].strip() in ("", "---"):
            lines.pop()
        found.append((heading.strip(), "\n".join(lines).strip("\n")))
    return found


def _sync(session: Session, table, by: str, items: dict[str, dict]) -> int:
    """Makes the table's rows match items (keyed on column `by`): adds,
    overwrites what changed, deletes the rest. A rerun writes nothing."""
    rows = {getattr(r, by): r for r in session.exec(select(table))}
    for k, row in rows.items():
        if k not in items:
            session.delete(row)
    for k, fields in items.items():
        row = rows.get(k) or table(**{by: k})
        if row.id is None or any(getattr(row, f) != v for f, v in fields.items()):
            for f, v in fields.items():
                setattr(row, f, v)
            session.add(row)
    return len(items)


def _letters(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _process_files(session: Session, root: Path, suffix: str, what: str, errors: list[dict]):
    """Yields (process id, file name, text or None when unreadable) for each
    interview/<slug><suffix>, matched to the process whose key equals the slug,
    both with everything but letters and digits removed. A file that matches no
    process, or a second file for one process, is reported and skipped."""
    processes = {_letters(p.key): p.id for p in session.exec(select(InterviewProcess))}
    taken = set()
    for path in sorted((root / "interview").glob(f"*{suffix}")):
        name = f"interview/{path.name}"
        pid = processes.get(_letters(path.name.removesuffix(suffix)))
        if pid is None:
            errors.append({"file": name, "message": f"No interview process matches this {what}."})
        elif pid in taken:
            errors.append({"file": name, "message": f"Another {what} already belongs to this process."})
        else:
            taken.add(pid)
            yield pid, path.name, _read(root, name, errors)


def read_sheets(session: Session, root: Path, errors: list[dict]) -> int:
    """interview/<slug>-answers.md, one per process. One that can't be read keeps its row."""
    items, keep = {}, set()
    for pid, file, text in _process_files(session, root, "-answers.md", "answer sheet", errors):
        if text is None:
            keep.add(file)
        else:
            items[file] = {"process_id": pid, "text": text}
    rows = {r.file: r for r in session.exec(select(AnswerSheet).where(col(AnswerSheet.file).in_(keep)))}
    _sync(session, AnswerSheet, "file", items | {f: {"process_id": r.process_id, "text": r.text} for f, r in rows.items()})
    return len(items)


def read_asked(session: Session, root: Path, errors: list[dict]) -> int:
    """interview/<slug>-asked-questions.md, one per process: each
    "### " heading is a question, the text under it (to the next heading) its
    answer, and asked_on the first date in the intro. The files own the imported
    rows; a logged question is never touched, even when a file repeats it."""
    found: dict[tuple[int, str], dict] = {}
    unread: set[int] = set()  # processes whose file couldn't be read keep their rows
    for pid, _, text in _process_files(session, root, "-asked-questions.md", "asked-questions file", errors):
        if text is None:
            unread.add(pid)
            continue
        intro, *parts = re.split(r"^### ", text, flags=re.M)
        day = _first_date(intro)
        for part in parts:
            question, _, body = part.partition("\n")
            answer = re.split(r"^#{1,6} ", body, maxsplit=1, flags=re.M)[0].strip()
            if question.strip():
                found.setdefault((pid, question.strip()), {"answer": answer, "asked_on": day})
    imported = len(found)
    for row in session.exec(select(AskedQuestion)):
        fields = found.pop((row.process_id, row.question), None)
        if row.logged or row.process_id in unread:
            continue
        if fields is None:
            session.delete(row)
        elif any(getattr(row, f) != v for f, v in fields.items()):
            for f, v in fields.items():
                setattr(row, f, v)
            session.add(row)
    for (pid, question), fields in found.items():
        session.add(AskedQuestion(process_id=pid, question=question, **fields))
    return imported


STORIES = "interview/story-bank.md"
PLATFORMS = ("interview-platforms.md", "interview/interview-platforms.md")


def _keyed(found: list[tuple[str, str]], file: str, errors: list[dict], fields) -> dict[str, dict]:
    """Sections by key(heading); a repeated key is reported and the first kept."""
    items: dict[str, dict] = {}
    for i, (heading, body) in enumerate(found):
        k, row = fields(heading, body, i)
        if k in items:
            errors.append({"file": file, "message": f'"{heading}" repeats an earlier section and was skipped.'})
        else:
            items[k] = row
    return items


def _count(session: Session, table) -> int:
    return len(session.exec(select(table.id)).all())


def read_stories(session: Session, root: Path, errors: list[dict]) -> int:
    """The story bank's "## " sections after its first "---" line (the intro).
    With no such line there is no intro to skip."""
    text = _read(root, STORIES, errors)
    if text is None:
        return _count(session, Story)
    text = re.split(r"^---[ \t]*\r?$", text, maxsplit=1, flags=re.M)[-1]
    items = _keyed(_sections(text), STORIES, errors,
                   lambda t, b, i: (key(t), {"title": t, "body": b, "position": i}))
    return _sync(session, Story, "key", items)


def read_platforms(session: Session, root: Path, errors: list[dict]) -> int:
    """Both platform files' "## " sections, keyed by the name before its "("."""
    texts = [_read(root, name, errors) for name in PLATFORMS]
    if None in texts:
        return _count(session, InterviewPlatform)
    found = [s for text in texts for s in _sections(text)]

    def fields(heading: str, body: str, i: int):
        name = heading.split("(")[0].strip()
        return key(name), {"name": name, "body": body, "position": i}

    items = _keyed(found, " and ".join(PLATFORMS), errors, fields)
    return _sync(session, InterviewPlatform, "key", items)


def import_trackers(session: Session, root: Path) -> dict:
    """The one import entry point. Returns the counts, each file that failed,
    and notes: the processes with no application, and the ones kept."""
    with _import_lock:
        errors: list[dict] = []
        notes: list[str] = []
        try:
            counts = read_tracker(session, root, errors, notes)
            session.flush()  # new processes get ids for their sheets
            mail.link_processes(session)  # a new or relinked process gets its mail now, a deleted one lets go
            # A missing interview folder means a wrong or unmounted Job Search
            # path (the tracker error says so), not deleted files: keep the rows.
            if (root / "interview").is_dir():
                counts.update(sheets=read_sheets(session, root, errors), stories=read_stories(session, root, errors),
                              platforms=read_platforms(session, root, errors), asked=read_asked(session, root, errors))
            session.commit()
        except Exception as error:  # never stops the app
            session.rollback()
            counts = {}
            errors.append({"file": TRACKER, "message": _message(error)})
        last.update(imported_at=now(), errors=errors, notes=notes)
        return {"counts": counts, "errors": errors, "notes": notes}


# ponytail: global lock, as in events.py; imports are rare and short.
_import_lock = threading.Lock()


def import_safely(engine: Engine) -> None:
    """For startup and after an interview-prep run: a failure is logged, never raised."""
    try:
        with Session(engine) as session:
            result = import_trackers(session, folder())
        for error in result["errors"]:
            log.warning("Interviews import: %s: %s", error["file"], error["message"])
    except Exception as error:
        log.warning("Interviews import failed: %s", type(error).__name__)


runs.AFTER_RUN["interview-prep"] = import_safely


router = APIRouter()


HOT_DAYS = 2  # the chip here and the Today PREP row turn hot together


def _chip(row: InterviewProcess, day: date) -> tuple[str, bool]:
    """(text, hot): "today", "tomorrow", "in N days" within a week, else "Jan 4";
    the label when there's no date. Hot at 2 days or less."""
    if row.next_date is None:
        return row.next_label, False
    days = (row.next_date - day).days
    text = ("today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days" if 1 < days < 7
            else f"{row.next_date:%b} {row.next_date.day}")
    return text, 0 <= days <= HOT_DAYS


def _stage(row: InterviewProcess) -> str:
    """The current stage's label, else the tracker's stage text."""
    if row.current is not None and 0 <= row.current < len(row.stages):
        return row.stages[row.current]
    return row.stage_text


def _card(row: InterviewProcess, day: date) -> dict:
    chip, hot = _chip(row, day)
    return {"id": row.id, "company": row.company, "role": row.role, "stage": _stage(row),
            "chip": chip, "hot": hot, "closed_reason": row.closed_reason,
            "closed_on": row.closed_on.isoformat() if row.closed_on else None}


@router.get("/interviews")
def get_interviews(session: SessionDep) -> dict:
    """Header counts, active processes soonest first (undated after), closed newest first."""
    from . import today

    day = today.local_day()
    all_rows = list(session.exec(select(InterviewProcess)))
    active = sorted((r for r in all_rows if r.closed_reason is None),
                    key=lambda r: (r.next_date or date.max, r.company.lower()))
    closed = sorted((r for r in all_rows if r.closed_reason is not None),
                    key=lambda r: r.closed_on or date.min, reverse=True)
    return {
        "counts": {"active": len(active), "volunteer": sum("volunteer" in r.role.lower() for r in active),
                   "closed_this_month": sum(r.closed_on is not None and (r.closed_on.year, r.closed_on.month)
                                            == (day.year, day.month) for r in closed)},
        "active": [_card(r, day) for r in active], "closed": [_card(r, day) for r in closed],
        "imported_at": stamp(last["imported_at"]), "errors": last["errors"], "notes": last["notes"],
    }


# Before /interviews/{process_id}, which would otherwise capture these paths.
@router.get("/interviews/stories")
def get_stories(session: SessionDep) -> list[dict]:
    return [{"title": s.title, "body": s.body} for s in session.exec(select(Story).order_by(Story.position))]


@router.get("/interviews/platforms")
def get_platforms(session: SessionDep) -> list[dict]:
    return [{"name": p.name, "body": p.body}
            for p in session.exec(select(InterviewPlatform).order_by(InterviewPlatform.position))]


@router.get("/interviews/{process_id}/sheet")
def get_sheet(process_id: int, session: SessionDep) -> dict:
    sheet = session.exec(select(AnswerSheet).where(AnswerSheet.process_id == _process(session, process_id).id)).first()
    if sheet is None:
        raise HTTPException(404, "No answer sheet yet.")
    return {"file": sheet.file, "text": sheet.text}


@router.get("/interviews/{process_id}")
def get_interview(process_id: int, session: SessionDep) -> dict:
    """One process: the card, plus stages, next, prep, asked questions, sheet and mail."""
    from . import today

    row = _process(session, process_id)
    prep = session.exec(select(PrepItem).where(PrepItem.process_id == row.id).order_by(PrepItem.position))
    asked = sorted(session.exec(select(AskedQuestion).where(AskedQuestion.process_id == row.id)
                                .order_by(AskedQuestion.id)), key=lambda q: q.asked_on or date.min, reverse=True)
    mails = session.exec(select(Mail).where(Mail.process_id == row.id).order_by(col(Mail.received).desc()))
    return {
        **_card(row, today.local_day()),
        "stage_text": row.stage_text, "next_text": row.next_text, "stages": row.stages, "current": row.current,
        "next_date": row.next_date.isoformat() if row.next_date else None, "next_label": row.next_label,
        "application_id": row.application_id,
        "prep": [{"id": p.id, "text": p.text, "done": p.done} for p in prep],
        "asked": [{"id": q.id, "question": q.question, "answer": q.answer,
                   "asked_on": q.asked_on.isoformat() if q.asked_on else None} for q in asked],
        "sheet": session.exec(select(AnswerSheet.id).where(AnswerSheet.process_id == row.id)).first() is not None,
        "mail": [{"id": m.id, "subject": m.subject, "from": m.from_name or m.from_address,
                  "received": stamp(m.received), "thread_id": m.thread_id} for m in mails],
    }


class PrepIn(BaseModel):
    id: int | None = None  # None adds a new item
    text: str


class Edit(BaseModel):
    """The Hired-owned fields; only the ones sent change. A label clears the
    date; a date sent with it wins. prep is the full ordered list."""

    stages: list[str] | None = None
    current: int | None = None  # index into stages; null clears
    next_date: date | None = None
    next_label: Literal["time pending", "not booked"] | None = None
    prep: list[PrepIn] | None = None


def edit(session: Session, row: InterviewProcess, body: Edit) -> None:
    """Applies an Edit, for PATCH and cli.py interview. Checks everything
    first: a ValueError means nothing changed. The caller commits."""
    sent = body.model_fields_set
    stages = [s.strip() for s in body.stages] if "stages" in sent and body.stages is not None else row.stages
    current = body.current if "current" in sent else row.current
    if any(not s for s in stages):
        raise ValueError("A stage can't be empty.")
    if current is not None and not 0 <= current < len(stages):
        raise ValueError(f"The current stage isn't one of the {len(stages)} stages.")
    items = {p.id: p for p in session.exec(select(PrepItem).where(PrepItem.process_id == row.id))}
    prep = body.prep if "prep" in sent and body.prep is not None else None
    ids = [p.id for p in prep or () if p.id is not None]
    if len(ids) != len(set(ids)):
        raise ValueError("A prep item is listed twice.")
    for p in prep or ():
        if not p.text.strip():
            raise ValueError("A prep item can't be empty.")
        if p.id is not None and p.id not in items:
            raise ValueError(f"No prep item {p.id} on {row.company}.")
    row.stages, row.current = stages, current
    if "next_label" in sent and body.next_label:
        row.next_label, row.next_date = body.next_label, None
    if "next_date" in sent:
        row.next_date = body.next_date
    if prep is not None:
        kept = {p.id for p in prep}
        for item in items.values():
            if item.id not in kept:
                session.delete(item)
        for i, p in enumerate(prep):
            item = items.get(p.id) or PrepItem(process_id=row.id, text="")
            item.text, item.position = p.text.strip(), i
            session.add(item)
    session.add(row)


def log_asked(session: Session, row: InterviewProcess, questions: list[str], asked_on: date,
              answer: str = "") -> int:
    """Logs each question (trimmed, blanks dropped, once each), for POST .../asked
    and cli.py interview asked. One the import already brought in becomes logged,
    so Hired keeps it, and takes the answer if it had none. Returns how many were
    added. The caller commits."""
    have = {q.question: q for q in session.exec(select(AskedQuestion).where(AskedQuestion.process_id == row.id))}
    added = 0
    for q in dict.fromkeys(q.strip() for q in questions):
        if not q:
            continue
        old = have.get(q)
        if old is None:
            session.add(AskedQuestion(process_id=row.id, question=q, answer=answer.strip(), asked_on=asked_on,
                                      logged=True))
            added += 1
        elif not old.logged:
            old.logged = True
            old.answer = old.answer or answer.strip()
            session.add(old)
    return added


def tick(session: Session, item: PrepItem, done: bool) -> None:
    item.done = done
    session.add(item)


def _process(session: Session, process_id: int) -> InterviewProcess:
    row = session.get(InterviewProcess, process_id)
    if row is None:
        raise HTTPException(404, "No such interview process.")
    return row


@router.patch("/interviews/{process_id}")
def patch_interview(process_id: int, body: Edit, session: SessionDep) -> dict:
    with _import_lock:  # an import could delete a row with no Hired data between the read and the write
        try:
            edit(session, _process(session, process_id), body)
        except ValueError as error:
            raise HTTPException(422, str(error))
        session.commit()
    return get_interview(process_id, session)


class Asked(BaseModel):
    text: str  # one question per line
    asked_on: date


@router.post("/interviews/{process_id}/asked")
def post_asked(process_id: int, body: Asked, session: SessionDep) -> dict:
    """Logs the questions; returns the detail."""
    if not body.text.strip():
        raise HTTPException(422, "No questions to log.")
    with _import_lock:  # same as PATCH
        log_asked(session, _process(session, process_id), body.text.splitlines(), body.asked_on)
        session.commit()
    return get_interview(process_id, session)


class Tick(BaseModel):
    done: bool


@router.put("/interviews/{process_id}/prep/{item_id}")
def put_prep(process_id: int, item_id: int, body: Tick, session: SessionDep) -> dict:
    with _import_lock:  # same as PATCH
        item = session.get(PrepItem, item_id)
        if item is None or item.process_id != _process(session, process_id).id:
            raise HTTPException(404, "No such prep item.")
        tick(session, item, body.done)
        session.commit()
    return {"id": item.id, "text": item.text, "done": item.done}
