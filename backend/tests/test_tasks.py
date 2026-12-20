from pathlib import Path
"""The checks every provider's answer must pass before anything is saved."""

import json
import subprocess

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app import auth, providers, tasks
from app.db import get_session
from app.profile_parser import parse_text
from app.profile_template import DEFAULT_TEMPLATE
from app.settings import Settings
from app.tables import Application, ProfileSource

PASSWORD = "correct horse battery staple"
SOURCE = DEFAULT_TEMPLATE
LINES = SOURCE.split("\n")
PROFILE = parse_text(SOURCE)
JD = "Front-End Developer. Build React interfaces in TypeScript. Required: 3+ years React. " * 2


class Scripted(providers.Provider):
    """Answers from a script, one reply per call, and keeps the prompts."""

    name, label = "scripted", "Scripted"

    def __init__(self, *replies, small=False):
        super().__init__("scripted-1")
        self.replies, self.prompts, self.small = list(replies), [], small

    def run(self, prompt, schema, read_dir=None):
        self.prompts.append(prompt)
        return self.replies.pop(0)


def quote() -> tuple[int, str]:
    """A real line of the template and a quote from it."""
    index = next(i for i, line in enumerate(LINES) if "text:" in line and len(line) > 40)
    return index + 1, LINES[index].split("text:", 1)[1].strip(" '\"")[:30]


def fit_answer(**over) -> dict:
    line, said = quote()
    return {
        "company": "Acme", "role": "Front-End Developer", "score": 7, "summary": "Good fit.",
        "met": [{"requirement": "React", "required": True, "line": line, "evidence": said}],
        "gaps": [{"requirement": "Kubernetes", "required": False}],
        **over,
    }


# ---------- fit ----------


def test_a_quote_on_its_cited_line_passes():
    line, _ = quote()
    assert tasks.check_fit(fit_answer(), SOURCE).met[0].line == line


def test_a_true_quote_on_the_wrong_line_is_corrected_not_refused():
    line, _ = quote()
    answer = fit_answer()
    answer["met"][0]["line"] = 1
    assert tasks.check_fit(answer, SOURCE).met[0].line == line


def test_an_invented_quote_is_refused():
    answer = fit_answer()
    answer["met"][0]["evidence"] = "Led a team of forty at NASA"
    with pytest.raises(tasks.Invalid, match="not in the profile"):
        tasks.check_fit(answer, SOURCE)


POSTING = "Senior React role. To apply, send your CV to jobs@acme.io with the subject React. Questions? hi@acme.io"


def test_an_email_application_quoting_the_posting_passes():
    answer = fit_answer(apply_method="email", apply_email="jobs@acme.io",
                        apply_quote="To apply, send your CV to jobs@acme.io with the subject React.")
    assert tasks.check_fit(answer, SOURCE, POSTING).apply_email == "jobs@acme.io"


def test_an_email_application_with_an_invented_quote_is_refused():
    answer = fit_answer(apply_method="email", apply_email="jobs@acme.io", apply_quote="Email jobs@acme.io to apply.")
    with pytest.raises(tasks.Invalid, match="not in the posting"):
        tasks.check_fit(answer, SOURCE, POSTING)


def test_an_address_missing_from_its_quote_is_refused():
    answer = fit_answer(apply_method="email", apply_email="hr@acme.io",
                        apply_quote="To apply, send your CV to jobs@acme.io with the subject React.")
    with pytest.raises(tasks.Invalid, match="must appear"):
        tasks.check_fit(answer, SOURCE, POSTING)


def test_a_link_application_drops_any_address():
    answer = fit_answer(apply_method="link", apply_email="hi@acme.io", apply_quote="Questions? hi@acme.io")
    checked = tasks.check_fit(answer, SOURCE, POSTING)
    assert (checked.apply_email, checked.apply_quote) == ("", "")


def test_a_requirement_both_met_and_missing_is_refused():
    with pytest.raises(tasks.Invalid, match="both met and a gap"):
        tasks.check_fit(fit_answer(gaps=[{"requirement": "react", "required": True}]), SOURCE)


