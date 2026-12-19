"""CV generation: the chosen provider picks a title, projects, bullet ids and the
order of the skills; plain code checks the pick, prints the person's own
sentences, keeps it to one page, then preview and PDF export.

The rules are prompts/cv.md. The answer is checked by tasks.check_cv before any
of it reaches a page, so an id that does not exist is never printed.
"""

import re

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import providers, tasks
from .db import SessionDep
from .models import (
    Bullet,
    CvSection,
    Flag,
    GeneratedCv,
    Profile,
    Project,
    SelectedBullet,
    SkillCoverage,
    SkillsLine,
)
from .profile_parser import parse_text
from .render import filename, measurer, render_html, to_pdf
from .tables import Application, current_profile

router = APIRouter(tags=["generate"])


class GenerateRequest(BaseModel):
    # The row this selection belongs to, if it has been saved. Given it, the
    # chosen bullets are recorded now rather than only at export: an email is
    # written from them, and requiring a PDF first made a posting you apply to
    # in a text box impossible to write for.
    application_id: int | None = None
    jd_text: str
    title_variant: str | None = None


class GenerateResponse(BaseModel):
    cv: GeneratedCv
    flags: list[Flag]
    provider: str = ""
    model: str = ""
    # Said out loud when an answer was rejected and asked for again.
    notice: str = ""


def select(profile: Profile, posting: str, provider: providers.Provider, forced: str | None = None) -> tuple[dict, str]:
    """The provider's checked choice, as a plain dict for _assemble. Shared with the CLI."""
    ask, picked = tasks.cv_prompt(provider, profile, posting)
    answer, notice = tasks.run(
        provider, ask, tasks.CV_SCHEMA, lambda raw: tasks.check_cv(raw, profile, forced)
    )
    return answer.model_dump(), notice or picked


@router.post("/generate")
def generate(body: GenerateRequest, session: SessionDep) -> GenerateResponse:
    text = (body.jd_text or "").strip()
    if len(text) < 80:
        raise HTTPException(422, "That is too short to select against.")

    row = current_profile(session)
    if row is None:
        raise HTTPException(404, "No profile saved yet. There is nothing to select from.")
    profile = parse_text(row.text)

    if not _pool(profile):
        raise HTTPException(
            422, "Every bullet in your profile is blocked, so there is nothing to print."
        )

    provider = providers.current(session)
    answer, notice = select(profile, text, provider, body.title_variant)
    cv, flags = _assemble(profile, answer, body.title_variant)

    if body.application_id is not None:
        saved = session.get(Application, body.application_id)
        if saved is not None:
            _remember(saved, cv)
            saved.cv_provider, saved.model = provider.name, provider.served
            session.add(saved)
            session.commit()

    return GenerateResponse(
        cv=cv, flags=flags, provider=provider.name, model=provider.served, notice=notice
    )


def _remember(row: Application, cv: GeneratedCv) -> None:
    """The selection, on the row. Export overwrites it with what actually printed."""
    row.title_variant = cv.title
    row.summary_text = cv.summary
    row.selected_bullet_ids = [b.id for s in cv.sections for b in s.bullets]
    row.selected_bullets = [
        {"id": bullet.id, "text": bullet.text, "project_name": section.project_name}
        for section in cv.sections
        for bullet in section.bullets
    ]
    row.coverage = [item.model_dump() for item in cv.coverage]


def attach(row: Application, profile: Profile, cv: GeneratedCv, provider: str, model: str) -> int:
    """Prints `cv` onto its application: the PDF, its file name and what was
    sent. Returns the page count. Shared by the CLI and the keep job."""
    pdf, pages = to_pdf(render_html(profile, cv))
    row.pdf, row.filename = pdf, filename(profile.identity.name, row.company)
    _remember(row, cv)
    row.cv_provider, row.model = provider, model
    return pages


