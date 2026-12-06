import re
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app import auth, generate, render
from app.db import get_session
from app.models import CvSection, GeneratedCv, SelectedBullet
from app.render import render_html
from app.profile_parser import parse_text
from app.profile_template import DEFAULT_TEMPLATE
from app.settings import Settings
from app.tables import ProfileSource

PASSWORD = "correct horse battery staple"

JD = """Front-End Developer, Montreal. Build customer-facing React interfaces in
TypeScript, contribute to a shared component library, work with designers on
accessible layouts. Required: 3+ years React and TypeScript."""

PICKED = {
    "title_id": "frontend",
    "sections": [{"project_id": "project-name", "bullet_ids": ["project-name-perf"]}],
}


@pytest.fixture
def client(monkeypatch):
    settings = Settings(secret_key="t", password_hash=auth.hash_password(PASSWORD))
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    auth.reset_gate()

    from app.main import app

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)

    def session_override():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = session_override
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        client.engine = engine
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def save_profile(client, text=DEFAULT_TEMPLATE):
    with Session(client.engine) as session:
        session.add(ProfileSource(text=text))
        session.commit()


def answers(monkeypatch, payload):
    """A finished selection, so the test exercises what is built from it.

    _select asks one small question per project, so faking the model call itself
    would mean answering each of them; these tests are about the page, not the
    asking. test_the_pool_never_contains_a_blocked_bullet covers the asking.
    """
    sent = {}

    def fake(profile, jd_text, provider, forced=None):
        sent["jd_text"] = jd_text
        return payload, ""

    monkeypatch.setattr(generate, "select", fake)
    return sent


def run(client, monkeypatch, payload, **body):
    answers(monkeypatch, payload)
    return client.post("/api/generate", json={"jd_text": JD, **body}).json()


# ---------- the route ----------


def test_it_needs_a_session(client):
    client.post("/api/auth/logout")
    assert client.post("/api/generate", json={"jd_text": JD}).status_code == 401


def test_no_profile_means_nothing_to_select_from(client):
    assert client.post("/api/generate", json={"jd_text": JD}).status_code == 404


def test_a_profile_of_only_blocked_bullets_says_so(client):
    save_profile(
        client,
        "# Identity\nname: N\n\n# Experience\n## Co\n### P\nbullets:\n"
        "  - id: p-one\n    status: blocked\n    text: x\n",
    )
    response = client.post("/api/generate", json={"jd_text": JD})
    assert response.status_code == 422
    assert "blocked" in response.json()["detail"]


# ---------- assembly ----------


def test_the_text_comes_from_the_profile_not_the_model(client, monkeypatch):
    save_profile(client)
    body = run(client, monkeypatch, PICKED)

    profile = parse_text(DEFAULT_TEMPLATE)
    bullet = profile.experience[0].projects[0].bullets[0]
    printed = body["cv"]["sections"][0]["bullets"][0]
    assert printed["text"] == bullet.text
    assert printed["source_id"] == bullet.id and printed["rephrased"] is False
    assert body["cv"]["title"] == next(t.text for t in profile.titles if t.id == "frontend")
    assert body["cv"]["summary"] == next(s.text for s in profile.summaries if s.id == "frontend")


def test_an_unknown_title_falls_back_and_says_so(client, monkeypatch):
    save_profile(client)
    body = run(client, monkeypatch, {**PICKED, "title_id": "ghost"})
    assert body["cv"]["title"]
    assert any("ghost" in flag["message"] for flag in body["flags"])


def test_the_chosen_framing_wins_over_the_model(client, monkeypatch):
    save_profile(client)
    body = run(client, monkeypatch, PICKED, title_variant="fullstack")
    profile = parse_text(DEFAULT_TEMPLATE)
    assert body["cv"]["title"] == next(t.text for t in profile.titles if t.id == "fullstack")


# ---------- the guard ----------


def test_an_id_that_does_not_exist_is_dropped_and_said_so(client, monkeypatch):
    save_profile(client)
    body = run(
        client,
        monkeypatch,
        {"title_id": "frontend", "sections": [{"project_id": "project-name", "bullet_ids": ["invented"]}]},
    )
    # A warning, not a block: it never printed, so the page is safe to export.
    assert any(f["type"] == "warn" and "invented" in f["message"] for f in body["flags"])
    assert not any(f["type"] == "block" and "invented" in f["message"] for f in body["flags"])
    assert body["cv"]["sections"] == []


