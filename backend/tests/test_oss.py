"""Open source: the oss CLI writes, and /api/oss through the test client.
Rows are seeded directly, as the skills write them (no tracker import, ADR 0008)."""

import io
import json
import sys
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import auth, cli, db, main, oss, providers, runs, today  # noqa: F401  (main: every module's registrations)
from app.tables import OssPick, OssPr, OssProject
from test_gmail import PASSWORD, make_client

WIDGETLY = "https://github.com/example-org/widgetly/issues/2407"
TUNNELO = "https://github.com/sample-co/tunnelo/issues/4341"
MAILER = "https://github.com/demo-inc/mailer/issues/649"
CUSTOM = "https://github.com/example-org/widgetly/issues/2410"
GIZMO = "https://github.com/acme-labs/gizmo/issues/9"


def picks(engine) -> list[dict]:
    with Session(engine) as session:
        rows = session.exec(select(OssPick).order_by(OssPick.position)).all()
        return [{k: getattr(r, k) for k in ("url", "repo", "number", "title", "note", "minutes", "do_today", "position", "state")}
                for r in rows]


PR = "https://github.com/{}/pull/{}".format
GIZMO_PR, TUNNELO_PR, WIDGETLY_PR = PR("acme-labs/gizmo", 55), PR("sample-co/tunnelo", 4010), PR("example-org/widgetly", 101)
MERGED_PR, ADAPTED_PR, MAILER_PR = PR("example-org/widgetly", 2317), PR("example-org/widgetly", 2341), PR("demo-inc/mailer", 610)
CLOSED_PR, FORMY_PR, QUEUEY_PR = PR("status-org/statusy", 3010), PR("formy-dev/formy", 88), PR("queue-co/queuey", 12)


WATCHED = ["fastapi/fastapi", "pallets/flask", "django/django", "psf/requests"]


def seed(engine) -> None:
    """The picks, PRs and watched projects the route tests read, as the skills
    write them through the CLI."""
    with Session(engine) as session:
        for position, (url, do_today) in enumerate(
                [(WIDGETLY, True), (TUNNELO, True), (MAILER, False), (CUSTOM, False), (GIZMO, True)], 1):
            oss.save_pick(session, None, {**oss.github_item(url, "issues"), "title": f"pick {position}", "note": "",
                                          "minutes": 60, "do_today": do_today}).position = position
        for url, state, opened, ended, title in [
                (GIZMO_PR, "open", date(2026, 11, 15), None, ""),
                (TUNNELO_PR, "merged", date(2026, 11, 10), date(2026, 11, 29), "root key from env had no actions"),
                (WIDGETLY_PR, "open", date(2026, 12, 6), None, ""),
                (MERGED_PR, "merged", date(2026, 12, 3), date(2026, 12, 10), "slash menu opened off screen"),
                (ADAPTED_PR, "adapted", date(2026, 12, 9), date(2026, 12, 13), ""),
                (MAILER_PR, "open", date(2026, 11, 29), None, ""),
                (CLOSED_PR, "closed", date(2026, 11, 1), date(2026, 11, 12), ""),
                (FORMY_PR, "open", None, None, ""),
                (QUEUEY_PR, "blocked", None, None, "")]:
            oss.save_pr(session, None, {**oss.github_item(url, "pull"), "state": state, "opened": opened,
                                        "ended": ended, "title": title})
        session.add_all(OssProject(repo=r, watched=True) for r in WATCHED)
        session.commit()


def prs(engine) -> dict[str, dict]:
    with Session(engine) as session:
        return {r.url: r.model_dump(exclude={"id", "url"}) for r in session.exec(select(OssPr))}


# CLI seam


NEW_ISSUE = "https://github.com/acme-labs/gizmo/issues/77"


def oss_cli(capsys, *argv) -> tuple[int, str]:
    """Exit code and everything printed, on the conftest in-memory database."""
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


