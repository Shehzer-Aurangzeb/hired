"""
The three tasks (fit, cv, profile): their prompts, their answer shapes, and the
checks an answer must pass before anything is saved.

The rules for each task live in prompts/*.md at the repository root, read by
every provider and by the Claude Code skills in .claude/skills, so there is one
copy of them. This module only adds the inputs and checks the output.

An answer that fails a check is asked for once more with the reason attached.
A second failure is an error on screen and nothing is saved.
"""

import json
import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal, TypeVar

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError

from .models import Profile
from .providers import Provider, Unreadable

PROMPTS = Path(__file__).resolve().parents[2] / "prompts"

T = TypeVar("T")


class Invalid(Exception):
    """An answer that parsed but broke a rule. The message goes back to the model."""


def prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8").strip()


def run(
    provider: Provider,
    ask: str,
    schema: dict[str, Any],
    check: Callable[[dict], T],
    read_dir: Path | None = None,
) -> tuple[T, str]:
    """The checked answer, and a notice when it took a second ask."""
    error = ""
    for attempt in (1, 2):
        text = ask if attempt == 1 else (
            f"{ask}\n\nYOUR PREVIOUS ANSWER WAS REJECTED: {error}\n"
            "Answer again from the start, fixing that."
        )
        try:
            answer = provider.run(text, schema, read_dir)
            result = check(answer)
        except (Invalid, Unreadable) as problem:
            error = str(problem)
            continue
        except ValidationError as problem:
            error = _short(problem)
            continue
        notice = "" if attempt == 1 else f"The first answer was rejected ({error}) and asked for again."
        return result, notice
    raise HTTPException(
        502, f"{provider.label} gave an answer that failed validation twice, so nothing was saved: {error}"
    )


def _short(error: ValidationError) -> str:
    first = error.errors()[0]
    where = ".".join(str(p) for p in first["loc"])
    return f"{where}: {first['msg']}" if where else first["msg"]


def _norm(text: str) -> str:
    return " ".join(text.replace("’", "'").split()).casefold().strip(" \"'")


# ---------- choosing what a small model reads ----------


@dataclass
class Chunk:
    id: str
    level: int
    title: str
    top: str  # the "# Section" it sits under, lowercased
    parent: str  # the "## Employer" it sits under, if any
    start: int  # 0-based, inclusive
    end: int  # exclusive


# What a small model may read of the profile, in characters (~4 per token):
# with the rules, the posting and room to answer, it fits ollama_ctx = 12288.
# ponytail: a fixed figure; derive it from ollama_ctx if that is ever changed.
LOCAL_PROFILE_CHARS = 30_000

# Always sent: who they are, what they claim, and what they say they lack.
ALWAYS = {"identity", "titles", "skills", "skill evidence", "education", "languages", "gaps"}


def chunks(lines: list[str]) -> list[Chunk]:
    """master.md cut at its #, ## and ### headings."""
    found: list[Chunk] = []
    top = parent = ""
    for index, line in enumerate(lines):
        heading = re.match(r"(#{1,3})\s+(.+)", line)
        if not heading:
            continue
        level, title = len(heading[1]), heading[2].strip()
        if level == 1:
            top, parent = title.lower(), ""
        elif level == 2:
            parent = title
        if found:
            found[-1].end = index
        found.append(Chunk(f"s{len(found) + 1}", level, title, top, parent, index, len(lines)))
    return found


def numbered(lines: list[str], keep: set[int] | None = None) -> str:
    """Lines as `L12: text`, numbered from 1, eliding what is not kept."""
    out: list[str] = []
    skipped = False
    for index, line in enumerate(lines):
        if keep is not None and index not in keep:
            skipped = True
            continue
        if skipped and out:
            out.append("…")
        skipped = False
        out.append(f"L{index + 1}: {line}")
    return "\n".join(out)


PICK_SCHEMA = {
    "type": "object",
    "properties": {"ids": {"type": "array", "items": {"type": "string"}}},
    "required": ["ids"],
}