def test_a_project_that_does_not_exist_is_dropped_and_said_so(client, monkeypatch):
    save_profile(client)
    body = run(
        client,
        monkeypatch,
        {"title_id": "frontend", "sections": [{"project_id": "ghost", "bullet_ids": ["x"]}]},
    )
    assert any(f["type"] == "warn" and "ghost" in f["message"] for f in body["flags"])


def test_a_blocked_bullet_selected_anyway_never_prints(client, monkeypatch):
    save_profile(client)
    body = run(
        client,
        monkeypatch,
        {
            "title_id": "frontend",
            "sections": [
                {"project_id": "project-name", "bullet_ids": ["project-name-migration"]}
            ],
        },
    )
    assert any(f["type"] == "warn" and "refused" in f["message"] for f in body["flags"])
    assert body["cv"]["sections"] == []


def test_the_rules_caps_are_enforced_after_the_answer():
    """A model that ignores "at most 3" must not put four on the page."""
    from app.models import Bullet, Project

    project = Project(id="p", name="P", bullets=[Bullet(id=f"b{i}", text=f"Did {i}.") for i in range(4)])
    chosen = generate._bullets(project, ["b0", "b1", "b2", "b3"], _PROFILE.rules, [])
    assert [b.id for b in chosen] == ["b0", "b1", "b2"]


BANNED = """# Identity
name: N

# Skills
- line: Frontend
  items: [React]

# Experience
## Co
### P
claim_boundary:
  cannot_claim:
    - The deploy
bullets:
  - id: p-one
    text: Spearheaded the rewrite.

# Rules
banned_words:
  - spearheaded
banned_chars:
  - U+2014
"""


def test_a_banned_word_that_reaches_the_page_is_blocked(client, monkeypatch):
    save_profile(client, BANNED)
    body = run(
        client,
        monkeypatch,
        {"title_id": "", "sections": [{"project_id": "p", "bullet_ids": ["p-one"]}]},
    )
    assert any(f["type"] == "block" and "spearheaded" in f["message"] for f in body["flags"])


def test_a_banned_character_is_matched_through_its_codepoint(client, monkeypatch):
    """Rules writes U+2014 so the profile itself contains no em dash."""
    save_profile(client, BANNED.replace("Spearheaded the", "Did the —"))
    body = run(
        client,
        monkeypatch,
        {"title_id": "", "sections": [{"project_id": "p", "bullet_ids": ["p-one"]}]},
    )
    assert any("banned character" in f["message"] for f in body["flags"])


QUALIFIED = """# Identity
name: N

# Experience
## Co
### P
claim_boundary:
  cannot_claim:
    - The deploy
  required_qualifiers:
    - The figure is estimated rather than measured
bullets:
  - id: p-one
    text: Cut load time by 40 percent.
  - id: p-two
    text: Cut load time by an estimated 40 percent.
"""


def test_a_missing_required_qualifier_is_a_warning(client, monkeypatch):
    save_profile(client, QUALIFIED)
    body = run(
        client,
        monkeypatch,
        {"title_id": "", "sections": [{"project_id": "p", "bullet_ids": ["p-one"]}]},
    )
    assert any(f["type"] == "warn" and "qualifier" in f["message"] for f in body["flags"])


def test_the_qualifier_travelling_with_the_claim_clears_it(client, monkeypatch):
    save_profile(client, QUALIFIED)
    body = run(
        client,
        monkeypatch,
        {"title_id": "", "sections": [{"project_id": "p", "bullet_ids": ["p-two"]}]},
    )
    assert not any("qualifier" in f["message"] for f in body["flags"])


# ---------- the skills line ----------


def test_a_gated_skill_stays_off_the_page_without_its_project(client, monkeypatch):
    save_profile(client)
    body = run(client, monkeypatch, PICKED)
    printed = [item for line in body["cv"]["skills_lines"] for item in line["items"]]
    assert "AWS" not in printed
    assert "React" in printed