def test_cli_oss_pick_add_creates_then_updates_one_pick(capsys):
    code, out = oss_cli(capsys, "oss-pick", "add", NEW_ISSUE + "?x=1", "--title", "Crash on empty board",
                        "--note", "Guard the loop.", "--minutes", "45", "--today")
    assert code == 0 and "Added" in out
    assert [(p["url"], p["repo"], p["number"], p["title"], p["note"], p["minutes"], p["do_today"], p["state"])
            for p in picks(db.engine)] == [
        (NEW_ISSUE, "acme-labs/gizmo", 77, "Crash on empty board", "Guard the loop.", 45, True, "picked")]
    code, out = oss_cli(capsys, "oss-pick", "add", NEW_ISSUE + "/", "--title", "Crash on an empty board",
                        "--note", "", "--minutes", "60")
    assert code == 0 and "Updated" in out
    assert [(p["title"], p["minutes"], p["do_today"]) for p in picks(db.engine)] == [("Crash on an empty board", 60, False)]


def add_pick(capsys, url=NEW_ISSUE):
    assert oss_cli(capsys, "oss-pick", "add", url, "--title", "T", "--note", "", "--minutes", "45")[0] == 0


def test_cli_oss_pick_later_clears_do_today_on_an_open_pick_only(capsys):
    assert oss_cli(capsys, "oss-pick", "add", NEW_ISSUE, "--title", "T", "--note", "N", "--minutes", "45", "--today")[0] == 0
    assert oss_cli(capsys, "oss-pick", "later", NEW_ISSUE) == (0, "Pick acme-labs/gizmo#77 not for today.\n")
    assert [(p["note"], p["do_today"], p["state"]) for p in picks(db.engine)] == [("N", False, "picked")]
    assert oss_cli(capsys, "oss-pick", "drop", NEW_ISSUE)[0] == 0
    code, out = oss_cli(capsys, "oss-pick", "later", NEW_ISSUE)
    assert code == 1 and "already dropped" in out


def test_cli_oss_pick_start_and_drop_change_only_an_open_pick(capsys):
    add_pick(capsys)
    other = NEW_ISSUE.replace("77", "78")
    add_pick(capsys, other)
    assert oss_cli(capsys, "oss-pick", "start", NEW_ISSUE) == (0, "Pick acme-labs/gizmo#77 started.\n")
    assert oss_cli(capsys, "oss-pick", "drop", other)[0] == 0
    code, out = oss_cli(capsys, "oss-pick", "drop", NEW_ISSUE)
    assert code == 1 and "already started" in out
    assert [p["state"] for p in picks(db.engine)] == ["started", "dropped"]
    # Adding a started pick again updates its fields and keeps its state.
    add_pick(capsys)
    assert [p["state"] for p in picks(db.engine)] == ["started", "dropped"]


@pytest.mark.parametrize("argv, reason", [
    (["oss-pick", "add", "https://github.com/acme-labs/gizmo/pull/77", "--title", "T", "--note", "", "--minutes", "45"],
     "Not a GitHub issue URL"),
    (["oss-pick", "add", NEW_ISSUE, "--title", "T", "--note", "", "--minutes", "lots"], "invalid int value"),
    (["oss-pick", "add", NEW_ISSUE, "--title", "T", "--minutes", "45"], "needs --title, --note and --minutes"),
    (["oss-pick", "start", NEW_ISSUE.replace("77", "99")], "No such pick"),
    (["oss-pr", "add", "not a url", "--title", "T"], "Not a GitHub pull request URL"),
    (["oss-pr", "set", "https://github.com/acme-labs/gizmo/pull/5", "--state", "merged"], "No PR"),
    (["oss-pr", "add", "https://github.com/acme-labs/gizmo/pull/5", "--title", "T", "--opened", "12/01"], "invalid"),
    (["oss-pick", "add", NEW_ISSUE, "--title", "T", "--note", "", "--minutes", "0"], "more than 0"),
    (["oss-pick", "add", NEW_ISSUE, "--title", " ", "--note", "", "--minutes", "45"], "can't be empty"),
    (["oss-pick", "start", NEW_ISSUE, "--title", "T"], "doesn't take --title"),
    (["oss-pr", "add", "https://github.com/acme-labs/gizmo/pull/5", "--title", "T", "--state", "merged"],
     "doesn't take --state"),
    (["oss-pr", "add", "https://github.com/acme-labs/gizmo/pull/5", "--title", "T", "--issue", "0"], "issue number"),
])
def test_cli_oss_refusals_change_nothing(capsys, argv, reason):
    add_pick(capsys)
    before = picks(db.engine)
    code, out = oss_cli(capsys, *argv)
    assert code != 0 and reason in out
    assert picks(db.engine) == before and prs(db.engine) == {}