def _pool(profile: Profile) -> list[Bullet]:
    """Bullets that may be printed. Blocked ones are left out entirely."""
    return [
        bullet
        for project in profile.all_projects()
        for bullet in project.bullets
        if bullet.status != "blocked"
    ]


def _assemble(
    profile: Profile, answer: dict, forced: str | None
) -> tuple[GeneratedCv, list[Flag]]:
    flags: list[Flag] = []
    projects = {project.id: project for project in profile.all_projects()}
    rules = profile.rules

    title_id = forced or str(answer.get("title_id") or "")
    title = next((t for t in profile.titles if t.id == title_id), None)
    if title is None:
        # The profile names its own fallback ("Default when nothing else fits").
        # File order picked "mobile" for a React web posting.
        title = next(
            (t for t in profile.titles if "default" in t.use_when.casefold()),
            profile.titles[0] if profile.titles else None,
        )
        if title_id:
            flags.append(
                Flag(
                    type="warn",
                    message=f'No title called "{title_id}". Fell back to '
                    f'"{title.id if title else "nothing"}".',
                )
            )
    summary = next((s for s in profile.summaries if title and s.id == title.id), None)
    if title and summary is None:
        flags.append(
            Flag(type="warn", message=f'No summary written for the "{title.id}" framing.')
        )

    sections: list[CvSection] = []
    for entry in (answer.get("sections") or [])[: rules.max_projects]:
        project = projects.get(str(entry.get("project_id") or ""))
        if project is None:
            flags.append(
                Flag(
                    type="warn",
                    message=f'The selector named a project that does not exist, '
                    f'"{entry.get("project_id")}". Nothing was printed for it.',
                )
            )
            continue
        bullets = _bullets(project, entry.get("bullet_ids") or [], rules, flags)
        if bullets:
            sections.append(
                CvSection(
                    project_id=project.id,
                    project_name=project.name,
                    label=project.label,
                    stack=project.stack,
                    named=project.named,
                    bullets=bullets,
                )
            )

    order = list(answer.get("skills") or [])
    _fill_page(profile, title, summary, sections, rules, flags, order)

    printed = " ".join(
        [summary.text if summary else ""]
        + [
            part
            for section in sections
            for part in [section.project_name, section.label, " ".join(section.stack)]
        ]
        + [bullet.text for section in sections for bullet in section.bullets]
    )
    # What the page says before any one project speaks: the summary, and the
    # headings it prints under. A standalone project sits beneath PROJECTS,
    # which is what "personal project" means next to WORK EXPERIENCE.
    standalone = {project.id for project in profile.projects}
    context = _words(summary.text if summary else "") | {"experience", "work"}
    if standalone & {section.project_id for section in sections}:
        context |= {"project", "personal"}
    _check_qualifiers(sections, projects, context, flags)
    _check_banned(rules, printed, flags)

    lines = _skills(profile, {section.project_id for section in sections}, order)
    cv = GeneratedCv(
        title=_headline(title.text, lines, order) if title else "",
        summary=summary.text if summary else "",
        skills_lines=lines,
        sections=sections,
        coverage=_coverage(answer, sections),
    )
    if not sections:
        # A real block: there is no page to export, rather than a page with
        # something wrong on it.
        flags.append(Flag(type="block", message="Nothing was selected, so there is no CV."))
    return cv, flags


