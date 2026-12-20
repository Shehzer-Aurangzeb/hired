"""
Gmail connection: Google's installed-app OAuth flow with PKCE, read-only.

The refresh token is stored Fernet-encrypted in gmail_account. The access token
lives only in this process's memory. Nothing here logs or returns either.
Google is called with httpx; tests swap `transport` for an httpx.MockTransport.
"""

import base64
import hashlib
import logging
import re
import secrets
import time
from datetime import datetime, timezone
from email.utils import parseaddr
from html import unescape
from html.parser import HTMLParser
from threading import Event, Lock
from urllib.parse import urlencode, urlparse

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, delete, func, select

from . import auth
from .db import SessionDep
from .settings import get_settings
from .tables import GmailAccount, Mail, now, stamp

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
HISTORY_URL = "https://gmail.googleapis.com/gmail/v1/users/me/history"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"

# Long enough to read the consent screen, short enough that a leaked state is stale.
STATE_TTL = 600

# None is the real network; tests put an httpx.MockTransport here.
transport: httpx.BaseTransport | None = None

# state -> (PKCE verifier, origin that started the flow, expires at).
# ponytail: in memory, so one process only and a restart drops flows in progress.
_pending: dict[str, tuple[str, str, float]] = {}
# The access token and when it expires. Never stored, never returned.
_access: dict[str, object] = {}
_lock = Lock()

# The first sync's window, and the labels a history sync skips to match it.
# Social and Updates stay: LinkedIn files its notifications there. Drafts
# are skipped: each save is a new message id, so a copy goes stale.
WINDOW = "newer_than:30d -category:promotions -in:spam -in:trash -in:drafts"
SKIPPED = {"CATEGORY_PROMOTIONS", "SPAM", "TRASH", "DRAFT"}
BODY_CAP = 100_000
EVERY = 600  # seconds between background syncs

# Held while a sync runs: one at a time, and Delete synced mail waits for none.
syncing = Lock()
# False in tests (conftest), so no thread ever syncs, or asks the model, behind a test's back.
background = True

log = logging.getLogger(__name__)

RECONNECT = "Google no longer accepts Hired's access (revoked or expired). Reconnect Gmail."


def forget() -> None:
    """Drop flows in progress and the cached access token."""
    with _lock:
        _pending.clear()
        _access.clear()


def _no_demo() -> None:
    if get_settings().demo:
        raise HTTPException(503, "Gmail is off in demo mode.")


def _client() -> httpx.Client:
    # ponytail: IPv4 only. httpx has no happy-eyeballs fallback, so on a network
    # with a broken IPv6 route every Google call waited out the IPv6 timeouts
    # first (minutes per sign-in). Drop local_address if Google ever goes v6-only.
    return httpx.Client(transport=transport or httpx.HTTPTransport(local_address="0.0.0.0"), timeout=20)


