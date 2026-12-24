"""Outreach people: the pure follow-up rule (people.state), fill-only-empty
(people.fill), the migration from Application.outreach (people.migrate) on a
copy of the real JSON, and GET /api/people through the test client.
See issues/12-outreach/prd.md. "Today" is 2026-12-18."""

import json
from datetime import date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import auth, db, people, today
from app.tables import Application, Person
from test_gmail import PASSWORD, make_client

FIXTURES = Path(__file__).parent / "fixtures"
DAY = date(2026, 12, 18)
D = date.fromisoformat


# The rule


def at(person: Person, day: str) -> dict:
    return people.state(person, D(day))


def test_due_seven_days_after_sent():
    p = Person(name="A", key="a", sent_on=D("2026-12-01"))
    assert not at(p, "2026-12-07")["is_due"]
    assert at(p, "2026-12-07")["status_text"] == "Note sent"
    s = at(p, "2026-12-08")
    assert (s["is_due"], s["due"], s["overdue"]) == (True, D("2026-12-08"), 0)
    assert (s["why_lead"], s["why_tail"]) == ("Due today", "one gentle follow-up")
    s = at(p, "2026-12-10")
    assert (s["overdue"], s["why_lead"]) == (2, "2 days overdue")


def test_due_on_accept_for_the_longer_message():
    p = Person(name="A", key="a", sent_on=D("2026-12-01"), accepted_on=D("2026-12-03"))
    s = at(p, "2026-12-03")
    assert (s["is_due"], s["overdue"], s["why_lead"], s["why_tail"]) == (
        True, 0, "Accepted today", "send the longer message")
    s = at(p, "2026-12-12")
    assert (s["overdue"], s["why_lead"], s["draft"]) == (9, "Accepted 9 days ago", "message")


def test_due_seven_days_after_the_longer_message():
    p = Person(name="A", key="a", sent_on=D("2026-12-01"), accepted_on=D("2026-12-03"),
               messaged_on=D("2026-12-04"))
    assert not at(p, "2026-12-10")["is_due"]
    s = at(p, "2026-12-11")
    assert (s["is_due"], s["why_tail"], s["draft"]) == (True, "one gentle follow-up", "follow-up")


def test_nothing_after_the_follow_up_then_stopped_no_reply_a_week_later():
    p = Person(name="A", key="a", sent_on=D("2026-12-01"), followed_up_on=D("2026-12-08"))
    s = at(p, "2026-12-14")
    assert (s["is_due"], s["status"], s["status_text"]) == (False, "followed_up", "Note sent, followed up")
    s = at(p, "2026-12-15")
    assert (s["is_due"], s["status"], s["stopped_reason"], s["status_text"]) == (
        False, "stopped", "no_reply", "Stopped, no reply")
    accepted = Person(name="A", key="a", sent_on=D("2026-12-01"), accepted_on=D("2026-12-02"),
                      messaged_on=D("2026-12-02"), followed_up_on=D("2026-12-09"))
    assert at(accepted, "2026-12-10")["status_text"] == "Accepted, followed up"


def test_a_stored_due_date_never_brings_a_second_follow_up():
    followed = Person(name="A", key="a", sent_on=D("2026-12-01"), followed_up_on=D("2026-12-08"),
                      follow_up_due=D("2026-12-10"))
    assert not at(followed, "2026-12-12")["is_due"]
    assert at(followed, "2026-12-15")["status_text"] == "Stopped, no reply"


@pytest.mark.parametrize("how", ["mail", "by hand"])
def test_an_accept_drops_the_notes_due_date_and_one_picked_after_it_holds(how):
    p = Person(name="A", key="a", sent_on=D("2026-12-14"), follow_up_due=D("2026-12-21"))  # stored for the note
    if how == "mail":
        for f, v in people.fill(p, {"accepted_on": D("2026-12-16")}).items():
            setattr(p, f, v)
    else:
        people.accept(p, D("2026-12-16"))
    s = at(p, "2026-12-16")
    assert (s["is_due"], s["why_tail"]) == (True, "send the longer message")

    people.remind(p, D("2026-12-28"), D("2026-12-16"))
    assert not at(p, "2026-12-27")["is_due"]
    s = at(p, "2026-12-28")
    assert (s["is_due"], s["overdue"], s["why_tail"]) == (True, 0, "send the longer message")
    # The same accept seen again (each mail sort, a corrected date) keeps the picked date.
    assert people.fill(p, {"accepted_on": D("2026-12-16")}) == {}
    people.accept(p, D("2026-12-15"))
    assert p.follow_up_due == D("2026-12-28")


