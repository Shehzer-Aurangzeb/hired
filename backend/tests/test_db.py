import pytest
from sqlalchemy import MetaData, inspect
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine, select

from app import db
from app.tables import Application, OssProject, ProfileSource, Seen


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def make_application(**overrides) -> Application:
    fields = {
        "company": "Air Canada",
        "role": "Front End Developer",
        "jd_text": "We are looking for...",
        "jd_parsed": {"required_skills": [{"name": "React", "importance": 3}]},
        "fit_score": 8,
        "fit_reasoning": "Strong React overlap.",
        "gaps": ["Kubernetes"],
        "selected_bullet_ids": ["ledgerline-frontend-scratch"],
        "selected_bullets": [{"id": "ledgerline-frontend-scratch", "text": "Built..."}],
        "pdf": b"%PDF-1.4 not really",
        "filename": "Maya_AirCanada.pdf",
        "title_variant": "frontend",
        "summary_text": "Front-end engineer...",
    }
    return Application(**{**fields, **overrides})


def test_json_columns_round_trip(session: Session):
    session.add(make_application())
    session.commit()

    saved = session.exec(select(Application)).one()
    assert saved.gaps == ["Kubernetes"]
    assert saved.jd_parsed["required_skills"][0]["importance"] == 3
    assert saved.selected_bullets[0]["id"] == "ledgerline-frontend-scratch"
    assert saved.pdf == b"%PDF-1.4 not really"
    assert saved.status == "saved"
    assert saved.applied_at is None