def test_a_score_out_of_range_is_refused():
    with pytest.raises(Exception):
        tasks.check_fit(fit_answer(score=11), SOURCE)


def test_a_bad_answer_is_asked_for_once_more_with_the_reason():
    bad = fit_answer(met=[{"requirement": "React", "required": True, "line": 1, "evidence": "invented words"}])
    provider = Scripted(bad, fit_answer())
    answer, notice = tasks.run(provider, "ask", tasks.FIT_SCHEMA, lambda raw: tasks.check_fit(raw, SOURCE))
    assert answer.score == 7
    assert "REJECTED" in provider.prompts[1] and "invented words" in provider.prompts[1]
    assert "asked for again" in notice


def test_two_bad_answers_are_an_error():
    bad = fit_answer(score=0)
    with pytest.raises(HTTPException) as caught:
        tasks.run(Scripted(bad, bad), "ask", tasks.FIT_SCHEMA, lambda raw: tasks.check_fit(raw, SOURCE))
    assert caught.value.status_code == 502


def test_prose_instead_of_json_counts_as_a_bad_answer():
    class Prose(Scripted):
        def run(self, prompt, schema, read_dir=None):
            self.prompts.append(prompt)
            raise providers.Unreadable("not JSON")

    provider = Prose()
    with pytest.raises(HTTPException):
        tasks.run(provider, "ask", {}, lambda raw: raw)
    assert len(provider.prompts) == 2


def test_a_small_model_reads_only_the_projects_it_picked():
    parts = [c for c in tasks.chunks(LINES) if c.level == 3]
    assert len(parts) >= 2, "the template needs two projects for this test"
    chosen, other = parts[0], parts[1]
    provider = Scripted({"ids": [chosen.id]}, small=True)

    ask, _ = tasks.fit_prompt(provider, SOURCE, JD)

    assert f"L{chosen.start + 1}: {LINES[chosen.start]}" in ask
    assert f"L{other.start + 1}: {LINES[other.start]}" not in ask
    assert tasks.prompt("fit") in ask


def test_a_large_model_reads_the_whole_profile():
    ask, _ = tasks.fit_prompt(Scripted(), SOURCE, JD)
    assert f"L{len(LINES)}: " in ask


# ---------- cv ----------


def cv_answer(**over) -> dict:
    project = next(p for p in PROFILE.all_projects() if any(b.status != "blocked" for b in p.bullets))
    bullet = next(b for b in project.bullets if b.status != "blocked")
    return {
        "title_id": PROFILE.titles[0].id,
        "sections": [{"project_id": project.id, "bullet_ids": [bullet.id]}],
        "skills": [PROFILE.skills[0].items[0]],
        "coverage": [{"requirement": "React", "bullet_ids": [bullet.id]}],
        **over,
    }


def test_a_valid_selection_passes():
    assert tasks.check_cv(cv_answer(), PROFILE).sections


@pytest.mark.parametrize(
    "change, reason",
    [
        ({"title_id": "astronaut"}, "title_id"),
        ({"sections": []}, "empty"),
        ({"sections": [{"project_id": "nope", "bullet_ids": ["x"]}]}, "does not exist"),
        ({"skills": ["Quantum Basket Weaving"]}, "not in the skills rows"),
        ({"coverage": [{"requirement": "React", "bullet_ids": ["unchosen"]}]}, "not chosen"),
    ],
)
def test_a_selection_that_breaks_a_rule_is_refused(change, reason):
    with pytest.raises(tasks.Invalid, match=reason):
        tasks.check_cv(cv_answer(**change), PROFILE)


def test_a_bullet_from_another_project_is_refused():
    projects = [p for p in PROFILE.all_projects() if p.bullets]
    answer = cv_answer(sections=[{"project_id": projects[0].id, "bullet_ids": [projects[1].bullets[0].id]}])
    with pytest.raises(tasks.Invalid, match="is not in project"):
        tasks.check_cv(answer, PROFILE)