def _fernet() -> Fernet:
    digest = hashlib.sha256(b"hired-gmail:" + get_settings().secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _set_up() -> bool:
    settings = get_settings()
    return bool(settings.google_client_id and settings.google_client_secret)


def _redirect_uri() -> str:
    return f"http://127.0.0.1:{get_settings().port}/api/gmail/callback"


def _origin(request: Request) -> str:
    """Where the browser started, so the callback can send it back (4200 in dev).
    Only known origins, or the callback becomes an open redirect."""
    port = get_settings().port
    default = f"http://127.0.0.1:{port}"
    allowed = {default, f"http://localhost:{port}", *get_settings().cors_origins}
    raw = request.headers.get("origin") or request.headers.get("referer") or ""
    parsed = urlparse(raw)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    return origin if origin in allowed else default


class GoogleError(Exception):
    """A failure in plain words, safe to show and store."""


class Revoked(GoogleError):
    """Google answered invalid_grant: the consent is gone."""


def _token(form: dict) -> dict:
    settings = get_settings()
    form = {**form, "client_id": settings.google_client_id, "client_secret": settings.google_client_secret}
    try:
        with _client() as client:
            response = client.post(TOKEN_URL, data=form)
    except httpx.HTTPError as error:
        raise GoogleError("Could not reach Google. Check the connection and try again.") from error
    if response.status_code != 200:
        try:
            code = response.json().get("error", "")
        except ValueError:
            code = ""
        if code == "invalid_grant":
            raise Revoked(RECONNECT)
        raise GoogleError(f"Google refused the sign-in ({code or response.status_code}).")
    return response.json()


def _remember(body: dict) -> str:
    with _lock:
        _access["token"] = body["access_token"]
        # A minute early, so a token never expires mid-request.
        _access["expires"] = time.time() + int(body.get("expires_in", 3600)) - 60
    return body["access_token"]


def access_token(session: Session) -> str:
    """A live access token, refreshed when needed. invalid_grant, or a token the
    current secret key cannot decrypt, marks the account as needing reconnect."""
    with _lock:
        if _access and float(_access["expires"]) > time.time():  # type: ignore[arg-type]
            return str(_access["token"])
    account = session.get(GmailAccount, 1)
    if account is None or account.needs_reconnect:
        raise GoogleError("Gmail is not connected.")
    try:
        refresh = _fernet().decrypt(account.refresh_token.encode()).decode()
        token = _remember(_token({"grant_type": "refresh_token", "refresh_token": refresh}))
    except (InvalidToken, GoogleError) as error:
        message = RECONNECT if isinstance(error, InvalidToken) else str(error)
        account.last_error = message
        account.needs_reconnect = isinstance(error, (InvalidToken, Revoked))
        session.add(account)
        session.commit()
        raise GoogleError(message) from error
    if account.last_error:
        # A blip that has passed should not stay on screen.
        account.last_error = ""
        session.add(account)
        session.commit()
    return token


class Busy(Exception):
    """A sync is already running."""


class _Text(HTMLParser):
    """HTML to readable text: the words, a line break per block, no scripts or styles."""

    BLOCKS = {"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "table", "blockquote"}

    def __init__(self):
        super().__init__()
        self.out: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.hidden += 1
        elif tag in self.BLOCKS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.hidden = max(0, self.hidden - 1)
        elif tag in self.BLOCKS:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.out.append(data)


def _html_text(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    lines = (re.sub(r"[ \t\xa0]+", " ", line).strip() for line in "".join(parser.out).splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _body(payload: dict) -> str:
    """The text/plain part, else the HTML part reduced to text. Attachments skipped."""
    parts, stack = [], [payload]
    while stack:
        part = stack.pop(0)
        parts.append(part)
        stack.extend(part.get("parts", []))
    for mime in ("text/plain", "text/html"):
        for part in parts:
            data = part.get("body", {}).get("data")
            if part.get("mimeType") == mime and data and not part.get("filename"):
                # ponytail: read as UTF-8; a part in another charset gets
                # replacement characters. Read the part's charset header if that shows up.
                text = base64.urlsafe_b64decode(data + "==").decode("utf-8", "replace")
                return (text if mime == "text/plain" else _html_text(text))[:BODY_CAP]
    return ""


def _mail(message: dict) -> Mail:
    payload = message.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    name, address = parseaddr(headers.get("from", ""))
    return Mail(
        gmail_id=message["id"],
        thread_id=message.get("threadId", ""),
        history_id=message.get("historyId", ""),
        from_name=name,
        from_address=address,
        to=headers.get("to", ""),
        subject=headers.get("subject", ""),
        snippet=unescape(message.get("snippet", "")),
        body=_body(payload),
        received=datetime.fromtimestamp(int(message["internalDate"]) / 1000, timezone.utc).replace(tzinfo=None),
        labels=message.get("labelIds", []),
    )


# Seconds to wait before each retry when Gmail says the per-user quota for
# this minute is used up. A first sync fetches hundreds of messages back to
# back and hits it after about a hundred; the waits add up past one minute.
RATE_LIMIT_WAITS = (5, 15, 30, 60)


def _rate_limited(response: httpx.Response) -> bool:
    if response.status_code == 429:
        return True
    if response.status_code != 403:
        return False
    try:
        errors = response.json()["error"]["errors"]
    except (ValueError, KeyError, TypeError):
        return False
    return any(e.get("reason") in ("rateLimitExceeded", "userRateLimitExceeded") for e in errors)


def _get(client: httpx.Client, url: str, **params) -> dict | None:
    """Gmail's JSON answer, None for a 404, GoogleError for anything else.
    Waits and retries while Gmail's per-minute quota is used up."""
    for wait in (*RATE_LIMIT_WAITS, None):
        response = client.get(url, params=params)
        if not _rate_limited(response) or wait is None:
            break
        time.sleep(wait)
    if response.status_code == 404:
        return None
    if _rate_limited(response):
        raise GoogleError("Gmail's per-minute limit is used up. The next sync continues where this one stopped.")
    if response.status_code != 200:
        raise GoogleError(f"Gmail refused the sync ({response.status_code}). Try again later.")
    return response.json()


def _pages(client: httpx.Client, url: str, **params) -> list[dict] | None:
    """Every page of a paged Gmail list, or None on a 404."""
    pages: list[dict] = []
    while True:
        page = _get(client, url, **params)
        if page is None:
            return None
        pages.append(page)
        if not page.get("nextPageToken"):
            return pages
        params["pageToken"] = page["nextPageToken"]


def _changes(client: httpx.Client, cursor: str) -> tuple[list[str], str] | None:
    """Ids added since the cursor and the new cursor. None when Gmail no longer
    keeps history that old (a 404): the caller falls back to the window."""
    pages = _pages(client, HISTORY_URL, startHistoryId=cursor, historyTypes="messageAdded")
    if pages is None:
        return None
    ids = [
        added["message"]["id"]
        for page in pages
        for record in page.get("history", [])
        for added in record.get("messagesAdded", [])
    ]
    return ids, str(pages[-1].get("historyId", cursor))


def _window(client: httpx.Client) -> tuple[list[str], str]:
    """Every id in the 30-day window, and the cursor to continue from. The
    cursor is read first, so mail arriving mid-list is caught by the next sync."""
    profile = _get(client, PROFILE_URL)
    if profile is None:
        raise GoogleError("Could not read the Gmail mailbox.")
    pages = _pages(client, MESSAGES_URL, q=WINDOW)
    if pages is None:
        raise GoogleError("Could not read the Gmail mailbox.")
    ids = [m["id"] for page in pages for m in page.get("messages", [])]
    return ids, str(profile["historyId"])


def sync(session: Session) -> None:
    """One sync: new mail since the cursor, or the 30-day window without one.
    Saves the mail and the new cursor together; on failure saves a plain
    error and keeps the old cursor. Busy if another sync is running."""
    if not syncing.acquire(blocking=False):
        raise Busy
    try:
        account = session.get(GmailAccount, 1)
        if account is None:
            raise GoogleError("Gmail is not connected.")
        if account.needs_reconnect:
            raise GoogleError(account.last_error or RECONNECT)
        token = access_token(session)  # saves its own error
        try:
            with _client() as client:
                client.headers["Authorization"] = f"Bearer {token}"
                # No cursor yet, or one Gmail has expired (history.list 404s
                # after about a week): fall back to the 30-day window.
                found = _changes(client, account.history_id) if account.history_id else None
                ids, cursor = found or _window(client)
                # Idempotent by Gmail id: anything already stored is skipped.
                ids = list(dict.fromkeys(ids))
                known = set(session.exec(select(Mail.gmail_id).where(Mail.gmail_id.in_(ids))).all())
                for n, id in enumerate(ids, 1):
                    if id in known:
                        continue
                    # Mail is saved in batches, so a failure late in a long first
                    # sync keeps what came before; the cursor is saved only at the end.
                    if n % 100 == 0:
                        session.commit()
                    message = _get(client, f"{MESSAGES_URL}/{id}", format="full")
                    # Gone since it was listed, or filtered out (history has no query).
                    if message is None or SKIPPED & set(message.get("labelIds", [])):
                        continue
                    session.add(_mail(message))
        except (httpx.HTTPError, ValueError, KeyError) as error:
            raise GoogleError("Could not reach Gmail. Hired will try again at the next sync.") from error
        account.history_id = cursor
        account.last_sync = now()
        account.last_error = ""
        session.add(account)
        session.commit()
        # Inside the lock, so Delete synced mail cannot run mid-sort.
        from . import mail  # here: mail imports this module

        mail.sort_safely(session)
        mail.learn(session)
        # The model step runs after, in its own thread: the sync never waits on it.
        if background and not get_settings().demo:
            mail.classify_later(session.get_bind())
    except Exception as error:
        session.rollback()
        if not isinstance(error, GoogleError):
            # The type only: a database error's text can carry mail.
            log.warning("Gmail sync failed: %s", type(error).__name__)
            error = GoogleError("Gmail sync failed unexpectedly. Hired will try again at the next sync.")
        account = session.get(GmailAccount, 1)
        if account is not None:
            account.last_error = str(error)
            session.add(account)
            session.commit()
        raise error
    finally:
        syncing.release()


def every(stop: Event, engine) -> None:
    """The background sync: wakes each minute and syncs once EVERY seconds have
    passed since the last try, so a fresh connection syncs within a minute."""
    tried = 0.0
    while not stop.wait(60):
        try:
            with Session(engine) as session:
                account = session.get(GmailAccount, 1)
                if account is None or account.needs_reconnect:
                    continue
                last = account.last_sync.replace(tzinfo=timezone.utc).timestamp() if account.last_sync else 0
                if time.time() - max(last, tried) < EVERY:
                    continue
                tried = time.time()
                sync(session)
        except (Busy, GoogleError):
            pass  # saved on the account, shown in Settings and the footer
        except Exception as error:
            # The type only: a database error's text can carry mail. The loop
            # goes on, so one locked database does not end background sync.
            log.warning("Gmail sync failed: %s", type(error).__name__)


# On the app, not the signed-in API router: the callback cannot carry the cookie.
router = APIRouter(prefix="/api/gmail", dependencies=[Depends(_no_demo)])
signed_in = APIRouter(dependencies=[Depends(auth.require_session)])


@signed_in.get("/status")
def status(session: SessionDep) -> dict:
    account = session.get(GmailAccount, 1)
    return {
        "set_up": _set_up(),
        "connected": account is not None,
        "email": account.email if account else None,
        "needs_reconnect": bool(account and account.needs_reconnect),
        "last_error": account.last_error if account else "",
        "last_sync": stamp(account.last_sync) if account else None,
        "mail_count": session.exec(select(func.count()).select_from(Mail)).one(),
    }


@signed_in.post("/sync")
def sync_now(session: SessionDep) -> dict:
    """Runs a sync now. A failed one still answers with the status, which carries the error."""
    try:
        sync(session)
    except Busy:
        raise HTTPException(409, "A Gmail sync is already running.")
    except GoogleError:
        pass
    return status(session)


@signed_in.delete("/mail")
def delete_mail(session: SessionDep) -> dict:
    """Deletes the local copy only; Gmail is untouched, and the cursor stays,
    so the next sync brings only newer mail."""
    if not syncing.acquire(blocking=False):
        raise HTTPException(409, "A Gmail sync is running. Try again in a moment.")
    try:
        session.exec(delete(Mail))
        session.commit()
    finally:
        syncing.release()
    return status(session)


@signed_in.get("/connect")
def connect(request: Request) -> dict[str, str]:
    if not _set_up():
        raise HTTPException(409, "Gmail is not set up. Follow the steps in Settings.")
    state = secrets.token_urlsafe(32)
    # The verifier stays here; Google only ever sees its hash.
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    now = time.time()
    with _lock:
        for key in [k for k, (_, _, expires) in _pending.items() if expires < now]:
            del _pending[key]
        _pending[state] = (verifier, _origin(request), now + STATE_TTL)
    query = {
        "client_id": get_settings().google_client_id,
        "redirect_uri": _redirect_uri(),
        "response_type": "code",
        "scope": SCOPE,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
    }
    return {"url": f"{AUTHORIZE_URL}?{urlencode(query)}"}


@router.get("/callback")
def callback(session: SessionDep, state: str = "", code: str = "", error: str = ""):
    """Google sends the browser here, without Hired's cookie: the single-use,
    short-lived `state` is what authorises it, and what stops login CSRF."""
    with _lock:
        pending = _pending.pop(state, None) if state else None
    if pending is None or pending[2] < time.time():
        raise HTTPException(400, "This Gmail sign-in link is not valid or has expired. Start again from Settings.")
    verifier, origin, _ = pending
    settings_page = f"{origin}/settings"
    if error or not code:
        return RedirectResponse(f"{settings_page}?{urlencode({'gmail_error': 'Google sign-in was cancelled.'})}", 303)
    try:
        body = _token({
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": _redirect_uri(),
        })
        if "refresh_token" not in body:
            raise GoogleError("Google sent no refresh token. Remove Hired at myaccount.google.com/permissions and connect again.")
        with _client() as client:
            profile = client.get(PROFILE_URL, headers={"Authorization": f"Bearer {body['access_token']}"})
        if profile.status_code != 200:
            raise GoogleError("Could not read the Gmail address for this account.")
        email = profile.json()["emailAddress"]
    except Revoked:
        # A stale or reused code during a fresh sign-in, not a revoked grant.
        message = "Google sign-in expired. Start again."
    except (GoogleError, httpx.HTTPError, ValueError, KeyError) as failure:
        message = str(failure) if isinstance(failure, GoogleError) else "Could not read the Gmail account from Google."
    else:
        message = ""
    if message:
        return RedirectResponse(f"{settings_page}?{urlencode({'gmail_error': message})}", 303)

    account = session.get(GmailAccount, 1) or GmailAccount(email=email, refresh_token="")
    if account.email != email:
        # History ids belong to one mailbox: another account starts from the window.
        account.history_id, account.last_sync = "", None
    account.email = email
    account.refresh_token = _fernet().encrypt(body["refresh_token"].encode()).decode()
    account.needs_reconnect = False
    account.last_error = ""
    session.add(account)
    session.commit()
    # Cached only once the row matches it, so a failed reconnect never leaves
    # another account's token in memory.
    _remember(body)
    return RedirectResponse(settings_page, 303)


@signed_in.post("/disconnect")
def disconnect(session: SessionDep) -> dict:
    # Not mid-sync: the sync's last write would land on a deleted row.
    if not syncing.acquire(blocking=False):
        raise HTTPException(409, "A Gmail sync is running. Try again in a moment.")
    try:
        account = session.get(GmailAccount, 1)
        if account is not None:
            try:
                refresh = _fernet().decrypt(account.refresh_token.encode()).decode()
                with _client() as client:
                    client.post(REVOKE_URL, data={"token": refresh})
            except (InvalidToken, httpx.HTTPError):
                pass  # Best effort: the token is forgotten either way.
            session.delete(account)
            session.commit()
        with _lock:
            _access.clear()
    finally:
        syncing.release()
    return status(session)


router.include_router(signed_in)
