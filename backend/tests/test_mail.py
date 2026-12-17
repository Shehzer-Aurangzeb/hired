"""Mail sorting and linking: the pure sorter on fixture mail, and /api/mail."""

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import mail as sorting
from app.tables import Mail

FIXTURE = json.loads((Path(__file__).parent / "fixtures/mail.json").read_text())
ME = FIXTURE["me"]
APPS = [SimpleNamespace(**a) for a in FIXTURE["applications"]]
IDS = {a.company: a.id for a in APPS}


def row(case: dict) -> Mail:
    return Mail(**{**case["mail"], "received": datetime.fromisoformat(case["mail"]["received"])})


def case(gmail_id: str) -> dict:
    return next(c for c in FIXTURE["mail"] if c["mail"]["gmail_id"] == gmail_id)


@pytest.mark.parametrize("case", FIXTURE["mail"], ids=lambda c: c["path"])
def test_every_fixture_sorts_to_its_kind_and_rule(case):
    result = sorting.sort(row(case), ME, APPS)
    assert (result.kind, result.rule) == (case["kind"], case["rule"])
    assert result.application_id == (IDS[case["application"]] if case["application"] else None)
    if "linkedin" in case:
        assert (result.linkedin_person, result.linkedin_company, result.linkedin_url) == (
            case["linkedin"]["person"], case["linkedin"]["company"], case["linkedin"]["url"],
        )


def test_a_sender_on_the_company_domain_links_to_its_application():
    assert sorting.sort(row(case("m0002")), ME, APPS).application_id == IDS["Globex"]


def test_an_ats_sender_links_by_company_name_not_by_the_ats_domain():
    # Initech's posting is on ashbyhq, like the sender: the domain must not match.
    assert sorting.sort(row(case("m0120")), ME, APPS).application_id == IDS["Initech"]


def test_a_job_board_digest_naming_an_application_is_other():
    digest = Mail(from_name="Wellfound", from_address="team@wellfound.com", subject="New jobs: UX Developer at Globex",
                  body="Ready to interview? 1 new job for you.", received=datetime(2026, 12, 1))
    assert (sorting.sort(digest, ME, APPS).kind, sorting.sort(digest, ME, APPS).application_id) == ("other", None)


def test_job_mail_no_rule_places_is_left_for_the_model():
    ats = Mail(from_name="Initech Hiring Team", from_address="no-reply@ashbyhq.com", subject="An update from Initech",
               body="Hi Sam, a quick note about your candidacy.", received=datetime(2026, 12, 1))
    result = sorting.sort(ats, ME, APPS)
    assert (result.kind, result.rule, result.sorted_by) == (None, "job_unplaced", None)


def test_sent_mail_is_mine_even_with_no_account():
    sent = Mail(from_name="Sam", from_address="old@example.com", subject="Re: Invite to Interview",
                labels=["SENT"], received=datetime(2026, 12, 1))
    assert sorting.sort(sent, None, APPS).rule == "from_me"


def test_robot_mail_from_a_linked_company_never_goes_to_the_model():
    receipt = Mail(from_name="Globex", from_address="no-reply@globex.example", subject="Your Globex receipt",
                   body="Thanks for your order.", received=datetime(2026, 12, 1))
    result = sorting.sort(receipt, ME, APPS)
    assert (result.kind, result.rule, result.application_id) == ("other", "other", IDS["Globex"])


def test_a_sorting_failure_is_logged_not_raised(api, monkeypatch):
    _, engine = api
    monkeypatch.setattr(sorting, "sort", lambda *a: 1 / 0)
    with Session(engine) as session:
        sorting.sort_safely(session)  # after a sync or at boot: never fails them


def test_a_company_name_matching_two_applications_stays_unlinked():
    result = sorting.sort(row(case("m0289")), ME, APPS)
    assert result.kind == "rejection" and result.application_id is None


# The API, on the fixture mail stored in an in-memory database.

from fastapi.testclient import TestClient  # noqa: E402
from sqlmodel import Session, select  # noqa: E402

from app import auth  # noqa: E402
from app.tables import Application, GmailAccount  # noqa: E402
from test_gmail import PASSWORD, make_client  # noqa: E402
from test_tasks import Scripted  # noqa: E402