def test_a_blocked_bullet_is_refused():
    blocked = next(
        ((p, b) for p in PROFILE.all_projects() for b in p.bullets if b.status == "blocked"), None
    )
    if blocked is None:
        pytest.skip("the template has no blocked bullet")
    project, bullet = blocked
    with pytest.raises(tasks.Invalid, match="blocked"):
        tasks.check_cv(cv_answer(sections=[{"project_id": project.id, "bullet_ids": [bullet.id]}]), PROFILE)


# ---------- profile ----------


def test_a_profile_edit_needs_evidence_and_an_exact_unique_match():
    line = next(line for line in LINES if "text:" in line)
    edit = {"section": "x", "old": line, "new": line, "evidence": []}
    with pytest.raises(tasks.Invalid, match="no evidence"):
        tasks.check_profile({"summary": "s", "edits": [edit]}, SOURCE)
    edit = {"section": "x", "old": "words that are not there", "new": "y", "evidence": ["a.ts:1"]}
    with pytest.raises(tasks.Invalid, match="appears 0 times"):
        tasks.check_profile({"summary": "s", "edits": [edit]}, SOURCE)


def test_a_profile_edit_that_breaks_the_format_is_refused():
    edit = {"section": "x", "old": "# Identity", "new": "# Identty", "evidence": ["a.ts:1"]}
    with pytest.raises(tasks.Invalid, match="no longer parses"):
        tasks.check_profile({"summary": "s", "edits": [edit]}, SOURCE)


# ---------- Claude Code ----------


def test_claude_code_runs_with_no_tools_and_reads_structured_output(monkeypatch, tmp_path):
    binary = tmp_path / "claude"
    binary.write_text("")
    monkeypatch.setattr(providers, "get_settings", lambda: Settings(secret_key="t", claude_path=str(binary)))
    seen = {}

    def fake(command, **kwargs):
        seen["command"], seen["input"] = command, kwargs["input"]
        out = {"is_error": False, "result": "", "structured_output": {"ok": True}}
        return subprocess.CompletedProcess(command, 0, json.dumps(out), "")

    monkeypatch.setattr(providers.subprocess, "run", fake)
    assert providers.ClaudeCode("claude-sonnet-5-5").run("hello", {"type": "object"}) == {"ok": True}
    command = seen["command"]
    assert command[command.index("--tools") + 1] == ""
    assert command[command.index("--model") + 1] == "claude-sonnet-5-5"
    assert seen["input"] == "hello"


def test_claude_code_says_when_its_login_has_expired(monkeypatch, tmp_path):
    binary = tmp_path / "claude"
    binary.write_text("")
    monkeypatch.setattr(providers, "get_settings", lambda: Settings(secret_key="t", claude_path=str(binary)))
    out = {"is_error": True, "result": "Failed to authenticate. OAuth access token has expired."}
    monkeypatch.setattr(
        providers.subprocess, "run",
        lambda command, **kw: subprocess.CompletedProcess(command, 0, json.dumps(out), ""),
    )
    with pytest.raises(HTTPException) as caught:
        providers.ClaudeCode().run("hello", {})
    assert "/login" in caught.value.detail and "OAuth" not in caught.value.detail


@pytest.mark.parametrize("said, hint", [
    ("API Error: 429 usage limit reached", "allowance"),
    ("There's an issue with the selected model (claude-fable-5-2). It may not exist or you may not have access to it.", "cannot use Fable 5.2"),
    ("API Error: 529 Overloaded", "busy"),
    ("something new", "It said: something new"),
])
def test_claude_code_errors_say_what_to_do(said, hint):
    assert hint in providers.ClaudeCode("claude-fable-5-2").plain(said)


def test_claude_code_missing_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(providers, "get_settings", lambda: Settings(secret_key="t", claude_path="/nope/claude"))
    with pytest.raises(HTTPException) as caught:
        providers.ClaudeCode().run("hello", {})
    assert caught.value.status_code == 503


# ---------- the routes ----------


