"""Skill runs: a Job Search skill run headlessly with `claude -p`, logged in skill_run.

A background thread reads Claude's stream-json, keeps the readable text on the
row (flushed about every FLUSH_SECONDS) and sets done or failed at exit.
"""

import contextlib
import json
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, or_, select

from . import providers
from .db import SessionDep
from .settings import get_settings
from .tables import SkillRun, now, stamp

router = APIRouter(prefix="/runs", tags=["runs"])

# Every tool a headless run may use; `dontAsk` refuses the rest, and the
# refusal shows in the log. A web page or issue a skill reads can carry a
# hidden instruction, so nothing outside this list runs. Grow it here as skills
# move onto Hired, never ad hoc.
ALLOWED_TOOLS = [
    "Read", "Glob", "Grep",
    # Write and Edit, inside the Job Search folder only (an Edit rule covers Write).
    "Edit(./**)",
    "WebSearch", "WebFetch",
    # Only the read-only gh calls the skills make. /oss-contribute's fork and
    # PR steps write to GitHub after a human approves the text, so they stay
    # out of headless runs and show up as refusals.
    "Bash(gh issue view *)",
    "Bash(gh pr view *)",
    "Bash(gh api repos/*/issues/*/timeline*)",
    # Hired's CLI, run from the Hired backend folder as the skills say.
    "Bash(cd *)",
    "Bash(.venv/bin/python -m app.cli *)",
    # The Python helpers in Job Search search/, by name.
    *(f"Bash(python3 -I search/{script}*)" for script in
      ("daily_scan.py", "getro.py", "li.py", "lid.py", "us_search.py", "young_scan.py")),
]
# A run must not rewrite the helpers it may execute, or the skills and settings
# the next run loads: either would turn one injected instruction into any command.
DENIED_TOOLS = [
    "Edit(search/**)", "Edit(.claude/**)",
    # No climbing out of the timeline path to another GitHub endpoint.
    "Bash(gh api *..*)",
]

FLUSH_SECONDS = 2
# How long a cancelled run gets to exit on SIGTERM before SIGKILL.
KILL_AFTER_SECONDS = 3

# The processes this Hired started, by run id: the only ones it ever kills.
_processes: dict[int, subprocess.Popen] = {}
# ponytail: one lock for all starts, so "is this skill running?" and the insert
# are atomic. Starts are rare; per-skill locks are not worth it.
_start_lock = threading.Lock()


def job_search() -> Path:
    if get_settings().demo:
        # A run uses the real Job Search folder and its app.cli calls write to
        # the real database, which the demo promises never to touch.
        raise HTTPException(503, "Skill runs are off in the demo: they would use your real Job Search folder and database.")
    folder = Path(get_settings().job_search_dir).expanduser()
    if not folder.is_dir():
        raise HTTPException(
            503,
            f"Skill runs need the Job Search folder, and {folder} is missing. Set "
            "HIRED_JOB_SEARCH_DIR to it. Runs are not available in Docker.",
        )
    return folder


def skill_names() -> list[str]:
    skills = job_search() / ".claude/skills"
    return sorted(p.name for p in skills.iterdir() if p.is_dir()) if skills.is_dir() else []


class StartBody(BaseModel):
    skill: str
    args: str = ""


def internal(args: str) -> bool:
    """A run Hired starts about a skill (a summary, a skill change turn), not the skill's own work.
    It is logged and holds the skill's lock, but is never the skill's last run."""
    return args == "summarize" or args.startswith("change:")


def last_done(session: Session, skill: str) -> datetime | None:
    """When the skill's own newest done run finished (UTC), or None."""
    done = session.exec(select(SkillRun).where(SkillRun.skill == skill, SkillRun.status == "done")
                        .order_by(col(SkillRun.finished_at).desc()))
    return next((r.finished_at for r in done if not internal(r.args)), None)


