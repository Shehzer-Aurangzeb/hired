"""Jobs: matches seeded directly, cli.py and /api/jobs/matches through the test
client. See issues/09-jobs-triage/prd.md."""

import io
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app import auth, cli, db, jobs, providers, runs
from app.tables import Application, Job, JobMatch, Seen
from test_gmail import PASSWORD, make_client

HELIUS = "https://jobs.ashbyhq.com/helius/b021b28c-916f-4cbd-b95c-7944a95484f5"
DECODA = "https://www.ycombinator.com/companies/decoda-health/jobs/UGFYbBZ-software-engineer"
# Matches as the job-search skill adds them, Strong to Stretch.
SEEDED = [
    {"company": "Decoda Health (YC S23)", "role": "Software Engineer", "rating": "Strong", "url": DECODA, "source": "YC",
     "found": date(2026, 12, 9), "where": "Toronto office", "pay": "CA$100K–160K",
     "posted": "Posted about 2026-12-03 on the YC board", "details": "Toronto office, in person, 3+ years.",
     "why_fits": "clinic EMR with scheduling, like ClinicCore.", "how_to_apply": "through the YC board, with a short note."},
    {"company": "Kong", "role": "Software Engineer", "rating": "Strong", "url": "https://kong.example.com/jobs/1",
     "source": "kong.example.com", "found": date(2026, 12, 12)},
    {"company": "Fabric Health", "role": "Full Stack Engineer", "rating": "Good", "url": "https://jobs.gem.com/fabric/1",
     "source": "Gem", "found": date(2026, 12, 7), "why_fits": "React/Next.js and healthtech with audit/RBAC work.",
     "watch_out": "Gaps: Django, Segment, consent platforms."},
    {"company": "Helius", "role": "Full Stack Engineer - Data Platform", "rating": "Good", "url": HELIUS,
     "source": "Ashby", "found": date(2026, 12, 12)},
    {"company": "Autostep (YC)", "role": "Engineer", "rating": "Stretch", "url": "https://autostep.example.com/1",
     "source": "autostep.example.com", "found": date(2026, 12, 3)},
]


@pytest.fixture
def api(monkeypatch, tmp_path):
    app, engine = make_client(monkeypatch, job_search_dir=str(tmp_path))
    monkeypatch.setattr(db, "engine", engine)  # cli.py writes where the API reads
    with Session(engine) as session:
        session.add_all(JobMatch(**m) for m in SEEDED)
        session.commit()
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        client.engine = engine
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def run_cli(capsys, *argv) -> tuple[int, dict]:
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def matches(api) -> list[dict]:
    return api.get("/api/jobs/matches").json()["matches"]


def by_company(api) -> dict[str, dict]:
    return {m["company"]: m for m in matches(api)}