def _bullets(project: Project, ids: list, rules, flags: list[Flag]) -> list[SelectedBullet]:
    by_id = {bullet.id: bullet for bullet in project.bullets}
    chosen: list[SelectedBullet] = []
    # Once each: the model has returned the same id twice and it printed twice.
    for raw in list(dict.fromkeys(ids))[: rules.max_bullets_per_project]:
        bullet = by_id.get(str(raw))
        if bullet is None:
            flags.append(
                Flag(
                    type="warn",
                    message=f'The selector named a bullet that is not in "{project.name}", '
                    f'"{raw}". It was dropped, so nothing invented reached the page.',
                )
            )
            continue
        if bullet.status == "blocked":
            # Never in the pool, so this id came from somewhere else. Refuse it.
            flags.append(
                Flag(
                    type="warn",
                    message=f'Blocked bullet "{bullet.id}" was selected anyway and refused. '
                    f"{bullet.blocked_reason or 'No reason was recorded.'}",
                )
            )
            continue
        chosen.append(
            SelectedBullet(id=bullet.id, text=bullet.text, source_id=bullet.id, rephrased=False)
        )
    # In the order written, not the order picked: a project's second bullet
    # opens "Built it on Next.js", and printed alone or first it reads as
    # nonsense. Trimming takes from the tail, so the lead line survives.
    order = {bullet.id: i for i, bullet in enumerate(project.bullets)}
    return sorted(chosen, key=lambda bullet: order[bullet.id])


def _coverage(answer: dict, sections: list[CvSection]) -> list[SkillCoverage]:
    """
    The provider's coverage, cut to what actually printed: the one-page trim
    can drop a bullet the provider counted on.
    """
    printed = {bullet.id for section in sections for bullet in section.bullets}
    return [
        SkillCoverage(
            skill=item["requirement"],
            bullet_ids=[b for b in item.get("bullet_ids") or [] if b in printed],
        )
        for item in answer.get("coverage") or []
    ]


def _words(text: str) -> set[str]:
    """Words of four letters or more, for matching a qualifier against a page."""
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 3}


_FIGURE = re.compile(r"\d+(?:\.\d+)?\s*%?")


def _about_one_bullet(qualifier: str, project: Project) -> str:
    """
    The bullet a qualifier is about, when it is about one in particular.

    "The 50% figure is estimated, not measured" qualifies the bullet carrying
    50%, and says nothing about a page that does not print it. "Prototype only,
    never shipped" qualifies the project itself and returns nothing here.
    """
    figures = set(_FIGURE.findall(qualifier))
    if not figures:
        return ""
    for bullet in project.bullets:
        carried = set(_FIGURE.findall(bullet.text))
        if figures & carried:
            return bullet.id
    return ""


def _check_qualifiers(sections, projects, context: set[str], flags: list[Flag]) -> None:
    """
    Warn when a project's required qualifier is missing from the printed page.

    Checked against that project's own words plus what the page says as a whole,
    never against another project's. Matched against the whole page by
    substring, "Solo build" on one project was answered by "native rebuilds" in
    another project's bullet, and the caveat went unsaid.
    """
    for section in sections:
        project = projects[section.project_id]
        on_page = {bullet.source_id or bullet.id for bullet in section.bullets}
        says = context | _words(
            " ".join(
                [section.project_name, section.label, " ".join(section.stack)]
                + [bullet.text for bullet in section.bullets]
            )
        )
        for qualifier in project.claim_boundary.required_qualifiers:
            # A caveat about a figure is not owed when the figure is not printed.
            tied = _about_one_bullet(qualifier, project)
            if tied and tied not in on_page:
                continue
            # Keyword overlap, since the qualifier rarely appears word for word.
            # "Solo build" is answered by a bullet saying "solo"; four letters count.
            words = _words(qualifier)
            if words and not words & says:
                flags.append(
                    Flag(
                        type="warn",
                        message=f'"{project.name}" requires a qualifier that is not on the '
                        f"page: {qualifier}",
                    )
                )


def _check_banned(rules, printed: str, flags: list[Flag]) -> None:
    lowered = printed.lower()
    for word in rules.banned_words:
        if word.strip() and word.lower() in lowered:
            flags.append(
                Flag(type="block", message=f'A banned word reached the page: "{word}".')
            )
    for raw in rules.banned_chars:
        character = _codepoint(raw)
        if character and character in printed:
            flags.append(
                Flag(type="block", message=f"A banned character reached the page: {raw}.")
            )


