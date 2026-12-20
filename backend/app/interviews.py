"""
Interviews: /api/interviews and the writes cli.py shares. See issues/11-interviews/prd.md.
The tracker import ended at the cutover (docs/adr/0008).
"""

import re
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, col, select

from .db import SessionDep
from .tables import AnswerSheet, AskedQuestion, InterviewPlatform, InterviewProcess, Mail, PrepItem, Story, stamp


def key(company: str) -> str:
    """"Pivot Operations (Canada) Inc." -> "pivot operations inc"."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"\([^)]*\)", " ", company).lower()).split())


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
    """The current stage's label, else the stage text."""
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
    and cli.py interview asked. One the old tracker import brought in becomes logged,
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
    log_asked(session, _process(session, process_id), body.text.splitlines(), body.asked_on)
    session.commit()
    return get_interview(process_id, session)


class Tick(BaseModel):
    done: bool


@router.put("/interviews/{process_id}/prep/{item_id}")
def put_prep(process_id: int, item_id: int, body: Tick, session: SessionDep) -> dict:
    item = session.get(PrepItem, item_id)
    if item is None or item.process_id != _process(session, process_id).id:
        raise HTTPException(404, "No such prep item.")
    tick(session, item, body.done)
    session.commit()
    return {"id": item.id, "text": item.text, "done": item.done}