def store(engine) -> None:
    # As db.py does for the real database; one connection, so it stays on.
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    with Session(engine) as session:
        session.add(GmailAccount(email=ME.upper(), refresh_token="x"))
        for a in FIXTURE["applications"]:
            session.add(Application(**a, role="Developer", jd_text="x", fit_score=7, fit_reasoning=""))
        for c in FIXTURE["mail"]:
            session.add(row(c))
        session.commit()
        sorting.sort_all(session)


@pytest.fixture
def api(monkeypatch):
    app, engine = make_client(monkeypatch)
    store(engine)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        yield client, engine
    app.dependency_overrides.clear()
    auth.reset_gate()


def gmail_ids(response) -> list[str]:
    assert response.status_code == 200
    return [m["gmail_id"] for m in response.json()]


def test_mail_lists_newest_first_without_bodies(api):
    client, _ = api
    listed = client.get("/api/mail").json()
    assert len(listed) == len(FIXTURE["mail"])
    assert [m["received"] for m in listed] == sorted((m["received"] for m in listed), reverse=True)
    assert "body" not in listed[0] and "snippet" not in listed[0]


def test_mail_filters_by_kind_application_and_needs_reply(api):
    client, _ = api
    assert set(gmail_ids(client.get("/api/mail", params={"kind": "rejection"}))) == {"m0120", "m0289"}
    assert set(gmail_ids(client.get("/api/mail", params={"application": IDS["Globex"]}))) == {"m0008", "m0004", "m0002"}
    assert client.get("/api/mail", params={"kind": "bogus"}).status_code == 422
    # Only the newest message of a thread can need a reply: m0002, not the
    # older invite m0008 in the same thread. The LinkedIn message is a person's.
    assert set(gmail_ids(client.get("/api/mail", params={"needs_reply": True}))) == {"m0002", "m9001"}


def test_needs_reply_clears_once_my_reply_is_the_latest_in_the_thread(api):
    client, engine = api
    with Session(engine) as session:
        session.add(Mail(
            gmail_id="m-reply", thread_id="t0002", from_name="Sam", from_address=ME,
            subject="Re: Invite to Interview", received=datetime(2026, 12, 17, 18, 0), labels=["SENT"],
        ))
        session.commit()
        sorting.sort_all(session)
    assert gmail_ids(client.get("/api/mail", params={"needs_reply": True})) == ["m9001"]


def mail_id(engine, gmail_id: str) -> int:
    with Session(engine) as session:
        return session.exec(select(Mail.id).where(Mail.gmail_id == gmail_id)).one()


def by_gmail_id(client) -> dict[str, dict]:
    return {m["gmail_id"]: m for m in client.get("/api/mail").json()}


def test_a_kind_i_set_survives_a_re_sort_and_a_model_pass(api, monkeypatch):
    client, engine = api
    changed = client.patch(f"/api/mail/{mail_id(engine, 'm0502')}", json={"kind": "other"})
    assert changed.status_code == 200
    assert (changed.json()["kind"], changed.json()["sorted_by"]) == ("other", "you")
    provider = Scripted()
    monkeypatch.setattr(sorting.providers, "current", lambda session: provider)
    with Session(engine) as session:
        sorting.sort_all(session)
        sorting.classify(session)
    assert provider.prompts == []
    mine = by_gmail_id(client)["m0502"]
    assert (mine["kind"], mine["sorted_by"]) == ("other", "you")


def test_a_kind_i_set_while_the_model_answers_is_kept(api, monkeypatch):
    client, engine = api

    class Slow(Scripted):
        def run(self, prompt, schema, read_dir=None):
            client.patch(f"/api/mail/{mail_id(engine, 'm0502')}", json={"kind": "other"})
            return super().run(prompt, schema, read_dir)

    monkeypatch.setattr(sorting.providers, "current", lambda session: Slow({"kind": "recruiter"}))
    with Session(engine) as session:
        sorting.classify(session)
    mine = by_gmail_id(client)["m0502"]
    assert (mine["kind"], mine["sorted_by"]) == ("other", "you")