NEW_PR = "https://github.com/acme-labs/gizmo/pull/80"


def test_cli_oss_pr_add_then_set_state_and_write_up(capsys):
    code, out = oss_cli(capsys, "oss-pr", "add", NEW_PR, "--title", "Guard the export loop", "--issue", "77",
                        "--opened", "2026-12-01")
    assert (code, out) == (0, "Added PR acme-labs/gizmo#80: Guard the export loop (open).\n")
    code, out = oss_cli(capsys, "oss-pr", "set", NEW_PR, "--state", "merged", "--date", "2026-12-10",
                        "--problem", "Empty boards\ncrashed.", "--fix", "A guard.", "--tech", "React.", "--angle", "Edge cases.")
    assert code == 0 and "merged 2026-12-10" in out
    row = prs(db.engine)[NEW_PR]
    assert {k: row[k] for k in ("repo", "number", "issue", "title", "opened", "state", "ended", "problem", "fix", "tech", "angle")} == {
        "repo": "acme-labs/gizmo", "number": 80, "issue": 77, "title": "Guard the export loop",
        "opened": date(2026, 12, 1), "state": "merged", "ended": date(2026, 12, 10),
        "problem": "Empty boards\ncrashed.", "fix": "A guard.", "tech": "React.", "angle": "Edge cases."}
    # show prints the list line, then the write-up outreach tells.
    assert oss_cli(capsys, "oss-pr", "show", NEW_PR) == (0, (
        "merged\tacme-labs/gizmo#80\t2026-12-01\t2026-12-10\tGuard the export loop\t" + NEW_PR + "\n"
        "Problem: Empty boards crashed.\nFix: A guard.\nTech: React.\nInterview angle: Edge cases.\n"))
    # Merged is final; an unknown state never gets as far.
    code, out = oss_cli(capsys, "oss-pr", "set", NEW_PR, "--state", "open")
    assert code == 1 and "already merged" in out
    code, out = oss_cli(capsys, "oss-pr", "set", NEW_PR, "--state", "shipped")
    assert code != 0 and "invalid choice" in out
    code, out = oss_cli(capsys, "oss-pr", "set", NEW_PR, "--state", "merged", "--date", "2026-12-20")
    assert code == 1 and "already merged on 2026-12-10" in out
    assert (prs(db.engine)[NEW_PR]["state"], prs(db.engine)[NEW_PR]["ended"]) == ("merged", date(2026, 12, 10))


def test_cli_oss_pr_set_needs_a_state_and_a_closed_pr_merged_later_gets_its_own_day(capsys, monkeypatch):
    assert oss_cli(capsys, "oss-pr", "add", NEW_PR, "--title", "T")[0] == 0
    code, out = oss_cli(capsys, "oss-pr", "show", NEW_PR)
    assert (code, out.splitlines()[1:]) == (0, ["No write-up yet."])
    code, out = oss_cli(capsys, "oss-pr", "show", NEW_PR.replace("80", "81"))
    assert code == 1 and "No PR" in out
    code, out = oss_cli(capsys, "oss-pr", "set", NEW_PR, "--date", "2026-12-02")
    assert code == 1 and "needs --state" in out
    code, out = oss_cli(capsys, "oss-pr", "set", NEW_PR, "--state", "open", "--date", "2026-12-02")
    assert code == 1 and "--date is the day" in out
    code, out = oss_cli(capsys, "oss-pr", "set", NEW_PR, "--state", "closed", "--date", "2026-12-02")
    assert code == 0 and out == "PR acme-labs/gizmo#80: closed 2026-12-02.\n"
    monkeypatch.setattr(today, "local_day", lambda: date(2026, 12, 15))
    assert oss_cli(capsys, "oss-pr", "set", NEW_PR, "--state", "merged")[0] == 0
    assert (prs(db.engine)[NEW_PR]["state"], prs(db.engine)[NEW_PR]["ended"]) == ("merged", date(2026, 12, 15))


