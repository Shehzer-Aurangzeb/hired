"""The Skills page API (/api/skills) on a temp Job Search folder."""

import hashlib
import json
import sys
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app import auth, providers, runs, skills
from app.tables import SkillChange, SkillRun
from test_gmail import PASSWORD, make_client
from test_runs import finished

CV = "---\nname: cv\ndescription: Choose a CV for <id>.\nargument-hint: <application id>\n---\n\n# CV\nSteps.\n"
PICKS = "---\nname: oss-picks\ndescription: Pick five issues.\n---\n\n# OSS picks\n"


# Leaves its arguments where it ran and answers whatever answer.txt holds,
# as Claude does: the last message, then the result repeating it.
FAKE_CLAUDE = f"""#!{sys.executable}
import json, pathlib, sys
open("argv.json", "w").write(json.dumps(sys.argv[1:]))
answer = pathlib.Path("answer.txt")
text = answer.read_text() if answer.exists() else "Done."
print(json.dumps({{"type": "assistant", "message": {{"content": [{{"type": "text", "text": text}}]}}}}), flush=True)
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "result": text, "session_id": "sess-1"}}), flush=True)
"""


def signed_in(monkeypatch, folder, **extra):
    app, engine = make_client(monkeypatch, job_search_dir=str(folder), **extra)
    settings = auth.get_settings()
    for module in (providers, runs):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    client = TestClient(app)
    client.__enter__()
    client.post("/api/auth/login", json={"password": PASSWORD})
    client.engine = engine
    return app, client


@pytest.fixture
def api(monkeypatch, tmp_path):
    folder = tmp_path / "Job Search"
    for name, text in (("cv", CV), ("oss-picks", PICKS)):
        (folder / ".claude/skills" / name).mkdir(parents=True)
        (folder / ".claude/skills" / name / "SKILL.md").write_text(text)
    (folder / ".claude/skills/empty").mkdir()  # no SKILL.md: not a skill
    (folder / "answer-voice.md").write_text("Plain words.\n")
    (folder / "voice-learnings.md").write_text("No dashes.\n")
    (folder / "master.md").write_text("Private.\n")
    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(0o755)
    # A file database: the run saves from a background thread.
    app, client = signed_in(monkeypatch, folder, db_dir=tmp_path, claude_path=str(fake))
    client.folder = folder
    yield client
    client.__exit__(None, None, None)
    app.dependency_overrides.clear()
    auth.reset_gate()


def test_listing_reads_every_skill_folder_with_its_frontmatter(api):
    body = api.get("/api/skills").json()
    assert body["skills"] == [
        {"name": "cv", "description": "Choose a CV for <id>.", "argument_hint": "<application id>", "last_run": None,
         "summary": None, "reads": [], "writes": [], "stale": True, "has_change": False},
        {"name": "oss-picks", "description": "Pick five issues.", "argument_hint": "", "last_run": None,
         "summary": None, "reads": [], "writes": [], "stale": True, "has_change": False},
    ]
    assert body["documents"] == ["answer-voice.md", "voice-learnings.md"]


def test_a_crlf_skill_still_has_its_frontmatter(api):
    crlf = runs.job_search() / ".claude/skills/fit"
    crlf.mkdir()
    (crlf / "SKILL.md").write_bytes(b"---\r\nname: fit\r\ndescription: Score it.\r\nargument-hint: <id>\r\n---\r\n\r\n# Fit\r\n")
    fit = next(s for s in api.get("/api/skills").json()["skills"] if s["name"] == "fit")
    assert (fit["description"], fit["argument_hint"]) == ("Score it.", "<id>")


def test_last_run_is_the_newest_run_of_that_skill(api):
    with Session(api.engine) as session:
        session.add(SkillRun(skill="cv", args="1", status="failed", started_at=datetime(2026, 12, 1)))
        session.add(SkillRun(skill="cv", args="2", status="done", started_at=datetime(2026, 12, 2)))
        session.add(SkillRun(skill="oss-picks", status="running", started_at=datetime(2026, 12, 3)))
        session.commit()
    skills = {s["name"]: s for s in api.get("/api/skills").json()["skills"]}
    assert skills["cv"]["last_run"]["args"] == "2"
    assert skills["cv"]["last_run"]["status"] == "done"
    assert api.get("/api/skills/cv").json()["last_run"]["args"] == "2"


def test_reading_a_skill_gives_frontmatter_body_and_hash(api):
    body = api.get("/api/skills/cv").json()
    assert body["name"] == "cv"
    assert body["frontmatter"] == {"name": "cv", "description": "Choose a CV for <id>.", "argument-hint": "<application id>"}
    assert body["body"] == "# CV\nSteps.\n"
    assert body["text"] == CV
    assert body["hash"] == hashlib.sha256(CV.encode()).hexdigest()
    assert body["last_run"] is None