class RunItem(BaseModel):
    id: int
    skill: str
    args: str
    status: str
    started_at: str
    finished_at: str | None
    exit_code: int | None
    internal: bool = False


class RunOut(RunItem):
    output: str
    error: str


def _item(row: SkillRun, out=RunItem):
    fields = row.model_dump()
    return out(**{**fields, "started_at": stamp(row.started_at), "finished_at": stamp(row.finished_at),
                  "internal": internal(row.args)})


@router.get("/skills")
def list_skills() -> list[str]:
    return skill_names()


@router.get("", response_model=list[RunItem])
def list_runs(session: SessionDep, limit: int = Query(20, ge=1, le=100)):
    rows = session.exec(select(SkillRun).order_by(SkillRun.id.desc()).limit(limit)).all()
    return [_item(row) for row in rows]


@router.get("/{run_id}", response_model=RunOut)
def get_run(run_id: int, session: SessionDep):
    row = session.get(SkillRun, run_id)
    if row is None:
        raise HTTPException(404, "No such run.")
    return _item(row, RunOut)


@router.post("", response_model=RunOut)
def start(body: StartBody, session: SessionDep):
    return launch(session, body.skill, f"/{body.skill} {body.args}".strip(), body.args)


# Called with (engine, final text, Claude session id) when a run ends done.
OnDone = Callable[[Engine, str, str], None]
# Per skill: called with the engine after any run of it ends done, after the
# caller's own on_done. A module registers here at import (oss.py does).
AFTER_RUN: dict[str, Callable[[Engine], None]] = {}


def launch(session: Session, skill: str, prompt: str, args: str = "", resume: str = "",
           on_done: OnDone | None = None, allowed_tools: list[str] = ALLOWED_TOOLS,
           after_run: bool = True) -> RunOut:
    """
    Starts one run of `skill` with `prompt` as Claude's message, or continues
    Claude session `resume` with it. `on_done` runs only when the run ends
    done, before its row says so. `allowed_tools` narrows the allowlist for a
    run that reads someone else's text; DENIED_TOOLS always applies.
    `after_run=False` skips the skill's AFTER_RUN hook (a summary run imports nothing).
    """
    folder = job_search()
    # An exact folder name, so "../x" or "a/b" can never match.
    if skill not in skill_names():
        raise HTTPException(404, f"No skill called /{skill} in {folder}/.claude/skills.")
    # claude reads a value starting with "-" as a flag ("--permission-mode=..."
    # would be one): a leading space keeps a chat message plain text.
    if prompt.startswith("-"):
        prompt = " " + prompt
    command = [
        providers.claude_binary(), "-p", prompt,
        *(["--resume", resume] if resume else []),
        "--output-format", "stream-json", "--verbose",
        "--setting-sources", "project",
        "--permission-mode", "dontAsk",
        # The skills cd here to run app.cli; dontAsk refuses a cd outside the run's dirs.
        "--add-dir", str(Path(__file__).resolve().parents[1]),
        "--allowedTools", *allowed_tools,
        "--disallowedTools", *DENIED_TOOLS,
    ]
    chosen = providers.current(session)
    if chosen.name == "claude_code" and chosen.model:
        command += ["--model", chosen.model]

    with _start_lock:
        # A cancelled run's group may still be dying, so a live process counts too.
        live = [run_id for run_id, process in _processes.items() if process.poll() is None]
        busy = select(SkillRun).where(
            SkillRun.skill == skill, or_(SkillRun.status == "running", col(SkillRun.id).in_(live))
        )
        if session.exec(busy).first():
            raise HTTPException(409, f"/{skill} is already running.")
        row = _spawn(session, SkillRun(skill=skill, args=args), command, folder, on_done, after_run)
    return _item(row, RunOut)


