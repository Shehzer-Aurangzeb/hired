"""The Skills page: the Job Search skills read from disk, each with its last run.

A skill changes only through a skill change (ADR 0007): Approve writes SKILL.md.
"""

import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime

import yaml
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from . import runs
from .db import SessionDep
from .runs import RunItem, RunOut, _item, job_search
from .settings import get_settings
from .tables import SkillChange, SkillRun, SkillSummary, now

router = APIRouter(prefix="/skills", tags=["skills"])

# Served read-only from the Job Search folder root; master.md lives on the Profile page.
DOCUMENTS = ["answer-voice.md", "voice-learnings.md"]


def _folders() -> dict[str, bytes]:
    """Every skill folder holding a SKILL.md, by name, with the file's bytes.
    The demo lists its invented skills instead; runs stay off (runs.job_search)."""
    if get_settings().demo:
        from .demo import SKILLS as skills
    else:
        skills = job_search() / ".claude/skills"
    if not skills.is_dir():
        return {}
    return {p.parent.name: p.read_bytes() for p in sorted(skills.glob("*/SKILL.md"))}


def _split(raw: bytes) -> tuple[dict, str]:
    """SKILL.md as (frontmatter, body). No or broken frontmatter reads as none."""
    # Line endings normalised, so a CRLF file still has frontmatter.
    text = raw.decode(errors="replace").replace("\r\n", "\n")
    if text.startswith("---\n"):
        head, sep, body = text[4:].partition("\n---\n")
        if sep:
            try:
                loaded = yaml.safe_load(head)
            except yaml.YAMLError:
                loaded = None
            if isinstance(loaded, dict):
                return loaded, body.lstrip("\n")
    return {}, text


def _last_run(session: Session, name: str) -> RunItem | None:
    """The skill's newest own run: summaries and change turns are Hired's, not the skill's."""
    rows = session.exec(select(SkillRun).where(SkillRun.skill == name).order_by(SkillRun.id.desc()))
    row = next((r for r in rows if not runs.internal(r.args)), None)
    return _item(row) if row else None