# Below MIN_FILL the page gets topped up; a bullet that pushes it past one page
# is undone. At 0.90 a page with room for a whole project stopped at 0.93.
MIN_FILL = 0.96


def _fill_page(profile, title, summary, sections, rules, flags, order: list[str]) -> None:
    """Trim or top up until the page is exactly one, measured in Chromium."""
    def build() -> GeneratedCv:
        lines = _skills(profile, {s.project_id for s in sections}, order)
        return GeneratedCv(
            title=_headline(title.text, lines, order) if title else "",
            summary=summary.text if summary else "",
            skills_lines=lines,
            sections=sections,
        )

    on_page = {b.source_id for s in sections for b in s.bullets}
    own = {project.id for project in profile.projects}
    # Top up only from the projects the provider chose, in its order, then by
    # the person's own priority. Another project walking on to fill the height
    # would be one nobody judged relevant to this posting.
    rank = {s.project_id: i for i, s in enumerate(sections)}
    by_id = {project.id: project for project in profile.all_projects()}
    spare: list[tuple[Project, Bullet]] = sorted(
        (
            (by_id[project_id], bullet)
            for project_id in rank
            for bullet in by_id[project_id].bullets
            if bullet.id not in on_page and bullet.status != "blocked"
        ),
        key=lambda pair: (rank[pair[0].id], pair[1].priority),
    )

    try:
        with measurer() as pages:
            filled = started = pages(render_html(profile, build()))
            added = dropped = 0

            # The selector used to come back short, so this loop only ever added.
            # Code now picks a full slate, which overruns the page as easily as it
            # falls short: the first live run printed two pages. Trim from the
            # tail, which is the least relevant project's weakest bullet.
            while filled > 1.0 and sum(len(s.bullets) for s in sections) > 1:
                # Your own project is there for its one line, so it gives up
                # the rest first. Then third bullets, lowest ranked project
                # first: taking the tail section whole cut the only .NET work
                # off a posting that asked for .NET. Then from the tail, your
                # own project last, so a page is never five one-bullet projects.
                most = max(len(s.bullets) for s in sections)
                extra = next((s for s in sections if s.project_id in own and len(s.bullets) > 1), None)
                last = extra or (
                    next(s for s in reversed(sections) if len(s.bullets) == most)
                    if most > 2
                    else next((s for s in reversed(sections) if s.project_id not in own), sections[-1])
                )
                last.bullets.pop()
                if not last.bullets:
                    sections.remove(last)
                filled = pages(render_html(profile, build()))
                dropped += 1
            while filled < MIN_FILL and spare:
                project, bullet = spare.pop(0)
                # Look the section up each time so a second bullet doesn't start a duplicate.
                section = next((s for s in sections if s.project_id == project.id), None)
                fresh = section is None
                if fresh:
                    if len(sections) >= rules.max_projects:
                        continue
                    section = CvSection(
                        project_id=project.id,
                        project_name=project.name,
                        label=project.label,
                        stack=project.stack,
                        named=project.named,
                    )
                    sections.append(section)
                elif len(section.bullets) >= rules.max_bullets_per_project:
                    continue
                section.bullets.append(
                    SelectedBullet(id=bullet.id, source_id=bullet.id, text=bullet.text)
                )
                grown = pages(render_html(profile, build()))
                # A bullet that turns one page into two is worse than the gap.
                # A shorter one further down may still fit, so keep looking.
                if grown > 1.0:
                    section.bullets.pop()
                    if fresh:
                        sections.remove(section)
                    continue
                filled, added = grown, added + 1

            if dropped:
                flags.append(
                    Flag(
                        type="warn",
                        message=f"Dropped {dropped} bullet{'s' if dropped > 1 else ''} to keep "
                        f"this to one page: it came to {started:.2f} of a page, now "
                        f"{filled:.2f}. The weakest evidence went first.",
                    )
                )
            if added:
                flags.append(
                    Flag(
                        type="warn",
                        message=f"Added {added} more bullet{'s' if added > 1 else ''} to fill the "
                        f"page: the selector came back at {started:.2f} of a page, now "
                        f"{filled:.2f}. "
                        "They are in your own priority order, so check the tail reads right.",
                    )
                )
            elif filled < MIN_FILL:
                flags.append(
                    Flag(
                        type="warn",
                        message=f"This comes to {filled:.2f} of a page and there is nothing "
                        "unused left to add. Write more bullets, or accept a short CV.",
                    )
                )
    except Exception as error:  # noqa: BLE001
        # Without a browser the CV is still valid, just unmeasured, so warn instead of failing.
        flags.append(
            Flag(type="warn", message=f"Could not measure the page length. {error}")
        )