def test_a_gated_skill_prints_once_its_project_is_selected(client, monkeypatch):
    save_profile(client)
    body = run(
        client,
        monkeypatch,
        {
            "title_id": "frontend",
            "sections": [{"project_id": "side-project", "bullet_ids": ["side-project-infra"]}],
        },
    )
    printed = [item for line in body["cv"]["skills_lines"] for item in line["items"]]
    assert "AWS" in printed


def test_never_standalone_is_dropped_when_it_would_be_alone():
    profile = parse_text(
        "# Identity\nname: N\n\n# Skills\n- line: Frontend\n  items: [RxJS]\n"
        "  never_standalone: [RxJS]\n"
    )
    assert generate._skills(profile, set()) == []


def test_nothing_selected_is_a_block_not_an_empty_page(client, monkeypatch):
    save_profile(client)
    body = run(client, monkeypatch, {"title_id": "frontend", "sections": []})
    assert any(f["type"] == "block" and "no CV" in f["message"] for f in body["flags"])


# ---------- export ----------


def stub_pdf(monkeypatch, pages=1):
    """No browser in the suite."""
    monkeypatch.setattr(generate, "to_pdf", lambda html: (b"%PDF-1.4 " + html[:20].encode(), pages))


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    """By default the page reports itself full, so the fill loop does nothing."""
    monkeypatch.setattr(generate, "measurer", lambda: _measures(lambda html: 1.0))


@contextmanager
def _measures(fn):
    yield fn


def fill_to(monkeypatch, heights):
    """A measurer that walks a scripted list of page heights."""
    seen = iter(heights)
    monkeypatch.setattr(
        generate, "measurer", lambda: _measures(lambda html: next(seen, heights[-1]))
    )


def make_application(client):
    return client.post(
        "/api/applications",
        json={
            "company": "Air Canada",
            "role": "Front End Developer",
            "jd_text": JD,
            "fit_score": 8,
        },
    ).json()["id"]


CV = {
    "title": "Front-End Engineer",
    "summary": "Two sentences.",
    "skills_lines": [{"line": "Frontend", "items": ["React"]}],
    "sections": [
        {
            "project_id": "project-name",
            "project_name": "Project Name",
            "label": "A product",
            "stack": ["React"],
            "bullets": [
                {"id": "project-name-perf", "text": "Built a thing.", "source_id": "project-name-perf", "rephrased": False}
            ],
        }
    ],
}


def test_export_needs_a_row_to_attach_to(client, monkeypatch):
    save_profile(client)
    stub_pdf(monkeypatch)
    response = client.post("/api/export", json={"application_id": 999, "cv": CV})
    assert response.status_code == 404


def test_export_attaches_the_pdf_and_records_what_was_sent(client, monkeypatch):
    save_profile(client)
    stub_pdf(monkeypatch)
    application_id = make_application(client)

    body = client.post("/api/export", json={"application_id": application_id, "cv": CV}).json()
    assert body["page_count"] == 1
    assert body["filename"] == "YourName_AirCanada.pdf"

    row = client.get(f"/api/applications/{application_id}").json()
    assert row["has_pdf"] is True
    assert row["title_variant"] == "Front-End Engineer"
    assert row["summary_text"] == "Two sentences."
    assert row["selected_bullet_ids"] == ["project-name-perf"]
    assert row["selected_bullets"][0]["project_name"] == "Project Name"

    served = client.get(f"/api/applications/{application_id}/pdf")
    assert served.status_code == 200 and served.content.startswith(b"%PDF")


def test_the_record_is_what_was_on_screen_not_what_the_selector_said(client, monkeypatch):
    save_profile(client)
    stub_pdf(monkeypatch)
    application_id = make_application(client)
    trimmed = {**CV, "sections": [{**CV["sections"][0], "bullets": []}]}

    client.post("/api/export", json={"application_id": application_id, "cv": trimmed})
    row = client.get(f"/api/applications/{application_id}").json()
    assert row["selected_bullet_ids"] == []


# ---------- the rendered page ----------


