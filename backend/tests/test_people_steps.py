"""Sent and Stop: POST /api/people/{id}/sent and /stop through the test client,
and cli.py people / person on the same database. Every name is invented.
See issues/12-outreach/03-sent-stop-draft-and-find.md. "Today" is 2026-12-18."""

import json
from datetime import timedelta

import pytest

from app import cli, today
from test_people import DAY, api  # noqa: F401  (the api fixture)


def person(api, name: str) -> dict:
    body = api.get("/api/people").json()
    return next(p for p in body["due"] + body["waiting"] if p["name"] == name)


def due_names(api) -> set[str]:
    return {p["name"] for p in api.get("/api/people").json()["due"]}


def test_sent_on_a_never_sent_person_records_the_note(api):
    tomas = person(api, "Tomas Reyes")
    assert tomas["status"] == "not_sent"
    api.post(f"/api/people/{tomas['id']}/sent").raise_for_status()
    tomas = person(api, "Tomas Reyes")
    assert (tomas["status_text"], tomas["due"], tomas["is_due"]) == ("Note sent", "2026-12-25", False)


def test_sent_on_a_due_accept_records_the_longer_message_then_the_follow_up(api, monkeypatch):
    mei = person(api, "Mei Lin")
    assert (mei["is_due"], mei["why_tail"]) == (True, "send the longer message")
    api.post(f"/api/people/{mei['id']}/sent").raise_for_status()
    mei = person(api, "Mei Lin")
    assert (mei["status_text"], mei["due"], mei["is_due"]) == ("Longer message sent", "2026-12-25", False)
    assert "Mei Lin" not in due_names(api)

    monkeypatch.setattr(today, "local_day", lambda: DAY + timedelta(days=7))
    assert "Mei Lin" in due_names(api)
    api.post(f"/api/people/{mei['id']}/sent").raise_for_status()
    mei = person(api, "Mei Lin")
    assert (mei["status_text"], mei["is_due"]) == ("Accepted, followed up", False)
    assert "Mei Lin" not in due_names(api)


def test_sent_on_an_overdue_person_with_a_stored_due_date_clears_due(api):
    # Sami is due from a stored follow-up date; Sent must move him on, not leave him due.
    sami = person(api, "Sami Haddad")
    assert sami["is_due"]
    api.post(f"/api/people/{sami['id']}/sent").raise_for_status()
    assert not person(api, "Sami Haddad")["is_due"]


def test_stop_moves_a_person_to_waiting_and_they_never_come_back(api, monkeypatch):
    sami = person(api, "Sami Haddad")
    api.post(f"/api/people/{sami['id']}/stop").raise_for_status()
    sami = person(api, "Sami Haddad")
    assert (sami["status"], sami["status_text"], sami["stopped_reason"]) == ("stopped", "Stopped", "by_hand")
    assert sami in api.get("/api/people").json()["waiting"]
    monkeypatch.setattr(today, "local_day", lambda: DAY + timedelta(days=60))
    assert "Sami Haddad" not in due_names(api)


def test_sent_and_stop_on_an_unknown_person_are_404(api):
    assert api.post("/api/people/9999/sent").status_code == 404
    assert api.post("/api/people/9999/stop").status_code == 404


def test_sent_and_stop_are_refused_when_nothing_is_left(api, capsys):
    sami = person(api, "Sami Haddad")["id"]
    assert api.post(f"/api/people/{sami}/stop").status_code == 200
    assert api.post(f"/api/people/{sami}/stop").status_code == 409  # keeps the first stop
    assert api.post(f"/api/people/{sami}/sent").status_code == 409
    code, out = run_cli(capsys, "person", str(sami), "sent")
    assert code == 1 and "nothing left to send" in out


# cli.py people / person, on the api's database (the api fixture points db.engine at it)


def run_cli(capsys, *argv) -> tuple[int, str]:
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


def test_cli_people_lists_everyone_or_the_due(api, capsys):
    code, out = run_cli(capsys, "people")
    assert code == 0 and len(json.loads(out)) == 17
    code, out = run_cli(capsys, "people", "--due")
    due = json.loads(out)
    assert code == 0 and {p["name"] for p in due} == due_names(api)
    mei = next(p for p in due if p["name"] == "Mei Lin")
    assert (mei["company"], mei["draft"]) == ("Kinda Health", "message")


def test_cli_person_sent_accepted_replied_stop(api, capsys):
    tomas = person(api, "Tomas Reyes")["id"]
    assert run_cli(capsys, "person", str(tomas), "sent", "--on", "2026-12-10")[0] == 0
    assert person(api, "Tomas Reyes")["due"] == "2026-12-17"
    assert run_cli(capsys, "person", str(tomas), "accepted")[0] == 0
    tomas_card = person(api, "Tomas Reyes")
    assert (tomas_card["is_due"], tomas_card["why_lead"]) == (True, "Accepted today")
    assert run_cli(capsys, "person", str(tomas), "replied", "--on", "2026-12-18")[0] == 0
    assert person(api, "Tomas Reyes")["status_text"] == "Replied"

    sami = person(api, "Sami Haddad")["id"]
    assert run_cli(capsys, "person", str(sami), "stop")[0] == 0
    assert person(api, "Sami Haddad")["stopped_reason"] == "by_hand"


def test_cli_person_unknown_or_bad_input_fails(api, capsys):
    code, out = run_cli(capsys, "person", "9999", "sent")
    assert code == 1 and "No person 9999" in out
    assert run_cli(capsys, "person", "1", "waved")[0] == 2
    assert run_cli(capsys, "person", "1", "sent", "--on", "soon")[0] == 2


def test_rejecting_an_application_stops_its_people(api):
    sami = person(api, "Sami Haddad")
    assert sami["is_due"] and sami["application_id"]
    api.patch(f"/api/applications/{sami['application_id']}", json={"status": "rejected"}).raise_for_status()
    sami = person(api, "Sami Haddad")
    assert (sami["status"], sami["status_text"], sami["is_due"]) == ("stopped", "Stopped, application rejected", False)


def test_a_person_who_replied_stays_replied_when_the_application_is_rejected(api):
    sami = person(api, "Sami Haddad")
    from app.db import engine
    from sqlmodel import Session
    from app.tables import Person

    with Session(engine) as session:
        row = session.get(Person, sami["id"])
        row.replied_on = row.sent_on
        session.add(row)
        session.commit()
    api.patch(f"/api/applications/{sami['application_id']}", json={"status": "rejected"}).raise_for_status()
    assert person(api, "Sami Haddad")["status"] == "replied"
