"""The application detail's outreach panel on the person table (GET/POST
/api/applications/{id}/people, PUT/DELETE /api/people/{id}), posting info, and
cli.py outreach keeping its arguments and JSON shape. Every name is invented.
See issues/12-outreach/04-application-panel-and-cli-on-the-table.md."""

import io
import json

from app import cli, db
from test_people import api, raw_outreach  # noqa: F401  (the api fixture)
from test_people_steps import person

KINDA = 187  # Kinda Health: Mei Lin (accepted) and Omar Siddiq (drafted)


def test_the_panel_lists_an_applications_people_with_their_dates_and_messages(api):
    got = api.get(f"/api/applications/{KINDA}/people").json()
    assert [p["name"] for p in got] == ["Omar Siddiq", "Mei Lin"]
    mei = got[1]
    assert (mei["accepted_on"], mei["status_text"], len(mei["messages"])) == ("2026-12-07", "Accepted", 2)
    assert api.get("/api/applications/9999/people").status_code == 404


def test_the_application_no_longer_carries_outreach(api):
    assert "outreach" not in api.get(f"/api/applications/{KINDA}").json()


def test_a_person_added_on_the_panel_shows_on_outreach_and_can_be_edited_and_deleted(api):
    before = raw_outreach(db.engine)
    added = api.post(f"/api/applications/{KINDA}/people", json={
        "name": "Wren Calloway", "title": "Hiring", "channel": "email", "link": "wren@example.com",
        "follow_up_due": "2026-12-22",
        "messages": [{"kind": "email", "text": "Hi Wren", "sent_at": None}],
    })
    assert added.status_code == 201
    wren = person(api, "Wren Calloway")
    assert (wren["company"], wren["application_id"], wren["status_text"]) == ("Kinda Health", KINDA, "Not sent")

    edit = {**added.json(), "notes": "Met at a meetup", "follow_up_due": None,
            "messages": [*added.json()["messages"], {"kind": "follow_up", "text": "Bump", "sent_at": None}]}
    saved = api.put(f"/api/people/{wren['id']}", json=edit).json()
    assert (saved["notes"], saved["follow_up_due"], len(saved["messages"])) == ("Met at a meetup", None, 2)

    sent = api.post(f"/api/people/{wren['id']}/sent").json()  # the panel's Sent reuses ticket 03's route
    assert sent["sent_on"] == "2026-12-18"

    assert api.delete(f"/api/people/{wren['id']}").status_code == 204
    assert "Wren Calloway" not in [p["name"] for p in api.get(f"/api/applications/{KINDA}/people").json()]
    assert raw_outreach(db.engine) == before  # the JSON column is never written


def test_panel_renames_clears_and_deletes_survive_a_restart(api):
    """The migration ran at startup; a second run must not bring the JSON back."""
    from sqlmodel import Session

    from app import people

    mei, omar = (person(api, n) for n in ("Mei Lin", "Omar Siddiq"))
    api.put(f"/api/people/{mei['id']}", json={**mei, "name": "Mei Lin-Chen", "notes": "", "follow_up_due": None})
    api.delete(f"/api/people/{omar['id']}")
    with Session(db.engine) as session:
        assert people.migrate(session) == 0
    got = api.get(f"/api/applications/{KINDA}/people").json()
    assert [(p["name"], p["notes"], p["follow_up_due"]) for p in got] == [("Mei Lin-Chen", "", None)]


def test_bad_panel_input_is_refused(api):
    url = f"/api/applications/{KINDA}/people"
    assert api.post(url, json={"name": "  "}).status_code == 422
    assert api.post(url, json={"name": "A", "channel": "fax"}).status_code == 422
    assert api.post(url, json={"name": "A", "follow_up_due": "next week"}).status_code == 422
    assert api.post(url, json={"name": "A", "messages": [{"text": "x", "sent_at": "yesterday"}]}).status_code == 422
    assert api.post(url, json={"name": "Mei Lin"}).status_code == 409  # one row per person
    assert api.post("/api/applications/9999/people", json={"name": "A"}).status_code == 404
    assert api.put("/api/people/9999", json={"name": "A"}).status_code == 404
    assert api.delete("/api/people/9999").status_code == 404