def test_status_is_constrained(session: Session):
    session.add(make_application(status="ghosted"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_a_kept_posting_needs_no_cv(session: Session):
    session.add(make_application(pdf=None, filename=None, title_variant=None, summary_text=None))
    session.commit()

    saved = session.exec(select(Application)).one()
    assert saved.pdf is None and saved.filename is None
    assert saved.selected_bullet_ids == ["ledgerline-frontend-scratch"]


def test_profile_source_keeps_every_version(session: Session):
    session.add(ProfileSource(text="# Identity\nname: Test"))
    session.add(ProfileSource(text="# Identity\nname: Someone Else"))
    session.commit()

    rows = session.exec(select(ProfileSource).order_by(ProfileSource.id)).all()
    assert [r.text.splitlines()[1] for r in rows] == ["name: Test", "name: Someone Else"]


def test_a_version_id_is_never_reused(session: Session):
    """SQLite reuses a deleted rowid unless the table uses AUTOINCREMENT."""
    for n in range(3):
        session.add(ProfileSource(text=f"# Identity\nname: v{n}"))
    session.commit()
    top = session.exec(select(ProfileSource).order_by(ProfileSource.id.desc())).first()
    freed = top.id
    session.delete(top)
    session.commit()

    session.add(ProfileSource(text="# Identity\nname: after the delete"))
    session.commit()
    fresh = session.exec(select(ProfileSource).order_by(ProfileSource.id.desc())).first()
    assert fresh.id > freed


# ---------- demo mode ----------


def test_demo_mode_refuses_a_real_database(monkeypatch):
    """
    Seeding invented applications over real ones cannot be undone, so the check
    lives in settings rather than only in the launcher, which can be bypassed.
    """
    from app.settings import get_settings

    monkeypatch.setenv("HIRED_DEMO", "1")
    monkeypatch.setenv("HIRED_DATABASE_URL", "sqlite:///./hired.db")
    monkeypatch.setenv("HIRED_SECRET_KEY", "t")
    get_settings.cache_clear()
    try:
        with pytest.raises(SystemExit) as exit:
            get_settings()
        assert "cannot touch real data" in str(exit.value)
    finally:
        get_settings.cache_clear()


def test_demo_mode_allows_memory(monkeypatch):
    from app.settings import get_settings

    monkeypatch.setenv("HIRED_DEMO", "1")
    monkeypatch.setenv("HIRED_DATABASE_URL", "sqlite://")
    monkeypatch.setenv("HIRED_SECRET_KEY", "t")
    get_settings.cache_clear()
    try:
        assert get_settings().demo is True
    finally:
        get_settings.cache_clear()


def test_demo_answers_pass_the_same_checks_as_real_ones():
    """A demo spends nothing, and its canned answers still validate."""
    from pathlib import Path

    from app import demo, tasks
    from app.profile_parser import parse_text
    from app.providers import Demo

    source = demo.PROFILE.read_text()
    fit = Demo().run("anything", tasks.FIT_SCHEMA)
    assert tasks.check_fit(fit, source).company == "Fernhill"
    cv = Demo().run("anything", tasks.CV_SCHEMA)
    assert tasks.check_cv(cv, parse_text(source)).title_id == "frontend"
    assert Path(demo.PROFILE).exists()


# ---------- the watch list becomes OSS projects ----------


def test_oss_project_status_is_constrained(session: Session):
    session.add(OssProject(repo="pallets/flask", status="watching"))
    with pytest.raises(IntegrityError):
        session.commit()


def old_watch_list(monkeypatch) -> list[str]:
    """A database from before OSS projects: an oss_watch table with two repos,
    one of them already a project. Returns the backups init_db makes."""
    backups = []
    monkeypatch.setattr(db, "_backup", lambda: backups.append("backup"))
    SQLModel.metadata.create_all(db.engine)
    with db.engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE oss_watch (id INTEGER PRIMARY KEY, repo VARCHAR NOT NULL UNIQUE, added DATETIME NOT NULL)")
        connection.exec_driver_sql(
            "INSERT INTO oss_watch (repo, added) VALUES ('pallets/flask', '2026-12-01 10:00:00'), "
            "('django/django', '2026-12-02 10:00:00')")
    with Session(db.engine) as session:
        session.add(OssProject(repo="pallets/flask", status="active", notes="Kept."))
        session.commit()
    return backups


def projects() -> list[tuple]:
    with Session(db.engine) as session:
        rows = session.exec(select(OssProject).order_by(OssProject.id)).all()
        return [(p.repo, p.status, p.watched, p.notes) for p in rows]


def test_startup_turns_the_watch_list_into_watched_projects_once(monkeypatch):
    backups = old_watch_list(monkeypatch)
    db.init_db()
    assert backups == ["backup"]
    assert projects() == [("pallets/flask", "active", True, "Kept."), ("django/django", "suggested", True, "")]
    assert not inspect(db.engine).has_table("oss_watch")
    db.init_db()
    assert backups == ["backup"]
    assert len(projects()) == 2


def test_a_failed_backup_keeps_the_watch_list(monkeypatch):
    old_watch_list(monkeypatch)

    def fail():
        raise RuntimeError("disk full")

    monkeypatch.setattr(db, "_backup", fail)
    with pytest.raises(RuntimeError):
        db.init_db()
    assert inspect(db.engine).has_table("oss_watch")
    assert projects() == [("pallets/flask", "active", False, "Kept.")]


# ---------- seen gains the dropped kind ----------


def _old_seen_table() -> None:
    SQLModel.metadata.create_all(db.engine)
    with db.engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE seen")
        connection.exec_driver_sql(
            "CREATE TABLE seen (id INTEGER NOT NULL, company_key VARCHAR NOT NULL, role_key VARCHAR NOT NULL, "
            "url VARCHAR, kind VARCHAR NOT NULL, reason VARCHAR, company VARCHAR NOT NULL, role VARCHAR, "
            "created_at DATETIME NOT NULL, PRIMARY KEY (id), "
            "CONSTRAINT seen_kind CHECK (kind IN ('skipped', 'blocked')), "
            "CONSTRAINT seen_key UNIQUE (kind, company_key, role_key))")
        connection.exec_driver_sql(
            "INSERT INTO seen VALUES (4, 'kong', '', NULL, 'blocked', 'No remote', 'Kong', NULL, '2026-12-01 10:00:00'), "
            "(7, 'initech', 'engineer', 'https://initech.example.com/1', 'skipped', NULL, 'Initech', 'Engineer', "
            "'2026-12-02 10:00:00')")


def test_startup_widens_an_old_seen_check_and_keeps_every_row(monkeypatch):
    backups = []
    monkeypatch.setattr(db, "_backup", lambda: backups.append("backup"))
    _old_seen_table()
    db.init_db()
    db.init_db()
    assert backups == ["backup"]
    with Session(db.engine) as session:
        rows = [(s.id, s.kind, s.company, s.role, s.url, s.reason) for s in session.exec(select(Seen).order_by(Seen.id))]
        assert rows == [(4, "blocked", "Kong", None, None, "No remote"),
                        (7, "skipped", "Initech", "Engineer", "https://initech.example.com/1", None)]
        session.add(Seen(kind="dropped", company_key="hooli", role_key="engineer", company="Hooli", role="Engineer",
                         reason="stale"))
        session.commit()


def test_a_seen_rebuild_that_fails_partway_leaves_the_old_table(monkeypatch):
    monkeypatch.setattr(db, "_backup", lambda: None)
    _old_seen_table()

    def create_then_fail(connection):
        SQLModel.metadata.tables["seen"].to_metadata(MetaData()).create(connection)
        raise RuntimeError("killed mid-swap")

    monkeypatch.setattr(Seen.__table__, "create", create_then_fail)
    with pytest.raises(RuntimeError):
        db.init_db()
    with db.engine.connect() as connection:
        names = {r[0] for r in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
        sql = connection.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name = 'seen'").scalar()
        count = connection.exec_driver_sql("SELECT count(*) FROM seen").scalar()
    assert "seen_old" not in names and "'dropped'" not in sql and count == 2
