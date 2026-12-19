"""Startups and boards: rows seeded directly, cli.py and /api/jobs/startups
through the test client. See issues/10-startups-boards/prd.md."""

import io
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import auth, cli, db, people
from app.tables import Application, Board, Person, Startup, StartupSeen
from test_gmail import PASSWORD, make_client

# Newest round first, then rank: Heylist, Roma, OpenCrawl, Volaren.
STARTUPS = [("Heylist", date(2026, 12, 14), 1), ("Roma", date(2026, 12, 14), 2),
            ("OpenCrawl", date(2026, 12, 13), 1), ("Volaren", date(2026, 12, 13), 2)]
BOARDS = [("Wellfound", "use", True), ("Job Bank", "sometimes", True), ("LinkedIn guest search", "use", True),
          ("Hunter Bond", "dead", False)]


def seed(engine) -> None:
    with Session(engine) as session:
        for name, found, rank in STARTUPS:
            session.add(Startup(company_key=name.lower(), name=name, what="a product", rank=rank, found=found))
        for name, status, enabled in BOARDS:
            session.add(Board(name=name, notes="", status=status, enabled=enabled))
        session.add(StartupSeen(company_key="agent relay", company="agent relay", kind="looked"))
        session.commit()


@pytest.fixture
def api(monkeypatch, tmp_path):
    app, engine = make_client(monkeypatch, job_search_dir=str(tmp_path))
    monkeypatch.setattr(db, "engine", engine)  # cli.py writes where the API reads
    seed(engine)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def run_cli(capsys, *argv) -> tuple[int, dict]:
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def by_name(api) -> dict[str, dict]:
    return {s["name"]: s for s in api.get("/api/jobs/startups").json()["startups"]}


def test_startups_need_sign_in(monkeypatch):
    app, _ = make_client(monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/jobs/startups").status_code == 401
    app.dependency_overrides.clear()


def test_startups_are_newest_round_first_then_rank(api):
    body = api.get("/api/jobs/startups").json()
    assert body["header"] == {"open": 4, "reached_out": 0, "last_scout": None}
    assert [s["name"] for s in body["startups"]] == ["Heylist", "Roma", "OpenCrawl", "Volaren"]


def test_reach_out_stamps_the_date_and_undo_clears_it(api):
    roma = by_name(api)["Roma"]
    assert api.post(f"/api/jobs/startups/{roma['id']}/reach-out").status_code == 200
    stamp = by_name(api)["Roma"]["reached_out_at"]
    assert stamp.endswith("+00:00")  # marked UTC, like every other API time
    assert api.post(f"/api/jobs/startups/{roma['id']}/reach-out").json()["reached_out_at"] == stamp  # a repeat keeps it
    assert api.delete(f"/api/jobs/startups/{roma['id']}/reach-out").status_code == 200
    assert by_name(api)["Roma"]["reached_out_at"] is None
    assert api.post("/api/jobs/startups/9999/reach-out").status_code == 404
    assert api.delete("/api/jobs/startups/9999/reach-out").status_code == 404


def test_open_startups_come_first_then_reached_out_newest_first(api):
    ids = {name: s["id"] for name, s in by_name(api).items()}
    for name in ("Volaren", "Heylist"):  # Heylist reached out last
        api.post(f"/api/jobs/startups/{ids[name]}/reach-out")
    body = api.get("/api/jobs/startups").json()
    assert body["header"]["open"] == 2 and body["header"]["reached_out"] == 2
    assert [s["name"] for s in body["startups"]] == ["Roma", "OpenCrawl", "Heylist", "Volaren"]


# Skip and the startup seen list (issues/10-startups-boards/02, docs/adr/0004).

def seen_rows() -> dict[str, str]:
    with Session(db.engine) as session:
        return {r.company_key: r.kind for r in session.exec(select(StartupSeen))}


def test_skip_removes_the_startup(api):
    roma = by_name(api)["Roma"]
    assert api.post(f"/api/jobs/startups/{roma['id']}/skip").status_code == 200
    assert "Roma" not in by_name(api) and len(by_name(api)) == 3
    assert api.post(f"/api/jobs/startups/{roma['id']}/skip").status_code == 404


def test_skipping_a_startup_leaves_job_matches_at_that_company(api, monkeypatch, capsys):
    match = {"company": "Heylist", "role": "Full-Stack Developer", "rating": "Good", "url": "https://www.heylist.com/careers/1"}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(match)))
    assert cli.main(["add-match"]) == 0
    capsys.readouterr()
    api.post(f"/api/jobs/startups/{by_name(api)['Heylist']['id']}/skip")
    assert [m["company"] for m in api.get("/api/jobs/matches").json()["matches"]] == ["Heylist"]
    assert run_cli(capsys, "check-seen", "Heylist", "Backend Developer") == (0, {"seen": False})