def _headline(text: str, lines: list[SkillsLine], order: list[str]) -> str:
    """
    The written title's role, then the four skills the provider ranked first
    that the page prints. The role stays as written, never the posting's:
    "Software Developer II" is vague and "Senior" is a claim. Fewer than two
    keeps the written list.
    """
    role, _, written = text.partition("|")
    printed = {item.casefold() for line in lines for item in line.items}
    ranked = [item for item in order if item.casefold() in printed]
    if not written or len(ranked) < 2:
        return text
    return f"{role.strip()} | {' · '.join(ranked[:4])}"


# ponytail: characters, not measured width. "Label: a · b · c" at 10pt Inter
# fills the content box at about this many; measure in Chromium if rows wrap.
_SKILLS_ROW_CHARS = 100


def _skills(profile: Profile, selected: set[str], order: list[str] | None = None) -> list[SkillsLine]:
    """
    The skills block, one printed line per row, tailored to the posting.

    Within a row: what the provider ranked first, in its order, then what a
    printed project uses, then the rest, until the line is full. A row with
    neither is dropped, keeping at least three. Row order stays as written.

    Gated skills print only when a project evidencing them is on the page.
    """
    printed = [project for project in profile.all_projects() if project.id in selected]
    tags = {tag.lower() for project in printed for tag in project.tags}
    used = {item.lower() for project in printed for item in project.stack}
    evidenced = {
        skill.name.lower()
        for skill in profile.skill_evidence
        if any(project in selected for project in skill.evidence)
    }
    rank = {item.lower(): len(order) - i for i, item in enumerate(order or [])}

    def score(item: str) -> int:
        lowered = item.lower()
        return rank[lowered] + 1 if lowered in rank else 1 if lowered in used | evidenced else 0

    rows: list[tuple[int, SkillsLine]] = []
    for row in profile.skills:
        # A whole row that belongs to one kind of work: no Mobile row on a web page.
        if row.only_with and not {tag.lower() for tag in row.only_with} & tags:
            continue
        gated = {item.lower() for item in row.gated}
        allowed = [
            item for item in row.items if item.lower() not in gated or item.lower() in evidenced
        ]
        ranked = sorted(allowed, key=score, reverse=True) if order else allowed
        items: list[str] = []
        for item in ranked:
            if len(f"{row.line}: " + " · ".join(items + [item])) > _SKILLS_ROW_CHARS:
                break
            items.append(item)
        # never_standalone earns its place only next to something else.
        alone = {item.lower() for item in row.never_standalone}
        if len(items) == 1 and items[0].lower() in alone:
            items = []
        if items:
            rows.append((max(map(score, items)) if order else 1, SkillsLine(line=row.line, items=items)))

    keep = {id(line) for best, line in rows if best}
    for _best, line in rows:
        if len(keep) >= 3:
            break
        keep.add(id(line))
    return [line for _best, line in rows if id(line) in keep]


def _codepoint(raw: str) -> str:
    """Turn "U+2014" into the character; anything else passes through."""
    token = raw.strip().upper()
    if token.startswith("U+"):
        try:
            return chr(int(token[2:], 16))
        except ValueError:
            return ""
    return raw