def test_cli_oss_pick_add_goes_after_the_other_picks_and_takes_a_comment_link(capsys):
    db.init_db()
    seed(db.engine)
    add_pick(capsys, NEW_ISSUE + "#issuecomment-1")
    rows = picks(db.engine)
    assert rows[-1]["url"] == NEW_ISSUE and rows[-1]["position"] == max(p["position"] for p in rows[:-1]) + 1


def project_cli(capsys, monkeypatch, *argv, stdin: str = "") -> tuple[int, str]:
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    return oss_cli(capsys, *argv)


def test_cli_oss_project_add_list_and_show(capsys, monkeypatch):
    notes = "# Flask\n\nClaim rule: comment on the issue first."
    code, out = project_cli(capsys, monkeypatch, "oss-project", "add", "pallets/flask", "--status", "active",
                            "--watched", "--notes", "-", stdin=notes + "\n")
    assert (code, out) == (0, "Added pallets/flask (active, watched).\n")
    assert project_cli(capsys, monkeypatch, "oss-project", "add", "django/django")[0] == 0
    assert oss_cli(capsys, "oss-project", "list") == (
        0, "pallets/flask\tactive\twatched\ndjango/django\tsuggested\tunwatched\n")
    assert oss_cli(capsys, "oss-project", "show", "pallets/flask") == (0, notes + "\n")


def test_cli_oss_project_set_replaces_and_note_appends_under_a_dated_heading(capsys, monkeypatch):
    monkeypatch.setattr(today, "local_day", lambda: date(2026, 12, 19))
    assert project_cli(capsys, monkeypatch, "oss-project", "add", "pallets/flask", "--watched")[0] == 0
    code, out = project_cli(capsys, monkeypatch, "oss-project", "set", "pallets/flask", "--status", "paused",
                            "--unwatched", "--notes", "-", stdin="Stack: Python.\n")
    assert (code, out) == (0, "pallets/flask: paused, unwatched, notes replaced.\n")
    assert project_cli(capsys, monkeypatch, "oss-project", "note", "pallets/flask",
                       stdin="Maintainer replies in a day.\n") == (0, "Noted on pallets/flask.\n")
    assert oss_cli(capsys, "oss-project", "list") == (0, "pallets/flask\tpaused\tunwatched\n")
    assert oss_cli(capsys, "oss-project", "show", "pallets/flask") == (
        0, "Stack: Python.\n\n## 2026-12-19\n\nMaintainer replies in a day.\n")