def test_the_html_puts_projects_back_under_their_employer():
    from app.render import render_html
    from app.models import GeneratedCv

    profile = parse_text(DEFAULT_TEMPLATE)
    cv = GeneratedCv.model_validate(
        {
            **CV,
            "sections": [
                CV["sections"][0],
                {
                    "project_id": "side-project",
                    "project_name": "Side Project",
                    "label": "Mine",
                    "stack": ["Next.js"],
                    "bullets": [
                        {"id": "side-project-infra", "text": "Built it.", "source_id": "side-project-infra"}
                    ],
                },
            ],
        }
    )
    html = render_html(profile, cv)
    assert "Company Name" in html and "WORK EXPERIENCE" in html
    assert html.index("Company Name") < html.index("Project Name")
    assert html.index("Side Project") > html.index("PROJECTS")


def test_every_link_on_the_page_is_clickable_and_absolute():
    from app.render import render_html
    from app.models import GeneratedCv

    profile = parse_text(DEFAULT_TEMPLATE)
    plain = dict(CV["sections"][0], project_id="second-project", project_name="Second Project")
    html = render_html(
        profile, GeneratedCv.model_validate({**CV, "sections": [*CV["sections"], plain]})
    )

    # A PDF reader reads a scheme-less href as a file path.
    hrefs = re.findall(r'href="([^"]+)"', html)
    assert hrefs, "the header has links in it, so the page should have anchors"
    assert all(re.match(r"^(https?|mailto|tel):", href) for href in hrefs), hrefs

    assert 'href="mailto:you@example.com"' in html
    assert 'href="https://github.com/you"' in html
    assert "Stack Overflow" in html
    assert '<a href="https://product.example.com">Project Name</a>' in html
    assert '<span class="name">Second Project' in html


def test_certifications_never_reach_the_page():
    from app.render import render_html
    from app.models import GeneratedCv

    profile = parse_text(DEFAULT_TEMPLATE)
    assert profile.certifications, "the fixture should have some to leave out"
    html = render_html(profile, GeneratedCv.model_validate(CV))
    assert "CERTIFICATIONS" not in html
    assert "Certification Name" not in html
    assert "A Course You Are Halfway Through" not in html


def test_the_filename_says_who_and_where_and_nothing_else():
    """Role and date pushed it past eighty characters and told nobody anything."""
    from app.render import filename

    assert filename("Maya Adaeze Okafor", "Air Canada") == "MayaAdaezeOkafor_AirCanada.pdf"
    # Punctuation and spacing in a company name must not reach the filesystem.
    assert filename("Jane Doe", "Shopify Inc.") == "JaneDoe_ShopifyInc.pdf"
    assert filename("Jane Doe", "") == "JaneDoe.pdf"


# ---------- re-export ----------


def test_reexport_rebuilds_the_pdf_without_touching_the_record(client, monkeypatch):
    save_profile(client)
    stub_pdf(monkeypatch)
    application_id = make_application(client)
    client.post("/api/export", json={"application_id": application_id, "cv": CV})
    before = client.get(f"/api/applications/{application_id}").json()

    monkeypatch.setattr(generate, "to_pdf", lambda html: (b"%PDF-1.4 rebuilt", 1))
    assert client.post("/api/reexport", json={"application_id": application_id}).status_code == 200

    assert client.get(f"/api/applications/{application_id}/pdf").content == b"%PDF-1.4 rebuilt"
    after = client.get(f"/api/applications/{application_id}").json()
    for field in ("title_variant", "summary_text", "selected_bullet_ids", "selected_bullets"):
        assert after[field] == before[field], field


def test_reexport_uses_the_text_that_was_sent_not_the_profile_as_it_is_now(client, monkeypatch):
    save_profile(client)
    stub_pdf(monkeypatch)
    application_id = make_application(client)
    edited = {
        **CV,
        "sections": [{**CV["sections"][0], "bullets": [{**CV["sections"][0]["bullets"][0], "text": "What they read."}]}],
    }
    client.post("/api/export", json={"application_id": application_id, "cv": edited})

    printed = {}

    def capture(html):
        printed["html"] = html
        return b"%PDF-1.4 x", 1

    monkeypatch.setattr(generate, "to_pdf", capture)
    client.post("/api/reexport", json={"application_id": application_id})
    assert "What they read." in printed["html"]


def test_reexport_needs_something_to_rebuild(client, monkeypatch):
    save_profile(client)
    application_id = make_application(client)
    response = client.post("/api/reexport", json={"application_id": application_id})
    assert response.status_code == 422 and "nothing to rebuild" in response.json()["detail"]
    assert client.post("/api/reexport", json={"application_id": 999}).status_code == 404


