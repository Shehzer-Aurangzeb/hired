"""The Today queue through GET /api/today, with "today" pinned by the day function."""

import json
import sys
import time
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, delete, select

from app import auth, providers, runs, today
from app.tables import (Application, GmailAccount, InterviewProcess, JobMatch, Mail, OssPick, OssPr, Person,
                        SkillRun)
from test_gmail import PASSWORD, make_client

DAY = date(2026, 12, 17)


def mail(gmail_id: str, received: datetime, needs_reply: bool, kind: str = "interview", **fields) -> Mail:
    return Mail(gmail_id=gmail_id, thread_id=gmail_id, received=received, kind=kind,
                needs_reply=needs_reply, **fields)


@pytest.fixture
def api(monkeypatch, tmp_path):
    # An empty Job Search folder, never the real one.
    app, engine = make_client(monkeypatch, job_search_dir=str(tmp_path))
    monkeypatch.setattr(today, "local_day", lambda: DAY)
    # Mail is stored in UTC and shown in local time: pin local time to UTC.
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    with Session(engine) as session:
        session.add(mail("old", datetime(2026, 12, 10, 12), True, from_name="Jordan Pell",
                         from_address="jordan@globex.example", subject="Team interview time"))
        session.add(mail("early", datetime(2026, 12, 17, 9), True, from_name="Ana Ruiz",
                         subject="Offer call", draft="Hi Ana,\n\nThursday works."))
        session.add(mail("li", datetime(2026, 12, 17, 12), True, kind="linkedin_message",
                         from_name="Yilun Chen via LinkedIn", linkedin_person="Yilun Chen",
                         subject="New message from Yilun Chen"))
        session.add(mail("done", datetime(2026, 12, 16, 12), False, from_name="Answered",
                         subject="Already replied"))
        session.commit()
        ids = {m.gmail_id: m.id for m in session.exec(select(Mail)).all()}
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        client.ids, client.engine, client.job_search = ids, engine, tmp_path
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()
    monkeypatch.undo()
    time.tzset()


def rows(body: dict, group: str) -> list[dict]:
    return next(g for g in body["groups"] if g["key"] == group)["rows"]