@pytest.mark.parametrize("argv, stdin, reason", [
    (["oss-project", "add", "pallets/flask"], "", "already"),
    (["oss-project", "add", "https://github.com/pallets/click"], "", "owner/repo"),
    (["oss-project", "add", "pallets/click", "--status", "abandoned"], "", "invalid choice"),
    (["oss-project", "add", "pallets/click", "--unwatched"], "", "doesn't take --unwatched"),
    (["oss-project", "set", "pallets/flask"], "", "needs --status, --watched, --unwatched or --notes"),
    (["oss-project", "set", "pallets/click", "--status", "active"], "", "No project pallets/click"),
    (["oss-project", "set", "pallets/flask", "--watched", "--unwatched"], "", "not allowed with"),
    (["oss-project", "note", "pallets/flask"], "  \n", "Nothing on stdin"),
    (["oss-project", "set", "pallets/flask", "--notes", "-"], "  \n", "Nothing on stdin for --notes"),
    (["oss-project", "add", "pallets/click", "--notes", "-"], "", "Nothing on stdin for --notes"),
    (["oss-project", "note", "pallets/flask", "--status", "active"], "x", "doesn't take --status"),
    (["oss-project", "show", "pallets/click"], "", "No project pallets/click"),
    (["oss-project", "list", "--watched"], "", "doesn't take --watched"),
])
def test_cli_oss_project_refusals_change_nothing(capsys, monkeypatch, argv, stdin, reason):
    project_cli(capsys, monkeypatch, "oss-project", "add", "pallets/flask", "--notes", "-", stdin="Kept.")
    code, out = project_cli(capsys, monkeypatch, *argv, stdin=stdin)
    assert code != 0 and reason in out
    if code == 1:  # argparse's own refusals exit 2 with its usage line
        assert out.startswith("Refused, nothing was changed: ")
    assert oss_cli(capsys, "oss-project", "list") == (0, "pallets/flask\tsuggested\tunwatched\n")
    assert oss_cli(capsys, "oss-project", "show", "pallets/flask") == (0, "Kept.\n")


def issue(n: int) -> str:
    return f"https://github.com/acme-labs/gizmo/issues/{n}"


def test_cli_oss_pick_list_is_open_by_position_then_started_then_dropped(capsys):
    assert oss_cli(capsys, "oss-pick", "list") == (0, "Last oss-picks run: never\nNo picks.\n")
    assert oss_cli(capsys, "oss-pick", "add", issue(77), "--title", "Crash", "--note", "", "--minutes", "45", "--today")[0] == 0
    for n in (78, 79, 80):
        assert oss_cli(capsys, "oss-pick", "add", issue(n), "--title", f"Bug {n}", "--note", "", "--minutes", "60")[0] == 0
    assert oss_cli(capsys, "oss-pick", "start", issue(78))[0] == 0
    assert oss_cli(capsys, "oss-pick", "drop", issue(77))[0] == 0
    before = picks(db.engine)
    assert oss_cli(capsys, "oss-pick", "list") == (0, (
        "Last oss-picks run: never\n"
        f"picked\tacme-labs/gizmo#79\tBug 79\t60 min\t-\t{issue(79)}\n"
        f"picked\tacme-labs/gizmo#80\tBug 80\t60 min\t-\t{issue(80)}\n"
        f"started\tacme-labs/gizmo#78\tBug 78\t60 min\t-\t{issue(78)}\n"
        f"dropped\tacme-labs/gizmo#77\tCrash\t45 min\tdo today\t{issue(77)}\n"))
    assert picks(db.engine) == before


def test_cli_oss_pick_list_heads_with_the_last_finished_oss_picks_run(capsys):
    from app.tables import SkillRun

    def at(day: int) -> datetime:  # noon UTC: the same local day in any zone within 11 hours
        return datetime(2026, 12, day, 12)

    db.init_db()
    with Session(db.engine) as session:
        session.add_all([
            SkillRun(skill="oss-picks", status="done", finished_at=at(15)),
            SkillRun(skill="oss-picks", status="done", finished_at=at(17)),
            SkillRun(skill="oss-picks", status="failed", finished_at=at(18)),
            SkillRun(skill="oss-picks", status="running"),
            SkillRun(skill="oss-picks", args="summarize", status="done", finished_at=at(19)),
            SkillRun(skill="oss-picks", args="change: x", status="done", finished_at=at(19)),
            SkillRun(skill="job-search", status="done", finished_at=at(19)),
        ])
        session.commit()
    assert oss_cli(capsys, "oss-pick", "list") == (0, "Last oss-picks run: 2026-12-17\nNo picks.\n")


