"""Gmail connection through /api/gmail, with Google faked by httpx.MockTransport."""

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import auth, gmail
from app.db import get_session
from app.settings import Settings
from app.tables import GmailAccount, Mail

PASSWORD = "correct horse battery staple"
REFRESH = "fake-refresh-token-1234567890"
ACCESS = "fake-access-token-abcdef"
EMAIL = "someone@example.com"


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def part(mime: str, text: str) -> dict:
    return {"mimeType": mime, "body": {"data": b64(text)}}


def message(id: str, payload: dict, labels=("INBOX",), history="90") -> dict:
    return {
        "id": id,
        "threadId": f"t-{id}",
        "historyId": history,
        "labelIds": list(labels),
        "snippet": "It&#39;s a snippet",
        "internalDate": "1765000000000",
        "payload": {
            **payload,
            "headers": [
                {"name": "From", "value": "Ada Recruiter <ada@example.com>"},
                {"name": "To", "value": EMAIL},
                {"name": "Subject", "value": f"Subject {id}"},
            ],
        },
    }


PLAIN = message("a", part("text/plain", "Plain body"))
MULTIPART = message("b", {
    "mimeType": "multipart/alternative",
    "parts": [part("text/plain", "The plain part"), part("text/html", "<p>The html part</p>")],
})
HTML_ONLY = message("c", part(
    "text/html",
    "<html><style>p{color:red}</style><body><p>Interview on <b>Monday</b></p><p>Tom &amp; Ada</p></body></html>",
))
PROMOTION = message("p", part("text/plain", "Sale!"), labels=("CATEGORY_PROMOTIONS", "INBOX"))
NEW = message("d", part("text/plain", "A new reply"), history="120")


