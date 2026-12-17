import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app import auth
from app.db import get_session
from app.settings import Settings

PASSWORD = "correct horse battery staple"


@pytest.fixture
def client(monkeypatch):
    settings = Settings(secret_key="t", password_hash=auth.hash_password(PASSWORD))
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    auth.reset_gate()

    from app.main import app

    # Counts will query the database once pages add them, so keep it in memory.
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)

    def session_override():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = session_override
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def test_counts_need_sign_in(client):
    assert client.get("/api/nav/counts").status_code == 401


def test_counts_are_empty_until_a_page_adds_one(client):
    client.post("/api/auth/login", json={"password": PASSWORD})
    response = client.get("/api/nav/counts")
    assert response.status_code == 200
    assert response.json() == {}