# ---------- the layout ----------


def test_the_fonts_survive_autoescaping():
    """Escaped quotes in format('truetype') make Chromium drop every @font-face."""
    from app.render import render_html
    from app.models import GeneratedCv

    html = render_html(parse_text(DEFAULT_TEMPLATE), GeneratedCv.model_validate(CV))
    assert html.count("@font-face") == 4
    assert "format('truetype')" in html
    assert "&#39;" not in html


def test_a_project_leads_in_with_its_first_bullet_on_the_same_line():
    from app.render import render_html
    from app.models import GeneratedCv

    cv = GeneratedCv.model_validate(
        {
            **CV,
            "sections": [
                {
                    **CV["sections"][0],
                    "bullets": [
                        {"id": "a", "source_id": "a", "text": "First one."},
                        {"id": "b", "source_id": "b", "text": "Second one."},
                    ],
                }
            ],
        }
    )
    html = render_html(parse_text(DEFAULT_TEMPLATE), cv)
    assert "(A product)</span> · First one." in html
    assert "<li>Second one.</li>" in html
    assert "<li>First one.</li>" not in html


def test_an_unnamed_project_prints_bullets_with_no_lead_in():
    """Small client work in the source CV has no bold heading of its own."""
    from app.render import render_html
    from app.models import GeneratedCv

    cv = GeneratedCv.model_validate(
        {**CV, "sections": [{**CV["sections"][0], "named": False}]}
    )
    html = render_html(parse_text(DEFAULT_TEMPLATE), cv)
    assert "Project Name" not in html
    assert "Built a thing." in html


def test_dates_are_printed_for_a_person_not_a_sorter():
    from app.render import _month

    assert _month("2024-11") == "Nov 2024"
    assert _month("2026-6") == "Jun 2026"
    assert _month("present") == "Present"
    # Anything that is not a month passes through rather than being mangled.
    assert _month("2024") == "2024"
    assert _month("") == ""


# ---------- filling the page ----------


def test_a_short_page_is_topped_up_until_it_is_full(client, monkeypatch):
    save_profile(client)
    fill_to(monkeypatch, [0.5, 0.7, 0.9, 0.95])
    body = run(client, monkeypatch, PICKED)

    printed = [b["id"] for s in body["cv"]["sections"] for b in s["bullets"]]
    assert len(printed) > 1, "the selector picked one bullet and the page was half empty"
    assert "project-name-perf" in printed, "what the selector chose stays chosen"
    assert any("fill the page" in f["message"] for f in body["flags"])


def test_a_page_that_is_already_full_is_left_alone(client, monkeypatch):
    save_profile(client)
    fill_to(monkeypatch, [0.97])
    body = run(client, monkeypatch, PICKED)
    assert [b["id"] for s in body["cv"]["sections"] for b in s["bullets"]] == ["project-name-perf"]
    assert not any("fill the page" in f["message"] for f in body["flags"])


def test_a_top_up_that_would_spill_onto_a_second_page_is_taken_back(client, monkeypatch):
    save_profile(client)
    fill_to(monkeypatch, [0.5, 1.6])
    body = run(client, monkeypatch, PICKED)
    assert [b["id"] for s in body["cv"]["sections"] for b in s["bullets"]] == ["project-name-perf"]


def test_a_blocked_bullet_is_never_used_to_fill(client, monkeypatch):
    save_profile(client)
    fill_to(monkeypatch, [0.1] * 20)
    body = run(client, monkeypatch, PICKED)
    printed = [b["id"] for s in body["cv"]["sections"] for b in s["bullets"]]
    # project-name-migration is status: blocked in the shipped template.
    assert "project-name-migration" not in printed


def test_the_caps_still_hold_while_filling(client, monkeypatch):
    save_profile(client)
    fill_to(monkeypatch, [0.1] * 40)
    body = run(client, monkeypatch, PICKED)
    profile = parse_text(DEFAULT_TEMPLATE)
    assert len(body["cv"]["sections"]) <= profile.rules.max_projects
    for section in body["cv"]["sections"]:
        assert len(section["bullets"]) <= profile.rules.max_bullets_per_project


