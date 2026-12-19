"""
Jobs: work Hired does in the background for one application, shown in the run
log. See issues/17-cv-jobs/prd.md and docs/adr/0005.

A job is a row in `job` with a list of step names. The status column is the
queue: one worker thread takes the oldest `queued` job and runs its steps to
the end before the next, so jobs run one at a time with the engine chosen in
Settings. Each finished step is committed, so Retry resumes at the failed one.
`posting` has no function: it is where a job waits for the posting text.
"""

import logging
import threading
from collections.abc import Callable
from datetime import timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, or_, select

from . import fit, generate, jobs, providers
from .db import SessionDep
from .profile_parser import parse_text
from .tables import Application, Job, current_profile, now, stamp

log = logging.getLogger(__name__)

KEEP = ["posting", "fit"]
KEEP_AND_CV = ["posting", "fit", "cv"]
SHOWN_DAYS = 7  # finished jobs stay in the run log this long
MIN_POSTING = 80  # as the fit check: shorter is a title, not a posting

# Off in tests, which run the queue themselves with run_queued.
background = True
_wake = threading.Event()


def keep_job(application: Application, make_cv: bool) -> Job:
    """The job a Keep starts. With posting text it is queued at once; without,
    it waits at "posting" (jobs.FACTS_HEAD marks a kept match with none)."""
    has_posting = not application.jd_text.startswith(jobs.FACTS_HEAD)
    return Job(kind="keep", application_id=application.id, steps=KEEP_AND_CV if make_cv else KEEP,
               at=1 if has_posting else 0, status="queued" if has_posting else "waiting")


def wake() -> None:
    """Something was queued: the worker looks now instead of at its next tick."""
    _wake.set()


# ---------- steps ----------


def _application(session: Session, job: Job) -> Application:
    row = session.get(Application, job.application_id) if job.application_id else None
    if row is None:
        raise ValueError("The application was deleted.")
    return row


def _profile(session: Session) -> str:
    source = current_profile(session)
    if source is None:
        raise ValueError("No profile saved yet. There is nothing to score against.")
    return source.text


def fit_step(session: Session, job: Job) -> None:
    posting, profile = _application(session, job).jd_text, _profile(session)
    provider = providers.current(session)
    session.commit()  # no transaction held open through a minute-long engine call
    answer, _ = fit.score(provider, profile, posting)
    fit.apply(_application(session, job), answer, provider.name, provider.served)


def cv_step(session: Session, job: Job) -> None:
    """A weak fit still gets a CV: the Keep was the decision."""
    posting, profile = _application(session, job).jd_text, parse_text(_profile(session))
    provider = providers.current(session)
    session.commit()
    answer, _ = generate.select(profile, posting, provider)
    cv, flags = generate._assemble(profile, answer, None)
    if blocks := [f.message for f in flags if f.type == "block"]:
        raise ValueError(" ".join(blocks))
    generate.attach(_application(session, job), profile, cv, provider.name, provider.served)


STEPS: dict[str, Callable[[Session, Job], None]] = {"fit": fit_step, "cv": cv_step}


# ---------- the worker ----------


def run_queued(engine: Engine) -> None:
    """Runs queued jobs, oldest first, one at a time, until none is left."""
    while (job_id := _claim(engine)) is not None:
        _run(engine, job_id)


def _claim(engine: Engine) -> int | None:
    with Session(engine) as session:
        job = session.exec(select(Job).where(Job.status == "queued").order_by(Job.id)).first()
        if job is None:
            return None
        job.status, job.error = "running", ""
        job.started_at = job.started_at or now()
        session.add(job)
        session.commit()
        return job.id


def _run(engine: Engine, job_id: int) -> None:
    with Session(engine) as session:
        job = session.get(Job, job_id)
        while job.at < len(job.steps):
            try:
                STEPS[job.steps[job.at]](session, job)
            except Exception as error:
                session.rollback()
                job = session.get(Job, job_id)
                job.status, job.error, job.finished_at = "failed", _message(error), now()
                session.add(job)
                session.commit()
                return
            job.at += 1
            session.add(job)
            session.commit()
        job.status, job.finished_at = "done", now()
        session.add(job)
        session.commit()


