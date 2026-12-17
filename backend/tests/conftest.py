import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import create_engine

from app import db, gmail


@pytest.fixture(autouse=True)
def throwaway_database(monkeypatch):
    """The app's startup (init_db, leftover-run cleanup) runs on an in-memory
    database, never on backend/hired.db, where it could kill a real run."""
    monkeypatch.setattr(gmail, "background", False)
    monkeypatch.setattr(db, "engine", create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    ))
