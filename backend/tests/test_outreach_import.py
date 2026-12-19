"""The outreach log and targets import (people.import_trackers) on a temp Job Search
folder and engine, after and before the migration, the outreach run hook,
cli.py outreach-import, and the startup order. Every name is invented.
See issues/12-outreach/02-outreach-log-and-targets-import.md."""

import shutil
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import auth, cli, db, people, runs, today
from app.tables import Application, Person
from test_gmail import PASSWORD, make_client
from test_people import seed, snapshot

FIXTURES = Path(__file__).parent / "fixtures"
D = date.fromisoformat


def job_search(root: Path) -> Path:
    folder = root / "outreach"
    folder.mkdir(parents=True)
    shutil.copy(FIXTURES / "outreach-log.md", folder / "outreach-log.md")
    for part in "AB":
        shutil.copy(FIXTURES / f"outreach-targets-{part}.md", folder / f"targets-{part}.md")
    return root


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    seed(engine)
    return engine


@pytest.fixture
def no_json(engine):
    """The same applications with no outreach JSON: the log alone fills people."""
    with Session(engine) as session:
        for app in session.exec(select(Application)):
            app.outreach = []
            session.add(app)
        session.commit()
    return engine


def run_import(engine, folder: Path) -> dict:
    with Session(engine) as session:
        return people.import_trackers(session, folder)


def migrate(engine) -> None:
    with Session(engine) as session:
        people.migrate(session)


def everyone(engine) -> dict[str, Person]:
    with Session(engine) as session:
        return {p.name: p for p in session.exec(select(Person))}


def test_the_log_imports_its_people(no_json, tmp_path):
    engine = no_json
    result = run_import(engine, job_search(tmp_path))
    assert result["errors"] == []
    rows = everyone(engine)
    # 13 rows, one naming two people
    assert len(rows) == 14
    ravi, anika = rows["Ravi Kapoor"], rows["Anika Rao"]
    assert (ravi.company, ravi.title, ravi.application_id, ravi.sent_on, ravi.follow_up_due) == (
        "Molar Health", "founder and CTO", None, D("2026-12-13"), D("2026-12-20"))
    assert (anika.company, anika.title) == ("Molar Health", "co-founder")
    claire = rows["Claire Dubois"]
    assert (claire.application_id, claire.channel, claire.sent_on) == (None, "linkedin", D("2026-12-12"))
    assert claire.notes.startswith("Applied on a job board")
    paul = rows["Paul Moreno"]
    assert (paul.sent_on, paul.accepted_on, paul.follow_up_due) == (D("2026-11-30"), None, D("2026-12-07"))
    mei = rows["Mei Lin"]  # "sent (date not recorded)" and a free-text follow-up are ignored
    assert (mei.sent_on, mei.accepted_on, mei.follow_up_due, mei.application_id) == (
        None, D("2026-12-07"), None, None)
    desk = rows["Talent Desk"]
    assert (desk.channel, desk.application_id, desk.follow_up_due, desk.title) == (
        "email", 131, D("2026-12-20"), "")
    assert rows["Sami Haddad"].application_id == 170
    assert rows["Lena Brooks"].title == "COO and co-founder, instead of the CEO"


def kinds(p: Person) -> list[tuple]:
    return [(m["kind"], m["sent_at"]) for m in p.messages]


@pytest.mark.parametrize("migrate_first", [True, False])
def test_a_log_only_person_gets_its_sections_messages_and_json_people_keep_theirs(engine, tmp_path, migrate_first):
    folder = job_search(tmp_path)
    if migrate_first:
        migrate(engine)
    run_import(engine, folder)
    migrate(engine)
    rows = everyone(engine)
    claire = rows["Claire Dubois"]
    assert kinds(claire) == [("connection_note", None), ("message", None)]
    assert claire.messages[0]["text"].startswith("Hi Claire I applied for the Founding Full-Stack role")
    assert claire.messages[1]["text"] == ("Hi Claire thanks for connecting. I applied for the Founding Full-Stack "
                                          "Engineer role.\n\nI built a clinic system on my own that is live. "
                                          "Portfolio is example.com/portfolio.")
    assert all(not m["from_them"] for m in claire.messages)
    # From the JSON, whichever ran first
    assert rows["Mei Lin"].messages[0]["text"] == (
        "Hi Mei, I applied for the engineering role at Kinda Health and would like to connect.")
    assert kinds(rows["Talent Desk"]) == [("follow_up", "2026-12-13")]
    assert rows["Ravi Kapoor"].messages == [] and rows["Anika Rao"].messages == []