def _spawn(session: Session, row: SkillRun, command: list[str], folder: Path, on_done: OnDone | None,
           after_run: bool = True) -> SkillRun:
    # The row first, so a process never runs without one.
    session.add(row)
    session.flush()
    try:
        process = subprocess.Popen(
            command,
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            # Merged, so a crash before any JSON still lands in the log.
            stderr=subprocess.STDOUT,
            text=True,
            # Its own process group, so a cancel can kill whatever it started.
            start_new_session=True,
        )
    except OSError as exc:
        session.rollback()
        raise HTTPException(503, f"Claude Code would not start: {exc}. Check HIRED_CLAUDE_PATH.")
    row.pid = process.pid
    session.add(row)
    session.commit()
    session.refresh(row)
    _processes[row.id] = process
    threading.Thread(target=_watch, args=(session.get_bind(), row.id, process, on_done, row.skill if after_run else ""), daemon=True).start()
    return row


@router.post("/{run_id}/cancel", response_model=RunOut)
def cancel(run_id: int, session: SessionDep):
    row = session.get(SkillRun, run_id)
    if row is None:
        raise HTTPException(404, "No such run.")
    if row.status == "running":
        cancel_run(session.get_bind(), run_id)
        session.refresh(row)
    return _item(row, RunOut)


def cancel_run(engine: Engine, run_id: int) -> None:
    _stop(engine, [run_id])


def cancel_all(engine: Engine) -> None:
    """At shutdown: cancel every run this Hired started that is still going."""
    _stop(engine, [run_id for run_id, process in _processes.items() if process.poll() is None])


def _stop(engine: Engine, run_ids: list[int]) -> None:
    """
    Mark runs cancelled and stop their whole process groups: SIGTERM to every
    group, one shared grace period, then SIGKILL.
    """
    stopping = []
    for run_id in run_ids:
        process = _processes.get(run_id)
        if process is not None and process.poll() is not None:
            continue  # it already exited: the watcher records how
        # Status first, so the watcher sees the exit as a cancel, not a failure.
        _save(engine, run_id, status="cancelled", finished_at=now())
        if process is not None:
            _signal(process.pid, signal.SIGTERM)
            stopping.append(process)
    deadline = time.monotonic() + KILL_AFTER_SECONDS
    for process in stopping:
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=max(0, deadline - time.monotonic()))
    for process in stopping:
        # Its children may outlive it, so the group gets SIGKILL either way.
        _signal(process.pid, signal.SIGKILL)


def _signal(pgid: int, sig: int) -> None:
    # PermissionError: macOS refuses to signal a group holding only zombies.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


def recover(engine: Engine) -> None:
    """
    At startup: every row still `running` belongs to a Hired that died. Kill its
    process group if the pid is still a claude leading its own group (pids are
    reused, so anything else is left alone), and mark it interrupted. Never re-run.
    """
    with Session(engine) as session:
        rows = session.exec(select(SkillRun).where(SkillRun.status == "running")).all()
        for row in rows:
            if row.pid and _is_our_claude(row.pid):
                _signal(row.pid, signal.SIGKILL)
            row.status = "interrupted"
            row.finished_at = now()
            session.add(row)
        session.commit()


def _is_our_claude(pid: int) -> bool:
    # ponytail: if the claude leader died but its children live on, its group is
    # left alone, since nothing proves they are ours. Skill helpers are short.
    try:
        if os.getpgid(pid) != pid:  # every run leads its own group
            return False
    except ProcessLookupError:
        return False
    found = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True)
    words = found.stdout.split()
    # stream-json marks a headless run: a chat in a terminal also leads its group.
    return "stream-json" in words and any(Path(word).name == "claude" for word in words)