def pick(provider: Provider, posting: str, items: dict[str, str], most: int) -> tuple[list[str], str]:
    """The ids of the items most relevant to a posting, at most `most`."""

    def check(answer: dict) -> list[str]:
        ids = list(dict.fromkeys(str(i) for i in answer.get("ids") or []))
        unknown = [i for i in ids if i not in items]
        if unknown:
            raise Invalid(f"these ids are not in the list: {', '.join(unknown)}")
        if not ids:
            raise Invalid("no ids were chosen; choose at least one")
        return ids[:most]

    menu = "\n".join(f"{key}: {description}" for key, description in items.items())
    return run(
        provider,
        f"{prompt('sections').replace('{most}', str(most))}\n\nPOSTING:\n{posting}\n\nPROJECTS:\n{menu}",
        PICK_SCHEMA,
        check,
    )


# ---------- fit ----------


class Met(BaseModel):
    requirement: str = Field(min_length=1)
    required: bool = True
    line: int
    evidence: str = Field(min_length=3)


class Gap(BaseModel):
    requirement: str = Field(min_length=1)
    required: bool = True


class FitAnswer(BaseModel):
    company: str = ""
    role: str = ""
    location: str = ""
    work_mode: str = ""
    pay: str = ""
    unpaid: bool = False
    score: int = Field(ge=1, le=10)
    summary: str = Field(min_length=1)
    met: list[Met] = []
    gaps: list[Gap] = []
    # Defaults keep fits saved before these fields readable.
    verdict: Literal["apply", "maybe", "skip", ""] = ""  # "" = scored before verdicts existed
    verdict_reason: str = ""
    apply_method: Literal["email", "link"] = "link"
    apply_email: str = ""
    apply_quote: str = ""


_ITEM = {"type": "object", "properties": {"requirement": {"type": "string"}, "required": {"type": "boolean"}}}
FIT_SCHEMA = {
    "type": "object",
    "properties": {
        "company": {"type": "string"},
        "role": {"type": "string"},
        "location": {"type": "string"},
        "work_mode": {"type": "string"},
        "pay": {"type": "string"},
        "unpaid": {"type": "boolean"},
        "score": {"type": "integer", "minimum": 1, "maximum": 10},
        "summary": {"type": "string"},
        "met": {
            "type": "array",
            "items": {
                **_ITEM,
                "properties": {
                    **_ITEM["properties"],
                    "line": {"type": "integer"},
                    "evidence": {"type": "string"},
                },
                "required": ["requirement", "required", "line", "evidence"],
            },
        },
        "gaps": {"type": "array", "items": {**_ITEM, "required": ["requirement", "required"]}},
        "verdict": {"type": "string", "enum": ["apply", "maybe", "skip"]},
        "verdict_reason": {"type": "string"},
        "apply_method": {"type": "string", "enum": ["email", "link"]},
        "apply_email": {"type": "string"},
        "apply_quote": {"type": "string"},
    },
    "required": ["company", "role", "pay", "unpaid", "score", "summary", "met", "gaps",
                 "verdict", "verdict_reason", "apply_method", "apply_email", "apply_quote"],
}