@pytest.mark.parametrize("name", ["nope", "empty", "..%2Fx", "%2E%2E"])
def test_an_unknown_name_or_a_path_is_404(api, name):
    assert api.get(f"/api/skills/{name}").status_code == 404


def test_documents_serve_only_the_fixed_files(api):
    voice = api.get("/api/skills/documents/answer-voice.md")
    assert voice.status_code == 200
    assert voice.json() == {"name": "answer-voice.md", "text": "Plain words.\n"}
    assert api.get("/api/skills/documents/voice-learnings.md").json()["text"] == "No dashes.\n"
    for doc in ("master.md", "..%2Fmaster.md", "nope.md"):
        assert api.get(f"/api/skills/documents/{doc}").status_code == 404


def test_without_the_job_search_folder_it_answers_503_with_the_runs_message(monkeypatch, tmp_path):
    app, client = signed_in(monkeypatch, tmp_path / "missing")
    try:
        for path in ("/api/skills", "/api/skills/cv", "/api/skills/documents/answer-voice.md"):
            answer = client.get(path)
            assert answer.status_code == 503
            assert "Job Search folder" in answer.json()["detail"]
    finally:
        client.__exit__(None, None, None)
        app.dependency_overrides.clear()
        auth.reset_gate()


# Summaries

SUMMARY = {"summary": "Picks a one-page CV.", "reads": ["master.md"], "writes": ["cvs/<id>.pdf"]}


def summarize(client, name, answer):
    (client.folder / "answer.txt").write_text(answer)
    started = client.post(f"/api/skills/{name}/summarize")
    assert started.status_code == 200, started.text
    return finished(client, started.json()["id"])


def test_summarize_stores_the_answer_with_the_hash_and_reads_only(api):
    run = summarize(api, "cv", json.dumps(SUMMARY))
    assert (run["skill"], run["args"], run["status"]) == ("cv", "summarize", "done")
    argv = json.loads((api.folder / "argv.json").read_text())
    allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
    assert allowed == ["Read", "Glob", "Grep"]
    assert ".claude/skills/cv/SKILL.md" in argv[argv.index("-p") + 1]
    detail = api.get("/api/skills/cv").json()
    assert (detail["summary"], detail["reads"], detail["writes"], detail["stale"]) == (
        "Picks a one-page CV.", ["master.md"], ["cvs/<id>.pdf"], False)
    cv = api.get("/api/skills").json()["skills"][0]
    assert (cv["summary"], cv["stale"]) == ("Picks a one-page CV.", False)


def test_editing_skill_md_makes_the_summary_stale(api):
    summarize(api, "cv", json.dumps(SUMMARY))
    (api.folder / ".claude/skills/cv/SKILL.md").write_text(CV + "One more step.\n")
    detail = api.get("/api/skills/cv").json()
    assert (detail["summary"], detail["reads"], detail["writes"], detail["stale"]) == (None, [], [], True)


@pytest.mark.parametrize("answer", ["Sure, here is what it does.", '{"summary": "x"}', '{"summary": "", "reads": [], "writes": []}'])
def test_output_that_is_not_the_json_leaves_the_summary_missing(api, answer):
    run = summarize(api, "cv", answer)
    assert run["status"] == "failed"
    assert answer in api.get(f"/api/runs/{run['id']}").json()["output"]
    assert api.get("/api/skills/cv").json()["stale"] is True


@pytest.mark.parametrize("wrap", ["```json\n{}\n```", "It takes `{{id}}`:\n{}"])
def test_json_inside_fences_or_prose_is_still_read(api, wrap):
    summarize(api, "cv", wrap.format(json.dumps(SUMMARY)))
    assert api.get("/api/skills/cv").json()["summary"] == "Picks a one-page CV."


def test_a_summary_run_skips_the_skills_after_run_import(api, monkeypatch):
    imported = []
    monkeypatch.setitem(runs.AFTER_RUN, "cv", lambda engine: imported.append(engine))
    assert summarize(api, "cv", json.dumps(SUMMARY))["status"] == "done"
    assert imported == []


def test_summarize_all_starts_runs_only_for_stale_skills(api):
    summarize(api, "cv", json.dumps(SUMMARY))
    started = api.post("/api/skills/summarize")
    assert started.status_code == 200
    assert [(r["skill"], r["args"]) for r in started.json()] == [("oss-picks", "summarize")]
    finished(api, started.json()[0]["id"])
    assert api.post("/api/skills/summarize").json() == []


