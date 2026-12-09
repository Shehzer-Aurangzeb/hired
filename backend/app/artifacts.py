"""
The email and the form answer, written from an application already scored.

The model is never asked what to say. Code works that out from the row — the
company, the strongest bullets for this posting, what the profile covers, the
gap — and the model only joins it into prose. That split is the one that fixed
the fit reasoning, where output went from eleven fabricated sentences to three
accurate ones the moment the facts arrived already decided.

See docs/artifacts.md for why, and for what this deliberately does not promise.
"""

import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import providers, tasks
from .db import SessionDep
from .generate import _check_banned
from .models import Flag
from .profile_parser import parse_text
from .tables import Application, current_profile, now, stamp

router = APIRouter(prefix="/applications", tags=["artifacts"])

KINDS = ("email", "answer")

# Enough to carry the point and not a word more. A recruiter skims; a form has a
# character limit. Both punish padding, which is also what the model reaches for
# when it has nothing to say.
MOST_BULLETS = 3

# Asked not to use these, granite used them anyway. A prompt is a request and a
# check is a rule, so they are matched on the stem: "passion" catches
# "passionate", which the profile's own banned list missed by one suffix.
TELLS = (
    "excit", "thrill", "passion", "delight", "deeply", "truly", "dive in",
    "leverag", "synerg", "robust", "cutting-edge", "innovat", "game-chang",
    "dynamic", "seamless", "spearhead", "proven track record",
    "hit the ground running", "perfect fit", "wealth of experience",
    "i am confident", "look forward to hearing", "utilis", "utiliz",
    "genuinely", "align", "resonate", "tangible impact",
    "a strong fit", "make a difference",
)
_TELL = re.compile(r"\b(" + "|".join(TELLS) + r")", re.I)


def tells(text: str) -> list[Flag]:
    """The register that makes writing read as a machine's. Flagged, not removed:
    a word in a quoted bullet may be the candidate's own."""
    return [
        Flag(type="warn", message=f'Reads as AI: "{found.group(0)}".')
        for found in dict.fromkeys(_TELL.finditer(text), None)
    ]


SCHEMA = {
    "type": "object",
    "properties": {"subject": {"type": "string"}, "body": {"type": "string"}},
    "required": ["subject", "body"],
}

# The voice, the email and the form answer are prompts/voice.md, email.md and
# answer.md, read by every provider. The voice's examples are the candidate's
# own, from applications written by hand.


class ArtifactIn(BaseModel):
    kind: str
    # Required for an answer, ignored for an email.
    question: str = ""
    # A draft to rewrite and what to change about it.
    draft: str = ""
    change: str = ""


class ArtifactOut(BaseModel):
    kind: str
    question: str = ""
    subject: str = ""
    body: str
    model: str = ""
    created_at: str = ""
    # Banned phrases that reached the text. The caller decides what to do.
    flags: list[Flag] = []


# "Acme is a …", "Acme builds …". A definitional sentence, which is what the
# company actually says about itself.
_ABOUT = re.compile(
    r"[^.]*\b{name}\b\s+(?:is|builds|makes|provides|powers|helps|delivers|develops)\b[^.]*\.",
    re.I,
)


def about(row: Application) -> str:
    """
    What the company says it does, or nothing.

    Not the first paragraph: half the postings open with the job board's own
    furniture — "Company logo for, Homebase. Reposted 11 hours ago" — or an ATS
    header, and handing that over as the company's self-description is worse
    than handing over nothing.
    """
    text = " ".join((row.jd_text or "").split())
    name = (row.company or "").strip()
    if not name:
        return ""
    found = re.search(_ABOUT.pattern.format(name=re.escape(name)), text, re.I)
    if not found:
        return ""
    # From the name itself: a posting rarely puts a full stop before it, so the
    # match otherwise reaches back through the title, the location and the ATS id.
    said = found.group(0)
    start = re.search(re.escape(name), said, re.I)
    return said[start.start() :].strip()[:400]


