"""
Jobs: matches, the seen check and /api/jobs. See issues/09-jobs-triage/prd.md.

The job-search skill adds matches through cli.py add-match; Hired no longer
reads the match files (docs/adr/0008).
"""

import re
import threading
from datetime import date
from urllib.parse import urlsplit, urlunsplit

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints
from sqlmodel import Session, select

from . import runs, work
from .db import SessionDep
from .oss import _bare
from .outreach import Info
from .tables import RATING_SCORES, RATINGS, Application, JobMatch, Seen, local

BOARDS = {"news.ycombinator.com": "HN", "ycombinator.com": "YC", "wellfound.com": "Wellfound", "ashbyhq.com": "Ashby",
          "greenhouse.io": "Greenhouse", "linkedin.com": "LinkedIn", "applytojob.com": "JazzHR",
          "dover.com": "Dover", "gem.com": "Gem", "himalayas.app": "Himalayas", "lever.co": "Lever"}


TRACKING = {"ref", "ref_src", "source", "src", "gclid", "fbclid", "lever-source", "lever-origin", "trk"}


def bare(url: str) -> str:
    """The match key: as oss and Today compare URLs (no trailing slash), but only
    tracking parameters go; the rest stay, sorted, since ?gh_jid= or HN's ?id=
    is what tells one posting from another. No query: exactly _bare."""
    parts = urlsplit(url)
    kept = sorted(p for p in parts.query.split("&")  # raw pairs: the key is also the link shown
                  if p and (k := p.split("=")[0]) not in TRACKING and not k.startswith("utm_"))
    if not kept:
        return _bare(url)
    return urlunsplit(parts._replace(path=parts.path.rstrip("/"), query="&".join(kept), fragment=""))


def role_key(name: str) -> str:
    """How seen compares roles: lower case, "(…)" dropped, any run of
    non-letters/digits one space. "Full-Stack Engineer" -> "full stack engineer"."""
    return " ".join(re.sub(r"[\W_]+", " ", re.sub(r"\([^)]*\)", " ", name.lower())).split())


def company_key(name: str) -> str:
    """role_key, then a trailing inc/ltd/llc/corp dropped. "c4media, inc." -> "c4media"."""
    return re.sub(r" (?:inc|ltd|llc|corp)$", "", role_key(name))


def _job_ids(url: str | None) -> set[str]:
    """The posting ids in a link's path: a UUID, a segment with a long number, or
    one in mixed case ("qRtYpLmNab"). A company slug can pass as one, so
    duplicates also compares roles. The query is left out: LinkedIn repeats
    tracking ids there."""
    return {part for part in urlsplit(url or "").path.split("/")
            if re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", part, re.I) or re.search(r"\d{5}", part)
            or (len(part) >= 6 and part.isalnum() and re.search(r"[a-z][A-Z]", part))}


def _same_role(a: str, b: str) -> bool:
    """One role's words start the other's: "Frontend Developer" and "Frontend Developer, Webshop"."""
    short, long = sorted((role_key(a).split(), role_key(b).split()), key=len)
    return bool(short) and long[:len(short)] == short


def duplicates(session: Session, app: Application) -> list[dict]:
    """Other applications that look like the same job: a like role, and the same
    company or the same posting id in the link. Only a warning, so looser than
    seen_check, which refuses."""
    company, ids = company_key(app.company), _job_ids(app.url)
    rows = session.exec(select(Application.id, Application.company, Application.role, Application.status, Application.url)
                        .where(Application.id != app.id).order_by(Application.id.desc()))
    return [{"id": id_, "company": other, "role": role, "status": status} for id_, other, role, status, url in rows
            if _same_role(app.role, role) and (company_key(other) == company or ids & _job_ids(url))]


def source(url: str) -> str:
    """The board from the URL's host; a company's own site is its host."""
    host = urlsplit(url).hostname or ""
    board = next((name for domain, name in BOARDS.items() if host == domain or host.endswith("." + domain)), None)
    return board or host.removeprefix("www.")


# ponytail: a per-process lock, as in oss.py, around each check-then-write.
# Its ceiling: two add-match processes can both insert one new URL, and the
# second fails on the unique url; or a server Skip or Keep landing between a CLI
# add-match's check and insert leaves a seen match. Upgrade to a DB-level upsert
# (INSERT ... ON CONFLICT(url)) if that ever bites.
_lock = threading.Lock()