def test_summarize_an_unknown_skill_is_404(api):
    assert api.post("/api/skills/nope/summarize").status_code == 404


# Skill changes

def turn(client, name, message, answer="Got it."):
    (client.folder / "answer.txt").write_text(answer)
    started = client.post(f"/api/skills/{name}/change", json={"message": message})
    assert started.status_code == 200, started.text
    run = finished(client, started.json()["id"])
    argv = json.loads((client.folder / "argv.json").read_text())
    return run, argv


def test_the_first_turn_starts_a_read_only_session_about_the_skill(api):
    run, argv = turn(api, "cv", "Make the steps shorter please", "You want shorter steps in # CV.")
    assert (run["skill"], run["args"], run["status"]) == ("cv", "change: Make the steps shorter please", "done")
    allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
    assert allowed == ["Read", "Glob", "Grep"]
    assert "--resume" not in argv
    prompt = argv[argv.index("-p") + 1]
    assert ".claude/skills/cv/SKILL.md" in prompt and "Make the steps shorter please" in prompt
    change = api.get("/api/skills/cv/change").json()
    assert change["messages"] == [
        {"role": "user", "text": "Make the steps shorter please"},
        {"role": "claude", "text": "You want shorter steps in # CV."},
    ]
    assert (change["run"]["id"], change["proposal"]) == (run["id"], "")
    assert change["base_hash"] == hashlib.sha256(CV.encode()).hexdigest()
    assert api.get("/api/skills/cv").json()["change"]["messages"] == change["messages"]
    listed = {s["name"]: s["has_change"] for s in api.get("/api/skills").json()["skills"]}
    assert listed == {"cv": True, "oss-picks": False}


def test_later_turns_resume_the_session_and_messages_accumulate(api):
    turn(api, "cv", "Shorter steps", "Which steps?")
    run, argv = turn(api, "cv", "All of them", "Then all of them.")
    assert argv[argv.index("--resume") + 1] == "sess-1"
    assert argv[argv.index("-p") + 1].strip() == "All of them"
    allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
    assert allowed == ["Read", "Glob", "Grep"]
    texts = [m["text"] for m in api.get("/api/skills/cv/change").json()["messages"]]
    assert texts == ["Shorter steps", "Which steps?", "All of them", "Then all of them."]


@pytest.mark.parametrize("message", ["/cv 12", "  /oss-picks", ""])
def test_a_slash_or_empty_message_is_refused(api, message):
    assert api.post("/api/skills/cv/change", json={"message": message}).status_code == 422
    assert api.get("/api/skills/cv/change").status_code == 404


def test_a_turn_while_the_skill_runs_is_409_and_keeps_nothing(api):
    with Session(api.engine) as session:
        session.add(SkillRun(skill="cv", status="running"))
        session.commit()
    assert api.post("/api/skills/cv/change", json={"message": "Shorter"}).status_code == 409
    assert api.get("/api/skills/cv/change").status_code == 404


def test_discard_deletes_the_change_and_leaves_the_file(api):
    turn(api, "cv", "Shorter steps")
    assert api.post("/api/skills/cv/change/discard").status_code == 200
    assert api.get("/api/skills/cv/change").status_code == 404
    assert api.get("/api/skills/cv").json()["change"] is None
    assert (api.folder / ".claude/skills/cv/SKILL.md").read_text() == CV
    assert api.post("/api/skills/cv/change/discard").status_code == 404


def test_after_a_failed_first_turn_the_next_one_starts_the_session_again(api):
    run, _ = turn(api, "cv", "Shorter steps", "")  # no answer: the turn fails, no session id
    assert run["status"] == "failed"
    run, argv = turn(api, "cv", "All of them", "Then all of them.")
    assert "--resume" not in argv
    prompt = argv[argv.index("-p") + 1]
    assert ".claude/skills/cv/SKILL.md" in prompt and "Shorter steps" in prompt and "All of them" in prompt
    _, argv = turn(api, "cv", "Yes")
    assert argv[argv.index("--resume") + 1] == "sess-1"


def test_discard_cancels_a_turn_still_running(api):
    with Session(api.engine) as session:
        running = SkillRun(skill="cv", args="change: Shorter", status="running")
        session.add(running)
        session.flush()
        session.add(SkillChange(skill="cv", base_hash="x", messages=[{"role": "user", "text": "Shorter"}], run_id=running.id))
        session.commit()
        run_id = running.id
    assert api.post("/api/skills/cv/change/discard").status_code == 200
    assert api.get(f"/api/runs/{run_id}").json()["status"] == "cancelled"