VELLUM = {"name": "Vellum Labs", "city": "Toronto", "team_size": "6 people", "what": "an AI evals tool",
          "rank": 1, "found": "2026-12-18", "person": "Ana Ruiz (CEO)"}


def add_startup(monkeypatch, capsys, body) -> tuple[int, str, str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(body)))
    code = cli.main(["add-startup"])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_check_startup_seen_and_add_startup_refuse_looked_at_and_skipped_companies(api, monkeypatch, capsys):
    assert run_cli(capsys, "check-startup-seen", "Vellum Labs") == (0, {"seen": False})
    code, out = run_cli(capsys, "check-startup-seen", "  Agent   Relay ")
    assert code == 1 and out == {"seen": True, "reason": "looked at: agent relay"}
    api.post(f"/api/jobs/startups/{by_name(api)['Roma']['id']}/skip")
    code, out = run_cli(capsys, "check-startup-seen", "roma")
    assert code == 1 and out == {"seen": True, "reason": "skipped: Roma"}

    code, out, err = add_startup(monkeypatch, capsys, VELLUM | {"name": "Agent Relay"})
    assert (code, out) == (1, "") and "looked at: agent relay" in err
    code, out, err = add_startup(monkeypatch, capsys, VELLUM | {"name": "Roma"})
    assert (code, out) == (1, "") and "skipped: Roma" in err
    assert "Agent Relay" not in by_name(api) and "Roma" not in by_name(api)

    code, out, _ = add_startup(monkeypatch, capsys, VELLUM)
    assert code == 0
    added = by_name(api)["Vellum Labs"]
    assert json.loads(out) == {"id": added["id"]}
    assert {k: added[k] for k in ("city", "what", "person", "found", "fit")} == {
        "city": "Toronto", "what": "an AI evals tool", "person": "Ana Ruiz (CEO)", "found": "2026-12-18", "fit": None}


def test_check_startup_seen_and_add_startup_refuse_a_company_already_in_outreach(api, monkeypatch, capsys):
    with Session(db.engine) as session:
        session.add(Person(name="Ana Ruiz", key=people.name_key("Ana Ruiz"), company="Vellum Labs, Inc."))
        session.add(Person(name="Bo Chen", key=people.name_key("Bo Chen")))  # no company matches nothing
        session.add(Startup(company_key="vellum labs", name="Vellum Labs", what="evals", rank=1, found=date(2026, 12, 18)))
        session.commit()
    code, out = run_cli(capsys, "check-startup-seen", "vellum  labs")
    assert code == 1 and out == {"seen": True, "reason": "already in Outreach: Ana Ruiz"}
    code, out, err = add_startup(monkeypatch, capsys, VELLUM)
    assert (code, out) == (1, "") and "already in Outreach: Ana Ruiz" in err  # before "already a startup"
    assert run_cli(capsys, "check-startup-seen", "Quill AI") == (0, {"seen": False})


