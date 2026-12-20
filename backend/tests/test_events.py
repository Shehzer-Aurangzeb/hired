"""Events: GET /api/events through the test client and the event CLI, on rows
seeded directly as the skills write them (no tracker import, ADR 0008).
"Today" is 2026-12-18."""

import io
import sys
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import auth, cli, db, events, today
from app.tables import Event, Lesson
from test_gmail import PASSWORD, make_client

DAY = date(2026, 12, 18)
NOV24 = date(2026, 11, 24)
VOLUNTEER_NOTE = ("(INTERVIEW RESCHEDULED: new slots Dec 2-8) Canopy Circle, Website Lead (remote, 2-5 h/week, "
               "4 months, leads the website team). DEADLINE NOV 20. Apply via Google Form")
DEVWEEK_DETAILS = """- **What it is:** the online hackathon of DeveloperWeek, a big developer conference.
- **What to expect:** about 2.5 weeks to build, part-time is fine.
- **How it's judged:** not posted yet.
- **Who can enter:** anyone above the age of majority.
- **Fit:** 9 = skills 3 + getting in 2 + time 2 + payoff 2."""


def hackathon(name: str, dates: str, where: str, fit: int | None, status: str, note: str = "", **fields) -> Event:
    return Event(kind="hackathon", key=events.key(name), name=name, dates=dates, where=where, fit=fit,
                 status=status, note=note, **events.event_dates(dates, "hackathon", DAY), **fields)


def seed_events(engine) -> None:
    """The events the route and Today tests read, as the skills write them through the CLI."""
    with Session(engine) as session:
        session.add_all([
            hackathon("DeveloperWeek 2027 Hackathon", "Jan 25 – Feb 11, 2027", "Online (Devpost)", 9, "suggested",
                      details=DEVWEEK_DETAILS),
            hackathon("Agent Stack 48 (lablab)", "Dec 11 – Dec 13, 2026", "Online", 7, "watching"),
            hackathon("Hack-Nation 8th Global AI Hackathon", "Jan 30–31, 2027", "Online + city hubs", 6,
                      "confirm date"),
            hackathon('Mila "Hack The High Seas"', "Mar 22–23, 2027", "Montreal, in person", None, "unconfirmed"),
            hackathon("Larpathon", "Dec 22, 2026", "Online (Devpost)", 4, "suggested", "tiny, non-cash prizes"),
            hackathon("AGENTRA 2K26", "until Feb 12, 2027", "Online (Devpost)", 5, "suggested"),
            hackathon("Dark Factory Hackathon (Starfield Labs, BAND Desktop)", "Dec 14 – 21, 2026", "Online", None,
                      "suggested"),
            hackathon("Codegeist 2026 (Atlassian)", "until Dec 22, 2026", "Online (Devpost)", 0, "cant_enter"),
            Event(kind="meetup", key="civic tech toronto", name="Civic Tech Toronto", dates="Nov 24",
                  start=NOV24, end=NOV24, status="open"),
            Event(kind="volunteering", key="canopy circle", name="Canopy Circle", status="acted",
                  note=VOLUNTEER_NOTE),
            Event(kind="volunteering", key="r&e ocean community conservation",
                  name="R&E Ocean Community Conservation", status="acted"),
            Event(kind="volunteering", key="neil squire society", name="Neil Squire Society", status="open"),
        ])
        session.commit()


def lessons(engine) -> list[tuple[date, str, str]]:
    with Session(engine) as session:
        return sorted((l.day, l.event, l.text[:30]) for l in session.exec(select(Lesson)))


def set_field(engine, key: str, **fields) -> None:
    with Session(engine) as session:
        row = session.exec(select(Event).where(Event.key == key)).one()
        for field, value in fields.items():
            setattr(row, field, value)
        session.add(row)
        session.commit()


# Route seam