def test_changing_a_kind_recomputes_needs_reply(api):
    client, engine = api
    assert client.patch(f"/api/mail/{mail_id(engine, 'm0502')}", json={"kind": "recruiter"}).json()["needs_reply"] is True
    assert client.patch(f"/api/mail/{mail_id(engine, 'm0002')}", json={"kind": "other"}).json()["needs_reply"] is False
    # The older invite in that thread stays clear: only the newest can need a reply.
    assert by_gmail_id(client)["m0008"]["needs_reply"] is False
    assert client.patch(f"/api/mail/{mail_id(engine, 'm0502')}", json={"kind": "bogus"}).status_code == 422
    assert client.patch("/api/mail/99999", json={"kind": "other"}).status_code == 404


# The model step, with a scripted provider: never a real model call.

def ats_update(engine) -> None:
    """Rule 9: an ATS update no rule can place."""
    with Session(engine) as session:
        session.add(Mail(gmail_id="m-ats", thread_id="t-ats", from_name="Initech Hiring Team",
                         from_address="no-reply@ashbyhq.com", subject="An update from Initech",
                         body="Hi Sam, a quick note about your candidacy.", received=datetime(2026, 12, 2)))
        session.commit()
        sorting.sort_all(session)


def test_only_mail_the_rules_left_for_the_model_is_sent_and_sorted(api, monkeypatch):
    client, engine = api
    ats_update(engine)
    provider = Scripted({"kind": "recruiter"}, {"kind": "recruiter"})
    monkeypatch.setattr(sorting.providers, "current", lambda session: provider)
    with Session(engine) as session:
        sorting.classify(session)
    # m0502 (rule 10) and m-ats (rule 9); not m0004, my own reply, which has no kind either.
    assert len(provider.prompts) == 2
    assert any("An update from Initech" in p and "no-reply@ashbyhq.com" in p for p in provider.prompts)
    mail = by_gmail_id(client)
    for gmail_id in ("m0502", "m-ats"):
        assert (mail[gmail_id]["kind"], mail[gmail_id]["sorted_by"]) == ("recruiter", "model")
    assert mail["m0004"]["kind"] is None
    # A recruiter from a person, awaiting an answer.
    assert mail["m0502"]["needs_reply"] is True


class Failing(Scripted):
    def __init__(self, error):
        super().__init__()
        self.error = error

    def run(self, prompt, schema, read_dir=None):
        self.prompts.append(prompt)
        raise self.error


@pytest.mark.parametrize("provider", [
    Scripted({"kind": "bogus"}), Scripted({"kind": "linkedin_message"}), Scripted({}),
    Failing(sorting.providers.Unreadable("prose")), Failing(RuntimeError("down")),
], ids=["unknown kind", "kind the model may not pick", "no kind", "unreadable", "provider failed"])
def test_a_bad_answer_or_a_failure_leaves_the_mail_for_the_next_pass(api, monkeypatch, provider):
    client, engine = api
    monkeypatch.setattr(sorting.providers, "current", lambda session: provider)
    with Session(engine) as session:
        sorting.classify(session)  # never raises
    assert len(provider.prompts) == 1
    left = by_gmail_id(client)["m0502"]
    assert (left["kind"], left["sorted_by"]) == (None, None)


@pytest.mark.parametrize(("error", "asked"), [(sorting.providers.Unreadable("prose"), 2), (RuntimeError("down"), 1)],
                         ids=["a bad answer moves on", "a provider failure stops the pass"])
def test_a_provider_failure_stops_the_pass(api, monkeypatch, error, asked):
    _, engine = api
    ats_update(engine)
    provider = Failing(error)
    monkeypatch.setattr(sorting.providers, "current", lambda session: provider)
    with Session(engine) as session:
        sorting.classify(session)
    assert len(provider.prompts) == asked


def test_deleting_an_application_unlinks_its_mail(api):
    client, _ = api
    assert client.delete(f"/api/applications/{IDS['Globex']}").status_code == 204
    assert gmail_ids(client.get("/api/mail", params={"application": IDS["Globex"]})) == []


def test_mail_is_off_in_demo_mode(monkeypatch):
    app, _ = make_client(monkeypatch, demo=True)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        assert client.get("/api/mail").status_code == 503
        assert client.patch("/api/mail/1", json={"kind": "other"}).status_code == 503
    app.dependency_overrides.clear()


