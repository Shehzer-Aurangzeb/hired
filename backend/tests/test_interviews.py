"""Interviews: GET/PATCH /api/interviews through the test client, cli.py
interview, sheet, story and platform, mail linking and the Today prep row, on
processes seeded the way the tracker import left them before the cutover
(docs/adr/0008). "Today" is 2026-12-18."""

import io
import sys
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import auth, cli, db, mail, today
from app.tables import AnswerSheet, AskedQuestion, Application, InterviewPlatform, InterviewProcess, Mail, Story
from test_gmail import PASSWORD, make_client

DAY = date(2026, 12, 18)

# (company, role, stage text, next text, closed on, closed reason, the linked application's role)
PROCESSES = [
    ("G Voyages", "", "HireVue DONE 2026-12-06, PASSED. Invited 2026-12-16 to a 1 hour Google Meet interview",
     "Interviews are early January.", None, None, "Intermediate Mobile Developer"),
    ("Emberly", "Applied via Wellfound Oct 5",
     "Pre-interview forms + 3 h technical test DONE Oct 2026. Invited 2026-12-15 to a live 15-min technical interview",
     "Confirmation email sent to dorian@emberly.com 2026-12-16, asked for Mon Dec 21 only.", None, None, None),
    ("Canopy Circle", "Website Lead (volunteer, remote, 2-5 h/week, 4 months)",
     "Live call DONE 2026-12-08, contract received 2026-12-13", "Onboarding starts January 2027.", None, None, None),
    ("Carvio", "", "REJECTED 2026-12-04 after the recruiter screen", "Closed.",
     date(2026, 12, 4), "rejected after the recruiter screen", "Full-Stack Software Engineer"),
    ("Pivot Operations", "", "REJECTED 2026-12-08 after the Spark Hire recorded video (done 2026-12-02)", "Closed.",
     date(2026, 12, 8), "rejected after the Spark Hire recorded video", "Full Stack Developer (Pivot)"),
    ("Flintwood Group", "Full-Stack Developer (contract)",
     "LoanLane take-home submitted 2026-11-28 (repo github.com/Shehzer-Aurangzeb/LoanLane)",
     "Interview walking through the build.", None, None, None),
]
SHEETS = {"g voyages": "gvoyages-answers.md", "canopy circle": "canopy-circle-answers.md",
          "carvio": "carvio-answers.md", "pivot operations": "pivot-operations-answers.md"}
STORIES = [('Intro: "Tell me about yourself"', "- Two years full stack at a small studio."),
           ("Clinic management system (pride, architecture, data safety)", "- Built it end to end."),
           ("Soft answers from G Voyages (HireVue, 2026-12)", "- Favourite app: Duolingo (learning French).")]
PLATFORMS = [("Spark Hire", "First used: Pivot Operations, Software Engineer, 2026-12."),
             ("Test Partnership", "First used: an earlier application."),
             ("Live recruiter screen on Zoom", "First used: Carvio, 2026-12-03."),
             ("HireVue", "First used: G Voyages, Intermediate Mobile Developer (React Native), invite 2026-12-04.")]
PIVOT_Q1 = "Your current situation, and what are you looking for in a next role?"
PIVOT_Q2 = "The biggest shift in how you work or think as an engineer (1.5 min)"


def applications(engine) -> None:
    """Saved applications for three of the six companies; Pivot twice, the newer one is linked."""
    with Session(engine) as session:
        for company, role, made in (("Pivot", "Old Pivot role", datetime(2026, 11, 1)),
                                    ("Pivot", "Full Stack Developer (Pivot)", datetime(2026, 11, 20)),
                                    ("G Voyages", "Intermediate Mobile Developer", datetime(2026, 11, 2)),
                                    ("Carvio Inc.", "Full-Stack Software Engineer", datetime(2026, 11, 3))):
            session.add(Application(company=company, role=role, jd_text="", fit_score=7, fit_reasoning="",
                                    status="interview", created_at=made))
        session.commit()


def seed(engine) -> None:
    """The six processes, four answer sheets, the stories, the platforms and
    Pivot's two imported (not logged) questions."""
    from app.interviews import key

    with Session(engine) as session:
        apps = {a.role: a.id for a in session.exec(select(Application))}
        ids = {}
        for company, role, stage, next_text, closed_on, reason, app_role in PROCESSES:
            row = InterviewProcess(key=key(company), company=company, role=app_role or role, stage_text=stage,
                                   next_text=next_text, closed_on=closed_on, closed_reason=reason,
                                   application_id=apps.get(app_role))
            session.add(row)
            session.flush()
            ids[row.key] = row.id
        for k, file in SHEETS.items():
            session.add(AnswerSheet(process_id=ids[k], file=file, text=f"# {k.title()} interview, answers\n"))
        for i, (title, body) in enumerate(STORIES):
            session.add(Story(key=key(title), title=title, body=body, position=i))
        for i, (name, body) in enumerate(PLATFORMS):
            session.add(InterviewPlatform(key=key(name), name=name, body=body, position=i))
        for q in (PIVOT_Q1, PIVOT_Q2):
            session.add(AskedQuestion(process_id=ids["pivot operations"], question=q, answer="An answer.",
                                      asked_on=date(2026, 12, 3)))
        session.commit()


