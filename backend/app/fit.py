"""Fit check: the chosen provider reads a posting against master.md and scores it.

The rules are prompts/fit.md. The answer is checked by tasks.check_fit, so every
requirement it calls met cites a line of the profile that really says it.
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import select

from . import providers, tasks
from .db import SessionDep
from .models import Fit, ParsedJd, RequiredSkill
from .tables import Application, current_profile, stamp

router = APIRouter(tags=["fit"])


class FitRequest(BaseModel):
    jd_text: str


class PriorApplication(BaseModel):
    id: int
    role: str
    status: str
    created_at: str
    applied_at: str | None = None


class FitResponse(BaseModel):
    # Derived from `answer`, in the shapes the job list and the CV step read.
    parsed_jd: ParsedJd
    fit: Fit
    # The validated answer itself, saved on the row as fit_json.
    answer: tasks.FitAnswer
    provider: str = ""
    model: str = ""
    # Said out loud when an answer was rejected and asked for again.
    notice: str = ""
    # Earlier applications to the same company.
    seen: list[PriorApplication] = []


def parsed(answer: tasks.FitAnswer) -> ParsedJd:
    """What the posting asks for, required first, from the fit's own lists."""
    asks = [(m.requirement, m.required) for m in answer.met] + [
        (g.requirement, g.required) for g in answer.gaps
    ]
    return ParsedJd(
        company=answer.company,
        role=answer.role,
        location=answer.location,
        work_mode=answer.work_mode,
        required_skills=[RequiredSkill(name=name, importance=3) for name, req in asks if req],
        preferred_skills=[RequiredSkill(name=name, importance=1) for name, req in asks if not req],
    )


def summary(answer: tasks.FitAnswer) -> Fit:
    return Fit(score=answer.score, reasoning=answer.summary, gaps=[g.requirement for g in answer.gaps])


def apply(row: Application, answer: tasks.FitAnswer, provider: str, model: str) -> None:
    """A checked fit, onto its application. Shared by the CLI and the keep job."""
    row.fit_json = answer.model_dump()
    row.fit_score = answer.score
    row.fit_reasoning = answer.summary
    row.gaps = [g.requirement for g in answer.gaps]
    row.jd_parsed = parsed(answer).model_dump()
    row.fit_provider, row.fit_model = provider, model
    pay_from_fit(row)


def pay_from_fit(row: Application) -> None:
    """The posting's own pay onto the row's info, over whatever a match
    brought: a kept match's pay can belong to another job (ZOVU, #209)."""
    fit = row.fit_json or {}
    pay = "Unpaid" if fit.get("unpaid") else (fit.get("pay") or "").strip()
    if pay:
        row.info = {**(row.info or {}), "pay": pay}


def score(provider: providers.Provider, source: str, posting: str) -> tuple[tasks.FitAnswer, str]:
    """The checked fit and any notice. Shared by the route and the CLI."""
    ask, picked = tasks.fit_prompt(provider, source, posting)
    answer, notice = tasks.run(
        provider, ask, tasks.FIT_SCHEMA, lambda raw: tasks.check_fit(raw, source, posting)
    )
    return answer, notice or picked


@router.post("/fit")
def check_fit(body: FitRequest, session: SessionDep) -> FitResponse:
    text = (body.jd_text or "").strip()
    if len(text) < 80:
        raise HTTPException(
            422, "That is too short to score. Paste the requirements, not just the title."
        )
    row = current_profile(session)
    if row is None:
        raise HTTPException(404, "No profile saved yet. There is nothing to score against.")

    provider = providers.current(session)
    answer, notice = score(provider, row.text, text)
    return FitResponse(
        parsed_jd=parsed(answer),
        fit=summary(answer),
        answer=answer,
        provider=provider.name,
        model=provider.served,
        notice=notice,
        seen=_seen(session, answer.company),
    )


def _seen(session: SessionDep, company: str) -> list[PriorApplication]:
    # Exact case-insensitive match, so "Shopify Inc." and "Shopify" differ.
    name = (company or "").strip()
    if not name:
        return []
    rows = session.exec(
        select(Application)
        .where(func.lower(Application.company) == name.lower())
        .order_by(Application.created_at.desc())
        .limit(5)
    ).all()
    return [
        PriorApplication(
            id=row.id,
            role=row.role,
            status=row.status,
            created_at=stamp(row.created_at) or "",
            applied_at=stamp(row.applied_at),
        )
        for row in rows
    ]
