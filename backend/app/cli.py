"""
The tasks from a Claude Code chat, for the /fit, /cv and /profile skills.

In a chat the model is the Claude you are talking to, so there is nothing to
call: `context` prints the same prompt the app would send, and `save` puts the
answer through the same checks the app uses before anything is written.

Run from backend/ (the database path in .env is relative to it):

  .venv/bin/python -m app.cli context fit 42
  .venv/bin/python -m app.cli save fit 42 < answer.json
  .venv/bin/python -m app.cli context cv 42
  .venv/bin/python -m app.cli save cv 42 < answer.json
  .venv/bin/python -m app.cli context profile ~/code/some-repo
  .venv/bin/python -m app.cli save profile < answer.json            # shows the diff
  .venv/bin/python -m app.cli save profile --write < answer.json    # saves a new version

A rejected answer exits 1 with the reason, so the chat can fix it and try once more.
"""

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError
from sqlmodel import Session

from . import fit, generate, tasks
from .db import engine, init_db
from .profile_parser import parse_text
from .providers import ClaudeCode
from .render import filename, render_html, to_pdf
from .tables import Application, current_profile, stamp

PROVIDER = "claude_chat"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    parser.add_argument("step", choices=("context", "save"))
    parser.add_argument("task", choices=("fit", "cv", "profile"))
    parser.add_argument("target", nargs="?", default="", help="application id, or a folder for profile context")
    parser.add_argument("--model", default="claude", help="the model name saved on the row")
    parser.add_argument("--write", action="store_true", help="profile only: save the new version")
    args = parser.parse_args(argv)

    init_db()
    with Session(engine) as session:
        source = current_profile(session)
        if source is None:
            return fail("No profile saved yet.")
        try:
            if args.step == "context":
                print(context(session, args.task, args.target, source.text))
                return 0
            return save(session, args, source)
        except (tasks.Invalid, ValidationError, ValueError) as error:
            return fail(f"Rejected, nothing was saved: {error}")


def context(session: Session, task: str, target: str, text: str) -> str:
    # Built as for Claude Code: the whole profile, no section picking.
    if task == "profile":
        folder = Path(target).expanduser().resolve()
        if not folder.is_dir():
            raise ValueError(f"No folder at {folder}.")
        return tasks.profile_prompt(text, folder)
    row = application(session, target)
    if task == "fit":
        return tasks.fit_prompt(ClaudeCode(), text, row.jd_text)[0]
    return tasks.cv_prompt(ClaudeCode(), parse_text(text), row.jd_text)[0]


def save(session: Session, args: argparse.Namespace, source) -> int:
    answer = json.loads(sys.stdin.read())

    if args.task == "profile":
        proposal = tasks.check_profile(answer, source.text)
        print(proposal.summary)
        print("\n".join(proposal.diff) or "(no changes)")
        if args.write and proposal.diff:
            from .main import SourceBody, put_source

            saved = put_source(
                SourceBody(text=proposal.text, expected_updated_at=stamp(source.updated_at)), session
            )
            if getattr(saved, "status_code", 200) >= 400:
                return fail(f"Not saved: {saved.body.decode()}")
            print("Saved as a new profile version.")
        elif proposal.diff:
            print("\nNot saved. Run again with --write once approved.")
        return 0

    row = application(session, args.target)
    if args.task == "fit":
        checked = tasks.check_fit(answer, source.text)
        row.fit_json = checked.model_dump()
        row.fit_score = checked.score
        row.fit_reasoning = checked.summary
        row.gaps = [g.requirement for g in checked.gaps]
        row.jd_parsed = fit.parsed(checked).model_dump()
        row.fit_provider, row.fit_model = PROVIDER, args.model
        session.add(row)
        session.commit()
        print(f"Saved fit for #{row.id}: {checked.score}/10, {len(checked.met)} met, {len(checked.gaps)} gaps.")
        return 0

    profile = parse_text(source.text)
    checked = tasks.check_cv(answer, profile)
    cv, flags = generate._assemble(profile, checked.model_dump(), None)
    blocks = [f.message for f in flags if f.type == "block"]
    if blocks:
        return fail("Not saved: " + " ".join(blocks))
    pdf, pages = to_pdf(render_html(profile, cv))
    generate._remember(row, cv)
    row.pdf, row.filename = pdf, filename(profile.identity.name, row.company)
    row.cv_provider, row.model = PROVIDER, args.model
    session.add(row)
    session.commit()
    for flag in flags:
        print(f"{flag.type}: {flag.message}")
    print(f"Saved CV for #{row.id}: {row.filename}, {pages} page{'s' if pages != 1 else ''}.")
    return 0


def application(session: Session, target: str) -> Application:
    row = session.get(Application, int(target)) if target.isdigit() else None
    if row is None:
        raise ValueError(f"No application #{target}. Give the id shown in Hired's job list.")
    return row


def fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