def fit_prompt(provider: Provider, source: str, posting: str) -> tuple[str, str]:
    """The fit prompt, with the whole profile or, for a small model, the parts the posting needs."""
    lines = source.split("\n")
    notice = ""
    if provider.small:
        parts = chunks(lines)
        projects = {
            c.id: f"{c.parent + ' › ' if c.parent else ''}{c.title}. {_gist(lines, c)}"
            for c in parts
            if c.level == 3
        }
        keep: set[int] = set()
        for c in parts:
            if c.level == 2 or (c.level == 1 and c.top in ALWAYS):
                keep |= set(range(c.start, c.end))
            elif c.level == 1:
                keep.add(c.start)  # the heading alone, so the structure reads
        if projects:
            ids, notice = pick(provider, posting, projects, 5)
            # In the order chosen, while they fit: five large projects came to
            # 14k tokens against a 12k window, and Ollama drops the overflow
            # from the front, which is the rules.
            room = LOCAL_PROFILE_CHARS - sum(len(lines[i]) + 8 for i in keep)
            for chunk in (c for key in ids for c in parts if c.id == key):
                size = sum(len(line) + 8 for line in lines[chunk.start : chunk.end])
                if size <= room:
                    keep |= set(range(chunk.start, chunk.end))
                    room -= size
        profile = numbered(lines, keep)
    else:
        profile = numbered(lines)
    return f"{prompt('fit')}\n\nPOSTING:\n{posting}\n\nMASTER PROFILE:\n{profile}", notice


def _gist(lines: list[str], chunk: Chunk) -> str:
    """What a project is, from its own label, stack and domain lines."""
    keys = ("label:", "stack:", "domain:", "tags:")
    said = [line.strip() for line in lines[chunk.start : chunk.end] if line.strip().startswith(keys)]
    return " ".join(said)[:300]


def check_fit(answer: dict, source: str, posting: str = "") -> FitAnswer:
    """`posting` given: an email application must quote the posting, address included.
    Without it (the CLI saving a hand-run fit) that check is skipped."""
    fit = FitAnswer.model_validate(answer)
    if fit.apply_method == "email":
        if not fit.apply_email.strip() or "@" not in fit.apply_email:
            raise Invalid("apply_method is email but apply_email is not an address")
        if posting and not (_norm(fit.apply_quote) and _norm(fit.apply_quote) in _norm(posting)):
            raise Invalid(f'apply_quote "{fit.apply_quote}" is not in the posting. Copy the sentence exactly.')
        if posting and fit.apply_email.strip().casefold() not in fit.apply_quote.casefold():
            raise Invalid("apply_email must appear in apply_quote, the posting's own sentence")
    else:
        fit.apply_email = fit.apply_quote = ""
    if not fit.met and not fit.gaps:
        raise Invalid("met and gaps are both empty; list what the posting asks for")
    lines = source.split("\n")
    for item in fit.met:
        fit_line = _cited(lines, item.line, item.evidence)
        if fit_line is None:
            raise Invalid(
                f'"{item.requirement}" cites line {item.line} with evidence "{item.evidence}", '
                "which is not in the profile. Quote the profile exactly, from one line."
            )
        item.line = fit_line
    both = {_norm(m.requirement) for m in fit.met} & {_norm(g.requirement) for g in fit.gaps}
    if both:
        raise Invalid(f"these are listed as both met and a gap: {', '.join(sorted(both))}")
    return fit


def _cited(lines: list[str], line: int, evidence: str) -> int | None:
    """
    The line that holds the quote, or None when the quote is not in the profile.

    Taken in order: the cited line (or it and the next two, since a folded YAML
    string spans lines); then anywhere in the YAML entry holding the cited
    line, because a small model cites the field it was reading (`level:` on
    L119) and quotes the entry's name (L116), which is the same proof; then the
    nearest line anywhere that holds it. A quote found nowhere is invented.
    """
    want = _norm(evidence)
    if len(want) < 4:
        return None

    def holds(index: int, span: int = 1) -> bool:
        return want in _norm(" ".join(lines[index : index + span]))

    cited = line - 1
    if 0 <= cited < len(lines):
        if holds(cited) or holds(cited, 3):
            return line
        start, end = _entry(lines, cited)
        found = next((i for i in range(start, end) if holds(i)), None)
        found = found if found is not None else next((i for i in range(start, end) if holds(i, 3)), None)
        if found is not None:
            return found + 1

    # ponytail: nearest occurrence. Small models count lines badly, and the
    # promise that matters is that the words are really in the profile. A
    # common quote can land on a sibling entry; the prompt asks for specific
    # words, and a stricter check would need the model to cite well.
    for span in (1, 3):
        found = [index + 1 for index in range(len(lines)) if holds(index, span)]
        if found:
            return min(found, key=lambda n: abs(n - line))
    return None


