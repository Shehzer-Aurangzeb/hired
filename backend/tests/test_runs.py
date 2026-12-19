import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select

from app import auth, db, providers, runs
from app.db import get_session
from app.tables import SkillRun
from app.settings import Settings

PASSWORD = "correct horse battery staple"

# Picks its behaviour from the skill in the prompt: `claude -p "/<skill> ..."`.
FAKE_CLAUDE = f"""#!{sys.executable}
import json, subprocess, sys, time
prompt = sys.argv[sys.argv.index("-p") + 1]
# Leaves its arguments where it ran, so a test can check the command and folder.
open("argv.json", "w").write(json.dumps(sys.argv[1:]))
def say(event):
    print(json.dumps(event), flush=True)
say({{"type": "system", "subtype": "init"}})
# Real streams carry events whose message or content is a plain string.
say({{"type": "system", "subtype": "notice", "message": "Skill loaded."}})
say({{"type": "user", "message": {{"content": "Base directory for this skill: ..."}}}})
if prompt.startswith("/works"):
    say({{"type": "assistant", "message": {{"content": [
        {{"type": "text", "text": "Reading your skills."}},
        {{"type": "tool_use", "name": "Bash", "input": {{"command": "rm -rf /"}}}},
    ]}}}})
    say({{"type": "user", "message": {{"content": [
        {{"type": "tool_result", "is_error": True,
          "content": "Claude requested permissions to use Bash, but you haven't granted it yet."}},
    ]}}}})
    say({{"type": "result", "subtype": "success", "is_error": False, "result": "All done.",
         "permission_denials": [{{"tool_name": "Bash", "tool_input": {{"command": "rm -rf /"}}}}]}})
    sys.exit(0)
if prompt.startswith("/sleeps"):
    # A child in its process group, as real tool calls are.
    subprocess.Popen(["sleep", "60"])
    time.sleep(60)
say({{"type": "result", "subtype": "success", "is_error": True, "result": "Usage limit reached."}})
sys.exit(1)
"""


@pytest.fixture
def client(monkeypatch, tmp_path):
    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(0o755)
    job_search = tmp_path / "Job Search"
    for skill in ("works", "fails", "sleeps"):
        (job_search / ".claude/skills" / skill).mkdir(parents=True)

    settings = Settings(
        secret_key="t",
        password_hash=auth.hash_password(PASSWORD),
        claude_path=str(fake),
        job_search_dir=str(job_search),
    )
    for module in (auth, providers, runs):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    auth.reset_gate()

    from app.main import app

    # A file, not one shared in-memory connection: a run saves from its own
    # thread, and with one connection the polling request's rollback (when it
    # returns the connection) undoes that save, so the run looks stuck running.
    engine = create_engine(f"sqlite:///{tmp_path}/test.db", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)

    def session_override():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = session_override
    monkeypatch.setattr(db, "engine", engine)  # startup cleanup reads this database
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        client.settings = settings
        client.engine = engine
        client.fake = fake
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def finished(client, run_id):
    for _ in range(100):
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(0.05)
    raise AssertionError("the run never finished")


def test_a_run_ends_done_with_readable_output(client):
    started = client.post("/api/runs", json={"skill": "works", "args": ""})
    assert started.status_code == 200
    assert started.json()["status"] == "running"

    run = finished(client, started.json()["id"])
    assert run["status"] == "done"
    assert run["exit_code"] == 0
    assert "Reading your skills." in run["output"]
    assert "Bash" in run["output"]
    # The refusal is said in words, and no raw event leaks into the log.
    assert "refused" in run["output"].lower()
    assert '"type"' not in run["output"]
    # The result event repeats the last message; it is not printed twice.
    assert "All done." not in run["output"]


def test_a_run_is_claude_in_the_job_search_folder_under_the_allowlist(client):
    finished(client, client.post("/api/runs", json={"skill": "works", "args": "42"}).json()["id"])
    argv = json.loads((Path(client.settings.job_search_dir) / "argv.json").read_text())
    assert argv[:2] == ["-p", "/works 42"]
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert argv[argv.index("--setting-sources") + 1] == "project"
    # The skills cd into Hired's backend to run app.cli; dontAsk refuses a cd outside the run's dirs.
    assert argv[argv.index("--add-dir") + 1] == str(Path(runs.__file__).resolve().parents[1])
    allowed = argv[argv.index("--allowedTools") + 1 : argv.index("--disallowedTools")]
    assert allowed == runs.ALLOWED_TOOLS
    assert "Write" not in allowed and "Edit" not in allowed  # file writes are scoped
    gh = [tool for tool in allowed if "gh " in tool]
    assert gh and all(" view " in tool or "/timeline" in tool for tool in gh)  # read-only gh
    assert argv[argv.index("--disallowedTools") + 1 :] == runs.DENIED_TOOLS


def test_a_failing_run_is_failed_with_its_error(client):
    run = finished(client, client.post("/api/runs", json={"skill": "fails"}).json()["id"])
    assert run["status"] == "failed"
    assert run["exit_code"] == 1
    assert "Usage limit reached." in run["error"]