def test_section_labels_give_the_kind_and_sent_date(engine, tmp_path):
    """Without the JSON (no migration), the log's sections are the only messages."""
    run_import(engine, job_search(tmp_path))
    rows = everyone(engine)
    assert kinds(rows["Sami Haddad"]) == []  # from the JSON's application, which owns its messages
    with Session(engine) as session:
        for p in session.exec(select(Person)):
            p.messages = []
            session.add(p)
        session.commit()
    # Clear the JSON so the log's sections are all there is.
    with Session(engine) as session:
        from app.tables import Application
        for a in session.exec(select(Application)):
            a.outreach = []
            session.add(a)
        session.commit()
    run_import(engine, job_search(tmp_path / "again"))
    rows = everyone(engine)
    assert kinds(rows["Sami Haddad"]) == [("connection_note", "2026-12-08")]
    assert kinds(rows["Talent Desk"]) == [("email", "2026-12-13")]
    assert kinds(rows["Leo Tran"]) == [("connection_note", None), ("message", "2026-12-12")]
    assert kinds(rows["Dario Conti"]) == [("connection_note", None), ("follow_up", None)]
    # The blockquote under the "## Update" heading belongs to no section.
    assert kinds(rows["Paul Moreno"]) == [("connection_note", None), ("message", None)]


def test_json_and_log_people_merge_into_one_each(engine, tmp_path):
    migrate(engine)
    run_import(engine, job_search(tmp_path))
    rows = everyone(engine)
    # 17 from the JSON, plus Claire Dubois, Ravi Kapoor and Anika Rao from the log only
    assert len(rows) == 20
    assert {"Claire Dubois", "Ravi Kapoor", "Anika Rao"} <= set(rows)
    assert rows["Claire Dubois"].application_id is None and rows["Ravi Kapoor"].application_id is None
    assert (rows["Owen Park"].application_id, rows["Mei Lin"].application_id) == (95, 187)


def test_a_second_import_adds_and_changes_nothing(engine, tmp_path):
    folder = job_search(tmp_path)
    migrate(engine)
    run_import(engine, folder)
    first = snapshot(engine)
    result = run_import(engine, folder)
    assert (result["counts"]["created"], result["counts"]["changed"], result["counts"]["research"]) == (0, 0, 0)
    assert snapshot(engine) == first


def test_an_import_never_overwrites_a_date_already_set(engine, tmp_path):
    migrate(engine)
    with Session(engine) as session:
        ivy = session.exec(select(Person).where(Person.key == "ivy sutton")).one()
        ivy.accepted_on = D("2026-12-09")  # set by mail
        session.add(ivy)
        session.commit()
    run_import(engine, job_search(tmp_path))
    assert everyone(engine)["Ivy Sutton"].accepted_on == D("2026-12-09")


def test_at_startup_the_logs_real_dates_land_before_the_migrations_guesses(monkeypatch, tmp_path):
    """Ivy's JSON contact is accepted with no date, so the migration would guess
    its created date (2026-11-30); the log has the real one (2026-12-02)."""
    from app.settings import get_settings

    app, engine = make_client(monkeypatch)
    monkeypatch.setattr(db, "engine", engine)
    seed(engine)
    job_search(Path(get_settings().job_search_dir))
    with TestClient(app):
        pass
    app.dependency_overrides.clear()
    auth.reset_gate()
    rows = everyone(engine)
    assert rows["Ivy Sutton"].accepted_on == D("2026-12-02")
    assert len(rows) == 20


def test_targets_create_nobody_and_append_research_once(engine, tmp_path):
    folder = job_search(tmp_path)
    migrate(engine)
    before = set(everyone(engine))
    result = run_import(engine, folder)
    rows = everyone(engine)
    # Hugo Varga, Pavel Hale and Kai Moreno are research only
    assert set(rows) == before | {"Claire Dubois", "Ravi Kapoor", "Anika Rao"}
    assert result["counts"]["research"] == 3
    nadia = rows["Nadia Hale"]
    assert nadia.notes.startswith("Research (targets-A.md): Chief Technology Officer.")
    assert rows["Ivy Sutton"].notes.startswith("Invented note: Ivy")  # appended, never replaced
    assert "https://people.example/nadiahale" in nadia.notes
    assert "https://www.linkedin.com/in/example-nadia-hale" in nadia.notes
    assert "Rosa Whitfield" in nadia.notes and "Felix Grant" in nadia.notes
    tomas = rows["Tomas Reyes"]
    assert "https://craft.example/harbor-stays" in tomas.notes and "Clara Benoit" in tomas.notes
    assert "Marek Novak" in rows["Ivy Sutton"].notes
    assert "Ines Moreau" not in rows["Lena Brooks"].notes  # Wavelet's primary is someone else
    assert run_import(engine, folder)["counts"]["research"] == 0
    assert everyone(engine)["Nadia Hale"].notes == nadia.notes


