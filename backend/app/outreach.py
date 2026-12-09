"""
The posting's facts by section, and the people messaged about a posting.

Both live on the application row as JSON (see tables.Application) and are
checked here on the way in, so a typo in a status cannot reach the page.
"""

import secrets
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy.orm.attributes import flag_modified

from .db import SessionDep
from .tables import Application, now, stamp

router = APIRouter(prefix="/applications", tags=["outreach"])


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


def _get(session: SessionDep, application_id: int) -> Application:
    row = session.get(Application, application_id)
    if row is None:
        raise HTTPException(404, "No such application.")
    return row


def _save(session: SessionDep, row: Application, contacts: list[dict]) -> None:
    row.outreach = contacts
    flag_modified(row, "outreach")  # a new list object is enough, but say it plainly
    session.add(row)
    session.commit()
    session.refresh(row)


@router.post("/{application_id}/outreach", status_code=201)
def add_contact(application_id: int, body: Contact, session: SessionDep) -> Contact:
    row = _get(session, application_id)
    contact = body.model_copy(
        update={"id": secrets.token_hex(4), "created_at": stamp(now()) or ""}
    )
    _save(session, row, [*row.outreach, contact.model_dump()])
    return contact


@router.put("/{application_id}/outreach/{contact_id}")
def replace_contact(
    application_id: int, contact_id: str, body: Contact, session: SessionDep
) -> Contact:
    row = _get(session, application_id)
    kept = [c for c in row.outreach if c["id"] == contact_id]
    if not kept:
        raise HTTPException(404, "No such contact on this application.")
    contact = body.model_copy(
        update={"id": contact_id, "created_at": kept[0].get("created_at", "")}
    )
    _save(
        session,
        row,
        [contact.model_dump() if c["id"] == contact_id else c for c in row.outreach],
    )
    return contact


@router.delete("/{application_id}/outreach/{contact_id}", status_code=204)
def delete_contact(application_id: int, contact_id: str, session: SessionDep) -> None:
    row = _get(session, application_id)
    if not any(c["id"] == contact_id for c in row.outreach):
        raise HTTPException(404, "No such contact on this application.")
    _save(session, row, [c for c in row.outreach if c["id"] != contact_id])
