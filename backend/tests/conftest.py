import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import create_engine

from app import db, gmail, work
from app.settings import get_settings


@pytest.fixture(autouse=True)
def throwaway_database(monkeypatch, tmp_path):
    """The app's startup (init_db, leftover-run cleanup) runs on an in-memory
    database, never on backend/hired.db, where it could kill a real run."""
    monkeypatch.setattr(gmail, "background", False)
    monkeypatch.setattr(work, "background", False)  # tests run the job queue with work.run_queued
    monkeypatch.setattr(db, "engine", create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    ))
    # Nor on the real Job Search folder, which the Today queue reads.
    monkeypatch.setenv("HIRED_JOB_SEARCH_DIR", str(tmp_path / "Job Search"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