def test_check_startup_seen_and_add_startup_refuse_a_company_already_applied_to(api, monkeypatch, capsys):
    with Session(db.engine) as session:
        session.add(Application(company="Vellum Labs, Inc.", role="Frontend Engineer", url="https://vellum.example.com/1",
                                jd_text="", fit_score=6, fit_reasoning=""))
        session.commit()
    code, out = run_cli(capsys, "check-startup-seen", "vellum  labs")
    assert code == 1 and out == {"seen": True, "reason": "already applied: Vellum Labs, Inc. (Frontend Engineer)"}
    code, out, err = add_startup(monkeypatch, capsys, VELLUM)
    assert (code, out) == (1, "") and "already applied" in err
    assert run_cli(capsys, "check-startup-seen", "Quill AI") == (0, {"seen": False})


def test_startup_looked_adds_looked_at_rows_once_and_hides_no_startup(api, monkeypatch, capsys):
    add_startup(monkeypatch, capsys, VELLUM)
    before = seen_rows()
    assert run_cli(capsys, "startup-looked", "Quill AI", "vellum labs", "Quill  AI") == (0, {"added": 2})
    assert run_cli(capsys, "startup-looked", "Quill AI", "Vellum Labs") == (0, {"added": 0})
    assert seen_rows() == before | {"quill ai": "looked", "vellum labs": "looked"}
    code, out = run_cli(capsys, "check-startup-seen", "Quill AI")
    assert code == 1 and out["reason"] == "looked at: Quill AI"
    assert "Vellum Labs" in by_name(api)  # docs/adr/0004: looked at only filters scouting
    assert cli.main(["startup-looked"]) == 1 and "Usage" in capsys.readouterr().err


def test_add_startup_refuses_an_existing_startup_and_a_bad_one(api, monkeypatch, capsys):
    add_startup(monkeypatch, capsys, VELLUM | {"raised": "$2M seed (https://example.com/vellum)"})
    assert by_name(api)["Vellum Labs"]["raised_link"] == "https://example.com/vellum"
    code, out = run_cli(capsys, "check-startup-seen", "Vellum Labs")
    assert code == 1 and out["reason"].startswith("already a startup")
    code, out, err = add_startup(monkeypatch, capsys, VELLUM | {"name": "vellum  labs"})
    assert (code, out) == (1, "") and "already a startup" in err
    assert cli.main(["check-startup-seen", "  "]) == 1 and "Usage" in capsys.readouterr().err
    for bad in ({"name": " "}, {"rank": "first"}, {"typo": 1}, {"raised_link": "javascript:x"}):
        code, out, err = add_startup(monkeypatch, capsys, VELLUM | bad)
        assert (code, out) == (1, "") and err.startswith("Refused, nothing was changed")
    names = [s["name"] for s in api.get("/api/jobs/startups").json()["startups"]]
    assert names.count("Vellum Labs") == 1 and len(names) == 5


def boards(api) -> dict[str, dict]:
    return {b["name"]: b for b in api.get("/api/jobs/boards").json()}


def test_boards_list_enabled_first(api):
    rows = [(not b["enabled"], b["name"].lower()) for b in api.get("/api/jobs/boards").json()]
    assert rows == sorted(rows) and rows[0][0] is False


# Add, edit and disable boards, plus the board CLI (issues/10-startups-boards/05).

def test_add_patch_and_toggle_a_board(api):
    added = api.post("/api/jobs/boards", json={"name": "  Otta ", "url": "https://otta.com", "notes": "weekly"})
    assert added.status_code == 200
    otta = boards(api)["Otta"]
    assert added.json() == otta
    assert {k: otta[k] for k in ("url", "notes", "status", "enabled", "last_searched")} == {
        "url": "https://otta.com", "notes": "weekly", "status": "use", "enabled": True, "last_searched": None}

    patched = api.patch(f"/api/jobs/boards/{otta['id']}", json={"url": "", "notes": "monthly", "status": "sometimes"})
    assert patched.status_code == 200
    assert {k: boards(api)["Otta"][k] for k in ("url", "notes", "status", "enabled")} == {
        "url": None, "notes": "monthly", "status": "sometimes", "enabled": True}
    api.patch(f"/api/jobs/boards/{otta['id']}", json={"enabled": False})
    assert boards(api)["Otta"]["enabled"] is False and boards(api)["Otta"]["notes"] == "monthly"
    # No rename: the job-search skill names boards in board-searched and board set.
    assert api.patch(f"/api/jobs/boards/{otta['id']}", json={"name": "Otta (WTTJ)"}).status_code == 422


