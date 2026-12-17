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
  .venv/bin/python -m app.cli context profile ~/code/some-repo --note "new personal project"
  .venv/bin/python -m app.cli save profile < answer.json            # shows the diff
  .venv/bin/python -m app.cli save profile --write < answer.json    # saves a new version

A rejected answer exits 1 with the reason, so the chat can fix it and try once more.

Outreach and the posting's facts go in the same way, through the models the API uses:

  .venv/bin/python -m app.cli outreach 42 < contact.json   # add a person (outreach.Contact)
  .venv/bin/python -m app.cli outreach 42 --update ID < contact.json   # replace that person
  .venv/bin/python -m app.cli info 42 < info.json          # set the sections (outreach.Info)

Mail sorting, to tune the rules (read only, prints counts and never content):

  .venv/bin/python -m app.cli mail-report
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
from .tables import Application, current_profile, now, stamp

PROVIDER = "claude_chat"


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if argv[:1] == ["mail-report"]:
        return mail_report()
    if argv[:1] in (["outreach"], ["info"]):
        return record(argv)
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    parser.add_argument("step", choices=("context", "save"))
    parser.add_argument("task", choices=("fit", "cv", "profile"))
    parser.add_argument("target", nargs="?", default="", help="application id, or a folder for profile context")
    parser.add_argument("--model", default="claude", help="the model name saved on the row")
    parser.add_argument("--write", action="store_true", help="profile only: save the new version")
    parser.add_argument("--note", action="append", default=[], help="profile only: what the person says about the folder")
    args = parser.parse_args(argv)

    init_db()
    with Session(engine) as session:
        source = current_profile(session)
        if source is None:
            return fail("No profile saved yet.")
        try:
            if args.step == "context":
                print(context(session, args.task, args.target, source.text, args.note))
                return 0
            return save(session, args, source)
        except (tasks.Invalid, ValidationError, ValueError) as error:
            return fail(f"Rejected, nothing was saved: {error}")


def record(argv: list[str]) -> int:
    """Add or replace a contact, or set the info sections, on an application."""
    import secrets

    from .outreach import Contact, Info

    parser = argparse.ArgumentParser(prog="python -m app.cli")
    parser.add_argument("what", choices=("outreach", "info"))
    parser.add_argument("target")
    parser.add_argument("--update", metavar="CONTACT_ID", help="outreach only: replace this person")
    args = parser.parse_args(argv)
    init_db()
    with Session(engine) as session:
        try:
            row = application(session, args.target)
            data = json.loads(sys.stdin.read())
            if args.what == "info":
                row.info = Info(**data).model_dump()
                print(f"Saved the posting sections for #{row.id}.")
            else:
                contact = Contact(**data).model_dump()
                people = list(row.outreach)
                if args.update:
                    if not any(c["id"] == args.update for c in people):
                        raise ValueError(f"#{row.id} has no contact {args.update}.")
                    contact["id"] = args.update
                    people = [contact if c["id"] == args.update else c for c in people]
                else:
                    contact["id"] = secrets.token_hex(4)
                    people.append(contact)
                contact["created_at"] = contact["created_at"] or stamp(now())
                row.outreach = people
                print(f"Saved {contact['name']} on #{row.id} (contact id {contact['id']}).")
            session.add(row)
            session.commit()
        except (ValidationError, ValueError) as error:
            return fail(f"Rejected, nothing was saved: {error}")
    return 0


def context(session: Session, task: str, target: str, text: str, notes: list[str] = ()) -> str:
    # Built as for Claude Code: the whole profile, no section picking.
    if task == "profile":
        folder = Path(target).expanduser().resolve()
        if not folder.is_dir():
            raise ValueError(f"No folder at {folder}.")
        return tasks.profile_prompt(text, folder, list(notes))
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


def mail_report() -> int:
    """Dry run of the sorter over the stored mail: counts per kind and per rule.
    Never prints a subject, name, address or body. Writes nothing, and reads
    only columns that predate sorting, so it needs no migration."""
    from collections import Counter
    from types import SimpleNamespace

    from sqlmodel import select

    from . import mail
    from .tables import Mail

    with Session(engine) as session:
        me, apps = mail.inputs(session)
        fields = (Mail.from_name, Mail.from_address, Mail.subject, Mail.body, Mail.labels)
        results = [
            mail.sort(SimpleNamespace(**dict(zip(("from_name", "from_address", "subject", "body", "labels"), values))), me, apps)
            for values in session.exec(select(*fields))
        ]
    for title, counts in (
        ("kind", Counter(r.kind or "(unsorted)" for r in results)),
        ("rule", Counter(r.rule for r in results)),
    ):
        print(f"By {title}:")
        for name, count in counts.most_common():
            print(f"  {name:<20} {count}")
    print(f"Linked to an application: {sum(r.application_id is not None for r in results)} of {len(results)}")
    return 0


def fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