def app_id(engine, role: str) -> int:
    with Session(engine) as session:
        return session.exec(select(Application).where(Application.role == role)).one().id


# Route seam


@pytest.fixture
def api(monkeypatch):
    app, engine = make_client(monkeypatch)
    monkeypatch.setattr(today, "local_day", lambda: DAY)
    applications(engine)
    seed(engine)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        client.engine = engine
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def set_process(engine, key: str, **fields) -> int:
    with Session(engine) as session:
        row = session.exec(select(InterviewProcess).where(InterviewProcess.key == key)).one()
        for name, value in fields.items():
            setattr(row, name, value)
        session.add(row)
        session.commit()
        return row.id


def test_interviews_needs_sign_in(monkeypatch):
    app, _ = make_client(monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/interviews").status_code == 401
    app.dependency_overrides.clear()


def test_interviews_lists_active_and_closed(api):
    set_process(api.engine, "emberly", stages=["Forms", "3 h test", "Live technical", "Offer"], current=2,
                next_date=DAY + timedelta(days=3))
    set_process(api.engine, "g voyages", next_label="time pending")
    body = api.get("/api/interviews").json()
    assert body["counts"] == {"active": 4, "volunteer": 1, "closed_this_month": 2}
    assert [(p["company"], p["stage"], p["chip"], p["hot"]) for p in body["active"]] == [
        ("Emberly", "Live technical", "in 3 days", False),
        ("Canopy Circle", "Live call DONE 2026-12-08, contract received 2026-12-13", "not booked", False),
        ("Flintwood Group",
         "LoanLane take-home submitted 2026-11-28 (repo github.com/Shehzer-Aurangzeb/LoanLane)", "not booked", False),
        ("G Voyages", body["active"][3]["stage"], "time pending", False),
    ]
    assert [(p["company"], p["closed_reason"]) for p in body["closed"]] == [
        ("Pivot Operations", "rejected after the Spark Hire recorded video"),
        ("Carvio", "rejected after the recruiter screen"),
    ]
    assert set(body) == {"counts", "active", "closed"}  # no import status after the cutover


@pytest.mark.parametrize("days, chip, hot", [(0, "today", True), (1, "tomorrow", True), (2, "in 2 days", True),
                                             (5, "in 5 days", False), (6, "in 6 days", False), (17, "Jan 4", False)])
def test_the_countdown_chip(api, days, chip, hot):
    set_process(api.engine, "canopy circle", next_date=DAY + timedelta(days=days))
    card = next(p for p in api.get("/api/interviews").json()["active"] if p["company"] == "Canopy Circle")
    assert (card["chip"], card["hot"]) == (chip, hot)


def test_interview_detail(api):
    pid = set_process(api.engine, "emberly", stages=["Forms", "Live technical"], current=1)
    body = api.get(f"/api/interviews/{pid}").json()
    assert body["company"] == "Emberly" and body["stages"] == ["Forms", "Live technical"] and body["current"] == 1
    assert body["next_text"].startswith("Confirmation email sent to dorian@emberly.com")
    assert (body["next_date"], body["next_label"], body["chip"]) == (None, "not booked", "not booked")
    assert (body["prep"], body["asked"], body["sheet"], body["mail"]) == ([], [], False, [])
    assert api.get("/api/interviews/9999").status_code == 404


def test_sheet_stories_and_platforms_routes(api):
    pid = set_process(api.engine, "g voyages")
    assert api.get(f"/api/interviews/{pid}").json()["sheet"] is True
    sheet = api.get(f"/api/interviews/{pid}/sheet").json()
    assert sheet["file"] == "gvoyages-answers.md"
    assert sheet["text"].startswith("# G Voyages interview, answers\n")
    emberly = set_process(api.engine, "emberly")
    assert api.get(f"/api/interviews/{emberly}/sheet").status_code == 404
    stories = api.get("/api/interviews/stories").json()
    assert [s["title"] for s in stories] == ['Intro: "Tell me about yourself"',
                                             "Clinic management system (pride, architecture, data safety)",
                                             "Soft answers from G Voyages (HireVue, 2026-12)"]
    assert stories[2]["body"] == "- Favourite app: Duolingo (learning French)."
    platforms = api.get("/api/interviews/platforms").json()
    assert [p["name"] for p in platforms] == ["Spark Hire", "Test Partnership", "Live recruiter screen on Zoom",
                                              "HireVue"]
    assert platforms[3]["body"].startswith("First used: G Voyages")


# Edit: PATCH and the prep tick


def test_patch_sets_stages_current_date_and_prep(api):
    pid = set_process(api.engine, "emberly")
    body = api.patch(f"/api/interviews/{pid}", json={
        "stages": ["Forms", "3 h test", "Live technical", "Offer"], "current": 2, "next_date": "2026-12-21",
        "prep": [{"text": "Company brief"}, {"text": "Walk through the redis export"}]}).json()
    assert (body["stages"], body["current"], body["stage"]) == (
        ["Forms", "3 h test", "Live technical", "Offer"], 2, "Live technical")
    assert (body["next_date"], body["chip"], body["hot"]) == ("2026-12-21", "in 3 days", False)
    assert [p["text"] for p in body["prep"]] == ["Company brief", "Walk through the redis export"]


def test_patch_keeps_prep_by_id_adds_new_and_removes_missing(api):
    pid = set_process(api.engine, "emberly")
    first = api.patch(f"/api/interviews/{pid}", json={"prep": [{"text": "A"}, {"text": "B"}]}).json()["prep"]
    a, b = first
    api.put(f"/api/interviews/{pid}/prep/{a['id']}", json={"done": True})
    body = api.patch(f"/api/interviews/{pid}", json={
        "prep": [{"text": "C"}, {"id": a["id"], "text": "A, renamed"}]}).json()
    assert [(p["text"], p["done"]) for p in body["prep"]] == [("C", False), ("A, renamed", True)]
    assert body["prep"][1]["id"] == a["id"] and b["id"] not in [p["id"] for p in body["prep"]]


def test_patch_a_label_clears_the_date(api):
    pid = set_process(api.engine, "emberly", next_date=DAY + timedelta(days=1))
    body = api.patch(f"/api/interviews/{pid}", json={"next_label": "time pending"}).json()
    assert (body["next_date"], body["next_label"], body["chip"]) == (None, "time pending", "time pending")


@pytest.mark.parametrize("patch", [
    {"stages": ["Forms", "Offer"], "current": 2},
    {"current": 0},  # no stages yet
    {"current": -1, "stages": ["Forms"]},
    {"next_label": "soon"},
    {"stages": ["Forms", " "]},
    {"prep": [{"text": ""}]},
    {"prep": [{"id": 9999, "text": "Not this process's"}]},
])
def test_patch_refuses_a_bad_edit_and_changes_nothing(api, patch):
    pid = set_process(api.engine, "emberly")
    before = api.get(f"/api/interviews/{pid}").json()
    assert api.patch(f"/api/interviews/{pid}", json=patch).status_code == 422
    assert api.get(f"/api/interviews/{pid}").json() == before


def test_patch_refuses_a_prep_item_listed_twice(api):
    pid = set_process(api.engine, "emberly")
    item = api.patch(f"/api/interviews/{pid}", json={"prep": [{"text": "Rehearse"}]}).json()["prep"][0]
    twice = [{"id": item["id"], "text": "A"}, {"id": item["id"], "text": "B"}]
    assert api.patch(f"/api/interviews/{pid}", json={"prep": twice}).status_code == 422
    assert api.get(f"/api/interviews/{pid}").json()["prep"] == [item]


def test_shrinking_the_stages_below_the_current_one_is_refused(api):
    pid = set_process(api.engine, "emberly", stages=["Forms", "Test", "Live"], current=2)
    assert api.patch(f"/api/interviews/{pid}", json={"stages": ["Forms"]}).status_code == 422


def test_patch_unknown_process_is_404(api):
    assert api.patch("/api/interviews/9999", json={"stages": []}).status_code == 404


def test_a_prep_tick_persists(api):
    pid = set_process(api.engine, "emberly")
    item = api.patch(f"/api/interviews/{pid}", json={"prep": [{"text": "A"}]}).json()["prep"][0]
    assert api.put(f"/api/interviews/{pid}/prep/{item['id']}", json={"done": True}).status_code == 200
    assert api.get(f"/api/interviews/{pid}").json()["prep"][0]["done"] is True
    api.put(f"/api/interviews/{pid}/prep/{item['id']}", json={"done": False})
    assert api.get(f"/api/interviews/{pid}").json()["prep"][0]["done"] is False
    other = set_process(api.engine, "g voyages")
    assert api.put(f"/api/interviews/{other}/prep/{item['id']}", json={"done": True}).status_code == 404


def test_a_past_date_shows_plain_and_not_hot(api):
    set_process(api.engine, "canopy circle", next_date=DAY - timedelta(days=3))
    card = next(p for p in api.get("/api/interviews").json()["active"] if p["company"] == "Canopy Circle")
    assert (card["chip"], card["hot"]) == ("Dec 15", False)


# CLI seam: cli.main on the api's database, then GET /api/interviews/{id}


@pytest.fixture
def cli_api(api, monkeypatch):
    monkeypatch.setattr(db, "engine", api.engine)
    return api


def run_cli(capsys, *argv) -> tuple[int, str]:
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


def test_cli_interview_set_stages_current_and_date(cli_api, capsys):
    pid = set_process(cli_api.engine, "emberly")
    code, _ = run_cli(capsys, "interview", "set", "Emberly", "--stages", "Forms|Test|Live", "--current", "2",
                      "--date", "2026-12-21")
    assert code == 0
    body = cli_api.get(f"/api/interviews/{pid}").json()
    # --current is 1-based, as the stages read: 2 is "Test".
    assert (body["stages"], body["current"], body["stage"], body["next_date"]) == (
        ["Forms", "Test", "Live"], 1, "Test", "2026-12-21")
    assert run_cli(capsys, "interview", "set", "emberly", "--pending")[0] == 0
    assert cli_api.get(f"/api/interviews/{pid}").json()["chip"] == "time pending"
    assert run_cli(capsys, "interview", "set", "Emberly", "--not-booked")[0] == 0
    assert cli_api.get(f"/api/interviews/{pid}").json()["chip"] == "not booked"


def test_cli_interview_prep_add_done_undo_remove(cli_api, capsys):
    pid = set_process(cli_api.engine, "emberly")
    assert run_cli(capsys, "interview", "prep", "Emberly", "add", "Company brief")[0] == 0
    assert run_cli(capsys, "interview", "prep", "Emberly", "add", "Redis export")[0] == 0
    assert run_cli(capsys, "interview", "prep", "Emberly", "done", "2")[0] == 0

    def prep():
        return [(p["text"], p["done"]) for p in cli_api.get(f"/api/interviews/{pid}").json()["prep"]]

    assert prep() == [("Company brief", False), ("Redis export", True)]
    assert run_cli(capsys, "interview", "prep", "Emberly", "undo", "2")[0] == 0
    assert run_cli(capsys, "interview", "prep", "Emberly", "remove", "1")[0] == 0
    assert prep() == [("Redis export", False)]


@pytest.mark.parametrize("argv, reason", [
    (("interview", "set", "Nowhere Inc", "--pending"), "No interview process Nowhere Inc"),
    (("interview", "prep", "Nowhere Inc", "add", "X"), "No interview process Nowhere Inc"),
    (("interview", "set", "Emberly", "--stages", "A|B", "--current", "3"), "isn't one of the 2 stages"),
    (("interview", "set", "Emberly"), "needs at least one of"),
    (("interview", "prep", "Emberly", "done", "4"), "No prep item 4"),
    (("interview", "prep", "Emberly", "done", "x"), "a number"),
])
def test_cli_interview_refusals_exit_1_with_the_reason(cli_api, capsys, argv, reason):
    pid = set_process(cli_api.engine, "emberly")
    before = cli_api.get(f"/api/interviews/{pid}").json()
    code, out = run_cli(capsys, *argv)
    assert code == 1 and reason in out
    assert cli_api.get(f"/api/interviews/{pid}").json() == before


# Asked questions: POST /api/interviews/{id}/asked and cli.py interview asked

def test_post_asked_saves_each_new_line_once(api):
    pid = set_process(api.engine, "emberly")
    body = api.post(f"/api/interviews/{pid}/asked",
                    json={"text": "  Why Emberly?\n\nWhy Emberly?  \nWalk me through the export", "asked_on": "2026-12-10"})
    assert body.status_code == 200
    assert [(q["question"], q["asked_on"]) for q in body.json()["asked"]] == [
        ("Why Emberly?", "2026-12-10"), ("Walk me through the export", "2026-12-10")]
    again = api.post(f"/api/interviews/{pid}/asked", json={"text": "Why Emberly?\nSalary?", "asked_on": "2026-12-12"})
    assert [(q["question"], q["asked_on"]) for q in again.json()["asked"]] == [
        ("Salary?", "2026-12-12"), ("Why Emberly?", "2026-12-10"), ("Walk me through the export", "2026-12-10")]


def test_post_asked_with_only_blank_lines_is_refused(api):
    pid = set_process(api.engine, "emberly")
    assert api.post(f"/api/interviews/{pid}/asked", json={"text": " \n\n", "asked_on": "2026-12-10"}).status_code == 422
    assert api.post("/api/interviews/9999/asked", json={"text": "Why?", "asked_on": "2026-12-10"}).status_code == 404


def test_cli_interview_asked_logs_a_question(cli_api, capsys):
    pid = set_process(cli_api.engine, "emberly")
    code, _ = run_cli(capsys, "interview", "asked", "Emberly", "Why Emberly?", "--answer", "The product.",
                      "--on", "2026-12-11")
    assert code == 0
    assert run_cli(capsys, "interview", "asked", "emberly", "Salary?")[0] == 0  # --on defaults to today
    assert run_cli(capsys, "interview", "asked", "Emberly", "Why Emberly?")[0] == 0  # already there: nothing added
    assert [(q["question"], q["answer"], q["asked_on"]) for q in cli_api.get(f"/api/interviews/{pid}").json()["asked"]] == [
        ("Salary?", "", "2026-12-18"), ("Why Emberly?", "The product.", "2026-12-11")]


def test_cli_interview_asked_unknown_company_exits_1(cli_api, capsys):
    code, out = run_cli(capsys, "interview", "asked", "Nowhere Inc", "Why?")
    assert code == 1 and "No interview process Nowhere Inc" in out


# CLI seam, feature 16: interview add, set --stage-text/--next-text/--close/--reopen, list and show.


def test_cli_interview_add_creates_a_process_the_page_lists(cli_api, capsys):
    app = app_id(cli_api.engine, "Old Pivot role")
    code, _ = run_cli(capsys, "interview", "add", "Acme Corp.", "--role", "Backend Developer", "--application", str(app))
    assert code == 0
    card = next(c for c in cli_api.get("/api/interviews").json()["active"] if c["company"] == "Acme Corp.")
    assert card["role"] == "Backend Developer" and card["closed_reason"] is None
    assert cli_api.get(f"/api/interviews/{card['id']}").json()["application_id"] == app
    # Keyed on the company: the same company again is the same, open, process.
    code, out = run_cli(capsys, "interview", "add", "acme corp", "--role", "Other")
    assert code == 1 and "Acme Corp. already has an open interview process" in out
    # One application, one process: mail links by application.
    code, out = run_cli(capsys, "interview", "add", "Beta", "--role", "Engineer", "--application", str(app))
    assert code == 1 and f"Application {app} already belongs to Acme Corp." in out
    assert "Beta" not in [c["company"] for c in cli_api.get("/api/interviews").json()["active"]]


@pytest.mark.parametrize("argv, reason", [
    (("interview", "add", "Emberly", "--role", "Engineer"), "Emberly already has an open interview process"),
    (("interview", "add", "Acme", "--role", "Engineer", "--application", "9999"), "No application 9999"),
    (("interview", "add", "Acme", "--role", " "), "--role can't be empty"),
    (("interview", "set", "Emberly", "--reopen"), "Emberly isn't closed"),
    (("interview", "set", "Carvio", "--close", "withdrew"), "Carvio is already closed"),
    (("interview", "set", "Emberly", "--close", " "), "The reason can't be empty"),
    (("interview", "set", "Emberly", "--stage-text", " "), "--stage-text can't be empty"),
    (("interview", "set", "Emberly", "--next-text", " "), "--next-text can't be empty"),
    (("interview", "set", "Emberly"), "interview set needs at least one of"),
    (("interview", "set", "Nowhere Inc", "--close", "filled"), "No interview process Nowhere Inc"),
    (("interview", "add", "()", "--role", "Engineer"), "The company can't be empty"),
])
def test_cli_interview_add_and_set_refusals_change_nothing(cli_api, capsys, argv, reason):
    def everything():
        listed = cli_api.get("/api/interviews").json()
        cards = listed["active"] + listed["closed"]
        return cards, [cli_api.get(f"/api/interviews/{c['id']}").json() for c in cards]

    before = everything()
    code = cli.main(list(argv))
    out = capsys.readouterr()
    assert (code, out.out) == (1, "") and reason in out.err
    assert everything() == before


def test_cli_interview_add_reopens_a_closed_process_keeping_its_sheet_and_questions(cli_api, capsys):
    pid = process_id(cli_api.engine, "pivot operations")
    assert cli_api.get(f"/api/interviews/{pid}").json()["closed_reason"] is not None
    code, _ = run_cli(capsys, "interview", "add", "Pivot Operations", "--role", "Senior Developer")
    assert code == 0
    body = cli_api.get(f"/api/interviews/{pid}").json()
    assert (body["role"], body["closed_reason"], body["closed_on"], body["sheet"], len(body["asked"])) == (
        "Senior Developer", None, None, True, 2)
    # The closing stage and next text go with the close: the active card doesn't read "REJECTED ...".
    assert (body["stage_text"], body["next_text"]) == ("", "")
    card = next(c for c in cli_api.get("/api/interviews").json()["active"] if c["id"] == pid)
    assert "REJECTED" not in card["stage"]


def test_cli_interview_set_stage_and_next_text(cli_api, capsys):
    pid = process_id(cli_api.engine, "emberly")
    code, _ = run_cli(capsys, "interview", "set", "Emberly", "--stage-text", "Live interview booked",
                      "--next-text", "Mon Dec 21, 9 AM EST")
    assert code == 0
    body = cli_api.get(f"/api/interviews/{pid}").json()
    assert (body["stage_text"], body["next_text"], body["stage"]) == (
        "Live interview booked", "Mon Dec 21, 9 AM EST", "Live interview booked")


def test_cli_interview_close_stamps_today_and_reopen_clears_it(cli_api, capsys):
    pid = process_id(cli_api.engine, "emberly")
    assert run_cli(capsys, "interview", "set", "Emberly", "--close", "role filled")[0] == 0
    closed = next(c for c in cli_api.get("/api/interviews").json()["closed"] if c["id"] == pid)
    assert (closed["closed_reason"], closed["closed_on"]) == ("role filled", DAY.isoformat())
    assert run_cli(capsys, "interview", "set", "Emberly", "--reopen", "--stage-text", "Back in")[0] == 0
    body = cli_api.get(f"/api/interviews/{pid}").json()
    assert (body["closed_reason"], body["closed_on"], body["stage_text"], body["next_text"]) == (
        None, None, "Back in", "")


def test_cli_interview_list(cli_api, capsys):
    code, out = run_cli(capsys, "interview", "list")
    assert code == 0
    lines = {line.split("\t")[1]: line.split("\t") for line in out.splitlines()}
    assert len(lines) == 6
    carvio = lines["Carvio"]
    assert carvio[0] == str(process_id(cli_api.engine, "carvio"))
    assert carvio[2] == "Full-Stack Software Engineer"
    assert carvio[3] == "REJECTED 2026-12-04 after the recruiter screen"
    assert carvio[5] == "2026-12-04 rejected after the recruiter screen"
    assert lines["Emberly"][5] == "-"  # open


def test_cli_interview_show(cli_api, capsys):
    run_cli(capsys, "interview", "set", "Emberly", "--stages", "Forms|Test|Live", "--current", "2", "--date", "2026-12-21")
    run_cli(capsys, "interview", "prep", "Emberly", "add", "Company brief")
    run_cli(capsys, "interview", "prep", "Emberly", "done", "1")
    run_cli(capsys, "interview", "asked", "Emberly", "Why Emberly?", "--answer", "The product.", "--on", "2026-12-11")
    code, out = run_cli(capsys, "interview", "show", "emberly")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].split("\t")[:2] == [str(process_id(cli_api.engine, "emberly")), "Emberly"]
    assert lines[1:] == ["Next: 2026-12-21", "Stages:", "1. Forms", "2. Test (current)", "3. Live",
                         "Prep:", "1. [x] Company brief",
                         "Asked:", "2026-12-11\tWhy Emberly?\tThe product."]