def facts(row: Application, profile) -> dict:
    """
    What there is to say, worked out rather than asked for.

    Only the bullets that printed, in the order the CV step ranked them: they
    are the evidence chosen for this posting, already in his own sentences.
    What is covered and what is missing come from the saved fit.
    """
    bullets = [b for b in row.selected_bullets if (b.get("text") or "").strip()][:MOST_BULLETS]
    fit = row.fit_json or {}
    met = [f"{m['requirement']} — {m['evidence']}" for m in fit.get("met") or [] if m.get("required", True)]
    unmet = [g["requirement"] for g in fit.get("gaps") or [] if g.get("required", True)]
    return {
        # So "why this company" is answered from what the company said about
        # itself. Forbidding the topic did not work: asked why they wanted to
        # work at a school payments company, the model wrote about its "mission
        # of improving healthcare".
        "about": about(row),
        "candidate": profile.identity.name if profile else "",
        "summary": (row.summary_text or "").strip(),
        "company": row.company,
        "role": row.role,
        "evidence": [b["text"] for b in bullets],
        "covers": met[:6],
        "gap": (unmet or row.gaps)[:1],
        # Kept out of the email: see _prompt.
    }


def _prompt(kind: str, question: str, known: dict, draft: str = "", change: str = "") -> str:
    lines = [
        tasks.prompt("voice"),
        "",
        tasks.prompt("email" if kind == "email" else "answer"),
        f"\nCANDIDATE: {known['candidate']}",
        *(
            [f"HOW THEY DESCRIBE THEMSELVES, IN THEIR OWN WORDS:\n{known['summary']}"]
            if known["summary"]
            else []
        ),
        f"COMPANY: {known['company']}",
        f"ROLE: {known['role']}",
        "\nTHE TWO OR THREE SPECIFICS, IN THEIR OWN WORDS:",
        *(f"- {text}" for text in known["evidence"]),
    ]
    if kind == "answer" and known["about"]:
        lines += [
            "\nWHAT THE COMPANY SAYS ABOUT ITSELF. This is the only thing you know"
            " about them, and you may not go past it:",
            known["about"],
        ]
    if known["covers"]:
        lines += ["\nWHAT THEY COVER:", *(f"- {name}" for name in known["covers"])]
    if known["gap"] and kind == "answer":
        # Only where a question may ask for it, and never as something to soften:
        # handed this for an email, the model wrote that the candidate had "some
        # foundational experience" with the thing they had just been told is a gap.
        lines += [
            "\nWHAT THEY DO NOT HAVE. Mention it only if the question asks, and"
            " then as a plain absence, never as partial or foundational experience:",
            f"- {known['gap'][0]}",
        ]
    if kind == "answer":
        lines += [f"\nTHE QUESTION:\n{question}"]
    if draft and change:
        lines += [f"\nYOUR LAST DRAFT:\n{draft}", f"\nWHAT TO CHANGE:\n{change}\n\nWrite it again."]
    lines += ['\nAnswer with JSON only: {"subject": "", "body": ""}']
    return "\n".join(lines)


@router.post("/{application_id}/artifacts", status_code=201)
def write_artifact(
    application_id: int, body: ArtifactIn, session: SessionDep
) -> ArtifactOut:
    if body.kind not in KINDS:
        raise HTTPException(422, f"No such artifact as {body.kind!r}.")
    question = body.question.strip()
    if body.kind == "answer" and not question:
        raise HTTPException(422, "An answer needs the question it is answering.")

    row = session.get(Application, application_id)
    if row is None:
        raise HTTPException(404, "No such application.")
    if not row.selected_bullets:
        raise HTTPException(
            422,
            "No CV was generated for this posting, so there is no evidence to "
            "write from. Generate one first.",
        )

    source = current_profile(session)
    profile = parse_text(source.text) if source else None
    known = facts(row, profile)
    provider = providers.current(session)

    def check(written: dict) -> dict:
        if not str(written.get("body") or "").strip():
            raise tasks.Invalid("body is empty")
        return written

    answer, _notice = tasks.run(
        provider,
        _prompt(body.kind, question, known, body.draft.strip(), body.change.strip()),
        SCHEMA,
        check,
    )

    text = str(answer.get("body") or "").strip()
    flags: list[Flag] = []
    if profile:
        # The same guard the CV gets. It cannot catch an invented fact, which is
        # why the facts are chosen in code; it catches the words you never say.
        _check_banned(profile.rules, text, flags)
    flags += tells(text)

    made = ArtifactOut(
        kind=body.kind,
        question=question,
        subject=str(answer.get("subject") or "").strip(),
        body=text,
        model=provider.served,
        # stamp, not isoformat: a naive UTC string reads as local in the
        # browser, so a stamp four hours old rendered as "in 4 hours".
        created_at=stamp(now()) or "",
        flags=flags,
    )
    # Reassigned rather than appended: SQLModel does not see a mutated list.
    row.artifacts = [*row.artifacts, made.model_dump(exclude={"flags"})]
    session.add(row)
    session.commit()
    return made