def _message(error: Exception) -> str:
    detail = getattr(error, "detail", None)  # an HTTPException from the shared code
    return str(detail or error) or type(error).__name__


def every(stop: threading.Event, engine: Engine) -> None:
    """The worker thread: runs the queue, then sleeps until woken (or a minute)."""
    while not stop.is_set():
        _wake.clear()
        try:
            run_queued(engine)
        except Exception:
            log.exception("The job worker failed; it tries again on the next wake.")
        _wake.wait(60)


def recover(engine: Engine) -> None:
    """At startup: a job still `running` was cut off by a restart. It fails with
    Retry and is never re-run by itself, since a re-run spends money unasked."""
    with Session(engine) as session:
        for job in session.exec(select(Job).where(Job.status == "running")):
            job.status, job.error, job.finished_at = "failed", "Hired restarted during this step.", now()
            session.add(job)
        session.commit()


# ---------- API ----------

router = APIRouter(prefix="/work", tags=["work"])


class JobOut(BaseModel):
    id: int
    kind: str
    steps: list[str]
    at: int
    status: str
    error: str
    created_at: str
    started_at: str | None
    finished_at: str | None
    application_id: int | None
    company: str
    role: str
    url: str | None
    fit_score: int | None
    has_pdf: bool


def _out(session: Session, job: Job) -> JobOut:
    row = session.get(Application, job.application_id) if job.application_id else None
    return JobOut(
        **job.model_dump(include={"id", "kind", "steps", "at", "status", "error", "application_id"}),
        created_at=stamp(job.created_at), started_at=stamp(job.started_at), finished_at=stamp(job.finished_at),
        company=row.company if row else "", role=row.role if row else "(deleted)", url=row.url if row else None,
        # The rating's guess until the fit step has run.
        fit_score=row.fit_score if row and row.fit_provider else None,
        has_pdf=bool(row and row.pdf),
    )


@router.get("/jobs")
def list_jobs(session: SessionDep) -> list[JobOut]:
    """Every job still going, and finished ones from the last SHOWN_DAYS, newest first."""
    since = now() - timedelta(days=SHOWN_DAYS)
    query = select(Job).where(or_(col(Job.finished_at).is_(None), Job.finished_at >= since)).order_by(col(Job.id).desc())
    return [_out(session, job) for job in session.exec(query)]


def _job(session: Session, job_id: int, status: str) -> Job:
    if (job := session.get(Job, job_id)) is None:
        raise HTTPException(404, "No such job.")
    if job.status != status:
        raise HTTPException(409, f"This job is {job.status}, not {status}.")
    return job


class PostingIn(BaseModel):
    text: str


@router.post("/jobs/{job_id}/posting")
def give_posting(job_id: int, body: PostingIn, session: SessionDep) -> JobOut:
    """The posting text for a waiting job: saved on the application, then queued."""
    job = _job(session, job_id, "waiting")
    text = body.text.strip()
    if len(text) < MIN_POSTING:
        raise HTTPException(422, "That is too short to score. Paste the whole posting, not just the title.")
    _application(session, job).jd_text = text
    job.at, job.status = 1, "queued"
    session.add(job)
    session.commit()
    wake()
    return _out(session, job)


@router.post("/jobs/{job_id}/retry")
def retry(job_id: int, session: SessionDep) -> JobOut:
    """A failed job, queued again at the step that failed."""
    job = _job(session, job_id, "failed")
    job.status, job.error, job.finished_at = "queued", "", None
    session.add(job)
    session.commit()
    wake()
    return _out(session, job)


@router.delete("/jobs/{job_id}", status_code=204)
def delete_it(job_id: int, session: SessionDep) -> None:
    """Delete it, for a dead link: only while the job waits for the posting, so
    no fit or CV is lost. The application and the job go, and the role is
    recorded as skipped so the next import doesn't bring it back."""
    job = _job(session, job_id, "waiting")
    jobs.forget(session, job.application_id, job)