def test_cli_interview_show_unknown_company_exits_1(cli_api, capsys):
    code, out = run_cli(capsys, "interview", "show", "Nowhere Inc")
    assert code == 1 and "No interview process Nowhere Inc" in out


# CLI seam (feature 16, ticket 02): sheet, story and platform, read back through the API.


def write_cli(capsys, monkeypatch, *argv, stdin: str = "") -> tuple[int, str]:
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    return run_cli(capsys, *argv)


def test_cli_sheet_write_replaces_the_sheet_and_show_prints_it(cli_api, capsys, monkeypatch):
    pid = process_id(cli_api.engine, "pivot operations")
    old = cli_api.get(f"/api/interviews/{pid}/sheet").json()
    sheet = "# Pivot answers\n\n## Why Pivot?\n\nThe ops tooling.\n"
    assert write_cli(capsys, monkeypatch, "sheet", "write", "Pivot Operations", stdin=sheet)[0] == 0
    assert cli_api.get(f"/api/interviews/{pid}/sheet").json() == {"file": old["file"], "text": sheet}
    assert run_cli(capsys, "sheet", "show", "pivot operations") == (0, sheet)  # exact, so show then write round-trips


def test_cli_sheet_write_gives_a_process_with_no_sheet_one(cli_api, capsys, monkeypatch):
    pid = process_id(cli_api.engine, "emberly")
    assert cli_api.get(f"/api/interviews/{pid}/sheet").status_code == 404
    assert write_cli(capsys, monkeypatch, "sheet", "write", "Emberly", stdin="## Why Emberly?\n")[0] == 0
    assert cli_api.get(f"/api/interviews/{pid}/sheet").json() == {"file": "emberly-answers.md", "text": "## Why Emberly?\n"}
    assert cli_api.get(f"/api/interviews/{pid}").json()["sheet"] is True