def test_today_needs_sign_in(monkeypatch):
    app, _ = make_client(monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/today").status_code == 401
    app.dependency_overrides.clear()


def test_mail_needing_a_reply_is_hot_in_now_newest_first(api):
    body = api.get("/api/today").json()
    assert body["day"] == "2026-12-17"
    assert [g["key"] for g in body["groups"]] == ["now", "today", "later"]
    assert [g["title"] for g in body["groups"]] == ["Now", "Today", "When you have time"]
    now = rows(body, "now")
    ids = api.ids
    assert [r["key"] for r in now] == ["mail:li", "mail:early", "mail:old"]
    message, drafted, reply = now
    assert (message["kind"], message["hot"], message["minutes"], message["stale"], message["done"]) == (
        "Message", True, 2, False, False)
    assert message["context"] == "Yilun Chen · LinkedIn · 12:00 PM"
    assert message["action"] == {"type": "reply", "mail_id": ids["li"], "label": "Draft reply"}
    assert (reply["kind"], reply["title"], reply["since"], reply["stale"]) == (
        "Reply", "Team interview time", "2026-12-10", True)
    # An older day is the stale label's ("from Dec 10"), not repeated in the context.
    assert reply["context"] == "Jordan Pell · Gmail"
    assert drafted["action"]["label"] == "Review reply"
    assert rows(body, "later") == []
    assert body["week"] == [] and body["errors"] == []


def test_answered_mail_gives_no_row(api):
    keys = [r["key"] for g in api.get("/api/today").json()["groups"] for r in g["rows"]]
    assert "mail:done" not in keys


def test_a_failing_source_is_an_error_line_and_the_others_still_load(api, monkeypatch):
    def broken(session, day):
        raise ValueError("bad file")

    broken.__name__ = "matches"
    monkeypatch.setattr(today, "SOURCES", [broken, *today.SOURCES])
    body = api.get("/api/today").json()
    assert body["errors"] == [{"source": "matches", "message": "bad file"}]
    assert len(rows(body, "now")) == 3


def test_the_day_function_decides_what_is_stale(api, monkeypatch):
    monkeypatch.setattr(today, "local_day", lambda: date(2026, 12, 10))
    body = api.get("/api/today").json()
    assert body["day"] == "2026-12-10"
    assert [r["stale"] for r in rows(body, "now")] == [False, False, False]



def keys(body: dict, group: str = "now") -> list[str]:
    return [r["key"] for r in rows(body, group)]


def test_done_today_stays_ticked_after_the_open_rows_and_leaves_the_header(api):
    li, early, old = (f"mail:{k}" for k in ("li", "early", "old"))
    assert api.put("/api/today/marks", json={"key": li, "state": "done"}).status_code == 200
    body = api.get("/api/today").json()
    assert keys(body) == [early, old, li]
    assert [r["done"] for r in rows(body, "now")] == [False, False, True]
    # Two replies (2 min each) and "Apply to 3 more" (60 min) stay open.
    assert body["header"]["open"] == 3
    assert (body["header"]["minutes"], body["header"]["hot"]) == (64, 2)


def test_done_on_an_earlier_day_is_hidden(api, monkeypatch):
    li = "mail:li"
    monkeypatch.setattr(today, "local_day", lambda: date(2026, 12, 16))
    api.put("/api/today/marks", json={"key": li, "state": "done"})
    monkeypatch.setattr(today, "local_day", lambda: DAY)
    assert li not in keys(api.get("/api/today").json())


def test_dismissed_is_hidden_on_every_later_load(api, monkeypatch):
    old = "mail:old"
    api.put("/api/today/marks", json={"key": old, "state": "dismissed"})
    assert old not in keys(api.get("/api/today").json())
    monkeypatch.setattr(today, "local_day", lambda: date(2026, 12, 20))
    assert old not in keys(api.get("/api/today").json())


def test_a_null_state_clears_the_mark(api):
    li = "mail:li"
    api.put("/api/today/marks", json={"key": li, "state": "dismissed"})
    api.put("/api/today/marks", json={"key": li, "state": None})
    body = api.get("/api/today").json()
    assert keys(body)[0] == li and rows(body, "now")[0]["done"] is False
    # Clearing a key with no mark is fine too.
    assert api.put("/api/today/marks", json={"key": "mail:999", "state": None}).status_code == 200


def test_an_unknown_state_is_rejected(api):
    assert api.put("/api/today/marks", json={"key": "mail:1", "state": "snoozed"}).status_code == 422


def test_marks_need_sign_in(monkeypatch):
    app, _ = make_client(monkeypatch)
    with TestClient(app) as client:
        assert client.put("/api/today/marks", json={"key": "mail:1", "state": "done"}).status_code == 401
    app.dependency_overrides.clear()


def test_a_done_reply_row_leaves_the_mail_needing_a_reply(api):
    api.put("/api/today/marks", json={"key": "mail:li", "state": "done"})
    with Session(api.engine) as session:
        assert session.get(Mail, api.ids["li"]).needs_reply is True


def test_a_mark_follows_the_email_not_its_row_id(api):
    # Deleting mail and syncing again reuses row ids ("old" was row 1, and so is "fresh"):
    # a dismissal must not hide a different email.
    api.put("/api/today/marks", json={"key": "mail:old", "state": "dismissed"})
    with Session(api.engine) as session:
        session.exec(delete(Mail))
        session.add(mail("fresh", datetime(2026, 12, 17, 13), True, subject="Interview invite"))
        session.commit()
    assert keys(api.get("/api/today").json()) == ["mail:fresh"]


def applied(session: Session, *when: datetime) -> None:
    for at in when:
        session.add(Application(company="Acme", role="Engineer", jd_text="", fit_score=80,
                                fit_reasoning="", status="applied", applied_at=at))
    session.commit()


@pytest.mark.parametrize("count, more", [(0, 3), (1, 2), (2, 1)])
def test_fewer_than_three_applied_today_asks_for_the_rest(api, count, more):
    with Session(api.engine) as session:
        applied(session, *[datetime(2026, 12, 17, 8 + n) for n in range(count)])
    (row,) = rows(api.get("/api/today").json(), "today")
    assert row["key"] == "apply:2026-12-17"
    assert (row["kind"], row["title"], row["minutes"]) == ("Apply", f"Apply to {more} more today", 20 * more)
    assert (row["hot"], row["stale"], row["done"]) == (False, False, False)
    assert row["action"] == {"type": "open", "route": "/generate", "label": "New CV"}


def test_three_applied_today_gives_no_apply_row(api):
    with Session(api.engine) as session:
        applied(session, datetime(2026, 12, 17, 8), datetime(2026, 12, 17, 9), datetime(2026, 12, 17, 23, 59))
    assert rows(api.get("/api/today").json(), "today") == []


def test_applied_yesterday_does_not_count(api):
    with Session(api.engine) as session:
        applied(session, datetime(2026, 12, 16, 23, 59), datetime(2026, 12, 16, 12), datetime(2026, 12, 18, 0))
    body = api.get("/api/today").json()
    assert rows(body, "today")[0]["title"] == "Apply to 3 more today"
    assert body["header"]["applied_today"] == 0


def test_applied_today_uses_the_local_date_not_utc(api, monkeypatch):
    # UTC+5: 20:00 and 21:00 UTC on the 16th are early on the 17th locally; 20:00 UTC on the 17th is the 18th.
    monkeypatch.setenv("TZ", "Asia/Karachi")
    time.tzset()
    with Session(api.engine) as session:
        applied(session, datetime(2026, 12, 16, 20), datetime(2026, 12, 16, 21), datetime(2026, 12, 17, 20))
    assert api.get("/api/today").json()["header"]["applied_today"] == 2


def test_header_counts_open_rows_and_carries_pace_and_sync(api):
    with Session(api.engine) as session:
        applied(session, datetime(2026, 12, 17, 8))
        session.add(GmailAccount(email="me@example.com", refresh_token="x", last_sync=datetime(2026, 12, 17, 10, 30)))
        session.commit()
    api.put("/api/today/marks", json={"key": "mail:li", "state": "done"})
    assert api.get("/api/today").json()["header"] == {
        # Two open replies (2 min each, hot) and "Apply to 2 more" (40 min).
        "open": 3, "minutes": 44, "hot": 2,
        "applied_today": 1, "goal": 3, "synced_at": "2026-12-17T10:30:00+00:00",
    }


def test_header_synced_at_is_null_without_gmail(api):
    assert api.get("/api/today").json()["header"]["synced_at"] is None


def test_nav_badge_counts_replies_waiting_and_is_hot_while_any_wait(api):
    api.put("/api/today/marks", json={"key": "mail:li", "state": "done"})
    assert api.get("/api/nav/counts").json()["today"] == {"count": 2, "hot": True}
    for key in ("mail:early", "mail:old"):
        api.put("/api/today/marks", json={"key": key, "state": "dismissed"})
    # "Apply to 3 more" is not something waiting on him: no badge.
    assert api.get("/api/nav/counts").json()["today"] == {"count": 0, "hot": False}


PR = "[octo-org/sample-repo] fix: keep drafts on reload (PR #42)"
MERGED = "[octo-org/sample-repo] feat: dark mode (PR #43)"


def github(gmail_id: str, received: datetime, kind: str, subject: str = PR) -> Mail:
    return mail(gmail_id, received, False, kind=kind, from_name="jdoe",
                from_address="notifications@github.com", subject=subject)


def test_github_comments_are_hot_in_now_and_merges_quiet_in_later(api):
    with Session(api.engine) as session:
        session.add(github("gh-comment", datetime(2026, 12, 16, 9), "github_comment", "Re: " + PR))
        session.add(github("gh-review", datetime(2026, 12, 16, 10), "github_comment", "Re: " + PR))
        session.add(github("gh-issue", datetime(2026, 12, 17, 8), "github_comment",
                           "Re: [octo-org/sample-repo] Menu opens off screen (Issue #17)"))
        session.add(github("gh-merged", datetime(2026, 12, 17, 11), "github_merged", "Re: " + MERGED))
        session.commit()
    body = api.get("/api/today").json()
    now = {r["key"]: r for r in rows(body, "now")}
    # Only the newest comment in a thread gives a row.
    assert "mail:gh-comment" not in now
    review, issue = now["mail:gh-review"], now["mail:gh-issue"]
    assert (review["kind"], review["title"], review["minutes"], review["hot"], review["since"], review["stale"]) == (
        "PR", "fix: keep drafts on reload", 10, True, "2026-12-16", True)
    assert review["context"] == "octo-org/sample-repo #42 · jdoe"
    assert review["action"] == {"type": "link", "url": "https://github.com/octo-org/sample-repo/pull/42",
                                "label": "Open on GitHub"}
    assert (issue["kind"], issue["action"]["url"]) == ("Issue", "https://github.com/octo-org/sample-repo/issues/17")
    (merged,) = rows(body, "later")
    assert (merged["key"], merged["kind"], merged["title"], merged["minutes"], merged["hot"]) == (
        "mail:gh-merged", "Merged", "feat: dark mode", 1, False)
    assert merged["action"]["url"] == "https://github.com/octo-org/sample-repo/pull/43"
    # Two comment rows join the three replies as hot; the merge adds a minute but no heat.
    assert (body["header"]["hot"], body["header"]["minutes"]) == (5, 6 + 20 + 60 + 1)


def test_github_mail_older_than_seven_days_gives_no_row(api):
    with Session(api.engine) as session:
        session.add(github("gh-week", datetime(2026, 12, 10, 12), "github_comment"))
        session.add(github("gh-old", datetime(2026, 12, 9, 12), "github_merged", MERGED))
        session.add(github("gh-older", datetime(2026, 12, 9, 12), "github_comment",
                           "[octo-org/sample-repo] Crash on save (Issue #9)"))
        session.commit()
    body = api.get("/api/today").json()
    assert "mail:gh-week" in keys(body)
    assert "mail:gh-older" not in keys(body) and rows(body, "later") == []


def test_a_done_github_row_is_still_hot_but_leaves_the_header(api):
    with Session(api.engine) as session:
        session.add(github("gh-review", datetime(2026, 12, 17, 10), "github_comment"))
        session.commit()
    api.put("/api/today/marks", json={"key": "mail:gh-review", "state": "done"})
    body = api.get("/api/today").json()
    done = next(r for r in rows(body, "now") if r["key"] == "mail:gh-review")
    assert (done["done"], done["hot"]) == (True, True)
    assert body["header"]["hot"] == 3


def test_a_merged_thread_shows_only_its_merged_row(api):
    with Session(api.engine) as session:
        session.add(github("gh-review", datetime(2026, 12, 16, 10), "github_comment", "Re: " + PR))
        session.add(github("gh-merged", datetime(2026, 12, 16, 11), "github_merged", "Re: " + PR))
        session.add(github("gh-after", datetime(2026, 12, 17, 9), "github_comment", "Re: " + PR))
        # A merge older than the window still closes its thread.
        session.add(github("gh-old-merge", datetime(2026, 12, 1, 9), "github_merged", "Re: " + MERGED))
        session.add(github("gh-late", datetime(2026, 12, 17, 10), "github_comment", "Re: " + MERGED))
        session.commit()
    body = api.get("/api/today").json()
    assert not {"mail:gh-review", "mail:gh-after", "mail:gh-late"} & set(keys(body))
    assert [r["key"] for r in rows(body, "later")] == ["mail:gh-merged"]


def add_matches(engine, *ratings: str) -> None:
    with Session(engine) as session:
        for n, rating in enumerate(ratings):
            session.add(JobMatch(url=f"https://jobs.example.com/{n}", company=f"Co {n}", role="Dev",
                                 rating=rating, source="jobs.example.com", found=date(2026, 12, 12)))
        session.commit()


def match_rows(body: dict) -> list[dict]:
    return [r for g in body["groups"] for r in g["rows"] if r["source"] == "matches"]


def test_matches_to_triage_are_one_review_row_in_today_when_any_is_strong(api):
    add_matches(api.engine, "Good", "Strong", "Stretch")
    body = api.get("/api/today").json()
    assert match_rows(body) == [{
        "key": "matches:review:2026-12-17", "source": "matches", "kind": "Triage", "title": "3 matches to triage",
        "context": "1 Strong · 1 Good · 1 Stretch", "minutes": 6, "group": "today", "hot": False,
        "since": "2026-12-17", "done": False, "stale": False,
        "action": {"type": "open", "route": "/jobs", "label": "Triage"},
    }]


def test_matches_with_none_strong_wait_for_later(api):
    add_matches(api.engine, "Good")
    [row] = match_rows(api.get("/api/today").json())
    assert (row["title"], row["group"], row["minutes"]) == ("1 match to triage", "later", 2)


def test_a_triage_row_marked_done_or_dismissed_comes_back_the_next_day(api, monkeypatch):
    add_matches(api.engine, "Good")
    [row] = match_rows(api.get("/api/today").json())
    api.put("/api/today/marks", json={"key": row["key"], "state": "dismissed"})
    assert match_rows(api.get("/api/today").json()) == []
    monkeypatch.setattr(today, "local_day", lambda: date(2026, 12, 18))
    assert [r["title"] for r in match_rows(api.get("/api/today").json())] == ["1 match to triage"]


def test_no_matches_means_no_row(api):
    # A match file in the folder no longer counts: Today reads the table.
    (api.job_search / "job-matches-2026-12-15.md").write_text(
        "1. Acme: Platform Engineer — Strong\n   - https://acme.example.com/jobs/10\n")
    assert match_rows(api.get("/api/today").json()) == []


FIRST_PICK = "https://github.com/example-org/widgetly/issues/2407"


def add_picks(engine, *picks: OssPick) -> dict[str, int]:
    with Session(engine) as session:
        session.add_all(picks)
        session.commit()
        return {p.url: p.id for p in session.exec(select(OssPick))}


def sample_picks(engine) -> dict[str, int]:
    return add_picks(
        engine,
        OssPick(url=FIRST_PICK, repo="example-org/widgetly", number=2407, title="autosave posts a notification",
                minutes=60, do_today=True, position=1, picked_at=datetime(2026, 12, 15, 9)),
        OssPick(url="https://github.com/demo-inc/mailer/issues/649", repo="demo-inc/mailer", number=649,
                title="a retry sends twice", minutes=120, position=2, picked_at=datetime(2026, 12, 16, 9)),
        OssPick(url="https://github.com/sample-co/tunnelo/issues/4341", repo="sample-co/tunnelo", number=4341,
                minutes=45, position=3, state="started"),
        OssPick(url="https://github.com/acme-labs/gizmo/issues/9", repo="acme-labs/gizmo", number=9,
                minutes=45, position=4, state="dropped"),
    )


def pick_rows(body: dict) -> list[dict]:
    return [r for g in body["groups"] for r in g["rows"] if r["source"] == "picks"]


def test_open_picks_are_rows_do_today_in_today_and_the_rest_later(api):
    sample_picks(api.engine)
    body = api.get("/api/today").json()
    assert body["errors"] == []
    assert next(r for r in rows(body, "today") if r["source"] == "picks") == {
        "key": f"pick:{FIRST_PICK}", "source": "picks", "kind": "OSS",
        "title": "example-org/widgetly #2407: autosave posts a notification",
        "context": "OSS pick", "minutes": 60, "group": "today", "hot": False, "since": "2026-12-15",
        "done": False, "stale": True,
        "action": {"type": "run", "skill": "oss-contribute", "args": FIRST_PICK, "label": "Contribute"},
    }
    # Started and dropped picks give nothing.
    assert {r["key"]: (r["group"], r["minutes"], r["since"]) for r in pick_rows(body)} == {
        f"pick:{FIRST_PICK}": ("today", 60, "2026-12-15"),
        "pick:https://github.com/demo-inc/mailer/issues/649": ("later", 120, "2026-12-16")}


def test_a_dismiss_mark_on_a_pick_key_still_hides_the_pick(api):
    # A mark made on the MD-backed row, before picks came from the table.
    api.put("/api/today/marks", json={"key": f"pick:{FIRST_PICK}", "state": "dismissed"})
    sample_picks(api.engine)
    assert [r["key"] for r in pick_rows(api.get("/api/today").json())] == [
        "pick:https://github.com/demo-inc/mailer/issues/649"]


def test_dropping_a_pick_removes_it_from_today(api):
    ids = sample_picks(api.engine)
    assert api.post(f"/api/oss/picks/{ids[FIRST_PICK]}/drop").status_code == 200
    assert f"pick:{FIRST_PICK}" not in [r["key"] for r in pick_rows(api.get("/api/today").json())]


def test_no_picks_means_no_pick_rows_and_no_error(api):
    body = api.get("/api/today").json()
    assert pick_rows(body) == [] and body["errors"] == []


def test_the_nav_badge_counts_open_picks_and_is_never_hot(api):
    sample_picks(api.engine)
    assert api.get("/api/nav/counts").json()["oss"] == {"count": 2, "hot": False}


OLD_PR = "https://github.com/example-org/widgetly/pull/2400"


def sample_prs(engine) -> None:
    with Session(engine) as session:
        session.add_all([
            # Open 31 days, never reviewed: a ping row.
            OssPr(url=OLD_PR, repo="example-org/widgetly", number=2400, title="keep drafts on reload",
                  opened=date(2026, 11, 16)),
            # Open 31 days, a person commented 10 days ago: no row.
            OssPr(url="https://github.com/demo-inc/mailer/pull/650", repo="demo-inc/mailer", number=650,
                  opened=date(2026, 11, 16), last_review=datetime(2026, 12, 7, 12)),
            # Open 21 days exactly, merged 30 days old, and no opened date: no rows.
            OssPr(url="https://github.com/sample-co/tunnelo/pull/4400", repo="sample-co/tunnelo", number=4400,
                  opened=date(2026, 11, 26)),
            OssPr(url="https://github.com/acme-labs/gizmo/pull/10", repo="acme-labs/gizmo", number=10,
                  opened=date(2026, 11, 17), state="merged", ended=date(2026, 12, 1)),
            OssPr(url="https://github.com/acme-labs/gizmo/pull/11", repo="acme-labs/gizmo", number=11),
        ])
        session.commit()


def pr_rows(body: dict) -> list[dict]:
    return [r for g in body["groups"] for r in g["rows"] if r["source"] == "prs"]


def test_open_prs_past_21_days_without_review_are_quiet_ping_rows_later(api):
    sample_prs(api.engine)
    body = api.get("/api/today").json()
    assert body["errors"] == []
    assert pr_rows(body) == [{
        "key": f"pr:{OLD_PR}:2026-12-08", "source": "prs", "kind": "PR",
        "title": "example-org/widgetly #2400: keep drafts on reload",
        "context": "Open 31 days · Consider a polite ping", "minutes": 2, "group": "later", "hot": False,
        "since": "2026-12-08", "done": False, "stale": True,
        "action": {"type": "link", "url": OLD_PR, "label": "Open on GitHub"},
    }]


@pytest.mark.parametrize("state", ["done", "dismissed"])
def test_done_and_dismiss_work_on_a_ping_row(api, state):
    sample_prs(api.engine)
    api.put("/api/today/marks", json={"key": f"pr:{OLD_PR}:2026-12-08", "state": state})
    body = api.get("/api/today").json()
    assert [r["done"] for r in pr_rows(body)] == ([True] if state == "done" else [])
    assert body["header"]["open"] == 4  # three mail rows and the apply row: the ping row left
    assert api.get("/api/nav/counts").json()["oss"]["count"] == 0
    # A person replied on Nov 20, then 21 more quiet days: a new spell, so the row comes back.
    with Session(api.engine) as session:
        session.exec(select(OssPr).where(OssPr.url == OLD_PR)).one().last_review = datetime(2026, 11, 20, 12)
        session.commit()
    assert [(r["key"], r["done"]) for r in pr_rows(api.get("/api/today").json())] == [
        (f"pr:{OLD_PR}:2026-12-12", False)]


def test_the_nav_badge_adds_prs_needing_a_ping_and_is_never_hot(api):
    sample_picks(api.engine)
    sample_prs(api.engine)
    assert api.get("/api/nav/counts").json()["oss"] == {"count": 3, "hot": False}


# Leaves its arguments where it ran, then finishes.
FAKE_CLAUDE = f"""#!{sys.executable}
import json, sys
open("argv.json", "w").write(json.dumps(sys.argv[1:]))
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "result": "Done."}}), flush=True)
"""


def test_a_pick_run_action_starts_oss_contribute_with_the_issue_url(monkeypatch, tmp_path):
    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(0o755)
    job_search = tmp_path / "Job Search"
    (job_search / ".claude/skills/oss-contribute").mkdir(parents=True)
    # A file database: the run saves from a background thread.
    app, engine = make_client(monkeypatch, db_dir=tmp_path, claude_path=str(fake), job_search_dir=str(job_search))
    settings = auth.get_settings()
    for module in (providers, runs):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    monkeypatch.setattr(today, "local_day", lambda: DAY)
    with TestClient(app) as client:
        add_picks(engine, OssPick(url=FIRST_PICK, repo="example-org/widgetly", number=2407))
        client.post("/api/auth/login", json={"password": PASSWORD})
        action = next(r for g in client.get("/api/today").json()["groups"] for r in g["rows"]
                      if r["key"] == f"pick:{FIRST_PICK}")["action"]
        started = client.post("/api/runs", json={"skill": action["skill"], "args": action["args"]})
        assert started.status_code == 200, started.text
        assert (started.json()["skill"], started.json()["args"]) == ("oss-contribute", FIRST_PICK)
        for _ in range(100):
            if (run := client.get(f"/api/runs/{started.json()['id']}").json())["status"] != "running":
                break
            time.sleep(0.05)
        assert run["status"] == "done"
        argv = json.loads((job_search / "argv.json").read_text())
        assert argv[argv.index("-p") + 1] == f"/oss-contribute {FIRST_PICK}"
    app.dependency_overrides.clear()
    auth.reset_gate()


# Morning sweep: POST /api/today/sweep through the fake `claude` from test_runs.
SWEEP = today.SWEEP


@pytest.fixture
def sweep(monkeypatch, tmp_path):
    from test_runs import FAKE_CLAUDE as RUNS_CLAUDE

    fake = tmp_path / "claude"
    fake.write_text(RUNS_CLAUDE)
    fake.chmod(0o755)
    job_search = tmp_path / "Job Search"
    for skill in SWEEP:
        (job_search / ".claude/skills" / skill).mkdir(parents=True)
    app, engine = make_client(monkeypatch, db_dir=tmp_path, claude_path=str(fake), job_search_dir=str(job_search))
    settings = auth.get_settings()
    for module in (providers, runs):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        client.engine, client.job_search = engine, job_search
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def settle(client, run_ids):
    from test_runs import finished

    for run_id in run_ids:
        finished(client, run_id)


def test_the_sweep_starts_all_three_skills(sweep):
    body = sweep.post("/api/today/sweep").json()
    assert sorted(r["skill"] for r in body["started"]) == sorted(SWEEP)
    assert body["skipped"] == []
    settle(sweep, [r["id"] for r in body["started"]])
    assert sorted(r["skill"] for r in sweep.get("/api/runs").json()) == sorted(SWEEP)


def test_a_missing_and_a_busy_skill_are_skipped_and_the_rest_start(sweep):
    (sweep.job_search / ".claude/skills/oss-picks").rmdir()
    with Session(sweep.engine) as session:  # hackathons is mid-run
        session.add(SkillRun(skill="hackathons", status="running"))
        session.commit()
    body = sweep.post("/api/today/sweep").json()
    assert [r["skill"] for r in body["started"]] == ["job-search"]
    assert sorted(s["skill"] for s in body["skipped"]) == ["hackathons", "oss-picks"]
    assert {s["skill"]: s["reason"] for s in body["skipped"]} == {"hackathons": "already running", "oss-picks": "not found"}
    settle(sweep, [r["id"] for r in body["started"]])


def test_a_missing_job_search_folder_fails_the_whole_sweep(sweep):
    import shutil

    shutil.rmtree(sweep.job_search)
    assert sweep.post("/api/today/sweep").status_code == 503
    assert sweep.get("/api/runs").json() == []


def add_people(engine, *people: Person) -> dict[str, int]:
    with Session(engine) as session:
        session.add_all(people)
        session.commit()
        return {p.key: p.id for p in people}


def outreach_rows(body: dict) -> list[dict]:
    return [r for g in body["groups"] for r in g["rows"] if r["source"] == "outreach"]


def test_an_accepted_person_with_no_longer_message_is_a_message_row(api):
    ids = add_people(api.engine, Person(name="Tamsin Vale", key="tamsin vale", company="Brightloom",
                                        sent_on=date(2026, 12, 1), accepted_on=date(2026, 12, 15)))
    body = api.get("/api/today").json()
    assert body["errors"] == []
    assert outreach_rows(body) == [{
        "key": f"outreach:{ids['tamsin vale']}:message:2026-12-15", "source": "outreach", "kind": "Message",
        "title": "Tamsin Vale accepted, send the longer message",
        "context": "Brightloom · LinkedIn · Accepted 2 days ago", "minutes": 3, "group": "now", "hot": True,
        "since": "2026-12-17", "done": False, "stale": False, "person_id": ids["tamsin vale"],
        "action": {"type": "open", "route": "/outreach", "label": "Open"},
    }]


def sample_people(engine) -> dict[str, int]:
    return add_people(
        engine,
        # Note sent Dec 7, so due Dec 14: three days overdue.
        Person(name="Odile Brandt", key="odile brandt", company="Quarrystone", sent_on=date(2026, 12, 7)),
        # An email follow-up stored for today: due, not overdue.
        Person(name="Bram Okafor", key="bram okafor", channel="email", sent_on=date(2026, 12, 12),
               follow_up_due=DAY),
        # Not due yet, replied, stopped, never sent: no rows.
        Person(name="Lio Marsh", key="lio marsh", company="Fernworks", sent_on=date(2026, 12, 15)),
        Person(name="Ines Varga", key="ines varga", sent_on=date(2026, 12, 1), replied_on=date(2026, 12, 3)),
        Person(name="Cato Rheims", key="cato rheims", sent_on=date(2026, 12, 1), stopped_on=date(2026, 12, 9),
               stopped_reason="by_hand"),
        Person(name="Pell Arno", key="pell arno"),
    )


def test_people_past_their_due_date_are_follow_up_rows_hot_only_when_overdue(api):
    ids = sample_people(api.engine)
    body = api.get("/api/today").json()
    assert [(r["key"], r["kind"], r["title"], r["context"], r["minutes"], r["group"], r["hot"])
            for r in outreach_rows(body)] == [
        (f"outreach:{ids['odile brandt']}:follow-up:2026-12-14", "Follow-up", "Odile Brandt, Quarrystone",
         "3 days overdue · LinkedIn", 2, "now", True),
        (f"outreach:{ids['bram okafor']}:follow-up:2026-12-17", "Follow-up", "Bram Okafor", "Due today · Email", 2,
         "today", False),
    ]


def test_done_hides_an_outreach_row_and_a_new_due_date_brings_it_back(api):
    ids = sample_people(api.engine)
    key = f"outreach:{ids['bram okafor']}:follow-up:2026-12-17"
    api.put("/api/today/marks", json={"key": key, "state": "done"})
    assert [(r["key"], r["done"]) for r in outreach_rows(api.get("/api/today").json())
            if r["key"].startswith(f"outreach:{ids['bram okafor']}:")] == [(key, True)]
    assert api.get("/api/nav/counts").json()["outreach"] == {"count": 1, "hot": True}
    # A different due date is a new obligation, so a new, open row.
    with Session(api.engine) as session:
        session.get(Person, ids["bram okafor"]).follow_up_due = date(2026, 12, 16)
        session.commit()
    assert [(r["key"], r["done"]) for r in outreach_rows(api.get("/api/today").json())
            if r["key"].startswith(f"outreach:{ids['bram okafor']}:")] == [
        (f"outreach:{ids['bram okafor']}:follow-up:2026-12-16", False)]


def test_the_outreach_badge_counts_due_people_hot_when_one_is_overdue(api):
    assert api.get("/api/nav/counts").json()["outreach"] == {"count": 0, "hot": False}
    add_people(api.engine, Person(name="Bram Okafor", key="bram okafor", sent_on=date(2026, 12, 12),
                                  follow_up_due=DAY))
    assert api.get("/api/nav/counts").json()["outreach"] == {"count": 1, "hot": False}
    add_people(api.engine, Person(name="Odile Brandt", key="odile brandt", sent_on=date(2026, 12, 7)))
    assert api.get("/api/nav/counts").json()["outreach"] == {"count": 2, "hot": True}


def test_an_accept_due_on_a_done_follow_up_date_is_a_new_open_message_row(api):
    ids = add_people(api.engine, Person(name="Wren Halloway", key="wren halloway", channel="email",
                                        sent_on=date(2026, 12, 10)))
    api.put("/api/today/marks", json={"key": f"outreach:{ids['wren halloway']}:follow-up:2026-12-17",
                                       "state": "done"})
    with Session(api.engine) as session:
        session.get(Person, ids["wren halloway"]).accepted_on = DAY
        session.commit()
    assert [(r["key"], r["title"], r["context"], r["group"], r["hot"], r["done"])
            for r in outreach_rows(api.get("/api/today").json())] == [
        (f"outreach:{ids['wren halloway']}:message:2026-12-17", "Wren Halloway accepted, send the longer message",
         "Email · Accepted today", "today", False, False)]


def application(company: str, role: str = "Frontend Engineer", fit: int = 8, status: str = "applied",
                applied: datetime | None = datetime(2026, 12, 15, 12), **fields) -> Application:
    return Application(company=company, role=role, jd_text="A posting.", fit_score=fit, fit_reasoning="",
                       status=status, applied_at=applied, **fields)


def add_applications(engine, *applications: Application) -> list[int]:
    with Session(engine) as session:
        session.add_all(applications)
        session.commit()
        return [a.id for a in applications]


def test_outreach_rows_name_the_linked_job(api):
    app_id, = add_applications(api.engine, application("Quarrystone", "Platform Engineer"))
    add_people(api.engine,
               Person(name="Odile Brandt", key="odile brandt", company="Quarrystone", sent_on=date(2026, 12, 7),
                      application_id=app_id),
               Person(name="Tamsin Vale", key="tamsin vale", company="Quarrystone", sent_on=date(2026, 12, 9),
                      accepted_on=DAY, application_id=app_id),
               Person(name="Pell Arno", key="pell arno", company="Quarrystone", application_id=app_id,
                      messages=[{"kind": "connection_note", "text": "Hi", "sent_at": None}]))
    assert [r["context"] for r in board(api)["outreach"]] == [
        "Platform Engineer · 3 days overdue · LinkedIn",
        "Quarrystone · Platform Engineer · LinkedIn · Accepted today",
        "Platform Engineer · Note drafted · LinkedIn"]


@pytest.mark.parametrize("person", [
    dict(sent_on=date(2026, 12, 7)),
    dict(sent_on=date(2026, 12, 7), accepted_on=date(2026, 12, 9)),
    dict(sent_on=date(2026, 12, 1), accepted_on=date(2026, 12, 2), messaged_on=date(2026, 12, 3)),
    dict(messages=[{"kind": "connection_note", "text": "Hi", "sent_at": None}]),
], ids=["note sent", "accepted", "messaged", "drafted"])
def test_a_reminder_hides_a_person_until_its_date_and_shows_them_on_it(api, monkeypatch, person):
    ids = add_people(api.engine, Person(name="Odile Brandt", key="odile brandt", **person))
    row, = board(api)["outreach"]
    assert row["person_id"] == ids["odile brandt"]
    api.post(f"/api/people/{row['person_id']}/remind", json={"on": "2027-01-04"}).raise_for_status()
    assert board(api)["outreach"] == []
    monkeypatch.setattr(today, "local_day", lambda: date(2027, 1, 3))
    assert board(api)["outreach"] == []
    monkeypatch.setattr(today, "local_day", lambda: date(2027, 1, 4))
    assert [r["person_id"] for r in board(api)["outreach"]] == [ids["odile brandt"]]


def test_a_reminder_needs_a_later_day(api):
    ids = add_people(api.engine, Person(name="Odile Brandt", key="odile brandt", sent_on=date(2026, 12, 7)))
    assert api.post(f"/api/people/{ids['odile brandt']}/remind", json={"on": "2026-12-17"}).status_code == 409
    assert api.post("/api/people/999/remind", json={"on": "2027-01-04"}).status_code == 404
    assert len(board(api)["outreach"]) == 1


# ---------- applied, nobody contacted ----------


def uncontacted(api, older: bool = False) -> list[str]:
    return [r["company"] for r in board(api)["uncontacted"] if r["older"] == older]


def test_uncontacted_shows_14_days_and_fit_7_best_first_and_the_rest_as_older(api):
    ids = add_applications(
        api.engine,
        application("Seven", fit=7),
        application("Nine", fit=9),
        application("Edge", fit=8, applied=datetime(2026, 12, 3, 12)),
        application("Too old", fit=9, applied=datetime(2026, 12, 2, 12)),
        application("Low fit", fit=6),
        application("No date", fit=5, applied=None),
        application("Not sent", status="saved", applied=None),
        application("Closed", status="rejected"))
    assert uncontacted(api) == ["Nine", "Edge", "Seven"]
    assert uncontacted(api, older=True) == ["Too old", "Low fit", "No date"]
    assert next(r for r in board(api)["uncontacted"] if r["company"] == "Nine") == {
        "key": f"contact:{ids[1]}", "application_id": ids[1], "company": "Nine", "role": "Frontend Engineer",
        "fit_score": 9, "applied_on": "2026-12-15", "older": False}


def test_a_dismissed_application_stays_hidden_and_unchanged(api, monkeypatch):
    app_id, = add_applications(api.engine, application("Globex"))
    api.put("/api/today/marks", json={"key": f"contact:{app_id}", "state": "dismissed"})
    assert uncontacted(api) == []
    monkeypatch.setattr(today, "local_day", lambda: date(2026, 12, 18))
    assert uncontacted(api) == []
    with Session(api.engine) as session:
        assert session.get(Application, app_id).status == "applied"


def test_an_uncontacted_row_goes_once_a_person_is_saved_or_the_status_moves(api):
    globex, initech = add_applications(api.engine, application("Globex"), application("Initech", fit=7))
    assert uncontacted(api) == ["Globex", "Initech"]
    api.post(f"/api/applications/{globex}/people", json={"name": "Odile Brandt"}).raise_for_status()
    assert uncontacted(api) == ["Initech"]
    api.patch(f"/api/applications/{initech}", json={"status": "replied"}).raise_for_status()
    assert uncontacted(api) == []


def test_a_person_at_the_company_counts_without_a_link_to_the_application(api):
    add_applications(api.engine, application("Globex, Inc."), application("Initech"))
    add_people(api.engine, Person(name="Odile Brandt", key="odile brandt", company="globex"))
    assert uncontacted(api) == ["Initech"]


# ---------- the board ----------


def board(api) -> dict:
    return api.get("/api/today").json()["board"]


def test_messages_carry_the_snippet_and_flag_job_board_trackers_as_old(api):
    with Session(api.engine) as session:
        session.add(mail("tracker", datetime(2026, 12, 16, 9), True, from_name="Himalayas",
                         from_address="hi@himalayas.app", subject="Did you hear back?", snippet="Applied 7 days ago."))
        session.commit()
    messages = {m["key"]: m for m in board(api)["messages"]}
    assert messages["mail:tracker"]["old"] and messages["mail:tracker"]["snippet"] == "Applied 7 days ago."
    assert not messages["mail:old"]["old"]


def test_motion_shows_processes_and_company_mail_once_with_rejections_last(api):
    with Session(api.engine) as session:
        session.add(InterviewProcess(key="globex", company="Globex", role="Engineer", stages=["Screen", "Team"],
                                     current=1, next_date=date(2026, 12, 18), next_text="Team call booked. Bring notes."))
        session.add(InterviewProcess(key="initech", company="Initech", closed_reason="rejected after the screen",
                                     closed_on=date(2026, 12, 12)))
        session.add(InterviewProcess(key="umbrella", company="Umbrella", closed_reason="withdrew",
                                     closed_on=date(2026, 11, 1)))  # closed too long ago
        session.add(mail("hooli", datetime(2026, 12, 15, 9), False, kind="rejection", from_name="Hooli Talent",
                         subject="Your application"))
        session.add(mail("globex-mail", datetime(2026, 12, 16, 9), False, from_name="Globex HR",
                         subject="Globex: your team call"))  # the process covers it
        session.commit()
    rows = [(r["company"], r["chip"], r["tone"], r["old"]) for r in board(api)["motion"]]
    assert rows[0] == ("Globex", "Next tomorrow", "hot", False)
    assert ("Hooli Talent", "Rejected Dec 15", "no", True) in rows
    assert ("Initech", "Closed Dec 12", "no", True) in rows
    assert all(r[0] not in ("Umbrella", "Globex HR") for r in rows)
    assert [r[3] for r in rows] == sorted(r[3] for r in rows)  # old last
    globex = board(api)["motion"][0]
    assert globex["note"] == "Team · Team call booked."


def test_oss_is_one_row_per_pr_with_its_news(api):
    sample_prs(api.engine)
    with Session(api.engine) as session:
        session.add(OssPr(url="https://github.com/octo-org/sample-repo/pull/42", repo="octo-org/sample-repo",
                          number=42, title="keep drafts", opened=date(2026, 12, 10)))
        session.add(github("gh-c", datetime(2026, 12, 16, 9), "github_comment", "Re: " + PR))
        session.add(github("gh-m", datetime(2026, 12, 15, 9), "github_merged", MERGED))
        session.commit()
    rows = {r["ref"]: r for r in board(api)["oss"]}
    assert rows["octo-org/sample-repo #42"]["chip"] == "New comment"
    assert rows["octo-org/sample-repo #43"]["chip"] == "Merged Dec 15" and rows["octo-org/sample-repo #43"]["old"]
    assert rows["example-org/widgetly #2400"]["chip"] == "Quiet"
    assert "acme-labs/gizmo #10" not in rows  # merged over a week ago


def test_backlog_is_counts_with_their_pages(api):
    sample_picks(api.engine)
    add_matches(api.engine, "Strong", "Good")
    labels = {b["label"]: b for b in board(api)["backlog"]}
    assert labels["Matches to triage"] == {"count": 2, "label": "Matches to triage", "note": "1 Strong", "route": "/jobs"}
    assert labels["OSS picks"]["route"] == "/open-source"
    assert "Outreach to send" not in labels  # none due: no line


def test_clear_dismisses_only_old_items(api):
    with Session(api.engine) as session:
        session.add(mail("tracker", datetime(2026, 12, 16, 9), True, from_address="hi@himalayas.app", subject="x"))
        session.add(mail("hooli", datetime(2026, 12, 15, 9), False, kind="rejection", from_name="Hooli"))
        session.commit()
    assert api.post("/api/today/clear").json() == {"cleared": 2}
    body = board(api)
    assert [m["key"] for m in body["messages"]] == ["mail:li", "mail:early", "mail:old"]
    assert all(not r["old"] for r in body["motion"])