def test_matches_need_sign_in(monkeypatch):
    app, _ = make_client(monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/jobs/matches").status_code == 401
    app.dependency_overrides.clear()


def test_matches_list_strong_then_good_then_stretch_newest_first(api):
    assert [m["company"] for m in matches(api)] == [
        "Kong", "Decoda Health (YC S23)", "Helius", "Fabric Health", "Autostep (YC)"]


# Seen: skip, skip company and the check (issues/09-jobs-triage/02).

@pytest.mark.parametrize("written, company, role", [
    ("Autostep (YC)", "autostep", "autostep"),
    ("c4media, inc.", "c4media", "c4media inc"),
    ("  Decoda   Health (YC S23) ", "decoda health", "decoda health"),
    ("Full-Stack Engineer / React", "full stack engineer react", "full stack engineer react"),
    ("ACME Corp", "acme", "acme corp"),
    ("Incredible Labs", "incredible labs", "incredible labs"),
])
def test_names_compare_after_normalising(written, company, role):
    assert (jobs.company_key(written), jobs.role_key(written)) == (company, role)


def check_seen(capsys, *argv) -> tuple[int, dict]:
    return run_cli(capsys, "check-seen", *argv)


def test_skip_removes_the_match_and_only_that_role_stays_seen(api, capsys):
    helius = by_company(api)["Helius"]
    assert api.post(f"/api/jobs/matches/{helius['id']}/skip").status_code == 200
    assert "Helius" not in by_company(api)
    code, out = check_seen(capsys, "helius", "Full Stack Engineer - Data Platform")
    assert code == 1 and out["seen"] and "skipped" in out["reason"]
    code, out = check_seen(capsys, "Somebody", "Anything", HELIUS + "/?utm_source=x")
    assert code == 1 and out["seen"]
    assert check_seen(capsys, "Helius", "Backend Engineer") == (0, {"seen": False})


def test_skip_company_refuses_every_role_there_with_the_reason(api, capsys):
    autostep = by_company(api)["Autostep (YC)"]
    assert api.post(f"/api/jobs/matches/{autostep['id']}/block", json={"reason": "  "}).status_code == 422
    response = api.post(f"/api/jobs/matches/{autostep['id']}/block", json={"reason": "AI-training gigs"})
    assert response.json() == {"removed": [autostep["id"]]}
    assert "Autostep (YC)" not in by_company(api)
    code, out = check_seen(capsys, "autostep", "Office Manager")
    assert (code, out) == (1, {"seen": True, "reason": "blocked company: Autostep (YC) (AI-training gigs)"})


def test_block_company_from_the_cli_removes_its_matches_and_is_idempotent(api, capsys):
    kong = by_company(api)["Kong"]["id"]
    assert run_cli(capsys, "block-company", "Kong Inc.", "--reason", "Not hiring in Canada") == (
        0, {"blocked": "Kong Inc.", "added": True, "removed": [kong]})
    assert run_cli(capsys, "block-company", "kong", "--reason", "Again") == (
        0, {"blocked": "kong", "added": False, "removed": []})
    code, out = check_seen(capsys, "Kong", "Any role")
    assert code == 1 and out["reason"].endswith("(Not hiring in Canada)")
    assert cli.main(["block-company", "Kong"]) != 0  # --reason is required
    assert cli.main(["block-company", "Initech", "--reason", " "]) == 1


def test_an_application_is_seen_by_company_and_role_or_by_url(api, capsys):
    with Session(api.engine) as session:
        session.add(Application(company="Globex, Inc.", role="Frontend Engineer", url="https://globex.example.com/jobs/7?ref=li",
                                jd_text="", fit_score=6, fit_reasoning=""))
        session.commit()
    code, out = check_seen(capsys, "Globex", "Frontend  Engineer")
    assert code == 1 and out["reason"].startswith("already an application")
    assert check_seen(capsys, "Other", "Other", "https://globex.example.com/jobs/7/")[0] == 1
    assert check_seen(capsys, "Globex", "Backend Engineer", "https://globex.example.com/jobs/8")[0] == 0


def test_triage_on_a_missing_match_is_a_404(api):
    assert api.post("/api/jobs/matches/999/skip").status_code == 404
    assert api.post("/api/jobs/matches/999/block", json={"reason": "x"}).status_code == 404


# Keep (issues/09-jobs-triage/03).

def test_keep_makes_one_saved_application_from_the_match_and_the_match_goes(api):
    decoda = by_company(api)["Decoda Health (YC S23)"]
    response = api.post(f"/api/jobs/matches/{decoda['id']}/keep")
    assert response.status_code == 200 and response.json()["removed"] == [decoda["id"]]
    rows = api.get("/api/applications").json()
    assert [r["id"] for r in rows] == [response.json()["application_id"]]
    kept = rows[0]
    assert {k: kept[k] for k in ("status", "company", "role", "url", "source", "fit_score")} == {
        "status": "saved", "company": "Decoda Health (YC S23)", "role": "Software Engineer",
        "url": DECODA, "source": "YC", "fit_score": 8}
    assert kept["fit_reasoning"].startswith("Strong: clinic EMR with scheduling")
    assert kept["gaps"] == []
    assert {k: kept["info"][k] for k in ("pay", "posted", "seen_on")} == {
        "pay": "CA$100K–160K", "posted": "Posted about 2026-12-03 on the YC board", "seen_on": "YC"}
    assert kept["info"]["apply"].startswith("through the YC board")
    # No posting text, so the posting is the match's facts written out.
    assert "Toronto office, in person" in kept["jd_text"] and "Why it fits: clinic EMR" in kept["jd_text"]
    assert "Decoda Health (YC S23)" not in by_company(api)


def test_keep_puts_watch_out_in_the_gaps_and_a_good_match_scores_6(api):
    fabric = by_company(api)["Fabric Health"]
    application_id = api.post(f"/api/jobs/matches/{fabric['id']}/keep").json()["application_id"]
    kept = api.get(f"/api/applications/{application_id}").json()
    assert (kept["fit_score"], kept["gaps"]) == (6, ["Gaps: Django, Segment, consent platforms."])
    assert kept["fit_reasoning"].startswith("Good: React/Next.js and healthtech")


def test_keep_on_a_missing_match_is_a_404(api):
    assert api.post("/api/jobs/matches/999/keep").status_code == 404


def add_match(api, **fields) -> int:
    with Session(api.engine) as session:
        row = JobMatch(**{"company": "Initech", "role": "Engineer", "rating": "Stretch", "source": "initech.example.com",
                          "found": date(2026, 12, 12)} | fields)
        session.add(row)
        session.commit()
        return row.id


def test_keep_also_removes_a_repost_of_the_same_role(api):
    first = add_match(api, url="https://initech.example.com/jobs/1")
    repost = add_match(api, url="https://initech.example.com/jobs/1-again")
    body = api.post(f"/api/jobs/matches/{first}/keep").json()
    assert sorted(body["removed"]) == [first, repost]
    assert "Initech" not in by_company(api) and len(api.get("/api/applications").json()) == 1


def test_a_match_with_no_posting_or_fit_keeps_its_facts_under_a_fixed_first_line(api):
    """New CV shows an empty posting box when jd_text starts with this line (generate-page.ts FACTS_HEAD)."""
    match_id = add_match(api, url="https://initech.example.com/jobs/2", details="Remote, Canada.")
    application_id = api.post(f"/api/jobs/matches/{match_id}/keep").json()["application_id"]
    kept = api.get(f"/api/applications/{application_id}").json()
    assert kept["jd_text"].splitlines()[0] == "From a /job-search match; no posting text yet."
    assert "Remote, Canada." in kept["jd_text"]
    assert (kept["fit_score"], kept["fit_reasoning"], kept["gaps"]) == (4, "Stretch", [])


# Badge, header and the /job-search run


def test_the_jobs_badge_counts_matches_to_triage_never_hot(api):
    add_match(api, url="https://initech.example.com/jobs/1", rating="Strong")
    assert len(matches(api)) == 6  # the 5 seeded, plus this one
    assert api.get("/api/nav/counts").json()["jobs"] == {"count": 6, "hot": False}


@pytest.fixture
def runner(monkeypatch, tmp_path):
    """An empty Job Search folder with a job-search skill and claude faked."""
    from test_oss import FAKE_CLAUDE

    folder = tmp_path / "Job Search"
    (folder / ".claude/skills/job-search").mkdir(parents=True)
    # A match file left behind before startup: neither startup nor a run reads it.
    (folder / "job-matches-2026-12-12.md").write_text(
        "1. Acme: Platform Engineer — Strong\n   - https://acme.example.com/jobs/10\n")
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
        client.engine = engine
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def test_a_summary_or_skill_change_run_is_not_a_search(runner):
    from datetime import datetime

    from app.tables import SkillRun

    with Session(runner.engine) as session:
        session.add(SkillRun(skill="job-search", args="", status="done", finished_at=datetime(2026, 12, 10, 12)))
        for args in ("summarize", "change: shorter"):
            session.add(SkillRun(skill="job-search", args=args, status="done", finished_at=datetime(2026, 12, 15, 12)))
        session.commit()
    assert runner.get("/api/jobs/matches").json()["header"]["last_search"] == "2026-12-10"


def test_a_finished_job_search_run_is_the_last_search_and_imports_nothing(runner):
    from test_runs import finished

    assert runner.get("/api/jobs/matches").json()["header"] == {"count": 0, "last_search": None}
    started = runner.post("/api/runs", json={"skill": "job-search"})
    assert finished(runner, started.json()["id"])["status"] == "done"
    assert runner.get("/api/jobs/matches").json()["header"] == {"count": 0, "last_search": date.today().isoformat()}


# add-match, the job-search skill's write (issues/09-jobs-triage/06).

INITECH = {"company": "Initech", "role": "Platform Engineer", "rating": "Good",
           "url": "https://jobs.lever.co/initech/42?utm_source=x", "where": "Remote, Canada", "posting": "We build TPS reports."}


def add_cli(monkeypatch, capsys, match) -> tuple[int, str, str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(match)))
    code = cli.main(["add-match"])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_add_match_adds_a_valid_match_with_the_bare_url_and_the_board(api, monkeypatch, capsys):
    code, out, _ = add_cli(monkeypatch, capsys, INITECH)
    assert code == 0
    added = by_company(api)["Initech"]
    assert json.loads(out) == {"id": added["id"]}
    assert {k: added[k] for k in ("role", "rating", "url", "source", "where", "posting", "pay", "found")} == {
        "role": "Platform Engineer", "rating": "Good", "url": "https://jobs.lever.co/initech/42", "source": "Lever",
        "where": "Remote, Canada", "posting": "We build TPS reports.", "pay": None, "found": date.today().isoformat()}