def test_cli_story_set_replaces_by_title_and_adds_a_new_one_last(cli_api, capsys, monkeypatch):
    before = cli_api.get("/api/interviews/stories").json()
    assert write_cli(capsys, monkeypatch, "story", "set", "clinic management system", stdin="New body.\n")[0] == 0
    assert write_cli(capsys, monkeypatch, "story", "set", "Conflict with a lead", stdin="What happened.")[0] == 0
    after = cli_api.get("/api/interviews/stories").json()
    assert [s["title"] for s in after] == [*(s["title"] for s in before), "Conflict with a lead"]
    assert after[1]["body"] == "New body."  # trimmed, as a section is stored
    assert after[-1]["body"] == "What happened."
    code, out = run_cli(capsys, "story", "list")
    assert code == 0 and out.splitlines()[-1] == f"{len(after)}\tConflict with a lead"
    assert run_cli(capsys, "story", "show", "Conflict with a lead") == (0, "What happened.\n")


def test_cli_platform_set_replaces_by_name_and_adds_a_new_one_last(cli_api, capsys, monkeypatch):
    before = cli_api.get("/api/interviews/platforms").json()
    assert write_cli(capsys, monkeypatch, "platform", "set", "spark hire", stdin="Three questions.")[0] == 0
    assert write_cli(capsys, monkeypatch, "platform", "set", "Codility (async)", stdin="Two tasks, 90 minutes.")[0] == 0
    after = cli_api.get("/api/interviews/platforms").json()
    assert [p["name"] for p in after] == [*(p["name"] for p in before), "Codility"]
    assert next(p["body"] for p in after if p["name"] == "Spark Hire") == "Three questions."
    code, out = run_cli(capsys, "platform", "list")
    assert code == 0 and out.splitlines()[-1] == f"{len(after)}\tCodility"
    assert run_cli(capsys, "platform", "show", "codility") == (0, "Two tasks, 90 minutes.\n")