def test_a_change_on_an_unknown_skill_is_404(api):
    assert api.post("/api/skills/nope/change", json={"message": "x"}).status_code == 404
    assert api.get("/api/skills/nope/change").status_code == 404


def test_summary_runs_and_change_turns_are_not_the_skills_last_run(api):
    summary = summarize(api, "cv", json.dumps(SUMMARY))
    assert api.get("/api/skills/cv").json()["last_run"] is None
    turn(api, "cv", "Shorter")
    assert api.get("/api/skills/cv").json()["last_run"] is None
    with Session(api.engine) as session:
        session.add(SkillRun(skill="cv", args="12", status="done"))
        session.commit()
    assert api.get("/api/skills").json()["skills"][0]["last_run"]["args"] == "12"
    logged = api.get("/api/runs").json()
    assert [(r["args"], r["internal"]) for r in logged][:3] == [("12", False), ("change: Shorter", True), ("summarize", True)]
    assert summary["internal"] is True


# Write it up and Approve

NEW_CV = "---\nname: cv\ndescription: Choose a CV, shorter.\n---\n\n# CV\nOne step.\n"


def write_up(client, name, answer):
    (client.folder / "answer.txt").write_text(answer)
    started = client.post(f"/api/skills/{name}/change/write-up")
    assert started.status_code == 200, started.text
    run = finished(client, started.json()["id"])
    argv = json.loads((client.folder / "argv.json").read_text())
    return run, argv


def marked(text):
    return f"Here it is.\n{skills.BEGIN}\n{text}{skills.END}\nDone."


def test_a_write_up_with_the_markers_becomes_the_proposal(api):
    turn(api, "cv", "Shorter steps", "One step then.")
    run, argv = write_up(api, "cv", marked(NEW_CV))
    assert run["status"] == "done" and run["args"].startswith("change:") and run["internal"] is True
    assert argv[argv.index("--resume") + 1] == "sess-1"
    allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
    assert allowed == ["Read", "Glob", "Grep"]
    change = api.get("/api/skills/cv/change").json()
    assert change["proposal"] == NEW_CV
    assert [m["text"] for m in change["messages"]] == ["Shorter steps", "One step then."]
    # A later write-up replaces it.
    write_up(api, "cv", marked(CV + "Again.\n"))
    assert api.get("/api/skills/cv/change").json()["proposal"] == CV + "Again.\n"


def test_a_write_up_without_the_markers_stays_in_the_chat(api):
    turn(api, "cv", "Shorter steps", "One step then.")
    write_up(api, "cv", "Which step should stay?")
    change = api.get("/api/skills/cv/change").json()
    assert change["proposal"] == ""
    assert change["messages"][-1] == {"role": "claude", "text": "Which step should stay?"}


def test_back_in_the_chat_a_new_message_clears_the_proposal(api):
    turn(api, "cv", "Shorter steps", "One step then.")
    write_up(api, "cv", marked(NEW_CV))
    turn(api, "cv", "Keep the title", "Kept.")
    assert api.get("/api/skills/cv/change").json()["proposal"] == ""


def test_a_write_up_without_a_change_is_404(api):
    assert api.post("/api/skills/cv/change/write-up").status_code == 404


def proposed(client, proposal):
    turn(client, "cv", "Shorter steps")
    write_up(client, "cv", marked(proposal))


def test_a_write_up_without_the_markers_after_a_proposal_leaves_none(api):
    proposed(api, NEW_CV)
    write_up(api, "cv", "Which step should stay?")
    assert api.get("/api/skills/cv/change").json()["proposal"] == ""


def test_approve_writes_the_file_backs_up_the_old_one_and_summarizes(api):
    proposed(api, NEW_CV)
    (api.folder / ".claude/skills/cv/SKILL.md").chmod(0o644)
    (api.folder / "answer.txt").write_text(json.dumps(SUMMARY))
    approved = api.post("/api/skills/cv/change/approve")
    assert approved.status_code == 200, approved.text
    run = approved.json()["run"]
    assert (run["skill"], run["args"]) == ("cv", "summarize")
    finished(api, run["id"])
    assert (api.folder / ".claude/skills/cv/SKILL.md").read_text() == NEW_CV
    assert (api.folder / ".claude/skills/cv/SKILL.md").stat().st_mode & 0o777 == 0o644
    backups = list((api.folder / "archive/skill-backups/cv").glob("SKILL-*.md"))
    assert len(backups) == 1 and backups[0].read_text() == CV
    assert sorted(p.name for p in (api.folder / ".claude/skills/cv").iterdir()) == ["SKILL.md"]
    assert api.get("/api/skills/cv/change").status_code == 404
    detail = api.get("/api/skills/cv").json()
    assert (detail["text"], detail["summary"], detail["change"]) == (NEW_CV, "Picks a one-page CV.", None)