def test_nothing_left_to_add_says_so_rather_than_silently_shipping_short(client, monkeypatch):
    save_profile(client, BANNED.replace("Spearheaded the rewrite.", "Built the rewrite."))
    fill_to(monkeypatch, [0.3] * 10)
    body = run(
        client,
        monkeypatch,
        {"title_id": "", "sections": [{"project_id": "p", "bullet_ids": ["p-one"]}]},
    )
    assert any("nothing unused left to add" in f["message"] for f in body["flags"])


def test_no_browser_does_not_stop_a_cv_being_generated(client, monkeypatch):
    save_profile(client)

    def broken():
        raise RuntimeError("Chromium is not installed")

    monkeypatch.setattr(generate, "measurer", broken)
    body = run(client, monkeypatch, PICKED)
    assert body["cv"]["sections"], "an unmeasurable page is still a page"
    assert any("Could not measure" in f["message"] for f in body["flags"])


# ---------- coverage: what the page backs ----------


_PROFILE = parse_text(DEFAULT_TEMPLATE)


def test_coverage_only_ever_names_a_bullet_that_printed():
    """The provider's coverage is cut to the page: a trim can drop a bullet it counted on."""
    answer = {"coverage": [{"requirement": "React", "bullet_ids": ["kept", "trimmed"]}]}
    result = generate._coverage(answer, _sections(p=["kept"]))
    assert [(c.skill, c.bullet_ids) for c in result] == [("React", ["kept"])]


def _sections(**by_project: list[str]) -> list[CvSection]:
    return [
        CvSection(
            project_id=project,
            project_name=project,
            bullets=[
                SelectedBullet(id=i, text=i, source_id=i) for i in ids
            ],
        )
        for project, ids in by_project.items()
    ]


# ---------- preview ----------


def test_preview_is_the_same_html_the_pdf_prints_from(client):
    save_profile(client)
    html = client.post("/api/preview", json={"cv": CV}).text

    source = client.get("/api/profile/source").json()["text"]
    assert html == render_html(parse_text(source), GeneratedCv.model_validate(CV))


def test_preview_needs_a_profile():
    from app.main import app

    with TestClient(app) as fresh:
        fresh.post("/api/auth/login", json={"password": PASSWORD})
        assert fresh.post("/api/preview", json={"cv": CV}).status_code in (404, 401)


# ---------- labels that name their own links ----------


def test_a_label_naming_its_links_gets_them_hyperlinked():
    """"live on App Store + Play Store" links both phrases, not the project name."""
    from app.models import Link

    links = [
        Link(label="App Store", url="apps.apple.com/ca/app/x/id1"),
        Link(label="Play Store", url="play.google.com/store/apps/details?id=y"),
    ]
    html, used = render._linkify("React Native application, live on App Store + Play Store", links)
    assert used
    assert '<a href="https://apps.apple.com/ca/app/x/id1">App Store</a>' in html
    assert '<a href="https://play.google.com/store/apps/details?id=y">Play Store</a>' in html


def test_a_label_that_names_nothing_leaves_the_links_for_the_name():
    from app.models import Link

    html, used = render._linkify("A tailoring app", [Link(label="Repo", url="github.com/x")])
    assert not used and html == "A tailoring app"


def test_linkify_escapes_the_label_it_did_not_link():
    from app.models import Link

    html, _ = render._linkify("Tools & <toys>", [Link(label="Tools", url="x.com")])
    assert "&amp;" in html and "&lt;toys&gt;" in html


# ---------- when the model answers badly ----------
# Each is a 502 with a sentence, not a traceback.


def test_url_filter_only_passes_safe_schemes():
    assert render._url("github.com/x") == "https://github.com/x"
    assert render._url("mailto:a@b.c") == "mailto:a@b.c"
    assert render._url("javascript:alert(1)").startswith("https://")
    assert render._url("file:///etc/passwd").startswith("https://")


def test_an_unknown_title_falls_back_to_the_declared_default():
    """File order put "mobile" first. The profile says which one is the default."""
    from app.generate import _assemble
    from app.profile_parser import parse_text
    from app.profile_template import DEFAULT_TEMPLATE

    profile = parse_text(DEFAULT_TEMPLATE)
    default = next(t for t in profile.titles if "default" in t.use_when.casefold())

    cv, flags = _assemble(profile, {"title_id": "dedicate", "sections": []}, None)

    assert cv.title == default.text
    assert 'No title called "dedicate"' in flags[0].message


