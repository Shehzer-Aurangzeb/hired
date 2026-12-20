"""The demo seed through the API, as the landing screenshots see it: every
page in the side menu has something on it."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, func, select

import app.main  # noqa: F401  read its settings now, before the fixture turns demo mode on
from app import auth, demo, generate, render, work
from app.settings import get_settings
from app.tables import (Application, AskedQuestion, Event, InterviewProcess, Job, JobMatch, Mail, OssPick, OssPr,
                        OssProject, Person, PrepItem, SkillSummary, Startup)
from test_generate import _measures
from test_gmail import PASSWORD, make_client


@pytest.fixture
def api(monkeypatch):
    # Demo mode, as the screenshots run it: Skills lists the invented skills, not a folder on disk.
    monkeypatch.setenv("HIRED_DEMO", "1")
    monkeypatch.setenv("HIRED_DATABASE_URL", "sqlite://")
    get_settings.cache_clear()
    # No browser: the seed's CVs print through these.
    monkeypatch.setattr(generate, "measurer", lambda: _measures(lambda html: 1.0))
    monkeypatch.setattr(render, "to_pdf", lambda html: (b"%PDF-1.4 test", 1))
    app, engine = make_client(monkeypatch)
    demo.seed(engine)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        client.engine = engine
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def test_today_has_rows_in_more_than_one_group(api):
    groups = api.get("/api/today").json()["groups"]
    assert len([g for g in groups if g["rows"]]) > 1


def test_matches_list_the_invented_matches_strong_first(api):
    ratings = [m["rating"] for m in api.get("/api/jobs/matches").json()["matches"]]
    assert ratings[0] == "Strong" and {"Strong", "Good", "Stretch"} <= set(ratings)


def test_run_log_has_one_cv_job_mid_run_and_one_waiting_for_its_posting(api):
    jobs = api.get("/api/work/jobs").json()
    running = [j for j in jobs if j["status"] == "running"]
    waiting = [j for j in jobs if j["status"] == "waiting"]
    assert len(running) == 1 and running[0]["steps"][running[0]["at"]] == "cv"
    assert len(waiting) == 1 and waiting[0]["at"] == 0


@pytest.mark.parametrize("path, listed", [
    ("/api/interviews", lambda page: page["active"] and page["closed"]),
    ("/api/events", lambda page: page["months"] and page["volunteering"]),
    ("/api/oss", lambda page: page["next"] and page["waiting"] and page["shipped"] and page["projects"]),
    ("/api/people", lambda page: page["due"] and page["waiting"]),
    ("/api/jobs/startups", lambda page: page["startups"]),
    ("/api/skills", lambda page: page["skills"]),
])
def test_every_menu_page_has_something_on_it(api, path, listed):
    response = api.get(path)
    assert response.status_code == 200 and listed(response.json())


def test_seeding_twice_adds_nothing(api):
    def counts():
        with Session(api.engine) as session:
            return [session.exec(select(func.count()).select_from(t)).one() for t in (Application, JobMatch, Job, Mail,
                                                                               InterviewProcess, Event, OssPick, Person, Startup,
                                                                               OssPr, OssProject, SkillSummary, PrepItem, AskedQuestion)]

    before = counts()
    demo.seed(api.engine)
    assert counts() == before


def test_the_worker_leaves_the_seeded_jobs_as_seeded(api):
    before = api.get("/api/work/jobs").json()
    work.run_queued(api.engine)
    assert api.get("/api/work/jobs").json() == before