_ITEM_START = re.compile(r"^\s*- |^#")


def _entry(lines: list[str], index: int) -> tuple[int, int]:
    """The YAML list item (or heading) a line belongs to: its first line and the next item's."""
    start = index
    while start > 0 and not _ITEM_START.match(lines[start]):
        start -= 1
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = index + 1
    while end < len(lines):
        text = lines[end]
        if text.startswith("#") or (
            _ITEM_START.match(text) and len(text) - len(text.lstrip()) <= indent
        ):
            break
        end += 1
    return start, end


# ---------- cv ----------


class Section(BaseModel):
    project_id: str
    bullet_ids: list[str]


class Covered(BaseModel):
    requirement: str
    bullet_ids: list[str] = []


class CvAnswer(BaseModel):
    title_id: str = ""
    sections: list[Section]
    skills: list[str] = []
    coverage: list[Covered] = []


CV_SCHEMA = {
    "type": "object",
    "properties": {
        "title_id": {"type": "string"},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "bullet_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["project_id", "bullet_ids"],
            },
        },
        "skills": {"type": "array", "items": {"type": "string"}},
        "coverage": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "requirement": {"type": "string"},
                    "bullet_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["requirement", "bullet_ids"],
            },
        },
    },
    "required": ["title_id", "sections", "skills", "coverage"],
}


def cv_prompt(provider: Provider, profile: Profile, posting: str) -> tuple[str, str]:
    projects = [p for p in profile.all_projects() if any(b.status != "blocked" for b in p.bullets)]
    notice = ""
    if provider.small and len(projects) > profile.rules.max_projects + 2:
        menu = {p.id: f"{p.name}. {p.label} Stack: {', '.join(p.stack)}" for p in projects}
        ids, notice = pick(provider, posting, menu, profile.rules.max_projects + 2)
        projects = [p for p in projects if p.id in ids]

    employer = {p.id: e.name for e in profile.experience for p in e.projects}
    blocks = []
    for p in projects:
        head = f"PROJECT {p.id}: {p.name}"
        head += f" ({employer[p.id]})" if p.id in employer else " (own project)"
        head += f". {p.label}" if p.label else ""
        head += f" Stack: {', '.join(p.stack)}." if p.stack else ""
        head += f" Tags: {', '.join(p.tags)}." if p.tags else ""
        bullets = [f"- {b.id}: {b.text}" for b in p.bullets if b.status != "blocked"]
        blocks.append("\n".join([head, *bullets]))

    rules = profile.rules
    text = "\n\n".join(
        [
            prompt("cv"),
            f"RULES: at most {rules.max_projects} projects and {rules.max_bullets_per_project} bullets per project.",
            "TITLES:\n" + "\n".join(f"- {t.id}: use when {t.use_when}" for t in profile.titles),
            "SKILLS ROWS:\n" + "\n".join(f"- {row.line}: {', '.join(row.items)}" for row in profile.skills),
            "PROJECTS:\n" + "\n\n".join(blocks),
            f"POSTING:\n{posting}",
        ]
    )
    return text, notice