def test_a_selection_that_overruns_the_page_is_trimmed_to_one_page(monkeypatch):
    """
    The fill loop only ever added, because the model came back short. Code picks
    a full slate, so it overruns instead: the first live run printed two pages.
    """
    from app.generate import _assemble
    from app.profile_parser import parse_text
    from app.profile_template import DEFAULT_TEMPLATE

    profile = parse_text(DEFAULT_TEMPLATE)
    everything = {
        "title_id": "frontend",
        "sections": [
            {
                "project_id": p.id,
                "bullet_ids": [b.id for b in p.bullets if b.status != "blocked"],
            }
            for p in profile.all_projects()
            if any(b.status != "blocked" for b in p.bullets)
        ],
    }
    asked = sum(len(s["bullet_ids"]) for s in everything["sections"])
    # Over a page, and under it only once two bullets have gone.
    fill_to(monkeypatch, [1.6, 1.3, 0.95])

    cv, flags = _assemble(profile, everything, None)

    assert any("to keep this to one page" in f.message for f in flags), [
        f.message for f in flags
    ]
    assert sum(len(s.bullets) for s in cv.sections) < asked


def test_a_caveat_about_a_figure_is_silent_when_the_figure_is_not_printed():
    """
    "The 50% figure is estimated" qualifies the bullet carrying 50%, and says
    nothing about a page that does not print it. Every qualifier firing on
    every printed project made the real ones easy to scroll past.
    """
    from app.generate import _about_one_bullet, _check_qualifiers
    from app.models import Bullet, ClaimBoundary, Project

    project = Project(
        id="p",
        name="P",
        bullets=[
            Bullet(id="with-figure", text="Cut repeat calls by an estimated 50%."),
            Bullet(id="plain", text="Built the data layer."),
        ],
        claim_boundary=ClaimBoundary(
            required_qualifiers=[
                "The 50% figure is estimated, not measured",
                "Prototype only, never shipped",
            ]
        ),
    )
    assert _about_one_bullet("The 50% figure is estimated, not measured", project) == "with-figure"
    assert _about_one_bullet("Prototype only, never shipped", project) == ""

    def warnings(printed_id):
        flags = []
        section = CvSection(
            project_id="p",
            project_name="P",
            bullets=[SelectedBullet(id=printed_id, source_id=printed_id, text="x")],
        )
        _check_qualifiers([section], {"p": project}, set(), flags)
        return [f.message for f in flags]

    # The project-wide caveat always fires; the figure one only with its bullet.
    assert len(warnings("plain")) == 1
    assert len(warnings("with-figure")) == 2


def test_one_project_does_not_answer_another_projects_caveat():
    """"Solo build" was answered by "native rebuilds" in a different project."""
    from app.generate import _check_qualifiers
    from app.models import Bullet, ClaimBoundary, Project

    # Named "Clinic", not "Solo": the project's own name is on the page and would answer it.
    solo = Project(
        id="solo",
        name="Clinic",
        bullets=[Bullet(id="s1", text="Designed the schema.")],
        claim_boundary=ClaimBoundary(required_qualifiers=["Solo build, so it proves ownership"]),
    )
    other = Project(id="other", name="Other", bullets=[Bullet(id="o1", text="x")])
    sections = [
        CvSection(
            project_id="solo",
            project_name="Clinic",
            bullets=[SelectedBullet(id="s1", source_id="s1", text="Designed the schema.")],
        ),
        CvSection(
            project_id="other",
            project_name="Other",
            bullets=[
                SelectedBullet(
                    id="o1", source_id="o1", text="Cut 30 minute native rebuilds to 3."
                )
            ],
        ),
    ]
    flags = []
    _check_qualifiers(sections, {"solo": solo, "other": other}, set(), flags)

    assert len(flags) == 1 and "Solo build" in flags[0].message