class FakeGoogle:
    """Scripted answers for the token, profile, revoke and Gmail endpoints."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.refresh_error = False
        # url -> a response or an exception to answer with instead.
        self.override: dict[str, httpx.Response | Exception] = {}
        # The mailbox, its current history id, and history.list's records.
        self.mailbox = {m["id"]: m for m in (PLAIN, MULTIPART, HTML_ONLY, PROMOTION)}
        self.history_id = "100"
        self.history: list[dict] = []
        self.history_expired = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url in self.override:
            answer = self.override.pop(url)
            if isinstance(answer, Exception):
                raise answer
            return answer
        if url == gmail.TOKEN_URL:
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["refresh_token"] and self.refresh_error:
                return httpx.Response(400, json={"error": "invalid_grant"})
            body = {"access_token": ACCESS, "expires_in": 3599, "token_type": "Bearer"}
            if form["grant_type"] == ["authorization_code"]:
                body["refresh_token"] = REFRESH
            return httpx.Response(200, json=body)
        if url == gmail.REVOKE_URL:
            return httpx.Response(200)
        assert request.headers["authorization"] == f"Bearer {ACCESS}"
        path, query = str(request.url.copy_with(query=None)), request.url.params
        if path == gmail.PROFILE_URL:
            return httpx.Response(200, json={"emailAddress": EMAIL, "historyId": self.history_id})
        if path == gmail.MESSAGES_URL:
            # Gmail applies the query; two per page so paging is exercised.
            ids = [
                id for id, m in self.mailbox.items()
                if query["q"] != gmail.WINDOW or "CATEGORY_PROMOTIONS" not in m["labelIds"]
            ]
            start = int(query.get("pageToken", 0))
            page = {"messages": [{"id": id, "threadId": f"t-{id}"} for id in ids[start:start + 2]]}
            if start + 2 < len(ids):
                page["nextPageToken"] = str(start + 2)
            return httpx.Response(200, json=page)
        if path.startswith(gmail.MESSAGES_URL + "/"):
            assert query["format"] == "full"
            found = self.mailbox.get(path.rsplit("/", 1)[1])
            return httpx.Response(200, json=found) if found else httpx.Response(404)
        if path == gmail.HISTORY_URL:
            if self.history_expired:
                return httpx.Response(404)
            assert query["historyTypes"] == "messageAdded"
            return httpx.Response(200, json={"history": self.history, "historyId": self.history_id})
        return httpx.Response(404)

    def to(self, url: str) -> list[httpx.Request]:
        return [r for r in self.requests if str(r.url.copy_with(query=None)) == url]

    def add(self, *messages: dict) -> None:
        """New mail arrives: in the mailbox, and in history after the cursor."""
        for m in messages:
            self.mailbox[m["id"]] = m
            self.history.append({"id": m["historyId"], "messagesAdded": [{"message": {"id": m["id"]}}]})
        self.history_id = "130"


def make_client(monkeypatch, db_dir=None, **fields):
    """`db_dir` puts the database in a file there: needed by tests whose skill
    runs save from a background thread (see test_runs.client)."""
    settings = Settings(**{
        "secret_key": "t",
        "password_hash": auth.hash_password(PASSWORD),
        "google_client_id": "test-client-id",
        "google_client_secret": "test-client-secret",
        "port": 8000,
        **fields,
    })
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(gmail, "get_settings", lambda: settings)
    auth.reset_gate()
    from app.main import app

    engine = (
        create_engine(f"sqlite:///{db_dir}/test.db", connect_args={"check_same_thread": False})
        if db_dir
        else create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    )
    SQLModel.metadata.create_all(engine)

    def session_override():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = session_override
    return app, engine


@pytest.fixture
def google(monkeypatch):
    fake = FakeGoogle()
    monkeypatch.setattr(gmail, "transport", httpx.MockTransport(fake))
    gmail.forget()
    yield fake
    gmail.forget()


@pytest.fixture
def setup(monkeypatch, google):
    app, engine = make_client(monkeypatch)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        yield client, engine
    app.dependency_overrides.clear()
    auth.reset_gate()


@pytest.fixture
def client(setup):
    return setup[0]


def connect(client, origin="http://localhost:4200"):
    url = client.get("/api/gmail/connect", headers={"Referer": f"{origin}/settings"}).json()["url"]
    return parse_qs(urlparse(url).query)


def callback(client, state, code="fake-code"):
    return client.get(
        "/api/gmail/callback", params={"state": state, "code": code}, follow_redirects=False
    )


def test_connect_returns_a_read_only_pkce_authorize_url(client):
    url = client.get("/api/gmail/connect").json()["url"]
    parsed = urlparse(url)
    query = parse_qs(parsed.query)

    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    assert query["scope"] == ["https://www.googleapis.com/auth/gmail.readonly"]
    assert query["code_challenge_method"] == ["S256"]
    # A SHA-256 digest, base64url without padding, is 43 characters.
    assert len(query["code_challenge"][0]) == 43
    assert len(query["state"][0]) >= 32
    assert query["access_type"] == ["offline"]
    assert query["prompt"] == ["consent"]
    assert query["response_type"] == ["code"]
    assert query["client_id"] == ["test-client-id"]
    assert query["redirect_uri"] == ["http://127.0.0.1:8000/api/gmail/callback"]
    # Each connect starts a new flow.
    assert connect(client)["state"] != query["state"]


@pytest.mark.parametrize("state", ["", "not-a-state-hired-made"])
def test_callback_rejects_a_missing_or_wrong_state(client, google, state):
    connect(client)
    response = callback(client, state)
    assert response.status_code == 400
    assert google.requests == []


def test_callback_rejects_a_reused_state(client):
    state = connect(client)["state"][0]
    assert callback(client, state).status_code == 303
    assert callback(client, state).status_code == 400


def test_callback_rejects_an_expired_state(client, google, monkeypatch):
    monkeypatch.setattr(gmail, "STATE_TTL", -1)
    state = connect(client)["state"][0]
    assert callback(client, state).status_code == 400
    assert google.requests == []


def test_good_callback_stores_the_token_encrypted_and_returns_to_settings(setup, google):
    client, engine = setup
    query = connect(client, origin="http://localhost:4200")
    response = callback(client, query["state"][0])

    assert response.status_code == 303
    assert response.headers["location"] == "http://localhost:4200/settings"
    # The code went back with the verifier whose hash Google was given.
    form = parse_qs(google.to(gmail.TOKEN_URL)[0].content.decode())
    assert form["code"] == ["fake-code"]
    verifier = form["code_verifier"][0]
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert [digest] == query["code_challenge"]

    with Session(engine) as session:
        account = session.exec(select(GmailAccount)).one()
    assert account.email == EMAIL
    assert REFRESH not in account.refresh_token
    status = client.get("/api/gmail/status").json()
    assert status["connected"] and status["email"] == EMAIL and not status["needs_reconnect"]


def test_callback_ignores_an_unknown_origin(client):
    state = connect(client, origin="https://evil.example")["state"][0]
    assert callback(client, state).headers["location"] == "http://127.0.0.1:8000/settings"


def test_invalid_grant_marks_the_connection_as_needing_reconnect(setup, google):
    client, _ = connected(setup)
    gmail.forget()  # the cached access token is gone, so the sync refreshes
    google.refresh_error = True

    status = client.post("/api/gmail/sync").json()

    assert status["needs_reconnect"] is True
    assert "Reconnect" in status["last_error"]
    assert status["mail_count"] == 0


def test_a_passing_refresh_failure_is_cleared_by_the_next_refresh(setup, google):
    client, engine = setup
    callback(client, connect(client)["state"][0])
    gmail.forget()
    google.override[gmail.TOKEN_URL] = httpx.ConnectError("down")
    with Session(engine) as session, pytest.raises(gmail.GoogleError):
        gmail.access_token(session)
    status = client.get("/api/gmail/status").json()
    assert status["last_error"] and not status["needs_reconnect"]

    with Session(engine) as session:
        assert gmail.access_token(session) == ACCESS
    assert client.get("/api/gmail/status").json()["last_error"] == ""


@pytest.mark.parametrize("params, answer", [
    ({"error": "access_denied"}, None),
    ({"code": "fake-code"}, httpx.Response(400, json={"error": "invalid_grant"})),
    ({"code": "fake-code"}, httpx.Response(500)),
])
def test_a_failed_sign_in_returns_to_settings_with_a_plain_error(setup, google, params, answer):
    client, engine = setup
    state = connect(client)["state"][0]
    if answer is not None:
        google.override[gmail.TOKEN_URL] = answer
    response = client.get("/api/gmail/callback", params={"state": state, **params}, follow_redirects=False)

    assert response.status_code == 303
    location = urlparse(response.headers["location"])
    assert location.path == "/settings" and parse_qs(location.query)["gmail_error"]
    with Session(engine) as session:
        assert session.exec(select(GmailAccount)).first() is None


def test_a_bad_profile_answer_returns_to_settings_with_a_plain_error(setup, google):
    client, engine = setup
    state = connect(client)["state"][0]
    google.override[gmail.PROFILE_URL] = httpx.Response(200, json={})
    response = callback(client, state)
    assert response.status_code == 303 and "gmail_error" in response.headers["location"]
    with Session(engine) as session:
        assert session.exec(select(GmailAccount)).first() is None


def test_access_token_is_refreshed_from_the_stored_token(setup, google):
    client, engine = setup
    callback(client, connect(client)["state"][0])
    gmail.forget()
    with Session(engine) as session:
        assert gmail.access_token(session) == ACCESS
    form = parse_qs(google.to(gmail.TOKEN_URL)[-1].content.decode())
    assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == [REFRESH]


def test_disconnect_revokes_at_google_and_forgets_the_token(setup, google):
    client, engine = setup
    callback(client, connect(client)["state"][0])

    status = client.post("/api/gmail/disconnect").json()

    revokes = google.to(gmail.REVOKE_URL)
    assert len(revokes) == 1 and parse_qs(revokes[0].content.decode())["token"] == [REFRESH]
    assert status["connected"] is False
    with Session(engine) as session:
        assert session.exec(select(GmailAccount)).first() is None


def test_disconnect_forgets_the_token_even_when_revoke_fails(setup, google):
    client, engine = setup
    callback(client, connect(client)["state"][0])
    google.override[gmail.REVOKE_URL] = httpx.ConnectError("down")
    assert client.post("/api/gmail/disconnect").json()["connected"] is False
    with Session(engine) as session:
        assert session.exec(select(GmailAccount)).first() is None


def test_status_never_contains_token_text(client):
    callback(client, connect(client)["state"][0])
    text = client.get("/api/gmail/status").text
    assert REFRESH not in text and ACCESS not in text
    assert set(json.loads(text)) == {
        "set_up", "connected", "email", "needs_reconnect", "last_error", "last_sync", "mail_count",
    }


def test_not_set_up_without_a_client(monkeypatch, google):
    app, _ = make_client(monkeypatch, google_client_id="")
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        assert client.get("/api/gmail/status").json()["set_up"] is False
        assert client.get("/api/gmail/connect").status_code == 409
    app.dependency_overrides.clear()


def test_every_gmail_route_is_off_in_demo_mode(monkeypatch, google):
    app, _ = make_client(monkeypatch, demo=True)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        assert client.get("/api/gmail/status").status_code == 503
        assert client.get("/api/gmail/connect").status_code == 503
        assert client.post("/api/gmail/disconnect").status_code == 503
        assert client.post("/api/gmail/sync").status_code == 503
        assert client.delete("/api/gmail/mail").status_code == 503
        assert client.get("/api/gmail/callback", params={"state": "x", "code": "y"}).status_code == 503
    app.dependency_overrides.clear()


def test_signed_out_requests_get_401(client):
    client.post("/api/auth/logout")
    assert client.get("/api/gmail/status").status_code == 401
    assert client.get("/api/gmail/connect").status_code == 401
    assert client.post("/api/gmail/disconnect").status_code == 401
    assert client.post("/api/gmail/sync").status_code == 401
    assert client.delete("/api/gmail/mail").status_code == 401


def connected(setup):
    client, engine = setup
    callback(client, connect(client)["state"][0])
    return client, engine


def stored(engine) -> dict[str, Mail]:
    with Session(engine) as session:
        return {m.gmail_id: m for m in session.exec(select(Mail)).all()}


def test_first_sync_stores_the_last_30_days_without_promotions(setup, google):
    client, engine = connected(setup)

    status = client.post("/api/gmail/sync").json()

    assert status["mail_count"] == 3 and status["last_sync"] and status["last_error"] == ""
    lists = google.to(gmail.MESSAGES_URL)
    assert lists[0].url.params["q"] == "newer_than:30d -category:promotions -in:spam -in:trash -in:drafts"
    assert len(lists) == 2  # paged
    mail = stored(engine)
    assert set(mail) == {"a", "b", "c"}
    assert mail["a"].body == "Plain body"
    assert mail["b"].body == "The plain part"
    assert "Interview on Monday" in mail["c"].body and "Tom & Ada" in mail["c"].body
    assert "<" not in mail["c"].body and "color" not in mail["c"].body
    a = mail["a"]
    assert (a.from_name, a.from_address, a.to, a.subject) == ("Ada Recruiter", "ada@example.com", EMAIL, "Subject a")
    assert a.thread_id == "t-a" and a.snippet == "It's a snippet" and a.labels == ["INBOX"]
    assert a.received.isoformat() == "2025-12-06T05:46:40"


def test_a_later_sync_adds_only_the_new_mail_through_history(setup, google):
    client, engine = connected(setup)
    client.post("/api/gmail/sync")
    google.add(NEW, message("q", part("text/plain", "Sale"), labels=("CATEGORY_PROMOTIONS",), history="125"))

    status = client.post("/api/gmail/sync").json()

    assert status["mail_count"] == 4 and set(stored(engine)) == {"a", "b", "c", "d"}
    history = google.to(gmail.HISTORY_URL)
    assert [r.url.params["startHistoryId"] for r in history] == ["100"]
    assert len(google.to(gmail.MESSAGES_URL)) == 2  # the window was not listed again

    client.post("/api/gmail/sync")
    assert google.to(gmail.HISTORY_URL)[-1].url.params["startHistoryId"] == "130"
    assert client.get("/api/gmail/status").json()["mail_count"] == 4


def test_an_expired_cursor_falls_back_to_the_window_without_duplicates(setup, google):
    client, engine = connected(setup)
    client.post("/api/gmail/sync")
    google.add(NEW)
    google.history_expired = True

    status = client.post("/api/gmail/sync").json()

    assert status["mail_count"] == 4 and status["last_error"] == ""
    assert set(stored(engine)) == {"a", "b", "c", "d"}
    assert len(google.to(gmail.MESSAGES_URL)) == 4  # the window, twice, two pages each


def test_a_failed_sync_keeps_the_cursor_and_says_why(setup, google):
    client, _ = connected(setup)
    first = client.post("/api/gmail/sync").json()
    google.add(NEW)
    google.override[f"{gmail.MESSAGES_URL}/d?format=full"] = httpx.Response(500)

    failed = client.post("/api/gmail/sync").json()

    assert failed["last_error"] and failed["mail_count"] == 3
    assert failed["last_sync"] == first["last_sync"]
    again = client.post("/api/gmail/sync").json()
    assert again["mail_count"] == 4 and again["last_error"] == ""
    assert [r.url.params["startHistoryId"] for r in google.to(gmail.HISTORY_URL)] == ["100", "100"]


def test_a_rate_limited_fetch_waits_and_retries(setup, google, monkeypatch):
    monkeypatch.setattr(gmail, "RATE_LIMIT_WAITS", (0,))
    client, engine = connected(setup)
    limited = {"error": {"code": 403, "errors": [{"reason": "rateLimitExceeded"}]}}
    google.override[f"{gmail.MESSAGES_URL}/b?format=full"] = httpx.Response(403, json=limited)

    status = client.post("/api/gmail/sync").json()

    assert status["last_error"] == "" and set(stored(engine)) == {"a", "b", "c"}


def test_a_forbidden_fetch_is_not_retried(setup, google, monkeypatch):
    monkeypatch.setattr(gmail, "RATE_LIMIT_WAITS", (0,))
    client, _ = connected(setup)
    google.override[f"{gmail.MESSAGES_URL}/b?format=full"] = httpx.Response(403, json={"error": {"errors": [{"reason": "forbidden"}]}})

    status = client.post("/api/gmail/sync").json()

    assert "403" in status["last_error"]
    assert len([r for r in google.to(f"{gmail.MESSAGES_URL}/b")]) == 1


def test_one_sync_at_a_time_and_no_disconnect_or_delete_during_it(client):
    with gmail.syncing:
        assert client.post("/api/gmail/sync").status_code == 409
        assert client.post("/api/gmail/disconnect").status_code == 409
        assert client.delete("/api/gmail/mail").status_code == 409


def test_an_unexpected_failure_is_saved_as_a_plain_error(setup, google, monkeypatch):
    client, _ = connected(setup)
    monkeypatch.setattr(gmail, "_mail", lambda message: (_ for _ in ()).throw(RuntimeError("Subject secret")))

    failed = client.post("/api/gmail/sync")

    assert failed.status_code == 200
    assert "unexpectedly" in failed.json()["last_error"] and "secret" not in failed.text


def test_reconnecting_another_account_starts_from_the_window(setup, google):
    client, _ = connected(setup)
    client.post("/api/gmail/sync")
    google.override[gmail.PROFILE_URL] = httpx.Response(200, json={"emailAddress": "other@example.com"})
    callback(client, connect(client)["state"][0])

    client.post("/api/gmail/sync")

    assert google.to(gmail.HISTORY_URL) == []
    assert len(google.to(gmail.MESSAGES_URL)) == 4  # two paged window lists


class Once:
    """A stop event that lets the background loop run one round."""

    def __init__(self):
        self.calls = 0

    def wait(self, _seconds):
        self.calls += 1
        return self.calls > 1


def test_the_background_loop_syncs_a_connected_account_once_due(setup, google):
    client, engine = connected(setup)
    gmail.every(Once(), engine)
    assert client.get("/api/gmail/status").json()["mail_count"] == 3

    gmail.every(Once(), engine)  # synced just now: not due yet
    assert len(google.to(gmail.PROFILE_URL)) == 2  # the callback's and the first sync's


def test_the_background_loop_skips_an_account_needing_reconnect(setup, google):
    client, engine = connected(setup)
    google.refresh_error = True
    gmail.forget()
    client.post("/api/gmail/sync")
    calls = len(google.requests)

    gmail.every(Once(), engine)

    assert len(google.requests) == calls


def test_delete_synced_mail_keeps_the_connection(setup, google):
    client, engine = connected(setup)
    client.post("/api/gmail/sync")

    status = client.delete("/api/gmail/mail").json()

    assert status["mail_count"] == 0 and status["connected"]
    assert stored(engine) == {}


def test_a_sync_sorts_the_new_mail(setup, google):
    client, engine = connected(setup)
    client.post("/api/gmail/sync")
    assert all(m.rule for m in stored(engine).values())


def test_a_sorting_failure_does_not_fail_the_sync(setup, google, monkeypatch):
    from app import mail as sorting

    client, engine = connected(setup)
    monkeypatch.setattr(sorting, "sort_all", lambda session: 1 / 0)
    status = client.post("/api/gmail/sync").json()
    assert status["mail_count"] == 3 and status["last_error"] == ""


def test_a_sync_learns_from_sent_mail(setup, google, monkeypatch):
    from app import mail as sorting

    client, engine = connected(setup)
    called = []
    monkeypatch.setattr(sorting, "learn", called.append)
    status = client.post("/api/gmail/sync").json()
    assert len(called) == 1 and status["last_error"] == ""


def test_a_sync_starts_the_model_step_in_the_background(setup, google, monkeypatch):
    from app import mail as sorting

    client, engine = connected(setup)
    started = []
    monkeypatch.setattr(gmail, "background", True)
    monkeypatch.setattr(sorting, "classify_later", started.append)
    status = client.post("/api/gmail/sync").json()
    assert len(started) == 1 and status["mail_count"] == 3 and status["last_error"] == ""