def test_targets_fill_an_empty_title_only(no_json, tmp_path):
    engine = no_json
    run_import(engine, job_search(tmp_path))  # Tomas has no title from the log
    rows = everyone(engine)
    assert rows["Tomas Reyes"].title == "Co-Founder & CEO"
    assert rows["Lena Brooks"].title == "COO and co-founder, instead of the CEO"


@pytest.mark.parametrize("content", [None, b"# Outreach log\n\nNo table here.\n", b"\xff\xfe broken"])
def test_a_missing_or_broken_log_is_reported_and_keeps_the_rows(engine, tmp_path, content):
    folder = job_search(tmp_path)
    run_import(engine, folder)
    first = snapshot(engine)
    log = folder / "outreach/outreach-log.md"
    if content is None:
        log.unlink()
    else:
        log.write_bytes(content)
    result = run_import(engine, folder)
    assert [e["file"] for e in result["errors"]] == ["outreach/outreach-log.md"]
    assert snapshot(engine) == first


def test_a_missing_targets_file_is_reported_and_the_log_still_imports(engine, tmp_path):
    folder = job_search(tmp_path)
    (folder / "outreach/targets-B.md").unlink()
    result = run_import(engine, folder)
    assert result["errors"] == [{"file": "outreach/targets-B.md", "message": "not found"}]
    assert "Claire Dubois" in everyone(engine)


def test_the_files_are_never_changed(engine, tmp_path):
    folder = job_search(tmp_path)
    before = {f: f.read_bytes() for f in (folder / "outreach").iterdir()}
    migrate(engine)
    run_import(engine, folder)
    assert {f: f.read_bytes() for f in (folder / "outreach").iterdir()} == before


def test_an_outreach_run_re_imports():
    assert runs.AFTER_RUN["outreach"] is people.import_safely


def test_cli_outreach_import(monkeypatch, tmp_path, capsys):
    folder = job_search(tmp_path)
    monkeypatch.setattr(people, "folder", lambda: folder)
    assert cli.main(["outreach-import"]) == 0
    assert "14 people, 14 created, 0 changed, 2 research" in capsys.readouterr().out
    (folder / "outreach/outreach-log.md").unlink()
    assert cli.main(["outreach-import"]) == 1
    assert "outreach/outreach-log.md: not found" in capsys.readouterr().err


def startup_order(engine, folder: Path) -> dict[str, Person]:
    """As main.py's lifespan: import, migrate, import."""
    run_import(engine, folder)
    migrate(engine)
    run_import(engine, folder)
    return everyone(engine)


def test_at_startup_json_people_keep_their_own_fields_and_still_get_research(engine, tmp_path):
    rows = startup_order(engine, job_search(tmp_path))
    assert rows["Owen Park"].title == "Co-Founder"  # not the log's "co-founder, verified on his LinkedIn"
    assert rows["Dario Conti"].company == "Pitchwell"  # not "Pitchwell (Pitch Well Inc)"
    assert rows["Tomas Reyes"].title == "Co-founder / CEO (current role unverified)"  # not the targets' title
    assert rows["Talent Desk"].channel == "email"
    assert "https://craft.example/harbor-stays" in rows["Tomas Reyes"].notes  # research after the migration
    with Session(engine) as session:
        json_paul = next(c for a in session.exec(select(Application)) for c in a.outreach if c["name"] == "Paul Moreno")
    assert rows["Paul Moreno"].messages == json_paul["messages"]  # not section 1's
    assert run_import(engine, tmp_path)["counts"] | {"people": 0} == {"people": 0, "created": 0, "changed": 0,
                                                                      "research": 0}


def test_a_json_person_with_no_messages_gets_the_logs(engine, tmp_path):
    with Session(engine) as session:
        for app in session.exec(select(Application)):
            if any(c["name"] == "Paul Moreno" for c in app.outreach):
                app.outreach = [{**c, "messages": []} if c["name"] == "Paul Moreno" else c for c in app.outreach]
                session.add(app)
        session.commit()
    paul = startup_order(engine, job_search(tmp_path))["Paul Moreno"]
    assert paul.messages and paul.application_id is not None


def test_a_hired_id_with_no_application_links_nothing(no_json, tmp_path):
    folder = job_search(tmp_path)
    log = folder / "outreach" / "outreach-log.md"
    log.write_text(log.read_text().replace("Hired id 95", "Hired id 999"))
    run_import(no_json, folder)
    assert everyone(no_json)["Owen Park"].application_id is None