def test_a_bad_board_is_a_422_and_changes_nothing(api):
    before = boards(api)
    for bad in ({"name": "wellfound"}, {"name": "Wellfound"}, {"name": "  "}, {"name": "X", "url": "ftp://x.com"},
                {"name": "X", "url": "javascript:alert(1)"}, {"name": "X", "url": "https://"}, {"name": "X", "typo": 1}):
        assert api.post("/api/jobs/boards", json=bad).status_code == 422, bad
    board_id = before["Wellfound"]["id"]
    for bad in ({"name": "LinkedIn guest search"}, {"name": ""}, {"url": "himalayas.app"}, {"status": "maybe"},
                {"enabled": "sometimes"}, {"name": None}, {"status": None}):
        assert api.patch(f"/api/jobs/boards/{board_id}", json=bad).status_code == 422, bad
    assert boards(api) == before
    assert api.patch("/api/jobs/boards/9999", json={"notes": "x"}).status_code == 404


def test_the_boards_cli_lists_enabled_boards_and_stamps_a_search(api, capsys):
    code, out = run_cli(capsys, "boards")
    assert code == 0 and len(out) == 3 and all(b["enabled"] for b in out)
    assert "Hunter Bond" not in {b["name"] for b in out}

    code, out = run_cli(capsys, "board-searched", "Wellfound", "2026-12-15")
    assert code == 0 and out["last_searched"] == "2026-12-15"
    assert boards(api)["Wellfound"]["last_searched"] == "2026-12-15"
    code, out = run_cli(capsys, "board-searched", "job bank")  # names ignore case, as uniqueness does
    assert code == 0 and boards(api)["Job Bank"]["last_searched"] == date.today().isoformat()

    for argv in (["board-searched", "Otta"], ["board-searched", "Wellfound", "15/12/2026"],
                 ["board-searched", "Wellfound", "20261215"], ["board-searched"]):
        assert cli.main(argv) == 1, argv
        assert capsys.readouterr().err
    assert boards(api)["Wellfound"]["last_searched"] == "2026-12-15"


# board add, board set and blocked-companies (issues/15-switch-jobs-startups/05).

def test_board_add_saves_a_board_in_use_and_refuses_a_taken_name_or_bad_url(api, capsys):
    code, out = run_cli(capsys, "board", "add", " Otta ", "--url", "https://otta.com", "--notes", "weekly")
    assert code == 0 and out == boards(api)["Otta"]
    assert {k: out[k] for k in ("url", "notes", "status", "enabled", "last_searched")} == {
        "url": "https://otta.com", "notes": "weekly", "status": "use", "enabled": True, "last_searched": None}
    before = boards(api)
    for argv in (["board", "add", "OTTA"], ["board", "add", "X", "--url", "otta.com"], ["board", "add", " "]):
        assert cli.main(argv) == 1, argv
        assert capsys.readouterr().err.startswith("Refused, nothing was changed: ")
    assert boards(api) == before