def test_mail_needs_sign_in(api):
    client, _ = api
    client.post("/api/auth/logout")
    assert client.get("/api/mail").status_code == 401


# Conversation (ticket 05): thread inheritance, learned domains, own messages,
# quote stripping and the threads endpoint. Hand-written fakes only.

def add(engine, **fields) -> None:
    with Session(engine) as session:
        session.add(Mail(**{"thread_id": fields["gmail_id"], "received": datetime(2026, 12, 18), **fields}))
        session.commit()
        sorting.sort_all(session)


COMPANY_REPLY = dict(gmail_id="m-riley", thread_id="t0002", from_name="Riley Park", from_address="riley@globexhq.example",
                     subject="Re: Invite to Interview", body="Thank you, see you Monday.", received=datetime(2026, 12, 18))


def test_a_company_reply_in_a_linked_thread_inherits_its_application(api):
    client, engine = api
    # Alone it matches nothing: its domain is not the posting's, no name in it.
    assert sorting.sort(Mail(**COMPANY_REPLY), ME, APPS).application_id is None
    add(engine, **COMPANY_REPLY)
    reply = by_gmail_id(client)["m-riley"]
    assert reply["application_id"] == IDS["Globex"]
    assert (reply["kind"], reply["rule"]) == ("interview", "interview")  # sorted by rules as job mail


def test_a_plain_company_reply_in_a_linked_thread_goes_to_the_model(api):
    client, engine = api
    add(engine, **{**COMPANY_REPLY, "subject": "Monday", "body": "Thanks Sam, see you then."})
    reply = by_gmail_id(client)["m-riley"]
    assert (reply["application_id"], reply["kind"], reply["rule"]) == (IDS["Globex"], None, "job_unplaced")


def test_a_learned_company_domain_links_the_next_email(api):
    client, engine = api
    add(engine, **COMPANY_REPLY)
    add(engine, gmail_id="m-next", from_name="Sam Lee", from_address="sam@globexhq.example",
        subject="Paperwork", body="Please sign the attached.", received=datetime(2026, 12, 19))
    assert by_gmail_id(client)["m-next"]["application_id"] == IDS["Globex"]


def test_a_free_mail_domain_is_never_learned(api):
    client, engine = api
    add(engine, **{**COMPANY_REPLY, "from_address": "riley@gmail.com"})
    add(engine, gmail_id="m-next", from_name="Someone", from_address="someone@gmail.com",
        subject="Paperwork", body="Please sign the attached.", received=datetime(2026, 12, 19))
    mail = by_gmail_id(client)
    assert mail["m-riley"]["application_id"] == IDS["Globex"]  # the thread still links it
    assert mail["m-next"]["application_id"] is None
    free = [h for h in ("gmail.com", "yahoo.co.uk", "mail.com", "rogers.com", "mail.sap.example", "globexhq.example")
            if sorting.FREE_MAIL.match(h)]
    assert free == ["gmail.com", "yahoo.co.uk", "mail.com", "rogers.com"]


def test_my_own_messages_have_no_kind_and_it_cannot_be_set(api):
    client, engine = api
    mine = by_gmail_id(client)["m0004"]
    assert (mine["kind"], mine["from_me"]) == (None, True)
    assert client.patch(f"/api/mail/{mail_id(engine, 'm0004')}", json={"kind": "interview"}).status_code == 422


GMAIL_REPLY = """Thanks, Tuesday works.

Sam

On Mon, Dec 15, 2026 at 3:00 PM Riley Park <riley@globexhq.example>
wrote:
> Could you do Tuesday?
> Riley
"""

OUTLOOK_REPLY = """Hi Sam,
Here is the link.

________________________________
From: Sam Lee <you@example.com>
Sent: Monday, December 15, 2026 3:00 PM
To: Riley Park <riley@globexhq.example>
Subject: Re: Invite to Interview

Which link?
"""

ORIGINAL_MESSAGE = """Sounds good.

-----Original Message-----
From: Riley Park
Which day?"""

INLINE_QUOTES = """> Are you free Tuesday?
Yes, any time after 10.
> And Wednesday?
Wednesday is harder."""