def test_info_round_trips_and_leaves_notes_alone(api):
    info = {"pay": "CAD 90-120k", "stack": ["React", "TypeScript"], "interview": ["Intro call", "Technical"]}
    got = api.patch(f"/api/applications/{KINDA}", json={"info": info}).json()
    assert (got["info"]["pay"], got["info"]["interview"]) == ("CAD 90-120k", ["Intro call", "Technical"])
    api.patch(f"/api/applications/{KINDA}", json={"notes": "mine"})
    assert api.patch(f"/api/applications/{KINDA}", json={"info": info}).json()["notes"] == "mine"


# cli.py outreach, as the outreach skill calls it


def run_outreach(monkeypatch, capsys, contact: dict, *argv: str) -> tuple[int, str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(contact)))
    code = cli.main(["outreach", str(KINDA), *argv])
    out = capsys.readouterr()
    return code, out.out + out.err


def test_cli_outreach_adds_a_person_to_the_table(api, monkeypatch, capsys):
    before = raw_outreach(db.engine)
    code, out = run_outreach(monkeypatch, capsys, {
        "name": "Wren Calloway", "title": "CTO", "status": "sent", "follow_up_on": "2026-12-24",
        "messages": [{"kind": "connection_note", "text": "Hi Wren", "sent_at": "2026-12-17"}],
    })
    wren = person(api, "Wren Calloway")
    assert code == 0 and f"person id {wren['id']}" in out
    assert (wren["application_id"], wren["title"], wren["sent_on"], wren["due"]) == (
        KINDA, "CTO", "2026-12-17", "2026-12-24")
    assert raw_outreach(db.engine) == before

    # the same name again upserts through fill: only empty fields change
    count = api.get("/api/people").json()["counts"]["people"]
    code, out = run_outreach(monkeypatch, capsys, {"name": "wren  calloway", "title": "CEO", "notes": "Warm intro"})
    again = person(api, "Wren Calloway")
    assert code == 0 and f"on #{KINDA} (person id {wren['id']})" in out
    assert (again["id"], again["title"], again["notes"]) == (wren["id"], "CTO", "Warm intro")
    assert api.get("/api/people").json()["counts"]["people"] == count


def test_cli_outreach_update_by_legacy_id_replaces_the_person(api, monkeypatch, capsys):
    before = raw_outreach(db.engine)
    mei = person(api, "Mei Lin")
    code, _ = run_outreach(monkeypatch, capsys, {
        "name": "Mei Lin", "title": "VP Engineering", "status": "replied", "notes": "Call booked",
        "messages": [{"kind": "message", "text": "Thanks!", "sent_at": "2026-12-16", "from_them": True}],
    }, "--update", "cfc1711b")
    assert code == 0
    got = person(api, "Mei Lin")
    assert got["id"] == mei["id"] and api.get("/api/people").json()["counts"]["people"] == 17
    assert (got["title"], got["notes"], got["status_text"], got["replied_on"]) == (
        "VP Engineering", "Call booked", "Replied", "2026-12-16")
    assert [m["text"] for m in got["messages"]] == ["Thanks!"]
    assert got["accepted_on"] == mei["accepted_on"]  # a date already recorded is kept
    assert raw_outreach(db.engine) == before

    # the person id works too
    assert run_outreach(monkeypatch, capsys, {"name": "Mei Lin", "title": "CTO"}, "--update", str(mei["id"]))[0] == 0
    assert person(api, "Mei Lin")["title"] == "CTO"


def test_cli_outreach_refuses_bad_input(api, monkeypatch, capsys):
    assert run_outreach(monkeypatch, capsys, {"name": "A", "status": "ghosted"})[0] == 1
    code, out = run_outreach(monkeypatch, capsys, {"name": "A"}, "--update", "nope")
    assert code == 1 and "no person nope" in out.lower()