@pytest.fixture
def client(monkeypatch):
    settings = Settings(secret_key="t", password_hash=auth.hash_password(PASSWORD))
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    auth.reset_gate()
    from app.main import app

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)

    def session_override():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = session_override
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        with Session(engine) as session:
            session.add(ProfileSource(text=SOURCE))
            session.commit()
        client.engine = engine
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def test_the_fit_route_returns_the_checked_answer_and_who_made_it(client, monkeypatch):
    monkeypatch.setattr(providers, "current", lambda session: Scripted(fit_answer()))
    body = client.post("/api/fit", json={"jd_text": JD}).json()
    assert body["fit"]["score"] == 7 and body["fit"]["gaps"] == ["Kubernetes"]
    assert body["answer"]["met"][0]["requirement"] == "React"
    assert (body["provider"], body["model"]) == ("scripted", "scripted-1")
    assert body["parsed_jd"]["required_skills"][0]["name"] == "React"


def test_a_fit_that_fails_twice_saves_nothing(client, monkeypatch):
    bad = fit_answer(score=99)
    monkeypatch.setattr(providers, "current", lambda session: Scripted(bad, bad))
    response = client.post("/api/fit", json={"jd_text": JD})
    assert response.status_code == 502
    with Session(client.engine) as session:
        assert session.query(Application).count() == 0


def test_the_provider_setting_is_saved_and_checked(client, monkeypatch):
    monkeypatch.setattr(providers, "local_models", lambda: ["granite3.3:8b"])
    assert client.put("/api/settings/provider", json={"provider": "gpt"}).status_code == 422
    assert client.put("/api/settings/provider", json={"provider": "ollama", "model": "missing:1b"}).status_code == 422
    assert client.put("/api/settings/provider", json={"provider": "claude_code", "model": "gpt-5"}).status_code == 422
    saved = client.put("/api/settings/provider", json={"provider": "claude_code", "model": "claude-sonnet-5-5"}).json()
    assert (saved["provider"], saved["model"]) == ("claude_code", "claude-sonnet-5-5")
    assert client.get("/api/settings/provider").json()["provider"] == "claude_code"


def test_the_profile_task_needs_a_provider_that_reads_files(client, monkeypatch, tmp_path):
    monkeypatch.setattr(providers, "current", lambda session: Scripted())
    response = client.post("/api/profile/propose", json={"source": str(tmp_path)})
    assert response.status_code == 422 and "cannot read a folder" in response.json()["detail"]


def test_the_profile_task_proposes_without_saving(client, monkeypatch, tmp_path):
    line = next(line for line in LINES if line.startswith("name:"))
    edit = {"section": "Identity", "old": line, "new": line + " Jr", "evidence": ["README.md:1"]}
    reader = Scripted({"summary": "Renamed.", "edits": [edit]})
    reader.reads_files = True
    monkeypatch.setattr(providers, "current", lambda session: reader)
    body = client.post("/api/profile/propose", json={"source": str(tmp_path)}).json()
    assert any(d["op"] == "+" and "Jr" in d["text"] for d in body["diff"])
    assert client.get("/api/profile/source").json()["text"] == SOURCE


def test_the_connection_test_tries_the_choice_on_screen_not_the_saved_one(client, monkeypatch):
    """An unsaved Claude Code choice once came back "Connected: granite3.3:8b"."""
    monkeypatch.setattr(providers, "local_models", lambda: ["granite3.3:8b"])
    client.put("/api/settings/provider", json={"provider": "ollama", "model": "granite3.3:8b"})
    tried = []
    monkeypatch.setattr(
        providers.ClaudeCode, "run", lambda self, *a, **k: tried.append(self.model) or {"ok": True}
    )
    body = client.post("/api/settings/provider/test", json={"provider": "claude_code", "model": "claude-opus-5-5"}).json()
    assert (body["provider"], body["model"], tried) == ("claude_code", "claude-opus-5-5", ["claude-opus-5-5"])
    assert client.get("/api/settings/provider").json()["provider"] == "ollama", "testing saves nothing"


def test_an_outdated_claude_says_to_update(monkeypatch):
    monkeypatch.setattr(providers, "claude_binary", lambda: "/old/claude")
    said = "Claude Code 2.1.109 does not support this model; version 2.1.280 or newer is required. Run 'claude update'"
    assert "claude update" in providers.ClaudeCode("claude-opus-5-5").plain(said)