@pytest.mark.parametrize("argv, stdin, reason", [
    (("sheet", "write", "Pivot Operations"), "", "Nothing on stdin"),
    (("sheet", "write", "Emberly"), " \n", "Nothing on stdin"),
    (("sheet", "write", "Nowhere Inc"), "## A\n", "No interview process Nowhere Inc"),
    (("sheet", "show", "Nowhere Inc"), "", "No interview process Nowhere Inc"),
    (("sheet", "show", "Emberly"), "", "Emberly has no answer sheet yet"),
    (("story", "set", "Clinic management system"), "", "Nothing on stdin"),
    (("story", "set", " "), "Body", "The title can't be empty"),
    (("story", "show", "Nothing like it"), "", "No story Nothing like it"),
    (("platform", "set", "Spark Hire"), "\n", "Nothing on stdin"),
    (("platform", "show", "Nothing like it"), "", "No platform Nothing like it"),
])
def test_cli_sheet_story_platform_refusals_change_nothing(cli_api, capsys, monkeypatch, argv, stdin, reason):
    def everything():
        cards = cli_api.get("/api/interviews").json()
        return (cli_api.get("/api/interviews/stories").json(), cli_api.get("/api/interviews/platforms").json(),
                [cli_api.get(f"/api/interviews/{c['id']}/sheet").json() for c in cards["active"] + cards["closed"]])

    before = everything()
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = cli.main(list(argv))
    out = capsys.readouterr()
    assert (code, out.out) == (1, "") and reason in out.err
    assert everything() == before


