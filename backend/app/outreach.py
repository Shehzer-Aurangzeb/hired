"""
The posting's facts by section (JSON on the application row), the old outreach
contact shape cli.py outreach still takes, and the application detail panel's
routes on the person table (people.py).
"""

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from . import people
from .db import SessionDep
from .tables import Application, Person

router = APIRouter(tags=["outreach"])


class Info(BaseModel):
    """What the posting says, one fact per field. Empty means the posting did not say."""

    posted: str = ""  # "2026-12-02", or "about 2 weeks ago" when that is all the board shows
    seen_on: str = ""  # where it was found: LinkedIn, Wellfound, the company site
    confirmed: str = ""  # whether the company's own system still lists it
    recruiter: str = ""  # a name from the posting, never a guess
    pay: str = ""  # amount, currency, hourly or yearly
    work_mode: str = ""  # remote, hybrid, on-site, and the real location rule
    hours: str = ""  # full-time, part-time, contract
    years: str = ""  # experience asked
    company: str = ""  # size or stage
    stack: list[str] = []
    interview: list[str] = []  # every stage in order
    apply: str = ""  # portal, email or form
    flags: list[str] = []  # anything odd: a blocker, a stale repost, an ID check
    angle: str = ""  # which projects to lead with, and the honest gaps


Channel = Literal["linkedin", "email", "other"]
Status = Literal["drafted", "sent", "accepted", "replied", "no_reply", "closed"]
Kind = Literal["connection_note", "message", "email", "follow_up", "reply"]


def _date(value: str | None) -> str | None:
    """Keep a date or datetime as given, once it parses. Empty is None."""
    if not value:
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"'{value}' is not a date. Use 2026-12-08.") from error
    return value


class Message(BaseModel):
    kind: Kind = "message"
    text: str
    # None means still a draft. A reply from them is a message too: it carries
    # the date they answered, and `from_them` says whose it is.
    sent_at: str | None = None
    from_them: bool = False

    _check = field_validator("sent_at")(lambda cls, v: _date(v))


class Contact(BaseModel):
    id: str = ""
    name: str
    title: str = ""
    channel: Channel = "linkedin"
    # A LinkedIn URL or email address, only when a public page showed it.
    link: str = ""
    status: Status = "drafted"
    follow_up_on: str | None = None
    notes: str = ""
    messages: list[Message] = []
    created_at: str = ""

    _check = field_validator("follow_up_on")(lambda cls, v: _date(v))

    @field_validator("name")
    @classmethod
    def _named(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A contact needs a name.")
        return value.strip()


class PersonIn(BaseModel):
    """The panel's form: a person's own fields. Dates other than the follow-up
    due date move only through Sent and Stop (people.py)."""

    name: str
    title: str = ""
    channel: Channel = "linkedin"
    link: str = ""
    notes: str = ""
    follow_up_due: date | None = None
    messages: list[Message] = []

    _named = field_validator("name")(lambda cls, v: Contact._named(v))


def _write(session: SessionDep, p: Person, body: PersonIn) -> dict:
    """The panel's edits are explicit, so they write directly, not through fill."""
    for f, v in body.model_dump().items():
        setattr(p, f, v)
    p.key = people.name_key(p.name)
    with people._import_lock:  # as the Sent and Stop routes
        session.add(p)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            raise HTTPException(409, f"{p.name} is already in outreach.")
    return people._card(p, _day())


def _day() -> date:
    from . import today  # today imports jobs, which imports this module

    return today.local_day()


def _person(session: SessionDep, person_id: int) -> Person:
    p = session.get(Person, person_id)
    if p is None:
        raise HTTPException(404, f"No person {person_id}.")
    return p


def _application(session: SessionDep, application_id: int) -> Application:
    row = session.get(Application, application_id)
    if row is None:
        raise HTTPException(404, "No such application.")
    return row


@router.get("/applications/{application_id}/people")
def get_application_people(application_id: int, session: SessionDep) -> list[dict]:
    _application(session, application_id)
    day = _day()
    rows = session.exec(select(Person).where(Person.application_id == application_id).order_by(Person.id))
    return [people._card(p, day) for p in rows]


@router.post("/applications/{application_id}/people", status_code=201)
def add_person(application_id: int, body: PersonIn, session: SessionDep) -> dict:
    row = _application(session, application_id)
    return _write(session, Person(name=body.name, key="", company=row.company, application_id=row.id), body)


@router.put("/people/{person_id}")
def replace_person(person_id: int, body: PersonIn, session: SessionDep) -> dict:
    return _write(session, _person(session, person_id), body)


@router.delete("/people/{person_id}", status_code=204)
def delete_person(person_id: int, session: SessionDep) -> None:
    with people._import_lock:
        session.delete(_person(session, person_id))
        session.commit()