@pytest.fixture
def api(monkeypatch):
    app, engine = make_client(monkeypatch)
    monkeypatch.setattr(today, "local_day", lambda: DAY)
    seed_events(engine)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        client.engine = engine
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def test_events_needs_sign_in(monkeypatch):
    app, _ = make_client(monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/events").status_code == 401
    app.dependency_overrides.clear()


def test_events_page_carries_an_events_log_whole(api):
    with Session(api.engine) as session:
        row = session.exec(select(Event).where(Event.key == "larpathon")).one()
        row.log = "## Dec 18\n\n- Signed up."
        session.add(row)
        session.commit()
    shown = {e["name"]: e for m in api.get("/api/events").json()["months"] for e in m["events"]}
    assert shown["Larpathon"]["log"] == "## Dec 18\n\n- Signed up."
    assert "details" not in shown["Larpathon"]


def test_events_lists_upcoming_events_by_month(api):
    body = api.get("/api/events").json()
    assert [(m["name"], [(e["name"], e["day"], e["span"]) for e in m["events"]]) for m in body["months"]] == [
        ("December 2026", [("Dark Factory Hackathon (Starfield Labs, BAND Desktop)", 14, "8 days"),
                           ("Larpathon", 22, "1 day")]),
        ("January 2027", [("DeveloperWeek 2027 Hackathon", 25, "18 days"),
                          ("Hack-Nation 8th Global AI Hackathon", 30, "2 days")]),
        ("February 2027", [("AGENTRA 2K26", 12, "deadline")]),
        ("March 2027", [('Mila "Hack The High Seas"', 22, "2 days")]),
    ]
    dw = body["months"][1]["events"][0]
    assert (dw["fit"], dw["status"], dw["where"], dw["kind"]) == (9, "suggested", "Online (Devpost)", "hackathon")
    assert [a["label"] for a in dw["about"]] == ["What it is", "What to expect", "How it's judged", "Who can enter", "Fit"]
    assert dw["about"][0]["text"].startswith("the online hackathon of DeveloperWeek")
    assert event(body, "Larpathon")["about"] == []


def test_an_event_with_no_date_is_listed_last(api):
    with Session(api.engine) as session:
        session.add(Event(kind="hackathon", key="someday hack", name="Someday Hack", dates="2027", status="suggested"))
        session.commit()
    months = api.get("/api/events").json()["months"]
    assert months[-1]["name"] == "No date yet"
    assert [(e["name"], e["day"], e["span"]) for e in months[-1]["events"]] == [("Someday Hack", None, "")]


def event(body: dict, name: str) -> dict | None:
    return next((e for m in body["months"] for e in m["events"] if e["name"] == name), None)


def test_join_shows_the_event_as_joined_and_clear_undoes_it(api):
    larp = event(api.get("/api/events").json(), "Larpathon")
    joined = api.post(f"/api/events/{larp['id']}/join")
    assert joined.status_code == 200 and joined.json()["status"] == "joined"
    assert event(api.get("/api/events").json(), "Larpathon")["status"] == "joined"
    assert api.post(f"/api/events/{larp['id']}/clear").json()["status"] == "suggested"
    assert event(api.get("/api/events").json(), "Larpathon")["decision"] is None


def test_skip_takes_the_event_off_the_page(api):
    larp = event(api.get("/api/events").json(), "Larpathon")
    assert api.post(f"/api/events/{larp['id']}/skip").status_code == 200
    assert event(api.get("/api/events").json(), "Larpathon") is None


def test_a_skipped_event_is_not_on_the_page(api):
    with Session(api.engine) as session:
        larp = session.exec(select(Event).where(Event.name == "Larpathon")).one()
        larp.status = "skipped"
        session.add(larp)
        session.commit()
    assert event(api.get("/api/events").json(), "Larpathon") is None


def test_deciding_an_unknown_event_is_404(api):
    assert api.post("/api/events/9999/join").status_code == 404


def test_only_events_on_the_page_can_be_decided(api):
    with Session(api.engine) as session:
        lead = Event(kind="volunteering", key="v", name="V")
        session.add(lead)
        session.commit()
        lead_id = lead.id
    assert api.post(f"/api/events/{lead_id}/join").status_code == 404
    larp = event(api.get("/api/events").json(), "Larpathon")
    assert api.post(f"/api/events/{larp['id']}/maybe").status_code == 422


# Today seam: today.queue(session, day)


def queue(engine, day: date = DAY) -> dict:
    with Session(engine) as session:
        return today.queue(session, day)


def event_rows(body: dict) -> list[dict]:
    return [r for g in body["groups"] for r in g["rows"] if r["source"] == "events"]


def test_a_fit_9_suggestion_gives_a_decide_row_and_joining_removes_it(api):
    [row] = event_rows(queue(api.engine))
    assert {k: row[k] for k in ("key", "kind", "title", "context", "minutes", "group", "hot", "action")} == {
        "key": "event:developerweek 2027 hackathon", "kind": "Decide", "title": "DeveloperWeek 2027 Hackathon, fit 9",
        "context": "Jan 25 – Feb 11, 2027 · Online (Devpost) · join or skip", "minutes": 1, "group": "later",
        "hot": False, "action": {"type": "open", "route": "/events", "label": "Open"},
    }
    dw = event(api.get("/api/events").json(), "DeveloperWeek 2027 Hackathon")
    api.post(f"/api/events/{dw['id']}/join")
    assert event_rows(queue(api.engine)) == []
    api.post(f"/api/events/{dw['id']}/skip")
    assert event_rows(queue(api.engine)) == []


def test_a_decide_row_is_hot_within_7_days_and_gone_once_past(api):
    # Hot over the same 7 days This week shows: Jan 25 is hot from Jan 19.
    assert [r["hot"] for r in event_rows(queue(api.engine, date(2027, 1, 19)))] == [True]
    assert [r["hot"] for r in event_rows(queue(api.engine, date(2027, 1, 18)))] == [False]
    assert [r["hot"] for r in event_rows(queue(api.engine, date(2027, 1, 26)))] == [False]  # started, still undecided
    assert event_rows(queue(api.engine, date(2027, 2, 12))) == []


def test_week_lists_the_events_starting_in_the_next_7_days(api):
    # Dark Factory started Dec 14; Codegeist (Dec 22) only has a deadline and can't be entered.
    assert queue(api.engine)["week"] == [
        {"date": date(2026, 12, 22), "dow": "TUE", "day": 22, "what": "Larpathon", "note": "Online (Devpost) · fit 4"},
    ]
    larp = event(api.get("/api/events").json(), "Larpathon")
    api.post(f"/api/events/{larp['id']}/skip")
    assert queue(api.engine)["week"] == []
    assert queue(api.engine, date(2026, 12, 15))["week"] == []  # Dec 22 is 7 days out


def test_the_events_badge_counts_open_decide_rows(api):
    assert api.get("/api/nav/counts").json()["events"] == {"count": 1, "hot": False}
    api.put("/api/today/marks", json={"key": "event:developerweek 2027 hackathon", "state": "dismissed"})
    assert api.get("/api/nav/counts").json()["events"] == {"count": 0, "hot": False}


def test_the_events_badge_is_hot_when_a_decide_row_is(api, monkeypatch):
    monkeypatch.setattr(today, "local_day", lambda: date(2027, 1, 20))
    assert api.get("/api/nav/counts").json()["events"] == {"count": 1, "hot": True}


def test_a_skipped_event_is_not_in_the_week(api):
    with Session(api.engine) as session:
        larp = session.exec(select(Event).where(Event.name == "Larpathon")).one()
        larp.status = "skipped"
        session.add(larp)
        session.commit()
    assert queue(api.engine)["week"] == []


def test_the_header_counts_leads_in_progress(api):
    assert api.get("/api/events").json()["volunteering"] == "Volunteering: 2 leads in progress"


def test_the_header_says_covered_once_a_lead_is_committed(api):
    set_field(api.engine, "canopy circle", committed=True, note="Website Co-Lead, Jan to Apr, 2-5 h/week")
    assert api.get("/api/events").json()["volunteering"] == \
        "Volunteering is covered: Canopy Circle, Website Co-Lead, Jan to Apr, 2-5 h/week"


def test_the_covered_line_takes_the_role_from_the_lead_note(api):
    set_field(api.engine, "canopy circle", committed=True)
    assert api.get("/api/events").json()["volunteering"] == ("Volunteering is covered: Canopy Circle, "
        "Website Lead (remote, 2-5 h/week, 4 months, leads the website team)")


def test_no_header_without_volunteering_rows(api):
    with Session(api.engine) as session:
        for row in session.exec(select(Event).where(Event.kind == "volunteering")):
            session.delete(row)
        session.commit()
    assert api.get("/api/events").json()["volunteering"] is None


def test_volunteering_is_never_an_event_row_a_decide_row_or_in_the_week(api):
    # Dated within the week and fit 9, so only the kind keeps it out.
    set_field(api.engine, "canopy circle", start=date(2026, 12, 20), end=date(2026, 12, 20), fit=9,
              status="suggested")
    names = [e["name"] for m in api.get("/api/events").json()["months"] for e in m["events"]]
    assert "Canopy Circle" not in names
    got = queue(api.engine)
    assert not any("Canopy Circle" in r["title"] for g in got["groups"] for r in g["rows"])
    assert all(w["what"] != "Canopy Circle" for w in got["week"])


def test_an_upcoming_meetup_is_listed_as_a_meetup(api):
    set_field(api.engine, "civic tech toronto", start=date(2026, 12, 22), end=date(2026, 12, 22))
    events_ = [e for m in api.get("/api/events").json()["months"] for e in m["events"]]
    assert [(e["kind"], e["day"]) for e in events_ if e["name"] == "Civic Tech Toronto"] == [("meetup", 22)]


# CLI seam: cli.main on the api's database, then GET /api/events


@pytest.fixture
def cli_api(api, monkeypatch):
    monkeypatch.setattr(db, "engine", api.engine)
    return api


def run_cli(capsys, *argv) -> tuple[int, str]:
    """Exit code and everything printed."""
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


def page(api) -> dict:
    return api.get("/api/events").json()


@pytest.mark.parametrize("text, start, end, deadline", [
    ("Dec 28 – Jan 3, 2027", date(2026, 12, 28), date(2027, 1, 3), None),
    ("Dec 30, 2026 – Jan 2, 2027", date(2026, 12, 30), date(2027, 1, 2), None),
    ("until Jan 11–25, 2027", None, None, date(2027, 1, 25)),
    ("Feb 30, 2027", None, None, None),
])
def test_dates_across_the_new_year_and_ranged_deadlines(text, start, end, deadline):
    assert events.event_dates(text, "hackathon", DAY) == {"start": start, "end": end, "deadline": deadline}


def test_cli_event_add_parses_the_dates(cli_api, capsys):
    code, out = run_cli(capsys, "event", "add", "--kind", "hackathon", "--name", "Snow Hack (MLH)",
                        "--where", "Online", "--dates", "Jan 9–10, 2027", "--fit", "8", "--link", "https://x.dev")
    assert code == 0 and "Added" in out
    snow = event(page(cli_api), "Snow Hack (MLH)")
    assert (snow["kind"], snow["where"], snow["dates"], snow["start"], snow["end"], snow["day"], snow["span"],
            snow["fit"], snow["status"], snow["link"]) == (
        "hackathon", "Online", "Jan 9–10, 2027", "2027-01-09", "2027-01-10", 9, "2 days", 8, "suggested", "https://x.dev")
    code, out = run_cli(capsys, "event", "add", "--kind", "hackathon", "--name", "snow hack")
    assert code == 1 and "event set" in out


def test_cli_event_add_a_meetup_defaults_to_open(cli_api, capsys):
    assert run_cli(capsys, "event", "add", "--kind", "meetup", "--name", "Build Night", "--dates", "Dec 29, 2026")[0] == 0
    night = event(page(cli_api), "Build Night")
    assert (night["kind"], night["status"], night["day"]) == ("meetup", "open", 29)


def test_cli_a_meetup_date_with_no_year_takes_the_nearest_year(cli_api, capsys, monkeypatch):
    monkeypatch.setattr(today, "local_day", lambda: DAY)
    assert run_cli(capsys, "event", "add", "--kind", "meetup", "--name", "Hack Night", "--dates", "Jan 3")[0] == 0
    assert event(page(cli_api), "Hack Night")["start"] == "2027-01-03"
    assert run_cli(capsys, "event", "set", "Hack Night", "--dates", "Dec 29")[0] == 0
    assert event(page(cli_api), "Hack Night")["start"] == "2026-12-29"


def test_cli_event_set_changes_only_the_fields_given(cli_api, capsys):
    code, out = run_cli(capsys, "event", "set", "Larpathon", "--fit", "8", "--status", "watching",
                        "--dates", "Dec 23–24, 2026")
    assert code == 0
    larp = event(page(cli_api), "Larpathon")
    assert (larp["fit"], larp["status"], larp["day"], larp["span"], larp["note"]) == (
        8, "watching", 23, "2 days", "tiny, non-cash prizes")


def test_cli_event_join_skip_and_clear(cli_api, capsys):
    assert run_cli(capsys, "event", "join", "Larpathon")[0] == 0
    assert event(page(cli_api), "Larpathon")["status"] == "joined"
    assert run_cli(capsys, "event", "skip", "larpathon")[0] == 0
    assert event(page(cli_api), "Larpathon") is None
    assert run_cli(capsys, "event", "clear", "Larpathon")[0] == 0
    larp = event(page(cli_api), "Larpathon")
    assert (larp["status"], larp["decision"]) == ("suggested", None)


def test_cli_event_commit_and_uncommit_a_volunteering_lead(cli_api, capsys):
    assert run_cli(capsys, "event", "commit", "Canopy Circle")[0] == 0
    assert page(cli_api)["volunteering"].startswith("Volunteering is covered: Canopy Circle")
    assert run_cli(capsys, "event", "uncommit", "Canopy Circle")[0] == 0
    assert page(cli_api)["volunteering"] == "Volunteering: 2 leads in progress"


@pytest.mark.parametrize("argv, reason", [
    (["event", "join", "Nowhere Hack"], "No event Nowhere Hack"),
    (["event", "set", "Nowhere Hack", "--fit", "3"], "No event Nowhere Hack"),
    (["event", "add", "--kind", "party", "--name", "X"], "invalid choice"),
    (["event", "add", "--kind", "hackathon", "--name", "X", "--status", "maybe"], "invalid choice"),
    (["event", "set", "Larpathon", "--fit", "11"], "--fit"),
    (["event", "set", "Larpathon", "--kind", "meetup"], "doesn't take --kind"),
    (["event", "add", "--kind", "hackathon"], "--name"),
    (["event", "commit", "Larpathon"], "volunteering"),
    (["event", "join", "Canopy Circle"], "volunteering"),
])
def test_cli_event_refusals_change_nothing(cli_api, capsys, argv, reason):
    before = page(cli_api)
    code, out = run_cli(capsys, *argv)
    assert code != 0 and reason in out
    assert page(cli_api) == before


def test_cli_lesson_add_defaults_to_today_and_a_duplicate_adds_nothing(cli_api, capsys):
    before = len(lessons(cli_api.engine))
    assert run_cli(capsys, "lesson", "add", "--event", "Larpathon", "--text", "Check eligibility first.")[0] == 0
    assert run_cli(capsys, "lesson", "add", "--event", "Larpathon", "--text", "Old one.", "--day", "2026-12-01")[0] == 0
    code, out = run_cli(capsys, "lesson", "add", "--event", "Larpathon", "--text", "Check eligibility first.")
    assert code == 0 and "Already" in out
    got = lessons(cli_api.engine)
    assert len(got) == before + 2
    assert (DAY, "Larpathon", "Check eligibility first.") in got
    assert (date(2026, 12, 1), "Larpathon", "Old one.") in got


# CLI seam, reads: cli.main on the conftest database, seeded directly


def seed(*rows) -> None:
    db.init_db()
    with Session(db.engine) as session:
        session.add_all(rows)
        session.commit()


def dump(engine) -> list[dict]:
    with Session(engine) as session:
        return [r.model_dump() for r in session.exec(select(Event))] + [r.model_dump() for r in session.exec(select(Lesson))]


def test_cli_event_list_shows_every_status_with_a_none_line_when_empty(capsys):
    assert run_cli(capsys, "event", "list") == (0, "No events.\n")
    seed(Event(kind="hackathon", key="snow hack", name="Snow Hack (MLH)", dates="Jan 9–10, 2027", fit=8,
               status="suggested", decision="joined", link="https://snow.dev"),
         Event(kind="hackathon", key="larpathon", name="Larpathon", status="skipped"),
         Event(kind="meetup", key="build night", name="Build Night", status="cant_enter", dates="Dec 29"),
         Event(kind="volunteering", key="canopy circle", name="Canopy Circle", status="acted",
               committed=True))
    before = dump(db.engine)
    assert run_cli(capsys, "event", "list") == (0, (
        "1\thackathon\tsuggested\tjoined\tJan 9–10, 2027\t8\tSnow Hack (MLH)\thttps://snow.dev\n"
        "2\thackathon\tskipped\t-\t-\t-\tLarpathon\t-\n"
        "3\tmeetup\tcant_enter\t-\tDec 29\t-\tBuild Night\t-\n"
        "4\tvolunteering\tacted\tcommitted\t-\t-\tCanopy Circle\t-\n"))
    assert dump(db.engine) == before


def test_cli_event_show_by_id_or_name_prints_where_note_details_then_log(capsys):
    seed(Event(kind="hackathon", key="snow hack", name="Snow Hack (MLH)", status="building", where="Online",
               note="Quebec excluded, checked Dec 18.",
               details="- **What it is:** a weekend build.", log="Dec 18: signed up."),
         Event(kind="meetup", key="build night", name="Build Night", status="open"))
    before = dump(db.engine)
    snow = ("1\thackathon\tbuilding\t-\t-\t-\tSnow Hack (MLH)\t-\n\n"
            "## Where\n\nOnline\n\n## Note\n\nQuebec excluded, checked Dec 18.\n\n"
            "## Details\n\n- **What it is:** a weekend build.\n\n## Log\n\nDec 18: signed up.\n")
    assert run_cli(capsys, "event", "show", "1") == (0, snow)
    assert run_cli(capsys, "event", "show", "snow hack") == (0, snow)
    assert run_cli(capsys, "event", "show", "Build Night") == (0, (
        "2\tmeetup\topen\t-\t-\t-\tBuild Night\t-\n\n## Where\n\nNone.\n\n## Note\n\nNone.\n\n"
        "## Details\n\nNone.\n\n## Log\n\nNone.\n"))
    assert dump(db.engine) == before


@pytest.mark.parametrize("argv, reason", [
    (["event", "show", "Nowhere Hack"], "No event Nowhere Hack"),
    (["event", "show", "99"], "No event 99"),
    (["event", "show", "9" * 30], "No event 999"),
    (["event", "show"], "needs the event"),
    (["event", "list", "Larpathon"], "takes no event"),
    (["event", "list", "--fit", "3"], "doesn't take --fit"),
])
def test_cli_event_read_refusals(capsys, argv, reason):
    seed(Event(kind="hackathon", key="larpathon", name="Larpathon", status="suggested"))
    code, out = run_cli(capsys, *argv)
    assert code == 1 and out.startswith("Refused, nothing was changed: ") and reason in out


def test_cli_lesson_list_is_newest_first(capsys):
    assert run_cli(capsys, "lesson", "list") == (0, "No lessons.\n")
    seed(Lesson(day=date(2026, 11, 2), event="Larpathon", text="Check eligibility first."),
         Lesson(day=date(2026, 12, 5), event="Snow Hack", text="Ship a demo by noon.\n\n- Then\tpolish."))
    before = dump(db.engine)
    assert run_cli(capsys, "lesson", "list") == (0, (
        "2026-12-05\tSnow Hack\tShip a demo by noon. - Then polish.\n"
        "2026-11-02\tLarpathon\tCheck eligibility first.\n"))
    assert dump(db.engine) == before


# CLI seam, write-ups, logs, id targets and dead: cli.main on the conftest database


def write_cli(capsys, monkeypatch, *argv, stdin: str = "") -> tuple[int, str]:
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    return run_cli(capsys, *argv)


def test_cli_event_set_and_add_save_details_and_log_from_stdin_whole(capsys, monkeypatch):
    seed(Event(kind="hackathon", key="snow hack", name="Snow Hack (MLH)", status="suggested"))
    log = "## Dec 18\n\n- Signed up.\n- Team: solo.\n\n## Dec 19\n\nBuilt the demo.\n"
    assert write_cli(capsys, monkeypatch, "event", "set", "1", "--log", "-", stdin=log)[0] == 0
    details = "- **What it is:** a weekend build.\n- **Fit:** 8"
    assert write_cli(capsys, monkeypatch, "event", "add", "--kind", "meetup", "--name", "Build Night",
                     "--details", "-", stdin=details + "\n")[0] == 0
    with Session(db.engine) as session:
        snow, night = session.get(Event, 1), session.get(Event, 2)
    assert (snow.log, snow.details) == (log, "")
    assert (night.details, night.log) == (details + "\n", "")


@pytest.mark.parametrize("argv, stdin, reason", [
    (["event", "set", "Larpathon", "--log", "-"], "", "Nothing on stdin for --log"),
    (["event", "set", "Larpathon", "--details", "-"], " \n", "Nothing on stdin for --details"),
    (["event", "add", "--kind", "meetup", "--name", "X", "--details", "-"], "", "Nothing on stdin for --details"),
    (["event", "set", "Larpathon", "--details", "-", "--log", "-"], "both", "one at a time"),
])
def test_cli_event_stdin_refusals_change_nothing(capsys, monkeypatch, argv, stdin, reason):
    seed(Event(kind="hackathon", key="larpathon", name="Larpathon", status="suggested", details="kept", log="kept"))
    before = dump(db.engine)
    code, out = write_cli(capsys, monkeypatch, *argv, stdin=stdin)
    assert code == 1 and out.startswith("Refused, nothing was changed: ") and reason in out
    assert dump(db.engine) == before


@pytest.mark.parametrize("target", ["1", "Larpathon"])
def test_cli_event_actions_find_an_event_by_id_or_name(capsys, target):
    seed(Event(kind="hackathon", key="larpathon", name="Larpathon", status="suggested"),
         Event(kind="volunteering", key="canopy circle", name="Canopy Circle", status="open"))
    lead = "2" if target == "1" else "Canopy Circle"

    def state():
        with Session(db.engine) as session:
            larp, cc = session.get(Event, 1), session.get(Event, 2)
            return larp.fit, larp.decision, cc.committed
    assert run_cli(capsys, "event", "set", target, "--fit", "7")[0] == 0
    assert run_cli(capsys, "event", "join", target)[0] == 0
    assert state() == (7, "joined", False)
    assert run_cli(capsys, "event", "skip", target)[0] == 0
    assert state() == (7, "skipped", False)
    assert run_cli(capsys, "event", "clear", target)[0] == 0
    assert run_cli(capsys, "event", "commit", lead)[0] == 0
    assert state() == (7, None, True)
    assert run_cli(capsys, "event", "uncommit", lead)[0] == 0
    assert state() == (7, None, False)


def test_cli_event_set_dead_is_accepted_and_off_the_page(cli_api, capsys):
    assert event(page(cli_api), "Larpathon") is not None
    code, out = run_cli(capsys, "event", "set", "Larpathon", "--status", "dead")
    assert code == 0 and "set status" in out
    assert event(page(cli_api), "Larpathon") is None
    assert run_cli(capsys, "event", "set", "Canopy Circle", "--status", "dead")[0] == 0
    with Session(cli_api.engine) as session:
        lead = session.exec(select(Event).where(Event.key == events.key("Canopy Circle"))).one()
    assert (lead.kind, lead.status) == ("volunteering", "dead")
