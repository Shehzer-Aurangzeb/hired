"""Jobs in the run log (issues/17-cv-jobs): Keep starts a job, the posting is
pasted, the queue runs the fit and the CV with the canned Demo engine, and
Delete it. The worker thread is off in tests; work.run_queued runs the queue."""

from datetime import timedelta

import pytest
from sqlmodel import Session

from app import demo, fit, generate, providers, today, work
from app import jobs as jobs_module
from app.providers import Demo
from app.tables import Job, ProfileSource, now
from test_generate import _measures
from test_jobs import add_match, api, by_company, run_cli  # noqa: F401  (api is a fixture)

POSTING = ("Fernhill is hiring a Front-End Engineer to build its design system in Angular and TypeScript. "
           "You will own accessibility, component APIs and performance across the product.")


@pytest.fixture(autouse=True)
def engine_and_profile(api, monkeypatch):  # noqa: F811
    """The Demo engine (canned answers that pass the real checks), its profile, and no browser."""
    monkeypatch.setattr(providers, "current", lambda session: Demo("demo"))
    monkeypatch.setattr(generate, "measurer", lambda: _measures(lambda html: 1.0))
    monkeypatch.setattr(generate, "to_pdf", lambda html: (b"%PDF-1.4 test", 1))
    with Session(api.engine) as session:
        session.add(ProfileSource(text=demo.PROFILE.read_text()))
        session.commit()


def keep(api, make_cv: bool, **fields) -> dict:  # noqa: F811
    match_id = add_match(api, **{"url": f"https://initech.example.com/jobs/{make_cv}"} | fields)
    return api.post(f"/api/jobs/matches/{match_id}/keep", json={"make_cv": make_cv}).json()


def jobs(api) -> list[dict]:  # noqa: F811
    return api.get("/api/work/jobs").json()


def application(api, kept: dict) -> dict:  # noqa: F811
    return api.get(f"/api/applications/{kept['application_id']}").json()


def test_keep_and_make_cv_with_no_posting_waits_for_it(api):  # noqa: F811
    kept = keep(api, True)
    [job] = jobs(api)
    assert job["id"] == kept["job_id"]
    assert {k: job[k] for k in ("status", "steps", "at", "company", "role", "fit_score", "has_pdf")} == {
        "status": "waiting", "steps": ["posting", "fit", "cv"], "at": 0, "company": "Initech",
        "role": "Engineer", "fit_score": None, "has_pdf": False}
    work.run_queued(api.engine)  # a waiting job is not run
    assert jobs(api)[0]["status"] == "waiting"


def test_pasting_the_posting_runs_the_fit_then_the_cv(api):  # noqa: F811
    kept = keep(api, True)
    assert api.post(f"/api/work/jobs/{kept['job_id']}/posting", json={"text": "Engineer, Toronto"}).status_code == 422
    queued = api.post(f"/api/work/jobs/{kept['job_id']}/posting", json={"text": POSTING}).json()
    assert (queued["status"], queued["at"]) == ("queued", 1)
    work.run_queued(api.engine)
    [job] = jobs(api)
    assert (job["status"], job["at"], job["has_pdf"], job["error"]) == ("done", 3, True, "")
    row = application(api, kept)
    assert row["jd_text"] == POSTING and row["fit_provider"] == "demo" and row["fit_score"] == job["fit_score"]
    assert row["has_pdf"] and row["selected_bullet_ids"]


def test_keep_only_stops_after_the_fit(api):  # noqa: F811
    kept = keep(api, False)
    api.post(f"/api/work/jobs/{kept['job_id']}/posting", json={"text": POSTING})
    work.run_queued(api.engine)
    [job] = jobs(api)
    assert (job["status"], job["steps"], job["has_pdf"]) == ("done", ["posting", "fit"], False)
    assert application(api, kept)["fit_provider"] == "demo"


def test_a_match_with_posting_text_is_queued_at_once(api):  # noqa: F811
    keep(api, False, posting=POSTING)
    assert (jobs(api)[0]["status"], jobs(api)[0]["at"]) == ("queued", 1)
    work.run_queued(api.engine)
    assert jobs(api)[0]["status"] == "done"


def test_posting_is_refused_unless_the_job_waits(api):  # noqa: F811
    kept = keep(api, False, posting=POSTING)
    assert api.post(f"/api/work/jobs/{kept['job_id']}/posting", json={"text": POSTING}).status_code == 409
    assert api.post("/api/work/jobs/999/posting", json={"text": POSTING}).status_code == 404