def test_a_note_recorded_after_its_accept_leaves_the_longer_message_due():
    p = Person(name="A", key="a", accepted_on=D("2026-12-16"))
    people.record_sent(p, D("2026-12-16"))
    assert at(p, "2026-12-16")["why_tail"] == "send the longer message"


def test_an_explicit_due_date_wins():
    p = Person(name="A", key="a", sent_on=D("2026-12-01"), follow_up_due=D("2026-12-20"))
    assert not at(p, "2026-12-18")["is_due"]  # computed would be Dec 8
    assert at(p, "2026-12-20")["is_due"]
    early = Person(name="A", key="a", sent_on=D("2026-12-14"), follow_up_due=D("2026-12-15"))
    assert at(early, "2026-12-16")["overdue"] == 1


def test_replied_stopped_and_never_sent_are_never_due():
    past = D("2026-12-01")
    replied = Person(name="A", key="a", sent_on=past, replied_on=D("2026-12-02"), follow_up_due=past)
    stopped = Person(name="A", key="a", sent_on=past, stopped_on=D("2026-12-02"), stopped_reason="by_hand",
                     follow_up_due=past)
    drafted = Person(name="A", key="a", follow_up_due=past)
    assert [at(p, "2026-12-18")["is_due"] for p in (replied, stopped, drafted)] == [False] * 3
    assert [at(p, "2026-12-18")["status_text"] for p in (replied, stopped, drafted)] == [
        "Replied", "Stopped", "Not sent"]


# Fill only what is empty


def test_fill_never_overwrites_a_filled_date():
    p = Person(name="A", key="a", accepted_on=D("2026-12-05"))
    assert people.fill(p, {"accepted_on": D("2026-12-01"), "sent_on": D("2026-11-30")}) == {
        "sent_on": D("2026-11-30")}


def test_fill_adds_messages_only_to_a_person_with_none():
    msg = [{"kind": "message", "text": "hi", "sent_at": None, "from_them": False}]
    had = Person(name="A", key="a", messages=[{"kind": "email", "text": "old", "sent_at": None, "from_them": False}])
    assert people.fill(had, {"messages": msg}) == {}
    assert people.fill(Person(name="A", key="a"), {"messages": msg}) == {"messages": msg}


def test_name_key():
    assert people.name_key("  Renée  Laborde (CTO) ") == "renee laborde"


# The migration


def seed(engine) -> None:
    """The 16 real applications that carry outreach JSON, with their real ids."""
    with Session(engine) as session:
        for app_id, row in json.loads((FIXTURES / "outreach-applications.json").read_text()).items():
            session.add(Application(id=int(app_id), company=row["company"], role="Dev", jd_text="", fit_score=7,
                                    fit_reasoning="", status="applied", outreach=row["outreach"]))
        session.commit()


def raw_outreach(engine) -> list:
    with engine.connect() as connection:
        return connection.execute(text("SELECT id, outreach FROM application ORDER BY id")).all()


def snapshot(engine) -> list:
    with Session(engine) as session:
        return [p.model_dump() for p in session.exec(select(Person).order_by(Person.id))]


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    seed(engine)
    return engine


def test_migration_creates_every_person_from_the_json(engine):
    before = raw_outreach(engine)
    with Session(engine) as session:
        assert people.migrate(session) == 17
    with Session(engine) as session:
        rows = {p.name: p for p in session.exec(select(Person))}
    assert len(rows) == 17
    owen = rows["Owen Park"]
    assert (owen.application_id, owen.company, owen.title, owen.channel, owen.legacy_id) == (
        95, "Pulsefit", "Co-Founder", "linkedin", "398b49e3")
    assert owen.link == "https://www.linkedin.com/in/example-owen-park/"
    assert owen.notes.startswith("Invented note: Owen works at Pulsefit")
    assert [m["kind"] for m in owen.messages] == ["connection_note", "message"]
    assert (owen.sent_on, owen.follow_up_due) == (D("2026-12-14"), D("2026-12-21"))
    desk = rows["Talent Desk"]
    assert (desk.channel, desk.followed_up_on) == ("email", D("2026-12-13"))
    assert rows["Leo Tran"].messaged_on == D("2026-12-12")
    assert rows["Renée Laborde"].key == "renee laborde"
    # drafted: never sent; accepted: sent and accepted on the note's date
    assert rows["Tomas Reyes"].sent_on is None
    mei = rows["Mei Lin"]
    assert (mei.sent_on, mei.accepted_on, mei.follow_up_due) == (D("2026-12-07"), D("2026-12-07"), None)
    # status sent with nothing sent: the contact's created date
    assert rows["Ethan Cole"].sent_on == D("2026-12-13")
    assert raw_outreach(engine) == before