def test_add_match_stores_a_blank_optional_field_as_missing(api, monkeypatch, capsys):
    add_cli(monkeypatch, capsys, INITECH | {"where": "  ", "pay": ""})
    added = by_company(api)["Initech"]
    assert (added["where"], added["pay"]) == (None, None)


def test_add_match_refuses_an_open_matchs_url(api, monkeypatch, capsys):
    add_cli(monkeypatch, capsys, INITECH)
    code, out, err = add_cli(monkeypatch, capsys, INITECH | {"company": "Other", "url": "https://jobs.lever.co/initech/42/"})
    assert (code, out) == (1, "") and "already a match" in err
    assert [m["company"] for m in matches(api)].count("Initech") == 1


def test_two_postings_on_one_careers_page_both_add(api, monkeypatch, capsys):
    page = "https://initech.com/careers?gh_jid="
    assert add_cli(monkeypatch, capsys, INITECH | {"url": page + "111"})[0] == 0
    assert add_cli(monkeypatch, capsys, INITECH | {"role": "Data Engineer", "url": page + "222&utm_source=x"})[0] == 0
    assert sorted(m["url"] for m in matches(api) if m["company"] == "Initech") == [page + "111", page + "222"]


def test_a_tracking_variant_of_an_open_match_is_refused(api, monkeypatch, capsys):
    add_cli(monkeypatch, capsys, INITECH | {"url": "https://initech.com/careers?gh_jid=111"})
    code, _, err = add_cli(monkeypatch, capsys, INITECH | {
        "company": "Other", "url": "https://initech.com/careers/?utm_source=hn&gh_jid=111"})
    assert code == 1 and "already a match" in err


