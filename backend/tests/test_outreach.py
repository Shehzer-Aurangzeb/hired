"""Outreach contacts and posting info on an application."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app import auth
from app.db import get_session
from app.settings import Settings

PASSWORD = "correct horse battery staple"

KEPT = {
    "company": "SmartD",
    "role": "Front-End Developer",
    "jd_text": "We are looking for...",
    "fit_score": 6,
    "status": "saved",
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
        yield client
    app.dependency_overrides.clear()
    auth.reset_gate()


def make(client, **extra):
    return client.post("/api/applications", json={**KEPT, **extra}).json()["id"]


def test_new_application_starts_empty(client):
    app_id = make(client)
    row = client.get(f"/api/applications/{app_id}").json()
    assert row["outreach"] == []
    assert row["info"]["stack"] == [] and row["info"]["pay"] == ""


def test_info_round_trips_and_rejects_nothing_it_does_not_know(client):
    app_id = make(client)
    info = {"pay": "CAD 90-120k", "stack": ["React", "TypeScript"], "interview": ["Intro call", "Technical"]}
    got = client.patch(f"/api/applications/{app_id}", json={"info": info}).json()
    assert got["info"]["pay"] == "CAD 90-120k"
    assert got["info"]["interview"] == ["Intro call", "Technical"]
    # Saving info must not touch the free-text notes.
    client.patch(f"/api/applications/{app_id}", json={"notes": "mine"})
    assert client.patch(f"/api/applications/{app_id}", json={"info": info}).json()["notes"] == "mine"


def test_contact_add_edit_delete(client):
    app_id = make(client)
    url = f"/api/applications/{app_id}/outreach"
    added = client.post(url, json={
        "name": "Victor Lecerf", "title": "Hiring", "channel": "linkedin",
        "status": "sent", "follow_up_on": "2026-12-15",
        "messages": [{"kind": "connection_note", "text": "Hi Victor", "sent_at": "2026-12-08"}],
    })
    assert added.status_code == 201
    contact = added.json()
    assert contact["id"] and contact["created_at"]

    row = client.get(f"/api/applications/{app_id}").json()
    assert [c["name"] for c in row["outreach"]] == ["Victor Lecerf"]

    contact["status"] = "accepted"
    contact["messages"].append({"kind": "message", "text": "Thanks for connecting", "sent_at": None})
    saved = client.put(f"{url}/{contact['id']}", json=contact).json()
    assert saved["status"] == "accepted" and len(saved["messages"]) == 2
    assert saved["created_at"] == contact["created_at"]

    assert client.delete(f"{url}/{contact['id']}").status_code == 204
    assert client.get(f"/api/applications/{app_id}").json()["outreach"] == []


def test_bad_input_is_refused(client):
    app_id = make(client)
    url = f"/api/applications/{app_id}/outreach"
    assert client.post(url, json={"name": "  "}).status_code == 422
    assert client.post(url, json={"name": "A", "status": "ghosted"}).status_code == 422
    assert client.post(url, json={"name": "A", "follow_up_on": "next week"}).status_code == 422
    bad = {"name": "A", "messages": [{"text": "x", "sent_at": "yesterday"}]}
    assert client.post(url, json=bad).status_code == 422
    assert client.put(f"{url}/nope", json={"name": "A"}).status_code == 404
    assert client.post("/api/applications/999/outreach", json={"name": "A"}).status_code == 404