def seen_check(session: Session):
    """The one seen check (docs/adr/0003): a function (company, role, url) ->
    the reason it is seen, or None. Checked in order: a blocked company, a
    skipped role, a dropped role (docs/adr/0009), an application (each by URL,
    or company + role keys)."""
    blocked = {s.company_key: s for s in session.exec(select(Seen).where(Seen.kind == "blocked"))}
    skipped: dict = {}
    dropped: dict = {}
    for s in session.exec(select(Seen).where(Seen.kind.in_(("skipped", "dropped")))):
        keys, reason = ((skipped, f"skipped role: {s.company}, {s.role}") if s.kind == "skipped"
                        else (dropped, f"dropped role: {s.company}, {s.role} ({s.reason})"))
        keys.setdefault((s.company_key, s.role_key), reason)
        if s.url:
            keys.setdefault(s.url, reason)
    applied: dict = {}
    for a in session.exec(select(Application)):
        reason = f"already an application (#{a.id}, {a.status}): {a.company}, {a.role}"
        applied.setdefault((company_key(a.company), role_key(a.role)), reason)
        if a.url:
            applied.setdefault(bare(a.url), reason)

    def check(company: str, role: str, url: str | None = None) -> str | None:
        ck, pair, u = company_key(company), (company_key(company), role_key(role)), bare(url) if url else None
        if ck in blocked:
            return f"blocked company: {blocked[ck].company} ({blocked[ck].reason})"
        return next((r for keys in (skipped, dropped, applied) if (r := keys.get(u) or keys.get(pair))), None)

    return check


def _drop_seen(session: Session, is_seen) -> list[int]:
    """Deletes every match the check now refuses; returns their ids."""
    dropped = [m for m in session.exec(select(JobMatch)) if is_seen(m.company, m.role, m.url)]
    for m in dropped:
        session.delete(m)
    return [m.id for m in dropped]


def skip(session: Session, match: JobMatch) -> list[int]:
    """Records a skipped role and deletes the match (and any repost of it).
    Returns the deleted match ids. Commits inside the lock, so an add-match's
    seen check never straddles a skip."""
    with _lock:
        removed = _skip(session, match)
        session.commit()
        return removed


def _skip(session: Session, match: JobMatch) -> list[int]:
    ck, rk = company_key(match.company), role_key(match.role)
    if not session.exec(select(Seen).where(Seen.kind == "skipped", Seen.company_key == ck, Seen.role_key == rk)).first():
        session.add(Seen(kind="skipped", company_key=ck, role_key=rk, url=match.url, company=match.company, role=match.role))
    session.flush()
    return _drop_seen(session, seen_check(session))


def drop_role(session: Session, company: str, role: str, url: str | None, reason: str) -> tuple[bool, list[int]]:
    """Records a role the job search turned down (docs/adr/0009): (whether it
    was new, the match ids deleted). One already dropped keeps its first
    reason and URL. Commits inside the lock, like skip."""
    ck, rk = company_key(company), role_key(role)
    if not ck:
        raise ValueError("The company name is empty.")
    if not rk:
        raise ValueError("The role is empty.")
    with _lock:
        added = not session.exec(select(Seen).where(Seen.kind == "dropped", Seen.company_key == ck, Seen.role_key == rk)).first()
        if added:
            session.add(Seen(kind="dropped", company_key=ck, role_key=rk, url=bare(url) if url else None,
                             company=company.strip(), role=role.strip(), reason=reason))
            session.flush()
        removed = _drop_seen(session, seen_check(session))
        session.commit()
        return added, removed


def block(session: Session, company: str, reason: str) -> tuple[bool, list[int]]:
    """Blocks a company: (whether it was new, the match ids deleted at it). A
    company already blocked keeps its first reason. Commits inside the lock."""
    with _lock:
        result = _block(session, company, reason)
        session.commit()
        return result


def _block(session: Session, company: str, reason: str) -> tuple[bool, list[int]]:
    ck = company_key(company)
    if not ck:
        raise ValueError("The company name is empty.")
    added = not session.exec(select(Seen).where(Seen.kind == "blocked", Seen.company_key == ck)).first()
    if added:
        session.add(Seen(kind="blocked", company_key=ck, company=company.strip(), reason=reason))
        session.flush()
    return added, _drop_seen(session, seen_check(session))


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
# Optional text from the skill: blank is missing (None).
OptText = Annotated[str | None, BeforeValidator(lambda v: v.strip() or None if isinstance(v, str) else v)]


def has_host(url: str) -> str:
    if not urlsplit(url).hostname:
        raise ValueError("the url has no host")
    return url


class MatchIn(BaseModel):
    """A match from the job-search skill (cli.py add-match). An unknown field is refused."""
    model_config = ConfigDict(extra="forbid")

    company: Text
    role: Text
    rating: Literal[RATINGS]
    url: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^https?://\S+$"), AfterValidator(has_host)]
    where: OptText = None
    pay: OptText = None
    posted: OptText = None
    why_fits: OptText = None
    watch_out: OptText = None
    how_to_apply: OptText = None
    details: OptText = None
    posting: str = ""
    found: date = Field(default_factory=date.today)