def test_an_hn_item_keeps_its_id(api, monkeypatch, capsys):
    add_cli(monkeypatch, capsys, INITECH | {"url": "https://news.ycombinator.com/item?id=41111111"})
    assert by_company(api)["Initech"]["url"] == "https://news.ycombinator.com/item?id=41111111"


def test_add_match_refuses_a_skipped_role_a_blocked_company_and_an_application(api, monkeypatch, capsys):
    add_cli(monkeypatch, capsys, INITECH)
    api.post(f"/api/jobs/matches/{by_company(api)['Initech']['id']}/skip")
    code, _, err = add_cli(monkeypatch, capsys, INITECH | {"url": "https://jobs.lever.co/initech/43"})
    assert code == 1 and "skipped role: Initech, Platform Engineer" in err
    assert add_cli(monkeypatch, capsys, INITECH | {"role": "Data Engineer", "url": "https://jobs.lever.co/initech/44"})[0] == 0

    cli.main(["block-company", "Globex", "--reason", "No remote"])
    capsys.readouterr()
    code, _, err = add_cli(monkeypatch, capsys, INITECH | {"company": "Globex, Inc.", "url": "https://globex.example.com/1"})
    assert code == 1 and "blocked company: Globex (No remote)" in err

    with Session(api.engine) as session:
        session.add(Application(company="Hooli", role="Engineer", url="https://hooli.example.com/7", jd_text="",
                                fit_score=6, fit_reasoning=""))
        session.commit()
    code, _, err = add_cli(monkeypatch, capsys, INITECH | {"company": "Hooli", "url": "https://hooli.example.com/7"})
    assert code == 1 and "already an application" in err
    assert [m["role"] for m in matches(api) if m["company"] in ("Initech", "Globex, Inc.", "Hooli")] == ["Data Engineer"]


