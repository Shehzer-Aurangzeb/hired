"""cli.py application show|find|status and applications --applied-since, on the api's
database (issues/16-switch-interviews-outreach/03). Every name is invented."""

from datetime import timedelta

from sqlmodel import Session, select

from app import db
from app.tables import Application, now
from test_people import api  # noqa: F401  (the api fixture: 16 applied applications and their people)
from test_people_steps import person, run_cli


def add(api, **fields) -> int:
    body = {"company": "Larkspur Labs", "role": "Backend Engineer", "url": "https://jobs.example/larkspur",
            "jd_text": "Build the billing API.\nPython and Postgres.", "fit_score": 8,
            "summary_text": "Backend engineer who ships billing systems.",
            "selected_bullets": [{"id": "b1", "text": "Cut invoice runs from 2h to 5m."},
                                 {"id": "b2", "text": "Led the Postgres move."}]} | fields
    return api.post("/api/applications", json=body).json()["id"]


def test_show_prints_the_application(api, capsys):
    app_id = add(api)
    with Session(db.engine) as session:
        row = session.get(Application, app_id)
        row.filename = "larkspur-cv.pdf"
        session.add(row)
        session.commit()
    code, out = run_cli(capsys, "application", "show", str(app_id))
    assert code == 0
    for text in ("Backend Engineer", "Larkspur Labs", "https://jobs.example/larkspur", "saved",
                 "Build the billing API.\nPython and Postgres.", "Backend engineer who ships billing systems.",
                 "- Cut invoice runs from 2h to 5m.\n- Led the Postgres move.", "larkspur-cv.pdf"):
        assert text in out


def test_show_an_unknown_id_fails(api, capsys):
    code, out = run_cli(capsys, "application", "show", "9999")
    assert code == 1 and "No application #9999" in out


def test_find_lists_a_company_s_applications(api, capsys):
    first = add(api)
    second = add(api, company="larkspur labs", role="Platform Engineer", status="applied")
    add(api, company="Other Co")
    code, out = run_cli(capsys, "application", "find", "Larkspur")
    assert code == 0
    assert out.splitlines() == [f"{first}\tLarkspur Labs\tBackend Engineer\tsaved",
                                f"{second}\tlarkspur labs\tPlatform Engineer\tapplied"]
    code, out = run_cli(capsys, "application", "find", "Nobody Inc")
    assert code == 0 and out.strip() == "No applications for Nobody Inc."
    code, out = run_cli(capsys, "application", "find", "%")  # a wildcard is plain text
    assert code == 0 and out.strip() == "No applications for %."
    code, out = run_cli(capsys, "application", "find", " ")
    assert code == 1 and "Give a company name." in out


def test_applied_since_lists_recent_applied_best_fit_first(api, capsys):
    with Session(db.engine) as session:  # the seeded applications are all older than 30 days
        for row in session.exec(select(Application)):
            row.created_at = now() - timedelta(days=40)
            session.add(row)
        session.commit()
    low = add(api, company="Low Fit", fit_score=5, status="applied")
    high = add(api, company="High Fit", fit_score=9, status="applied", url=None)
    add(api, company="Only Saved", fit_score=10)
    old = add(api, company="Old One", status="applied")
    with Session(db.engine) as session:
        row = session.get(Application, old)
        row.created_at = now() - timedelta(days=8)
        session.add(row)
        session.commit()
    code, out = run_cli(capsys, "applications", "--applied-since", "7")
    rows = [line.split("\t") for line in out.splitlines()]
    assert code == 0
    assert [r[:5] for r in rows] == [[str(high), "High Fit", "Backend Engineer", "-", "9"],
                                     [str(low), "Low Fit", "Backend Engineer", "https://jobs.example/larkspur", "5"]]
    assert all(r[5].startswith(str(now().date())) for r in rows)


def test_status_rejected_stops_a_person_messaged_about_it(api, capsys):
    sami = person(api, "Sami Haddad")
    assert sami["is_due"]
    code, out = run_cli(capsys, "application", "status", str(sami["application_id"]), "rejected")
    assert code == 0
    sami = person(api, "Sami Haddad")
    assert (sami["status"], sami["status_text"]) == ("stopped", "Stopped, application rejected")
    assert api.get(f"/api/applications/{sami['application_id']}").json()["status"] == "rejected"


def test_status_applied_stamps_applied_at(api, capsys):
    app_id = add(api)
    assert run_cli(capsys, "application", "status", str(app_id), "applied")[0] == 0
    got = api.get(f"/api/applications/{app_id}").json()
    assert got["status"] == "applied" and got["applied_at"]


def test_status_refusals_change_nothing(api, capsys):
    app_id = add(api)
    before = api.get(f"/api/applications/{app_id}").json()
    code, out = run_cli(capsys, "application", "status", str(app_id), "ghosted")
    assert code == 1 and "Unknown status 'ghosted'" in out
    assert api.get(f"/api/applications/{app_id}").json() == before
    code, out = run_cli(capsys, "application", "status", "9999", "rejected")
    assert code == 1 and "No application #9999" in out