def add_match(session: Session, match: MatchIn) -> int:
    """Adds a match unless it is seen, or an open match has its URL (raises
    ValueError with the reason). Returns the new match id."""
    url = bare(match.url)
    with _lock:
        reason = seen_check(session)(match.company, match.role, url)
        if not reason and (open_ := session.exec(select(JobMatch).where(JobMatch.url == url)).first()):
            reason = f"already a match (#{open_.id}): {open_.company}, {open_.role}"
        if reason:
            raise ValueError(reason)
        row = JobMatch(**match.model_dump() | {"url": url, "source": source(url)})
        session.add(row)
        session.commit()
        return row.id


# First line of jd_text when a kept match had no posting text, so New CV can
# show an empty posting box (user story 17). Keep in sync with generate-page.ts.
FACTS_HEAD = "From a /job-search match; no posting text yet."


def _facts(m: JobMatch) -> str:
    """The match's facts written as text, for a match with no posting."""
    parts = [FACTS_HEAD, f"{m.role} at {m.company}", m.details,
             m.why_fits and f"Why it fits: {m.why_fits}", m.watch_out and f"Watch out: {m.watch_out}",
             m.how_to_apply and f"How to apply: {m.how_to_apply}"]
    return "\n\n".join(p for p in parts if p)


def keep(session: Session, match_id: int, make_cv: bool = False) -> tuple[int, list[int], int] | None:
    """Keep: the match becomes a saved application and is deleted, with any
    repost the check now refuses, and a job starts for it (the fit, then the CV
    when `make_cv`), in one transaction. Returns (application id, removed match
    ids, job id), or None when the match is gone. No seen row: the application
    is the seen record. Read and committed inside the lock, so an add-match
    can't straddle it."""
    with _lock:
        if (match := session.get(JobMatch, match_id)) is None:
            return None
        row = Application(
            status="saved", company=match.company, role=match.role, url=match.url, source=match.source,
            jd_text=match.posting or _facts(match), fit_score=RATING_SCORES[match.rating],
            fit_reasoning=f"{match.rating}: {match.why_fits}" if match.why_fits else match.rating,
            gaps=[match.watch_out] if match.watch_out else [],
            info=Info(apply=match.how_to_apply or "", pay=match.pay or "", posted=match.posted or "",
                      seen_on=match.source).model_dump())
        session.add(row)
        session.delete(match)
        session.flush()
        removed = [match_id, *_drop_seen(session, seen_check(session))]
        session.add(job := work.keep_job(row, make_cv))
        session.commit()
        return row.id, removed, job.id


def forget(session: Session, application_id: int | None, *also) -> None:
    """Delete it (work.py), for a kept match whose link is dead: the application
    goes and the role is recorded as skipped, as Skip would have, so the job
    search doesn't add it back. Deletes `also` with it. Commits inside the
    lock, like skip."""
    with _lock:
        if application_id is not None and (row := session.get(Application, application_id)) is not None:
            session.delete(row)
            _skip(session, row)
        for other in also:
            session.delete(other)
        session.commit()


router = APIRouter()


def last_search(session: Session) -> date | None:
    """The local day the last finished job-search run ended (a summary run or a
    skill change turn searched nothing), or None."""
    return (run := runs.last_done(session, "job-search")) and local(run).date()


@router.get("/jobs/matches")
def get_matches(session: SessionDep) -> dict:
    """Strong, then Good, then Stretch; newest found first within each."""
    rows = sorted(session.exec(select(JobMatch).order_by(JobMatch.id)),
                  key=lambda m: (RATINGS.index(m.rating), -m.found.toordinal()))
    return {"header": {"count": len(rows), "last_search": last_search(session)},
            "matches": [m.model_dump(exclude={"created_at"}) for m in rows]}


def _match(session: Session, match_id: int) -> JobMatch:
    if (row := session.get(JobMatch, match_id)) is None:
        raise HTTPException(404, "No such match.")
    return row


class KeepIn(BaseModel):
    make_cv: bool = False


@router.post("/jobs/matches/{match_id}/keep")
def keep_match(match_id: int, session: SessionDep, body: KeepIn | None = None) -> dict:
    """Keep only / Keep and make CV: the new application's id, the match ids
    removed, and the job that gets the fit (and the CV) for it."""
    if (kept := keep(session, match_id, bool(body and body.make_cv))) is None:
        raise HTTPException(404, "No such match.")
    work.wake()
    return {"application_id": kept[0], "removed": kept[1], "job_id": kept[2]}


@router.post("/jobs/matches/{match_id}/skip")
def skip_match(match_id: int, session: SessionDep) -> dict:
    """Skip: the match goes, the role is remembered. Returns the match ids removed."""
    removed = skip(session, _match(session, match_id))
    return {"removed": removed}


class BlockIn(BaseModel):
    reason: Text


@router.post("/jobs/matches/{match_id}/block")
def block_match(match_id: int, body: BlockIn, session: SessionDep) -> dict:
    """Skip company: blocks it with the reason; every match there goes."""
    _, removed = block(session, _match(session, match_id).company, body.reason)
    return {"removed": removed}