def _watch(engine: Engine, run_id: int, process: subprocess.Popen, on_done: OnDone | None = None, skill: str = "") -> None:
    lines: list[str] = []
    result: dict = {}
    try:
        _read(engine, run_id, process, lines, result)
    except Exception as exc:  # never leave the row running with an unread pipe
        _signal(process.pid, signal.SIGKILL)
        lines.append(f"! Hired stopped reading the run: {exc!r}")
        result.update(is_error=True, result=f"Hired stopped reading the run: {exc!r}")
    code = process.wait()
    ok = code == 0 and not result.get("is_error")
    error = ""
    if not ok:
        tail = [line for line in lines if line.strip()]
        error = str(result.get("result") or "") or (tail[-1] if tail else f"claude exited with code {code}.")
    if ok and on_done and _status(engine, run_id) == "running":  # a cancelled run saves nothing
        # Before the row says done, so whoever polls the run finds the result saved.
        try:
            on_done(engine, str(result.get("result") or ""), result.get("session_id", ""))
        except Exception as exc:
            ok, error = False, f"Hired could not save the result: {exc!r}"
    if ok and (after := AFTER_RUN.get(skill)) and _status(engine, run_id) == "running":
        # Also before done; a failing hook is logged and never fails the run.
        try:
            after(engine)
        except Exception as exc:
            lines.append(f"! Hired's after-run step failed: {exc!r}")
    _save(engine, run_id, output="\n".join(lines), status="done" if ok else "failed",
          exit_code=code, error=error, finished_at=now(), session_id=result.get("session_id", ""))
    # Only after the save: until then a cancel sees the exited process and leaves the row alone.
    _processes.pop(run_id, None)


def _read(engine: Engine, run_id: int, process: subprocess.Popen, lines: list[str], result: dict) -> None:
    flushed = time.monotonic()
    assert process.stdout
    for raw in process.stdout:
        try:
            event = json.loads(raw)
        except ValueError:
            event = None
        if isinstance(event, dict):
            lines += readable(event)
            if event.get("type") == "system" and event.get("subtype") == "init":
                result["session_id"] = event.get("session_id") or ""
            if event.get("type") == "result":
                result.update(event)
        elif raw.strip():
            lines.append(raw.rstrip())
        if time.monotonic() - flushed >= FLUSH_SECONDS:
            _save(engine, run_id, output="\n".join(lines))
            flushed = time.monotonic()


def _status(engine: Engine, run_id: int) -> str | None:
    with Session(engine) as session:
        row = session.get(SkillRun, run_id)
        return row.status if row else None


def _save(engine: Engine, run_id: int, **fields) -> None:
    with Session(engine) as session:
        row = session.get(SkillRun, run_id)
        if row is None:
            return
        if row.status != "running":
            # A cancel already ended it: keep its status and time.
            fields = {k: v for k, v in fields.items() if k not in ("status", "finished_at")}
        for name, value in fields.items():
            setattr(row, name, value)
        session.add(row)
        session.commit()


def readable(event: dict) -> list[str]:
    """One stream-json event as log lines: what Claude said, tools by name, refusals spelled out."""
    kind = event.get("type")
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    # A plain-string message or content is the prompt or a notice, not a block list.
    content = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    if kind == "assistant":
        out = []
        for block in content:
            if block.get("type") == "text" and block.get("text", "").strip():
                out.append(block["text"].strip())
            elif block.get("type") == "tool_use":
                out.append(f"> {block.get('name')} {_brief(block.get('input'))}".rstrip())
        return out
    if kind == "user":
        return [
            f"  ! {_brief(block.get('content'), 300)}"
            for block in content
            if block.get("type") == "tool_result" and block.get("is_error")
        ]
    if kind == "result":
        # Its result text repeats Claude's last message, or is the error saved apart.
        return [
            f"Refused (not in the allowlist): {d.get('tool_name')} {_brief(d.get('tool_input'))}".rstrip()
            for d in event.get("permission_denials") or []
        ]
    return []


def _brief(value, limit: int = 100) -> str:
    """The first string worth showing from a tool's input or result, cut short."""
    if isinstance(value, dict):
        value = next((v for v in value.values() if isinstance(v, str)), "")
    elif isinstance(value, list):
        value = " ".join(b.get("text", "") for b in value if isinstance(b, dict))
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"