@pytest.mark.parametrize("change", [
    {"rating": "Great"}, {"company": " "}, {"role": None}, {"url": ""}, {"url": "initech.example.com/1"}, {"url": "https://?x"},
    {"why_fit": "typo"}, ["not", "an", "object"]])
def test_add_match_refuses_a_bad_match_and_changes_nothing(api, monkeypatch, capsys, change):
    body = change if isinstance(change, list) else {k: v for k, v in (INITECH | change).items() if v is not None}
    code, out, err = add_cli(monkeypatch, capsys, body)
    assert (code, out) == (1, "") and err.startswith("Refused, nothing was changed")
    assert "Initech" not in by_company(api)


def test_add_match_refuses_text_that_isnt_json(api, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("Initech, Engineer"))
    assert cli.main(["add-match"]) == 1 and "Initech" not in by_company(api)


# Dropped roles (issues/15-switch-jobs-startups/01, docs/adr/0009).

def drop(capsys, *argv) -> tuple[int, dict]:
    return run_cli(capsys, "drop-role", *argv)


def test_drop_role_is_seen_by_company_and_role_or_by_url_and_a_second_drop_is_a_no_op(api, monkeypatch, capsys):
    assert drop(capsys, "Initech, Inc.", "Platform Engineer", "https://jobs.lever.co/initech/42?utm_source=x",
                "--reason", "too senior") == (0, {"dropped": True, "removed": []})
    assert drop(capsys, "initech", "Platform  Engineer", "--reason", "again") == (0, {"dropped": False, "removed": []})
    reason = "dropped role: Initech, Inc., Platform Engineer (too senior)"
    assert check_seen(capsys, "Initech", "Platform Engineer (Remote)") == (1, {"seen": True, "reason": reason})
    assert check_seen(capsys, "Other", "Other", "https://jobs.lever.co/initech/42/") == (1, {"seen": True, "reason": reason})
    assert check_seen(capsys, "Initech", "Data Engineer") == (0, {"seen": False})
    code, _, err = add_cli(monkeypatch, capsys, INITECH | {"url": "https://jobs.lever.co/initech/43"})
    assert code == 1 and reason in err
    code, _, err = add_cli(monkeypatch, capsys, INITECH | {"company": "Other", "role": "Other"})
    assert code == 1 and reason in err
    assert add_cli(monkeypatch, capsys, INITECH | {"role": "Data Engineer", "url": "https://jobs.lever.co/initech/44"})[0] == 0