# Mail seam (ticket 05): mail.sort_all links interview and rejection mail to its process.


GVOYAGES_INVITE = dict(gmail_id="m-ga", thread_id="t-ga", from_name="Jordan Pell",
                          from_address="jordan.pell@gvoyages.example", subject="G Voyages: next interview",
                          body="We'd like to invite you to an interview with the team.",
                          received=datetime(2026, 12, 16, 15, 0))
# The real one: no application, and nothing the rules place, so its kind comes from the model.
EMBERLY_INVITE = dict(gmail_id="m-emberly", thread_id="t-emberly", from_name="Dorian", from_address="dorian@emberly.example",
                    subject="Re: Shehzar and Emberly", body="A live 15 minute technical interview.",
                    received=datetime(2026, 12, 15, 12, 0), kind="interview", sorted_by="model")


def add_mail(engine, *mails: dict) -> None:
    with Session(engine) as session:
        for m in mails:
            session.add(Mail(**m))
        session.commit()
        mail.sort_all(session)


def process_of(engine, gmail_id: str) -> int | None:
    with Session(engine) as session:
        return session.exec(select(Mail.process_id).where(Mail.gmail_id == gmail_id)).one()


def process_id(engine, key: str) -> int:
    with Session(engine) as session:
        return session.exec(select(InterviewProcess.id).where(InterviewProcess.key == key)).one()