class ExportRequest(BaseModel):
    application_id: int
    cv: GeneratedCv
    # What chose these bullets, carried from the generate response.
    provider: str = ""
    model: str = ""


class ExportResponse(BaseModel):
    # Bullet ids a re-export could not find in the profile.
    dropped: list[str] = []
    id: int
    filename: str
    page_count: int


class PreviewRequest(BaseModel):
    cv: GeneratedCv


@router.post("/preview", response_class=HTMLResponse)
def preview(body: PreviewRequest, session: SessionDep) -> str:
    """Preview HTML, from the same render_html the PDF uses."""
    source = current_profile(session)
    if source is None:
        raise HTTPException(404, "No profile saved yet.")
    return render_html(parse_text(source.text), body.cv)


@router.post("/export")
def export(body: ExportRequest, session: SessionDep) -> ExportResponse:
    row = session.get(Application, body.application_id)
    if row is None:
        raise HTTPException(404, "No such application to attach a CV to.")

    source = current_profile(session)
    if source is None:
        raise HTTPException(404, "No profile saved yet.")
    profile = parse_text(source.text)

    pdf, pages = to_pdf(render_html(profile, body.cv))

    row.pdf = pdf
    row.filename = filename(profile.identity.name, row.company)
    # Snapshot of what was sent, as printed: it can differ from what was
    # selected, since bullets can be deselected between the two.
    _remember(row, body.cv)
    row.model = body.model or row.model
    row.cv_provider = body.provider or row.cv_provider
    session.add(row)
    session.commit()
    session.refresh(row)
    return ExportResponse(id=row.id, filename=row.filename, page_count=pages)


# Temporary: rebuilds a stored PDF with the current template, no model call.
# Bullet text comes from the row but labels and skills from today's profile.


class ReexportRequest(BaseModel):
    application_id: int


@router.post("/reexport")
def reexport(body: ReexportRequest, session: SessionDep) -> ExportResponse:
    row = session.get(Application, body.application_id)
    if row is None:
        raise HTTPException(404, "No such application.")
    if not row.selected_bullets:
        raise HTTPException(422, "No CV was ever exported for this one, so there is nothing to rebuild.")

    source = current_profile(session)
    if source is None:
        raise HTTPException(404, "No profile saved yet.")
    profile = parse_text(source.text)

    # Matched on bullet id, not project name, so a rename still resolves.
    owner = {bullet.id: project for project in profile.all_projects() for bullet in project.bullets}

    sections: list[CvSection] = []
    missing: list[str] = []
    for saved in row.selected_bullets:
        project = owner.get(saved.get("id", ""))
        if project is None:
            missing.append(saved.get("id", "?"))
            continue
        if not sections or sections[-1].project_id != project.id:
            sections.append(
                CvSection(
                    project_id=project.id,
                    project_name=project.name,
                    label=project.label,
                    stack=project.stack,
                    named=project.named,
                )
            )
        sections[-1].bullets.append(
            SelectedBullet(id=saved["id"], source_id=saved["id"], text=saved["text"])
        )

    if not sections:
        raise HTTPException(
            422,
            "None of the bullets on this application are in the profile any more, "
            f"so there is nothing left to print. Missing: {', '.join(missing)}.",
        )

    cv = GeneratedCv(
        title=row.title_variant or "",
        summary=row.summary_text or "",
        skills_lines=_skills(profile, {section.project_id for section in sections}),
        sections=sections,
    )
    pdf, pages = to_pdf(render_html(profile, cv))

    # Only the bytes and the name. A re-render must not rewrite what was sent.
    row.pdf = pdf
    row.filename = filename(profile.identity.name, row.company)
    session.add(row)
    session.commit()
    session.refresh(row)
    return ExportResponse(id=row.id, filename=row.filename, page_count=pages, dropped=missing)