def test_a_failed_step_shows_its_error_and_retry_resumes_there(api, monkeypatch):  # noqa: F811
    kept = keep(api, True, posting=POSTING)
    real = generate.select

    def broken(*args, **kwargs):
        raise RuntimeError("The engine timed out.")

    monkeypatch.setattr(generate, "select", broken)
    work.run_queued(api.engine)
    [job] = jobs(api)
    assert (job["status"], job["at"], job["error"]) == ("failed", 2, "The engine timed out.")
    assert application(api, kept)["fit_provider"] == "demo"  # the fit that worked is kept

    scored = []
    monkeypatch.setattr(fit, "score", lambda *a: scored.append(a) or pytest.fail("the fit ran again"))
    monkeypatch.setattr(generate, "select", real)
    assert api.post(f"/api/work/jobs/{kept['job_id']}/retry").json()["status"] == "queued"
    work.run_queued(api.engine)
    assert (jobs(api)[0]["status"], jobs(api)[0]["has_pdf"]) == ("done", True)
    assert api.post(f"/api/work/jobs/{kept['job_id']}/retry").status_code == 409


def test_two_keeps_run_one_after_the_other(api, monkeypatch):  # noqa: F811
    first = keep(api, False, posting=POSTING)
    second = keep(api, True, posting=POSTING + " Second.")
    order, real = [], fit.score
    monkeypatch.setattr(fit, "score", lambda provider, profile, posting: order.append(posting) or real(provider, profile, posting))
    work.run_queued(api.engine)
    assert order == [POSTING, POSTING + " Second."]
    assert [j["status"] for j in jobs(api)] == ["done", "done"]
    assert {j["id"] for j in jobs(api)} == {first["job_id"], second["job_id"]}


def test_a_job_cut_off_by_a_restart_fails_with_retry_and_is_not_rerun(api):  # noqa: F811
    kept = keep(api, False, posting=POSTING)
    with Session(api.engine) as session:
        session.get(Job, kept["job_id"]).status = "running"
        session.commit()
    work.recover(api.engine)
    work.run_queued(api.engine)
    job = jobs(api)[0]
    assert (job["status"], job["error"]) == ("failed", "Hired restarted during this step.")


def test_delete_it_removes_the_application_and_the_role_stays_skipped(api, capsys):  # noqa: F811
    helius = by_company(api)["Helius"]
    kept = api.post(f"/api/jobs/matches/{helius['id']}/keep", json={"make_cv": True}).json()
    assert api.delete(f"/api/work/jobs/{kept['job_id']}").status_code == 204
    assert jobs(api) == [] and api.get("/api/applications").json() == []
    assert "Helius" not in by_company(api)
    again = jobs_module.MatchIn(company=helius["company"], role=helius["role"], rating="Good", url=helius["url"])
    with Session(api.engine) as session, pytest.raises(ValueError, match="skipped role"):
        jobs_module.add_match(session, again)  # the search finding it again is refused
    assert run_cli(capsys, "check-seen", helius["company"], helius["role"])[1]["reason"].startswith("skipped role")


def test_delete_it_is_refused_once_the_job_is_past_the_posting(api):  # noqa: F811
    kept = keep(api, True, posting=POSTING)
    assert api.delete(f"/api/work/jobs/{kept['job_id']}").status_code == 409
    assert len(api.get("/api/applications").json()) == 1


def test_finished_jobs_show_for_seven_days(api):  # noqa: F811
    old, new = keep(api, False), keep(api, True)
    with Session(api.engine) as session:
        session.get(Job, old["job_id"]).status = "done"
        session.get(Job, old["job_id"]).finished_at = now() - timedelta(days=8)
        session.commit()
    assert [j["id"] for j in jobs(api)] == [new["job_id"]]


def test_waiting_jobs_make_one_today_row(api, monkeypatch):  # noqa: F811
    with Session(api.engine) as session:
        assert today.postings(session, today.local_day()) == []
    keep(api, False)
    keep(api, True)
    with Session(api.engine) as session:
        [row] = today.postings(session, today.local_day())
    assert (row["title"], row["action"]["type"], row["group"]) == ("2 postings to paste", "log", "today")