@pytest.mark.parametrize(("body", "new"), [
    (GMAIL_REPLY, "Thanks, Tuesday works.\n\nSam"),
    (OUTLOOK_REPLY, "Hi Sam,\nHere is the link."),
    (ORIGINAL_MESSAGE, "Sounds good."),
    (INLINE_QUOTES, "Yes, any time after 10.\nWednesday is harder."),
    ("No history here.\nTwo lines.", "No history here.\nTwo lines."),
    ("Hi Riley,\nOn Tuesday I am free after 10.\n\nSam\n\nOn Mon, Dec 15 Riley wrote:\n> Which day?",
     "Hi Riley,\nOn Tuesday I am free after 10.\n\nSam"),
], ids=["gmail", "outlook", "original message", "quoted lines", "nothing quoted", "a line starting On"])
def test_quoted_history_is_stripped_to_the_new_text(body, new):
    assert sorting.new_text(body) == new


def test_an_applications_mail_comes_back_as_threads(api):
    client, engine = api
    add(engine, **{**COMPANY_REPLY, "body": GMAIL_REPLY})
    add(engine, gmail_id="m-other", from_name="Riley Park", from_address="riley@globexhq.example",
        subject="Paperwork", body="Please sign.", received=datetime(2026, 12, 10))
    threads = client.get("/api/mail/threads", params={"application": IDS["Globex"]}).json()
    # Newest thread first; messages oldest to newest.
    assert [t["thread_id"] for t in threads] == ["t0002", "m-other"]
    assert threads[0]["subject"] == "Invite to Interview"
    assert [m["gmail_id"] for m in threads[0]["messages"]] == ["m0008", "m0004", "m0002", "m-riley"]
    assert threads[0]["last"] == threads[0]["messages"][-1]["received"]
    riley = threads[0]["messages"][-1]
    assert riley["text"] == "Thanks, Tuesday works.\n\nSam" and "body" not in riley
    assert client.get("/api/mail/threads").status_code == 422  # an application is required


def test_threads_are_off_in_demo_mode(monkeypatch):
    app, _ = make_client(monkeypatch, demo=True)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        assert client.get("/api/mail/threads", params={"application": 1}).status_code == 503
    app.dependency_overrides.clear()


def test_a_reply_sent_as_a_new_email_joins_the_application_and_answers_the_thread(api):
    client, engine = api
    add(engine, **COMPANY_REPLY)  # teaches globexhq.example, needs a reply
    assert by_gmail_id(client)["m-riley"]["needs_reply"]
    add(engine, gmail_id="m-sent", from_name="Me", from_address=ME, to="Riley Park <riley@globexhq.example>",
        subject="Re: Invite to Interview", body="Monday works.", labels=["SENT"], received=datetime(2026, 12, 19))
    mail = by_gmail_id(client)
    assert mail["m-sent"]["application_id"] == IDS["Globex"]
    assert not mail["m-riley"]["needs_reply"]


def test_an_inherited_link_goes_when_its_application_is_skipped(api):
    client, engine = api
    add(engine, **{**COMPANY_REPLY, "subject": "Monday", "body": "Thanks Sam, see you then."})
    rid = mail_id(engine, "m-riley")
    assert client.patch(f"/api/mail/{rid}", json={"kind": "other"}).status_code == 200  # sorted_by you
    assert client.patch(f"/api/applications/{IDS['Globex']}", json={"status": "skipped"}).status_code == 200
    with Session(engine) as session:
        sorting.sort_all(session)
    assert by_gmail_id(client)["m-riley"]["application_id"] is None


def test_an_older_thread_stops_waiting_once_i_write_later_about_the_same_application(api):
    client, engine = api
    add(engine, **COMPANY_REPLY)  # linked to Globex, needs a reply
    assert by_gmail_id(client)["m-riley"]["needs_reply"]
    # A message in another thread, to someone else, about the same application.
    add(engine, gmail_id="m-later", thread_id="t-other", from_name="Me", from_address=ME,
        to="Recruiting <jobs@globexhq.example>", subject="Video interview done", body="Done.",
        labels=["SENT"], received=datetime(2026, 12, 20))
    assert by_gmail_id(client)["m-later"]["application_id"] == IDS["Globex"]
    assert not by_gmail_id(client)["m-riley"]["needs_reply"]