def _fake_claude(folder, version):
    folder.mkdir(parents=True)
    binary = folder / "claude"
    binary.write_text(f"#!/bin/sh\necho '{version} (Claude Code)'\n")
    binary.chmod(0o755)
    return str(binary)


def test_the_newest_claude_on_path_wins(monkeypatch, tmp_path):
    _fake_claude(tmp_path / "old", "2.1.109")
    new = _fake_claude(tmp_path / "new", "2.1.319")
    monkeypatch.setenv("PATH", f"{tmp_path / 'old'}:{tmp_path / 'new'}")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(providers, "INSTALL_DIRS", ())
    monkeypatch.setattr(providers, "_found", None)
    assert providers._newest_claude() == new


def test_claude_under_another_nvm_node_is_found(monkeypatch, tmp_path):
    # Hired started while nvm had a Node version active that has no claude.
    home = tmp_path / "home"
    (home / ".nvm/versions/node/v24.0.0/bin").mkdir(parents=True)
    installed = _fake_claude(home / ".nvm/versions/node/v22.21.1/bin", "2.1.319")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(providers, "INSTALL_DIRS", (".nvm/versions/node/*/bin",))
    monkeypatch.setattr(providers, "_found", None)
    assert providers._newest_claude() == installed


def test_a_miss_is_not_remembered(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(providers, "INSTALL_DIRS", ())
    monkeypatch.setattr(providers, "_found", None)
    monkeypatch.setattr(providers.get_settings(), "claude_path", "")
    with pytest.raises(HTTPException) as missing:
        providers.claude_binary()
    assert missing.value.status_code == 503 and "No restart needed" in missing.value.detail
    installed = _fake_claude(tmp_path / "bin", "2.1.319")
    assert providers.claude_binary() == installed


def test_a_revision_carries_the_notes_and_the_last_proposal(client, monkeypatch, tmp_path):
    line = next(line for line in LINES if line.startswith("name:"))
    edit = {"section": "Identity", "old": line, "new": line + " Jr", "evidence": ["README.md:1"]}
    reader = Scripted({"summary": "Renamed.", "edits": [edit]})
    reader.reads_files = True
    monkeypatch.setattr(providers, "current", lambda session: reader)
    last = {"summary": "First go.", "edits": []}
    client.post("/api/profile/propose", json={
        "source": str(tmp_path), "notes": ["existing project, new payments work", "drop the CI edit"], "last": last,
    })
    sent = reader.prompts[0]
    assert "existing project, new payments work" in sent and "drop the CI edit" in sent
    assert "YOUR LAST PROPOSAL" in sent and "First go." in sent


@pytest.mark.parametrize("link", ["https://github.com/owner", "https://github.com/owner/repo/tree/main", "https://gitlab.com/a/b"])
def test_only_a_repository_link_is_accepted(client, monkeypatch, link):
    reader = Scripted()
    reader.reads_files = True
    monkeypatch.setattr(providers, "current", lambda session: reader)
    response = client.post("/api/profile/propose", json={"source": link})
    assert response.status_code == 422 and not reader.prompts


def test_a_github_repository_is_read_from_a_temporary_copy(client, monkeypatch):
    from app import main

    cloned = []

    def fake_git(command, **kw):
        cloned.append(command)
        Path(command[-1]).mkdir(parents=True)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(main.subprocess, "run", fake_git)
    line = next(line for line in LINES if line.startswith("name:"))
    edit = {"section": "Identity", "old": line, "new": line + " Jr", "evidence": ["README.md:1"]}
    reader = Scripted({"summary": "Renamed.", "edits": [edit]})
    reader.reads_files = True
    monkeypatch.setattr(providers, "current", lambda session: reader)
    response = client.post("/api/profile/propose", json={"source": "https://github.com/owner/repo.git"})
    assert response.status_code == 200
    assert cloned[0][-2] == "https://github.com/owner/repo.git"
    assert not Path(cloned[0][-1]).exists()  # deleted after reading