def nothing_written(client):
    assert (client.folder / ".claude/skills/cv/SKILL.md").read_text() != NEW_CV
    assert not (client.folder / "archive").exists()
    assert client.get("/api/skills/cv/change").status_code == 200


def test_approve_is_409_when_the_file_changed_since_the_change_started(api):
    proposed(api, NEW_CV)
    (api.folder / ".claude/skills/cv/SKILL.md").write_text(CV + "Edited by hand.\n")
    assert api.post("/api/skills/cv/change/approve").status_code == 409
    nothing_written(api)


@pytest.mark.parametrize("proposal", [
    "# CV\nNo frontmatter.\n",
    "---\nname: [cv\n---\n\n# CV\n",
    "---\nname: fit\ndescription: x\n---\n\n# CV\n",
])
def test_approve_is_422_on_a_broken_frontmatter_or_a_wrong_name(api, proposal):
    proposed(api, proposal)
    assert api.post("/api/skills/cv/change/approve").status_code == 422
    nothing_written(api)


def test_approve_without_a_proposal_is_refused(api):
    turn(api, "cv", "Shorter steps")
    assert api.post("/api/skills/cv/change/approve").status_code == 409
    nothing_written(api)
    assert api.post("/api/skills/oss-picks/change/approve").status_code == 404


def test_approve_is_409_while_the_skill_is_running(api):
    proposed(api, NEW_CV)
    with Session(api.engine) as session:
        session.add(SkillRun(skill="cv", args="12", status="running"))
        session.commit()
    assert api.post("/api/skills/cv/change/approve").status_code == 409
    nothing_written(api)


OLD = "SKILL-20261201T090000000000Z.md"
OLDER = "SKILL-20261120T170512123456Z.md"


def backed_up(client):
    """Two earlier versions of cv, as Approve leaves them."""
    folder = client.folder / "archive/skill-backups/cv"
    folder.mkdir(parents=True)
    (folder / OLDER).write_text(PICKS.replace("oss-picks", "cv"))
    (folder / OLD).write_text(NEW_CV)
    return folder


def test_the_detail_lists_backups_newest_first_with_their_times(api):
    backed_up(api)
    assert api.get("/api/skills/cv").json()["backups"] == [
        {"name": OLD, "time": "2026-12-01T09:00:00Z"},
        {"name": OLDER, "time": "2026-11-20T17:05:12Z"},
    ]
    assert api.get("/api/skills/oss-picks").json()["backups"] == []


def test_revert_restores_the_backup_and_backs_up_the_current_file(api):
    folder = backed_up(api)
    reverted = api.post("/api/skills/cv/revert", json={"backup": OLD})
    assert reverted.status_code == 200, reverted.text
    assert (api.folder / ".claude/skills/cv/SKILL.md").read_text() == NEW_CV
    new = [p for p in folder.iterdir() if p.name not in (OLD, OLDER)]
    assert len(new) == 1 and new[0].read_text() == CV
    detail = api.get("/api/skills/cv").json()
    assert detail["backups"][0]["name"] == new[0].name
    assert detail["stale"] is True  # no summary run: the hash changed, that's all
    assert api.get("/api/runs").json() == []


@pytest.mark.parametrize("backup", ["SKILL-20990101T000000000000Z.md", "../../.claude/skills/oss-picks/SKILL.md", "", "SKILL.md"])
def test_revert_to_a_backup_not_in_the_listing_is_404(api, backup):
    backed_up(api)
    assert api.post("/api/skills/cv/revert", json={"backup": backup}).status_code == 404
    assert (api.folder / ".claude/skills/cv/SKILL.md").read_text() == CV


def test_revert_on_an_unknown_skill_is_404(api):
    backed_up(api)
    assert api.post("/api/skills/nope/revert", json={"backup": OLD}).status_code == 404


def test_revert_is_409_with_an_open_change(api):
    backed_up(api)
    turn(api, "cv", "Shorter steps")
    assert api.post("/api/skills/cv/revert", json={"backup": OLD}).status_code == 409
    assert (api.folder / ".claude/skills/cv/SKILL.md").read_text() == CV


def test_revert_is_409_while_the_skill_is_running(api):
    backed_up(api)
    with Session(api.engine) as session:
        session.add(SkillRun(skill="cv", args="12", status="running"))
        session.commit()
    assert api.post("/api/skills/cv/revert", json={"backup": OLD}).status_code == 409
    assert (api.folder / ".claude/skills/cv/SKILL.md").read_text() == CV