def test_interview_mail_gets_its_process_through_its_application(api):
    add_mail(api.engine, GVOYAGES_INVITE)
    assert process_of(api.engine, "m-ga") == process_id(api.engine, "g voyages")


def test_interview_mail_with_no_application_gets_its_process_by_company_name(api):
    add_mail(api.engine, EMBERLY_INVITE)
    assert process_of(api.engine, "m-emberly") == process_id(api.engine, "emberly")


def test_mail_of_other_kinds_gets_no_process(api):
    add_mail(api.engine, {**GVOYAGES_INVITE, "gmail_id": "m-ga-applied", "thread_id": "t-ga-applied",
                          "subject": "Thanks for applying to G Voyages", "body": "We received your application."},
             {**EMBERLY_INVITE, "kind": "other"})
    assert process_of(api.engine, "m-ga-applied") is None
    assert process_of(api.engine, "m-emberly") is None


def test_interview_detail_lists_its_mail_newest_first(api):
    add_mail(api.engine, EMBERLY_INVITE,
             {**EMBERLY_INVITE, "gmail_id": "m-emberly-2", "from_name": "", "subject": "Emberly: your slot",
              "received": datetime(2026, 12, 17, 9, 0)})
    body = api.get(f"/api/interviews/{process_id(api.engine, 'emberly')}").json()
    assert [(m["subject"], m["from"], m["received"], m["thread_id"]) for m in body["mail"]] == [
        ("Emberly: your slot", "dorian@emberly.example", "2026-12-17T09:00:00+00:00", "t-emberly"),
        ("Re: Shehzar and Emberly", "Dorian", "2026-12-15T12:00:00+00:00", "t-emberly"),
    ]
    assert all(set(m) == {"id", "subject", "from", "received", "thread_id"} for m in body["mail"])