def _hash(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _summary(session: Session, name: str, raw: bytes) -> dict:
    """The stored summary while it describes this SKILL.md; else none and stale."""
    row = session.get(SkillSummary, name)
    if row is None or row.hash != _hash(raw):
        return {"summary": None, "reads": [], "writes": [], "stale": True}
    return {"summary": row.summary, "reads": row.reads, "writes": row.writes, "stale": False}


@router.get("")
def list_skills(session: SessionDep) -> dict:
    skills = []
    changed = set(session.exec(select(SkillChange.skill)))
    for name, raw in _folders().items():
        meta, _ = _split(raw)
        skills.append({
            "name": name,
            "description": str(meta.get("description") or ""),
            "argument_hint": str(meta.get("argument-hint") or ""),
            "last_run": _last_run(session, name),
            **_summary(session, name, raw),
            "has_change": name in changed,
        })
    return {"skills": skills, "documents": DOCUMENTS}


# Before /{name}, so a document is never read as a skill name.
@router.get("/documents/{doc}")
def document(doc: str) -> dict:
    # Before the name check: without the folder, every request gets the runs module's 503.
    folder = job_search()
    if doc not in DOCUMENTS:
        raise HTTPException(404, "No such document.")
    path = folder / doc
    # A missing document reads as empty: the page says "Empty." rather than failing.
    return {"name": doc, "text": path.read_text(errors="replace") if path.is_file() else ""}


@router.get("/{name}")
def read_skill(name: str, session: SessionDep) -> dict:
    # Looked up among the folders on disk, so "../x" never becomes a path.
    raw = _folders().get(name)
    if raw is None:
        raise HTTPException(404, f"No skill called /{name}.")
    meta, body = _split(raw)
    return {
        "name": name,
        "frontmatter": meta,
        "body": body,
        # The whole file, as the page shows it.
        "text": raw.decode(errors="replace"),
        "hash": _hash(raw),
        "last_run": _last_run(session, name),
        **_summary(session, name, raw),
        "change": _change_out(session, row) if (row := _change(session, name)) else None,
        "backups": _backups(name),
    }


# A summary run reads; it never changes the Job Search folder.
SUMMARY_TOOLS = ["Read", "Glob", "Grep"]


def _parse(text: str) -> dict:
    """Claude's one JSON object, fences or a sentence around it allowed."""
    answer = None
    decoder = json.JSONDecoder()
    for start in (i for i, c in enumerate(text) if c == "{"):
        try:
            answer = decoder.raw_decode(text, start)[0]
            break
        except json.JSONDecodeError:
            continue
    if not (
        isinstance(answer, dict)
        and isinstance(answer.get("summary"), str) and answer["summary"].strip()
        and all(isinstance(answer.get(k), list) and all(isinstance(x, str) for x in answer[k]) for k in ("reads", "writes"))
    ):
        # Fails the run, which keeps its output; the summary stays missing.
        raise ValueError("The answer was not one JSON object with summary, reads and writes.")
    return answer


def _save_summary(name: str, started_hash: str):
    def save(engine: Engine, text: str, _session_id: str) -> None:
        answer = _parse(text)
        with Session(engine) as session:
            row = session.get(SkillSummary, name) or SkillSummary(skill=name, hash="", summary="")
            # The hash the run started from: an edit during the run leaves it stale.
            row.hash, row.summary, row.reads, row.writes = started_hash, answer["summary"].strip(), answer["reads"], answer["writes"]
            row.updated_at = now()
            session.add(row)
            session.commit()
    return save


def _start_summary(session: Session, name: str, raw: bytes) -> RunOut:
    prompt = (
        f"Read .claude/skills/{name}/SKILL.md and any file it points to; change nothing. "
        "Answer with one JSON object and nothing else: "
        '{"summary": "<one plain line on what the skill does>", '
        '"reads": ["<file or folder it reads>", ...], "writes": ["<file or folder it writes>", ...]}'
    )
    return runs.launch(session, name, prompt, "summarize", on_done=_save_summary(name, _hash(raw)),
                       allowed_tools=SUMMARY_TOOLS, after_run=False)


@router.post("/summarize", response_model=list[RunOut])
def summarize_all(session: SessionDep):
    """One summary run per skill whose summary is missing or stale."""
    started = []
    for name, raw in _folders().items():
        if _summary(session, name, raw)["stale"]:
            try:
                started.append(_start_summary(session, name, raw))
            except HTTPException as exc:
                if exc.status_code != 409:  # already running: its turn comes next time
                    raise
    return started


@router.post("/{name}/summarize", response_model=RunOut)
def summarize(name: str, session: SessionDep):
    raw = _folders().get(name)
    if raw is None:
        raise HTTPException(404, f"No skill called /{name}.")
    return _start_summary(session, name, raw)


# Skill changes (ADR 0007): a chat with Claude about one skill. Each message is a
# run of that skill that can read but never write; later turns resume the session.
CHANGE_TOOLS = SUMMARY_TOOLS


def _change(session: Session, name: str) -> SkillChange | None:
    return session.exec(select(SkillChange).where(SkillChange.skill == name)).first()


def _change_out(session: Session, row: SkillChange) -> dict:
    run = session.get(SkillRun, row.run_id) if row.run_id else None
    return {"messages": row.messages, "proposal": row.proposal, "base_hash": row.base_hash,
            "run": _item(run) if run else None}


# Write it up: Claude puts the whole new SKILL.md between these lines.
BEGIN = "=====BEGIN SKILL.md====="
END = "=====END SKILL.md====="


def _proposal(text: str) -> str | None:
    """The text between the markers, or None when they aren't both there."""
    start, end = text.find(BEGIN), text.rfind(END)
    if start < 0 or end < start:
        return None
    body = text[start + len(BEGIN):end].strip("\n")
    return body + "\n" if body.strip() else None


def _save_reply(name: str):
    def save(engine: Engine, text: str, session_id: str) -> None:
        if not text.strip():  # fails the run; the chat keeps its last message
            raise ValueError("Claude gave no answer.")
        with Session(engine) as session:
            row = _change(session, name)
            if row is None:  # discarded while the turn ran
                return
            proposal = _proposal(text)
            if proposal is not None:  # a write-up: replaces any earlier proposal
                row.proposal = proposal
            else:
                # A new list: an in-place append to a JSON column isn't saved.
                row.messages = [*row.messages, {"role": "claude", "text": text.strip()}]
            row.session_id = session_id or row.session_id  # as mail drafts: the newest id
            row.updated_at = now()
            session.add(row)
            session.commit()
    return save


class ChangeBody(BaseModel):
    message: str


@router.get("/{name}/change")
def get_change(name: str, session: SessionDep) -> dict:
    row = _change(session, name)
    if row is None:
        raise HTTPException(404, f"/{name} has no open change.")
    return _change_out(session, row)


@router.post("/{name}/change", response_model=RunOut)
def change(name: str, body: ChangeBody, session: SessionDep):
    """The first message starts the change; later ones continue it. Returns the turn's run."""
    raw = _folders().get(name)
    if raw is None:
        raise HTTPException(404, f"No skill called /{name}.")
    message = body.message.strip()
    if not message:
        raise HTTPException(422, "Say what you want changed.")
    if message.startswith("/"):
        # In a resumed session that would run another skill.
        raise HTTPException(422, "Say what to change in words; a message can't start with /.")
    row = _change(session, name) or SkillChange(skill=name, base_hash=_hash(raw))
    # Not committed here: launch commits it with the run row, or a refusal (409) drops it.
    row.messages = [*row.messages, {"role": "user", "text": message}]
    row.proposal = ""  # back in the chat: the next write-up makes a fresh one
    if row.session_id:
        prompt = message
    else:
        # No session yet (first turn, or every turn so far failed): frame it, with all asked so far.
        asked = "\n\n".join(m["text"] for m in row.messages if m["role"] == "user")
        prompt = (
            f"This is a skill change: we talk through a change to the skill at .claude/skills/{name}/SKILL.md "
            "before anything is written. Read it, and any file it points to if that helps. "
            "Discuss only: never write or edit any file. Say what you understood, what you would change "
            "and where in the file, and ask when you are unsure.\n\nMy request:\n\n" + asked
        )
    row.updated_at = now()
    session.add(row)
    run = runs.launch(session, name, prompt, "change: " + " ".join(message.split()[:8]),
                      resume=row.session_id, on_done=_save_reply(name),
                      allowed_tools=CHANGE_TOOLS, after_run=False)
    row = _change(session, name)  # launch committed; read it fresh
    if row is not None:  # None: discarded in between
        row.run_id = run.id
        session.add(row)
        session.commit()
    return run


@router.post("/{name}/change/discard")
def discard(name: str, session: SessionDep) -> dict:
    """Ends the change: the row goes, nothing on disk changes."""
    row = _change(session, name)
    if row is None:
        raise HTTPException(404, f"/{name} has no open change.")
    turn = session.get(SkillRun, row.run_id) if row.run_id else None
    if turn and turn.status == "running":  # it would hold the skill's lock with nothing to answer
        runs.cancel_run(session.get_bind(), turn.id)
    session.delete(row)
    session.commit()
    return {"ok": True}


@router.post("/{name}/change/write-up", response_model=RunOut)
def write_up(name: str, session: SessionDep):
    """A resumed, read-only turn asking for the whole new SKILL.md between the markers."""
    row = _change(session, name)
    if row is None:
        raise HTTPException(404, f"/{name} has no open change.")
    if not row.session_id:
        raise HTTPException(409, "Talk it through with Claude first.")
    prompt = (
        f"Write it up: give the complete new .claude/skills/{name}/SKILL.md with the change we agreed, "
        f"frontmatter included and its name still {name}. Put the whole file, and nothing else, "
        f"between a line {BEGIN} and a line {END}. Don't write any file."
    )
    # Not committed here: launch commits it with the run row, or a refusal (409) keeps the old one.
    row.proposal = ""  # replaced by this write-up, or none if Claude answers without the markers
    session.add(row)
    run = runs.launch(session, name, prompt, "change: write it up", resume=row.session_id,
                      on_done=_save_reply(name), allowed_tools=CHANGE_TOOLS, after_run=False)
    row = _change(session, name)
    if row is not None:
        row.run_id = run.id
        session.add(row)
        session.commit()
    return run


# Microseconds: an Approve and a Revert in the same second keep both backups.
STAMP = "%Y%m%dT%H%M%S%fZ"


def _backup_folder(name: str):
    return job_search() / "archive/skill-backups" / name


def _backups(name: str) -> list[dict]:
    """The skill's backups, newest first, each with the UTC time in its name."""
    if get_settings().demo:  # the invented skills have no backups
        return []
    out = []
    # Fixed-width stamps: name order is time order.
    for p in sorted(_backup_folder(name).glob("SKILL-*.md"), reverse=True):
        try:
            time = datetime.strptime(p.name[len("SKILL-"):-len(".md")], STAMP)
        except ValueError:  # not one Hired wrote
            continue
        out.append({"name": p.name, "time": time.strftime("%Y-%m-%dT%H:%M:%SZ")})
    return out


def write_skill(name: str, data: bytes) -> None:
    """Backs up the skill's SKILL.md, then replaces it with `data` atomically (a crash never leaves half a file)."""
    path = job_search() / ".claude/skills" / name / "SKILL.md"
    backups = _backup_folder(name)
    backups.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime(STAMP)
    (backups / f"SKILL-{stamp}.md").write_bytes(path.read_bytes())
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, suffix=".tmp", delete=False) as tmp:
        tmp.write(data)
    try:
        os.chmod(tmp.name, path.stat().st_mode)  # a temp file is 0600; keep SKILL.md's mode
        os.replace(tmp.name, path)
    except BaseException:
        os.unlink(tmp.name)
        raise