def test_cli_oss_pr_list(capsys):
    assert oss_cli(capsys, "oss-pr", "list") == (0, "No PRs.\n")
    assert oss_cli(capsys, "oss-pr", "add", NEW_PR, "--title", "Guard the loop", "--opened", "2026-12-01")[0] == 0
    other = NEW_PR.replace("80", "81")
    assert oss_cli(capsys, "oss-pr", "add", other, "--title", "Docs")[0] == 0
    assert oss_cli(capsys, "oss-pr", "set", NEW_PR, "--state", "merged", "--date", "2026-12-10")[0] == 0
    before = prs(db.engine)
    assert oss_cli(capsys, "oss-pr", "list") == (0, (
        f"merged\tacme-labs/gizmo#80\t2026-12-01\t2026-12-10\tGuard the loop\t{NEW_PR}\n"
        f"open\tacme-labs/gizmo#81\t-\t-\tDocs\t{other}\n"))
    assert prs(db.engine) == before


@pytest.mark.parametrize("argv, reason", [
    (["oss-pick", "list", NEW_ISSUE], "takes no URL"),
    (["oss-pick", "list", "--today"], "doesn't take --today"),
    (["oss-pr", "list", "--state", "open"], "doesn't take --state"),
    (["oss-pick", "start"], "needs the URL"),
])
def test_cli_oss_list_refusals(capsys, argv, reason):
    code, out = oss_cli(capsys, *argv)
    assert code == 1 and out.startswith("Refused, nothing was changed: ") and reason in out


# HTTP seam

# Leaves its arguments where it ran, then finishes.
FAKE_CLAUDE = f"""#!{sys.executable}
import json, sys
open("argv.json", "w").write(json.dumps(sys.argv[1:]))
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "result": "Done."}}), flush=True)
"""