def test_changing_a_mail_kind_by_hand_links_or_unlinks_its_process(api):
    add_mail(api.engine, EMBERLY_INVITE)
    with Session(api.engine) as session:
        mail_id = session.exec(select(Mail.id).where(Mail.gmail_id == "m-emberly")).one()
    assert api.patch(f"/api/mail/{mail_id}", json={"kind": "other"}).status_code == 200
    assert process_of(api.engine, "m-emberly") is None
    assert api.patch(f"/api/mail/{mail_id}", json={"kind": "rejection"}).status_code == 200
    assert process_of(api.engine, "m-emberly") == process_id(api.engine, "emberly")


# Today seam: today.queue(session, day) and /api/nav/counts


def queue(engine, day: date = DAY) -> dict:
    with Session(engine) as session:
        return today.queue(session, day)


def prep_rows(body: dict) -> list[dict]:
    return [r for g in body["groups"] for r in g["rows"] if r["source"] == "interviews"]


def emberly(api, days: int = 3, prep: tuple[bool, ...] = (False, False)) -> int:
    """Emberly at Live technical, dated `days` out, with prep items done or not."""
    pid = set_process(api.engine, "emberly")
    items = api.patch(f"/api/interviews/{pid}", json={
        "stages": ["Forms", "3 h test", "Live technical", "Offer"], "current": 2,
        "next_date": (DAY + timedelta(days=days)).isoformat(),
        "prep": [{"text": f"Item {i}"} for i in range(len(prep))]}).json()["prep"]
    for item, done in zip(items, prep):
        if done:
            api.put(f"/api/interviews/{pid}/prep/{item['id']}", json={"done": True})
    return pid


def test_an_interview_3_days_out_with_prep_left_gives_a_prep_row_in_today(api):
    pid = emberly(api)
    [row] = prep_rows(queue(api.engine))
    assert {k: row[k] for k in ("key", "kind", "title", "context", "minutes", "group", "hot", "action")} == {
        "key": f"interview:{pid}:2026-12-21", "kind": "Prep", "title": "Prep for Emberly: Live technical",
        "context": "Mon Dec 21 · 2 prep items left", "minutes": 30, "group": "today", "hot": False,
        "action": {"type": "open", "route": "/interviews", "query": {"p": str(pid)}, "label": "Open"},
    }


def test_the_prep_row_is_hot_in_now_at_2_days(api):
    emberly(api, days=2, prep=(True, False))
    [row] = prep_rows(queue(api.engine))
    assert (row["group"], row["hot"], row["minutes"], row["context"]) == ("now", True, 15, "Sun Dec 20 · 1 prep item left")


@pytest.mark.parametrize("days, prep, closed", [
    (3, (True, True), False),  # all prep done
    (3, (), False),  # no prep at all
    (-1, (False,), False),  # date past
    (7, (False,), False),  # 7 days out
    (3, (False,), True),  # closed
])
def test_no_prep_row(api, days, prep, closed):
    emberly(api, days=days, prep=prep)
    if closed:
        set_process(api.engine, "emberly", closed_reason="rejected")
    body = queue(api.engine)
    assert prep_rows(body) == []
    if days < 0 or days >= 7 or closed:
        assert [w for w in body["week"] if w["what"] == "Emberly"] == []


def test_no_prep_row_without_a_date(api):
    pid = emberly(api)
    api.patch(f"/api/interviews/{pid}", json={"next_label": "time pending"})
    assert prep_rows(queue(api.engine)) == []


def test_dismissing_then_moving_the_date_brings_a_new_row(api):
    pid = emberly(api)
    api.put("/api/today/marks", json={"key": f"interview:{pid}:2026-12-21", "state": "dismissed"})
    assert prep_rows(queue(api.engine)) == []
    api.patch(f"/api/interviews/{pid}", json={"next_date": "2026-12-22"})
    assert [r["key"] for r in prep_rows(queue(api.engine))] == [f"interview:{pid}:2026-12-22"]


def test_week_lists_the_interview(api):
    emberly(api, prep=(True,))  # in the week even with no prep left
    assert [w for w in queue(api.engine)["week"] if w["what"] == "Emberly"] == [
        {"date": date(2026, 12, 21), "dow": "MON", "day": 21, "what": "Emberly", "note": "Live technical"},
    ]


def test_the_interviews_badge_counts_open_prep_rows_and_is_hot_if_one_is(api):
    pid = emberly(api)
    assert api.get("/api/nav/counts").json()["interviews"] == {"count": 1, "hot": False}
    api.patch(f"/api/interviews/{pid}", json={"next_date": "2026-12-20"})
    assert api.get("/api/nav/counts").json()["interviews"] == {"count": 1, "hot": True}
    api.put("/api/today/marks", json={"key": f"interview:{pid}:2026-12-20", "state": "done"})
    assert api.get("/api/nav/counts").json()["interviews"] == {"count": 0, "hot": False}