def test_board_set_changes_only_the_options_given_and_refuses_an_unknown_name(api, capsys):
    run_cli(capsys, "board", "add", "Otta", "--url", "https://otta.com", "--notes", "weekly")
    code, out = run_cli(capsys, "board", "set", "otta", "--status", "sometimes", "--disable")
    assert code == 0 and out == boards(api)["Otta"]
    assert {k: out[k] for k in ("url", "notes", "status", "enabled")} == {
        "url": "https://otta.com", "notes": "weekly", "status": "sometimes", "enabled": False}
    assert "Otta" not in {b["name"] for b in run_cli(capsys, "boards")[1]}

    code, out = run_cli(capsys, "board", "set", "Otta", "--notes", "monthly", "--enable")
    assert (out["notes"], out["enabled"], out["status"]) == ("monthly", True, "sometimes")
    assert "Otta" in {b["name"] for b in run_cli(capsys, "boards")[1]}

    before = boards(api)
    for argv in (["board", "set", "Nope", "--notes", "x"], ["board", "set", "Otta", "--url", "ftp://otta.com"]):
        assert cli.main(argv) == 1, argv
        assert capsys.readouterr().err.startswith("Refused, nothing was changed: ")
    assert cli.main(["board", "set", "Otta", "--status", "maybe"]) != 0
    assert boards(api) == before


def test_blocked_companies_lists_exactly_the_blocked_companies_lower_case(api, capsys):
    cli.main(["block-company", "Globex Corp", "--reason", "No remote"])
    cli.main(["block-company", "Initech", "--reason", "Contract only"])
    cli.main(["drop-role", "Hooli", "Backend Developer", "--reason", "Too senior"])
    capsys.readouterr()
    assert cli.main(["blocked-companies"]) == 0
    assert capsys.readouterr().out.splitlines() == ["globex corp", "initech"]


# Badge, Today row and the /startup-scout run (issues/10-startups-boards/06)


def startup_rows(api) -> list[dict]:
    groups = api.get("/api/today").json()["groups"]
    return [r for g in groups for r in g["rows"] if r["source"] == "startups"]


def test_the_startups_badge_counts_open_startups_never_hot(api):
    rows = by_name(api)
    api.post(f"/api/jobs/startups/{rows['Heylist']['id']}/reach-out")
    api.post(f"/api/jobs/startups/{rows['OpenCrawl']['id']}/skip")
    assert api.get("/api/nav/counts").json()["startups"] == {"count": 2, "hot": False}


def test_today_has_a_look_at_startups_row_while_any_are_open(api):
    [row] = startup_rows(api)
    assert (row["title"], row["group"], row["hot"]) == ("Look at 4 startups", "later", False)
    assert row["action"]["route"] == "/jobs/startups"
    for startup in by_name(api).values():
        api.post(f"/api/jobs/startups/{startup['id']}/reach-out")
    assert startup_rows(api) == []


@pytest.fixture
def scout(monkeypatch, tmp_path):
    """An empty Job Search folder with a startup-scout skill and claude faked."""
    from test_oss import FAKE_CLAUDE
    from app import providers, runs

    folder = tmp_path / "Job Search"
    (folder / ".claude/skills/startup-scout").mkdir(parents=True)
    (folder / "startups").mkdir()
    # A scout file left behind before startup: neither startup nor a run reads it.
    (folder / "startups/startups-2026-12-14.md").write_text("1. Heylist (Montreal, 16 people) — creator marketing\n")
    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(0o755)
    # A file database: the run saves from a background thread.
    app, engine = make_client(monkeypatch, db_dir=tmp_path, claude_path=str(fake), job_search_dir=str(folder))
    settings = auth.get_settings()
    for module in (providers, runs):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        client.folder = folder
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def test_the_last_scout_is_the_last_finished_scout_run_and_the_run_imports_nothing(scout):
    from test_runs import finished

    before = scout.get("/api/jobs/startups").json()
    assert before["startups"] == [] and before["header"]["last_scout"] is None
    started = scout.post("/api/runs", json={"skill": "startup-scout"})
    assert finished(scout, started.json()["id"])["status"] == "done"
    body = scout.get("/api/jobs/startups").json()
    assert body["startups"] == []
    assert body["header"]["last_scout"] == date.today().isoformat()