def test_a_rerun_adds_and_changes_nothing(engine):
    with Session(engine) as session:
        people.migrate(session)
    first = snapshot(engine)
    with Session(engine) as session:
        assert people.migrate(session) == 0
    assert snapshot(engine) == first


def test_the_migration_never_overwrites_a_date_already_recorded(engine):
    with Session(engine) as session:
        people.migrate(session)
        mei = session.exec(select(Person).where(Person.key == "mei lin")).one()
        mei.accepted_on = D("2026-12-09")  # set by mail
        session.add(mei)
        session.commit()
    with Session(engine) as session:
        people.migrate(session)
        assert session.exec(select(Person).where(Person.key == "mei lin")).one().accepted_on == D("2026-12-09")


# GET /api/people


@pytest.fixture
def api(monkeypatch):
    app, engine = make_client(monkeypatch)
    monkeypatch.setattr(today, "local_day", lambda: DAY)
    monkeypatch.setattr(db, "engine", engine)  # startup migrates this database
    seed(engine)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def test_people_page(api):
    body = api.get("/api/people").json()
    assert body["counts"] == {"people": 17, "accepted": 2, "replied": 0}
    assert [p["name"] for p in body["due"]][:2] == ["Ivy Sutton", "Lena Brooks"]  # accepted 18 days ago
    assert {p["name"] for p in body["due"]} == {
        "Lena Brooks", "Nadia Hale", "Grant Ellis", "Ivy Sutton", "Sami Haddad", "Paul Moreno",
        "Dario Conti", "Mei Lin", "Hao Wen", "Julien Moreau"}
    mei = next(p for p in body["due"] if p["name"] == "Mei Lin")
    assert (mei["company"], mei["application_id"], mei["why_lead"], mei["why_tail"], mei["overdue"]) == (
        "Kinda Health", 187, "Accepted 11 days ago", "send the longer message", 11)
    sami = next(p for p in body["due"] if p["name"] == "Sami Haddad")
    assert (sami["why_lead"], sami["last_touch"]) == ("3 days overdue", "2026-12-08")
    waiting = {p["name"]: p["status_text"] for p in body["waiting"]}
    assert waiting == {"Owen Park": "Note sent", "Talent Desk": "Email sent, followed up",
                       "Ethan Cole": "Note sent", "Leo Tran": "Longer message sent", "Tomas Reyes": "Not sent", "Renée Laborde": "Not sent",
                       "Omar Siddiq": "Not sent"}
    assert [p["name"] for p in body["waiting"]][-3:] == ["Tomas Reyes", "Renée Laborde", "Omar Siddiq"]


def test_people_need_sign_in(monkeypatch):
    app, _ = make_client(monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/people").status_code == 401
    app.dependency_overrides.clear()


# Cutover (feature 16, ticket 06; docs/adr/0008): no tracker import, the migration stays


def test_a_finished_interview_prep_or_outreach_run_imports_nothing():
    import app.main  # noqa: F401  every module's registrations are in

    from app import runs

    assert not {"interview-prep", "outreach"} & set(runs.AFTER_RUN)


def test_startup_imports_leftover_tracker_files_no_more_but_still_migrates_the_json(monkeypatch):
    from app.settings import get_settings

    app, engine = make_client(monkeypatch)
    monkeypatch.setattr(db, "engine", engine)
    seed(engine)
    root = Path(get_settings().job_search_dir)
    (root / "interview").mkdir(parents=True)
    (root / "interview/tracker.md").write_text(
        "| Company | Role | Stage | Next |\n|---|---|---|---|\n| Acme | Dev | Screen DONE | Wait |\n")
    (root / "outreach").mkdir()
    (root / "outreach/outreach-log.md").write_text(
        "Started 2026-11-30.\n\n| # | Company | Person | Channel | Sent |\n|---|---|---|---|---|\n"
        "| 1 | Acme | Zed Quill | LinkedIn | 2026-11-30 |\n")
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        interviews = client.get("/api/interviews").json()
        page = client.get("/api/people").json()
    app.dependency_overrides.clear()
    auth.reset_gate()
    assert interviews["active"] == interviews["closed"] == []
    names = {p["name"] for p in page["due"] + page["waiting"]}
    assert len(names) == 17 and "Zed Quill" not in names  # the JSON's people, migrated; nobody from the log