@pytest.fixture
def api(monkeypatch, tmp_path):
    folder = tmp_path / "Job Search"
    (folder / ".claude/skills/oss-contribute").mkdir(parents=True)
    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(0o755)
    # A file database: the run saves from a background thread.
    app, engine = make_client(monkeypatch, db_dir=tmp_path, claude_path=str(fake), job_search_dir=str(folder))
    settings = auth.get_settings()
    for module in (providers, runs, oss):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        client.engine, client.folder = engine, folder
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def test_oss_needs_sign_in(monkeypatch):
    app, _ = make_client(monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/oss").status_code == 401
    app.dependency_overrides.clear()


def test_next_is_the_first_do_today_pick_and_the_rest_are_other_picks(api):
    seed(api.engine)
    body = api.get("/api/oss").json()
    assert body["header"]["picks"] == 5
    assert body["next"]["url"] == WIDGETLY
    assert [p["url"] for p in body["picks"]] == [TUNNELO, MAILER, CUSTOM, GIZMO]
    assert "errors" not in body and "imported_at" not in body


def test_next_falls_back_to_the_first_by_position(api):
    seed(api.engine)
    with Session(api.engine) as session:
        for pick in session.exec(select(OssPick)):
            pick.do_today = False
            session.add(pick)
        session.commit()
    body = api.get("/api/oss").json()
    assert body["next"]["url"] == WIDGETLY
    # Dropping it moves next to the second by position.
    api.post(f"/api/oss/picks/{body['next']['id']}/drop")
    body = api.get("/api/oss").json()
    assert (body["header"]["picks"], body["next"]["url"]) == (4, TUNNELO)


def test_no_open_picks_means_next_is_null(api):
    body = api.get("/api/oss").json()
    assert (body["header"], body["next"], body["picks"]) == ({"picks": 0, "waiting": 0, "merged": 0, "adapted": 0, "watched": 0}, None, [])
    assert (body["waiting"], body["shipped"], body["projects"]) == ([], [], [])


def test_drop_marks_the_pick_dropped(api):
    seed(api.engine)
    pick = api.get("/api/oss").json()["picks"][0]
    dropped = api.post(f"/api/oss/picks/{pick['id']}/drop")
    assert dropped.status_code == 200 and dropped.json()["state"] == "dropped"
    assert pick["url"] not in [p["url"] for p in api.get("/api/oss").json()["picks"]]
    assert api.post("/api/oss/picks/999/drop").status_code == 404
    # Start and Drop act only on open picks.
    assert api.post(f"/api/oss/picks/{pick['id']}/drop").status_code == 409
    assert api.post(f"/api/oss/picks/{pick['id']}/start").status_code == 409


def test_start_marks_the_pick_started_and_launches_oss_contribute(api):
    from test_runs import finished

    seed(api.engine)
    pick = api.get("/api/oss").json()["next"]
    started = api.post(f"/api/oss/picks/{pick['id']}/start")
    assert started.status_code == 200, started.text
    assert (started.json()["skill"], started.json()["args"]) == ("oss-contribute", WIDGETLY)
    assert finished(api, started.json()["id"])["status"] == "done"
    argv = json.loads((api.folder / "argv.json").read_text())
    assert argv[argv.index("-p") + 1] == f"/oss-contribute {WIDGETLY}"
    body = api.get("/api/oss").json()
    assert body["next"]["url"] == TUNNELO
    with Session(api.engine) as session:
        assert session.exec(select(OssPick).where(OssPick.url == WIDGETLY)).one().state == "started"


def test_a_start_that_cannot_launch_leaves_the_pick_open(api):
    seed(api.engine)
    (api.folder / ".claude/skills/oss-contribute").rmdir()
    pick = api.get("/api/oss").json()["next"]
    assert api.post(f"/api/oss/picks/{pick['id']}/start").status_code == 404
    assert api.get("/api/oss").json()["next"]["url"] == WIDGETLY


def test_waiting_is_open_prs_oldest_first_flagged_past_21_days_without_review(api, monkeypatch):
    monkeypatch.setattr(today, "local_day", lambda: date(2026, 12, 17))
    seed(api.engine)
    body = api.get("/api/oss").json()
    assert body["header"] == {"picks": 5, "waiting": 4, "merged": 2, "adapted": 1, "watched": 4}
    # Blocked and closed are stored, not listed. No opened date: last, age null.
    assert [(p["url"], p["age"], p["flagged"]) for p in body["waiting"]] == [
        (GIZMO_PR, 32, True), (MAILER_PR, 18, False), (WIDGETLY_PR, 11, False), (FORMY_PR, None, False)]
    # A person reviewed it 20 days ago: no longer flagged. 22 days ago: flagged again.
    with Session(api.engine) as session:
        row = session.exec(select(OssPr).where(OssPr.url == GIZMO_PR)).one()
        row.last_review = datetime(2026, 11, 27, 15)
        session.add(row)
        session.commit()
    assert api.get("/api/oss").json()["waiting"][0]["flagged"] is False
    monkeypatch.setattr(today, "local_day", lambda: date(2026, 12, 19))
    assert api.get("/api/oss").json()["waiting"][0]["flagged"] is True


def test_shipped_is_merged_and_adapted_newest_first(api):
    seed(api.engine)
    shipped = api.get("/api/oss").json()["shipped"]
    assert [(p["url"], p["state"], p["ended"], p["repo"], p["number"], p["title"]) for p in shipped] == [
        (ADAPTED_PR, "adapted", "2026-12-13", "example-org/widgetly", 2341, ""),
        (MERGED_PR, "merged", "2026-12-10", "example-org/widgetly", 2317, "slash menu opened off screen"),
        (TUNNELO_PR, "merged", "2026-11-29", "sample-co/tunnelo", 4010, "root key from env had no actions"),
    ]


def test_a_failing_after_run_step_still_saves_the_run_done(api, monkeypatch):
    from test_runs import finished

    def broken(engine):
        raise RuntimeError("boom")

    monkeypatch.setitem(runs.AFTER_RUN, "oss-picks", broken)
    (api.folder / ".claude/skills/oss-picks").mkdir()
    started = api.post("/api/runs", json={"skill": "oss-picks"})
    run = finished(api, started.json()["id"])
    assert run["status"] == "done"
    assert "after-run step failed" in run["output"]


# After-run hook


def test_finishing_a_run_of_a_switched_skill_imports_nothing():
    # main is imported above, so every module's registrations are in.
    assert not {"oss-picks", "oss-contribute", "hackathons", "volunteer-search"} & set(runs.AFTER_RUN)