def check_cv(answer: dict, profile: Profile, forced_title: str | None = None) -> CvAnswer:
    cv = CvAnswer.model_validate(answer)
    rules = profile.rules
    projects = {p.id: p for p in profile.all_projects()}

    if not forced_title and cv.title_id not in {t.id for t in profile.titles}:
        raise Invalid(
            f'title_id "{cv.title_id}" is not one of: {", ".join(t.id for t in profile.titles)}'
        )
    if not cv.sections:
        raise Invalid("sections is empty; choose at least one project")
    if len(cv.sections) > rules.max_projects:
        raise Invalid(f"{len(cv.sections)} projects chosen; the most is {rules.max_projects}")

    chosen: set[str] = set()
    for section in cv.sections:
        project = projects.get(section.project_id)
        if project is None:
            raise Invalid(f'project_id "{section.project_id}" does not exist')
        own = {b.id: b for b in project.bullets}
        if not section.bullet_ids:
            raise Invalid(f'"{section.project_id}" has no bullets; drop it or choose some')
        if len(section.bullet_ids) > rules.max_bullets_per_project:
            raise Invalid(
                f'"{section.project_id}" has {len(section.bullet_ids)} bullets; '
                f"the most is {rules.max_bullets_per_project}"
            )
        for bullet_id in section.bullet_ids:
            if bullet_id not in own:
                raise Invalid(f'bullet "{bullet_id}" is not in project "{section.project_id}"')
            if own[bullet_id].status == "blocked":
                raise Invalid(f'bullet "{bullet_id}" is blocked and may not be used')
        chosen |= set(section.bullet_ids)

    items = {_norm(item): item for row in profile.skills for item in row.items}
    unknown = [s for s in cv.skills if _norm(s) not in items]
    if unknown:
        raise Invalid(f"these skills are not in the skills rows: {', '.join(unknown)}")
    cv.skills = [items[_norm(s)] for s in cv.skills]

    for covered in cv.coverage:
        stray = [b for b in covered.bullet_ids if b not in chosen]
        if stray:
            raise Invalid(
                f'coverage for "{covered.requirement}" names bullets that were not chosen: {", ".join(stray)}'
            )
    return cv


# ---------- profile ----------


class Edit(BaseModel):
    section: str = ""
    old: str = Field(min_length=1)
    new: str
    evidence: list[str]


class ProfileAnswer(BaseModel):
    summary: str = Field(min_length=1)
    edits: list[Edit]


PROFILE_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "edits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "section": {"type": "string"},
                    "old": {"type": "string"},
                    "new": {"type": "string"},
                    "evidence": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["section", "old", "new", "evidence"],
            },
        },
    },
    "required": ["summary", "edits"],
}


def profile_prompt(source: str, folder: Path, notes: list[str] = (), last: dict | None = None) -> str:
    parts = [prompt("profile"), f"FOLDER: {folder}"]
    if notes:
        said = "\n".join(f"- {note}" for note in notes)
        parts.append(f"WHAT THE PERSON SAYS, oldest first. It says where edits go and what to change; it is not evidence:\n{said}")
    if last:
        parts.append(
            "YOUR LAST PROPOSAL. Revise it as the person's latest message asks, and keep what "
            f"they did not object to:\n{json.dumps(last, indent=1)}"
        )
    parts.append(f"MASTER PROFILE:\n{source}")
    return "\n\n".join(parts)


@dataclass
class Proposal:
    summary: str
    edits: list[Edit]
    text: str  # the whole profile with the edits applied
    diff: list[str]


def check_profile(answer: dict, source: str) -> Proposal:
    from .profile_parser import validate_text

    proposal = ProfileAnswer.model_validate(answer)
    text = source
    for number, edit in enumerate(proposal.edits, 1):
        if not [e for e in edit.evidence if e.strip()]:
            raise Invalid(f"edit {number} ({edit.section}) has no evidence")
        found = text.count(edit.old)
        if found != 1:
            raise Invalid(
                f"edit {number} ({edit.section}): its old text appears {found} times in the "
                "profile; it must appear exactly once, copied exactly"
            )
        text = text.replace(edit.old, edit.new)

    result = validate_text(text)
    if not result.ok:
        problems = "; ".join(
            f"line {e.line}: {e.message}" if e.line else e.message for e in result.errors[:3]
        )
        raise Invalid(f"the edited profile no longer parses: {problems}")

    diff = [
        line
        for line in difflib.unified_diff(source.splitlines(), text.splitlines(), lineterm="", n=2)
        if not line.startswith(("---", "+++"))
    ]
    return Proposal(proposal.summary, proposal.edits, text, diff)