def _refuse_while_running(session: Session, name: str, verb: str) -> None:
    """The busy rule: never swap the file under a run."""
    running = select(SkillRun).where(SkillRun.skill == name, SkillRun.status == "running")
    if session.exec(running).first():
        raise HTTPException(409, f"/{name} is running. {verb} once it ends.")


@router.post("/{name}/change/approve")
def approve(name: str, session: SessionDep) -> dict:
    """Writes the proposal over SKILL.md (old one backed up), ends the change, starts a summary run."""
    row = _change(session, name)
    raw = _folders().get(name)
    if row is None or raw is None:
        raise HTTPException(404, f"/{name} has no open change.")
    if not row.proposal:
        raise HTTPException(409, "Nothing written up yet.")
    _refuse_while_running(session, name, "Approve")
    if _hash(raw) != row.base_hash:
        raise HTTPException(409, "SKILL.md changed since this change started. Discard it and start again.")
    meta, _ = _split(row.proposal.encode())
    if not meta:
        raise HTTPException(422, "The proposal's frontmatter doesn't parse.")
    if meta.get("name") != name:
        raise HTTPException(422, f"The proposal's name isn't {name}.")
    text = row.proposal
    write_skill(name, text.encode())
    session.delete(row)
    session.commit()
    try:
        run = _start_summary(session, name, text.encode())
    except HTTPException:  # the file is written either way; the stale flag offers Summarize later
        run = None
    return {"run": run}


class RevertBody(BaseModel):
    backup: str


@router.post("/{name}/revert")
def revert(name: str, body: RevertBody, session: SessionDep) -> dict:
    """Writes a backup over SKILL.md, the current file backed up first so a revert can be undone.

    The summary goes stale by its hash; no summary run starts.
    """
    if name not in _folders():
        raise HTTPException(404, f"No skill called /{name}.")
    # Checked against the listing, so a path never reaches the disk.
    if body.backup not in {b["name"] for b in _backups(name)}:
        raise HTTPException(404, "No such backup.")
    if _change(session, name):
        raise HTTPException(409, f"/{name} has an open change. Approve or discard it first.")
    _refuse_while_running(session, name, "Revert")
    # Bytes as they are: CRLF and any odd byte come back exactly.
    write_skill(name, (_backup_folder(name) / body.backup).read_bytes())
    return {"ok": True}