def test_a_standalone_project_is_already_marked_personal_by_its_heading():
    """It prints under PROJECTS, beside WORK EXPERIENCE. That is what it means."""
    from app.generate import _check_qualifiers
    from app.models import Bullet, ClaimBoundary, Project

    side = Project(
        id="side",
        name="Side",
        bullets=[Bullet(id="b", text="Built it.")],
        claim_boundary=ClaimBoundary(required_qualifiers=["Personal project, single user"]),
    )
    section = CvSection(
        project_id="side",
        project_name="Side",
        bullets=[SelectedBullet(id="b", source_id="b", text="Built it.")],
    )
    under_projects, under_nothing = [], []
    _check_qualifiers([section], {"side": side}, {"project", "personal"}, under_projects)
    _check_qualifiers([section], {"side": side}, set(), under_nothing)

    assert under_projects == [] and len(under_nothing) == 1


def test_only_what_printed_can_stop_an_export():
    """
    A claim the guard caught and dropped is not a claim on the page. Blocking
    the export for one punishes the user for a hallucination already thrown
    away, and leaves them on a clean page they cannot use.
    """
    from app.generate import _assemble
    from app.profile_parser import parse_text
    from app.profile_template import DEFAULT_TEMPLATE

    profile = parse_text(DEFAULT_TEMPLATE)
    real = next(
        b for p in profile.all_projects() for b in p.bullets if b.status != "blocked"
    )
    owner = next(p for p in profile.all_projects() if real in p.bullets)

    cv, flags = _assemble(
        profile,
        {
            "title_id": "frontend",
            "sections": [{"project_id": owner.id, "bullet_ids": [real.id, f"{real.id}#React"]}],
        },
        None,
    )

    assert [f.type for f in flags if "#React" in f.message] == ["warn"]
    assert not [f for f in flags if f.type == "block"]
    assert cv.sections and all(b.id != f"{real.id}#React" for b in cv.sections[0].bullets)


def test_a_banned_word_still_stops_the_export():
    """That one is on the page, which is the whole difference."""
    from app.generate import _check_banned
    from app.models import Rules

    flags = []
    _check_banned(Rules(banned_words=["synergy"]), "we drove synergy", flags)
    assert [f.type for f in flags] == ["block"]


def test_generating_records_the_selection_without_an_export(client, monkeypatch):
    """
    The bullets were written to the row only when the PDF rendered, so an email
    could not be written for a posting you apply to in a text box — and the
    email flow silently required exporting first.
    """
    from sqlmodel import Session

    from app.tables import Application

    save_profile(client)
    answers(monkeypatch, PICKED)
    row_id = make_application(client)

    client.post(
        "/api/generate",
        json={"jd_text": JD, "parsed_jd": {}, "application_id": row_id},
    )

    with Session(client.engine) as session:
        saved = session.get(Application, row_id)
        assert saved.selected_bullets, "nothing to write an email from"
        assert saved.summary_text and saved.pdf is None  # selected, not sent


def test_generating_without_a_row_still_works(client, monkeypatch):
    """The fit screen generates before anything is saved."""
    save_profile(client)
    answers(monkeypatch, PICKED)
    body = client.post("/api/generate", json={"jd_text": JD, "parsed_jd": {}}).json()
    assert body["cv"]["sections"]


def test_a_skills_row_with_only_with_needs_a_project_of_that_kind_on_the_page():
    from app.models import SkillLine

    profile = parse_text(DEFAULT_TEMPLATE)
    profile.skills = [SkillLine(line="Infra", items=["Docker"], only_with=["infra"])]
    infra = next(p for p in profile.all_projects() if "infra" in p.tags)
    web = next(p for p in profile.all_projects() if "infra" not in p.tags)
    assert generate._skills(profile, {web.id}) == []
    assert [row.line for row in generate._skills(profile, {infra.id})] == ["Infra"]


def test_a_bullet_id_returned_twice_prints_once():
    project = _PROFILE.all_projects()[0]
    bullet = project.bullets[0]
    flags: list = []
    chosen = generate._bullets(project, [bullet.id, bullet.id], _PROFILE.rules, flags)
    assert [b.id for b in chosen] == [bullet.id] and flags == []


def test_bullets_print_in_the_order_written_not_the_order_picked():
    from app.models import Bullet, Project

    project = Project(id="p", name="P", bullets=[Bullet(id="lead", text="Built a tool."), Bullet(id="how", text="Built it on X.")])
    assert [b.id for b in generate._bullets(project, ["how", "lead"], _PROFILE.rules, [])] == ["lead", "how"]