def test_drop_role_removes_an_open_match_it_covers(api, monkeypatch, capsys):
    add_cli(monkeypatch, capsys, INITECH)
    initech = by_company(api)["Initech"]["id"]
    assert drop(capsys, "Initech", "Platform Engineer", "--reason", "stale") == (0, {"dropped": True, "removed": [initech]})
    assert "Initech" not in by_company(api)


@pytest.mark.parametrize("argv", [[" ", "Engineer", "--reason", "stale"], ["Initech", "Engineer", "--reason", " "],
                                  ["Initech", " ", "--reason", "stale"], ["Initech", "Engineer"]])
def test_drop_role_refuses_an_empty_company_role_or_reason(api, capsys, argv):
    code = cli.main(["drop-role", *argv])
    assert code not in (0, None)
    if "--reason" in argv:
        assert code == 1 and capsys.readouterr().err.startswith("Refused, nothing was changed")
    assert check_seen(capsys, "Initech", "Engineer") == (0, {"seen": False})


def test_reasons_come_in_order_blocked_skipped_dropped_application(api, monkeypatch, capsys):
    with Session(api.engine) as session:
        session.add(Application(company="Initech", role="Platform Engineer", url="https://initech.example.com/a",
                                jd_text="", fit_score=6, fit_reasoning=""))
        session.commit()
    drop(capsys, "Initech", "Platform Engineer", "--reason", "stale")
    assert check_seen(capsys, "Initech", "Platform Engineer")[1]["reason"].startswith("dropped role")
    with Session(api.engine) as session:
        session.add(Seen(kind="skipped", company_key="initech", role_key="platform engineer", company="Initech",
                         role="Platform Engineer"))
        session.commit()
    assert check_seen(capsys, "Initech", "Platform Engineer")[1]["reason"].startswith("skipped role")
    cli.main(["block-company", "Initech", "--reason", "No remote"])
    capsys.readouterr()
    assert check_seen(capsys, "Initech", "Platform Engineer")[1]["reason"].startswith("blocked company")


# keep-match, the same Keep from a chat (issues/15-switch-jobs-startups/03).

@pytest.mark.parametrize("flags, steps", [([], ["posting", "fit"]), (["--cv"], ["posting", "fit", "cv"])])
def test_keep_match_saves_the_application_queues_the_keep_job_and_removes_the_match(api, capsys, flags, steps):
    match_id = add_match(api, url="https://initech.example.com/jobs/3", posting="We build TPS reports.")
    code, out = run_cli(capsys, "keep-match", str(match_id), *flags)
    assert code == 0 and out["removed"] == [match_id]
    kept = api.get(f"/api/applications/{out['application_id']}").json()
    assert (kept["status"], kept["company"], kept["jd_text"]) == ("saved", "Initech", "We build TPS reports.")
    with Session(api.engine) as session:
        job = session.get(Job, out["job_id"])
        assert (job.kind, job.application_id, job.steps, job.status) == ("keep", out["application_id"], steps, "queued")
    assert "Initech" not in by_company(api)


def test_keep_match_removes_a_repost_and_leaves_a_match_with_no_posting_waiting(api, capsys):
    first = add_match(api, url="https://initech.example.com/jobs/5")
    repost = add_match(api, url="https://initech.example.com/jobs/5-again")
    code, out = run_cli(capsys, "keep-match", str(first))
    assert code == 0 and sorted(out["removed"]) == sorted([first, repost])
    with Session(api.engine) as session:
        assert session.get(Job, out["job_id"]).status == "waiting"
    assert "Initech" not in by_company(api)


def test_keep_match_refuses_an_unknown_match_and_changes_nothing(api, capsys):
    match_id = add_match(api, url="https://initech.example.com/jobs/4")
    assert cli.main(["keep-match", "999"]) == 1
    out = capsys.readouterr()
    assert out.out == "" and out.err.startswith("Refused, nothing was changed: no match 999.")
    assert by_company(api)["Initech"]["id"] == match_id and api.get("/api/applications").json() == []