def test_an_unknown_skill_is_404(client):
    assert client.post("/api/runs", json={"skill": "nope"}).status_code == 404
    assert client.post("/api/runs", json={"skill": "../works"}).status_code == 404


def test_a_missing_job_search_folder_is_503(client, tmp_path):
    client.settings.job_search_dir = str(tmp_path / "gone")
    response = client.post("/api/runs", json={"skill": "works"})
    assert response.status_code == 503
    assert "HIRED_JOB_SEARCH_DIR" in response.json()["detail"]


def test_runs_are_off_in_the_demo(client):
    client.settings.demo = True
    response = client.post("/api/runs", json={"skill": "works"})
    assert response.status_code == 503
    assert "demo" in response.json()["detail"]
    assert client.get("/api/runs/skills").status_code == 503


def test_a_missing_claude_is_503(client, tmp_path):
    client.settings.claude_path = str(tmp_path / "no-claude")
    response = client.post("/api/runs", json={"skill": "works"})
    assert response.status_code == 503
    assert "HIRED_CLAUDE_PATH" in response.json()["detail"]


def test_a_claude_that_will_not_start_is_503_and_leaves_no_row(client, tmp_path):
    broken = tmp_path / "broken-claude"
    broken.write_text("not a program")  # exists, but not executable
    client.settings.claude_path = str(broken)
    response = client.post("/api/runs", json={"skill": "works"})
    assert response.status_code == 503
    assert client.get("/api/runs").json() == []


def test_the_list_is_newest_first_without_output(client):
    first = client.post("/api/runs", json={"skill": "works"}).json()["id"]
    finished(client, first)
    second = client.post("/api/runs", json={"skill": "fails"}).json()["id"]
    finished(client, second)

    listed = client.get("/api/runs").json()
    assert [run["id"] for run in listed] == [second, first]
    assert all("output" not in run for run in listed)
    assert len(client.get("/api/runs?limit=1").json()) == 1
    assert client.get("/api/runs?limit=-1").status_code == 422


def test_skills_lists_the_job_search_skill_folders(client):
    assert client.get("/api/runs/skills").json() == ["fails", "sleeps", "works"]


def test_runs_need_sign_in(client):
    client.post("/api/auth/logout")
    assert client.get("/api/runs").status_code == 401
    assert client.post("/api/runs", json={"skill": "works"}).status_code == 401
    assert client.get("/api/runs/skills").status_code == 401


def group_gone(pgid):
    for _ in range(100):
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_cancel_stops_the_run_and_everything_it_started(client):
    started = client.post("/api/runs", json={"skill": "sleeps"}).json()
    with Session(client.engine) as session:
        pid = session.get(SkillRun, started["id"]).pid

    cancelled = client.post(f"/api/runs/{started['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert group_gone(pid)
    # The watcher sees the exit but keeps the cancel.
    time.sleep(0.3)
    assert client.get(f"/api/runs/{started['id']}").json()["status"] == "cancelled"
    # Cancelling a finished run changes nothing.
    assert client.post(f"/api/runs/{started['id']}/cancel").json()["status"] == "cancelled"
    assert client.post("/api/runs/999/cancel").status_code == 404


def test_one_run_per_skill_but_different_skills_run_together(client):
    first = client.post("/api/runs", json={"skill": "sleeps"}).json()
    try:
        assert client.post("/api/runs", json={"skill": "sleeps"}).status_code == 409
        other = client.post("/api/runs", json={"skill": "works"})
        assert other.status_code == 200
        finished(client, other.json()["id"])
    finally:
        client.post(f"/api/runs/{first['id']}/cancel")


def test_shutdown_cancels_running_runs(client):
    run_id = client.post("/api/runs", json={"skill": "sleeps"}).json()["id"]
    with Session(client.engine) as session:
        pid = session.get(SkillRun, run_id).pid
    client.__exit__(None, None, None)  # Hired shuts down
    assert group_gone(pid)
    with Session(client.engine) as session:
        assert session.get(SkillRun, run_id).status == "cancelled"


def test_startup_interrupts_leftover_runs_and_kills_only_a_live_claude(client, tmp_path):
    from app.main import app

    # Left over from a Hired that died mid-run: a live headless claude, and stale
    # pids now reused by something else and by a claude chat in a terminal.
    claude = subprocess.Popen(
        [str(client.fake), "-p", "/sleeps", "--output-format", "stream-json"], cwd=tmp_path, start_new_session=True
    )
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    chat = subprocess.Popen([str(client.fake), "-p", "/sleeps"], cwd=tmp_path, start_new_session=True)
    try:
        with Session(client.engine) as session:
            session.add(SkillRun(skill="sleeps", pid=claude.pid))
            session.add(SkillRun(skill="works", pid=other.pid))
            session.add(SkillRun(skill="fails", pid=chat.pid))
            session.commit()

        with TestClient(app):  # Hired starts again
            pass

        assert claude.wait(timeout=5) is not None
        assert group_gone(claude.pid)
        assert other.poll() is None  # not ours, not touched
        assert chat.poll() is None
        with Session(client.engine) as session:
            statuses = [row.status for row in session.exec(select(SkillRun)).all()]
        assert statuses == ["interrupted"] * 3
    finally:
        for process in (claude, other, chat):
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
