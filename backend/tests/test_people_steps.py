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


# person add|set and people --replied (issues/16-switch-interviews-outreach/04)


def run_stdin(capsys, monkeypatch, data, *argv) -> tuple[int, str]:
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    return run_cli(capsys, *argv)


NOTE = {"kind": "connection_note", "text": "Hi Ines, enjoyed your talk.", "sent_at": None}


def test_person_add_saves_a_networking_person_with_a_drafted_note(api, capsys, monkeypatch):
    code, out = run_stdin(capsys, monkeypatch, {"name": "Ines Okoro", "title": "CTO", "company": "Fernbrook",
                                                "messages": [NOTE]}, "person", "add")
    assert code == 0
    ines = person(api, "Ines Okoro")
    assert json.loads(out) == {"id": ines["id"]}
    assert (ines["company"], ines["title"], ines["application_id"]) == ("Fernbrook", "CTO", None)
    # A message with no sent date is a draft: the person is Not sent, the note unsent.
    assert (ines["status"], ines["sent_on"], ines["messages"][0]["sent_at"]) == ("not_sent", None, None)


def test_person_add_refuses_a_name_already_in_hired_and_changes_nothing(api, capsys, monkeypatch):
    before = api.get("/api/people").json()
    mei = person(api, "Mei Lin")["id"]
    code, out = run_stdin(capsys, monkeypatch, {"name": " mei  LIN (Founder)", "title": "Someone else"},
                          "person", "add")
    assert code == 1 and "already in Hired" in out and f"person id {mei}" in out
    assert api.get("/api/people").json() == before


def test_person_set_on_an_unknown_id_fails(api, capsys, monkeypatch):
    before = api.get("/api/people").json()
    code, out = run_stdin(capsys, monkeypatch, {"name": "Nobody"}, "person", "set", "9999")
    assert code == 1 and "No person 9999" in out
    assert api.get("/api/people").json() == before


def test_person_set_replaces_the_draft_and_keeps_the_accept_date(api, capsys, monkeypatch):
    mei = person(api, "Mei Lin")
    assert mei["accepted_on"]
    redraft = {"kind": "message", "text": "Thanks for connecting, Mei.", "sent_at": None}
    code, out = run_stdin(capsys, monkeypatch, {"name": "Mei Lin", "title": "VP Engineering", "notes": "Redrafted.",
                                                "messages": [redraft]}, "person", "set", str(mei["id"]))
    assert code == 0 and json.loads(out) == {"id": mei["id"]}
    after = person(api, "Mei Lin")
    assert (after["title"], after["notes"]) == ("VP Engineering", "Redrafted.")
    assert [(m["text"], m["sent_at"]) for m in after["messages"]] == [("Thanks for connecting, Mei.", None)]
    # Dates only fill: the accept (as mail would record it) and the sent date stay.
    assert (after["accepted_on"], after["sent_on"], after["application_id"]) == (
        mei["accepted_on"], mei["sent_on"], mei["application_id"])


def test_person_set_refuses_another_persons_name_and_changes_nothing(api, capsys, monkeypatch):
    mei = person(api, "Mei Lin")
    code, out = run_stdin(capsys, monkeypatch, {"name": "Tomas Reyes", "notes": "Wrong id."}, "person", "set", str(mei["id"]))
    assert code == 1 and "Mei Lin" in out
    assert person(api, "Mei Lin") == mei


def test_people_replied_lists_replied_people_with_their_notes(api, capsys, monkeypatch):
    tomas = person(api, "Tomas Reyes")
    run_stdin(capsys, monkeypatch, {"name": "Tomas Reyes", "notes": "What worked: a short note on their API."},
              "person", "set", str(tomas["id"]))
    assert run_cli(capsys, "person", str(tomas["id"]), "replied")[0] == 0
    code, out = run_cli(capsys, "people", "--replied")
    replied = json.loads(out)
    assert code == 0 and replied and all(p["replied_on"] for p in replied)
    after = next(p for p in replied if p["id"] == tomas["id"])
    assert after["notes"] == "What worked: a short note on their API."
    # A notes-only set keeps everything it wasn't given.
    assert (after["messages"], after["title"], after["link"]) == (tomas["messages"], tomas["title"], tomas["link"])


def test_a_drafted_note_shows_on_today_until_it_is_sent(api, capsys, monkeypatch):
    def rows():
        body = api.get("/api/today").json()
        return [r for g in body["groups"] for r in g["rows"] if r["source"] == "outreach" and "Ines" in r["title"]]

    code, out = run_stdin(capsys, monkeypatch, {"name": "Ines Okoro", "company": "Fernbrook", "messages": [NOTE]},
                          "person", "add")
    ines = json.loads(out)["id"]
    assert [(r["kind"], r["title"], r["context"], r["hot"]) for r in rows()] == [
        ("Send", "Ines Okoro, Fernbrook", "Note drafted · LinkedIn", False)]
    assert "Outreach to send" in [b["label"] for b in api.get("/api/today").json()["board"]["backlog"]]
    key = rows()[0]["key"]
    redraft = {**NOTE, "text": "A shorter note."}
    run_stdin(capsys, monkeypatch, {"name": "Ines Okoro", "messages": [redraft]}, "person", "set", str(ines))
    assert rows()[0]["key"] != key  # a redraft is a new row, so a dismissed draft comes back
    assert run_cli(capsys, "person", str(ines), "sent")[0] == 0
    assert rows() == []
