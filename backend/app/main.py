"""FastAPI app: middleware, profile and version routes, and the built frontend."""

from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile
import threading

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
import difflib
from datetime import timedelta

from sqlmodel import Session, func, select
from starlette.middleware.sessions import SessionMiddleware

from . import applications, artifacts, auth, db, events, fit, generate, gmail, interviews, jobs, mail, oss, outreach, people, providers, runs, skills, startups, tasks, today, work
from .db import SessionDep, init_db
from .models import Profile, ValidationResult
from .profile_parser import ProfileError, parse_text, replace_bullet_text, validate_text
from .profile_template import claude_prompt, template
from .settings import get_settings
from .tables import VERSION_DAYS, VERSIONS_KEPT, JobMatch, ProfileSource, current_profile, now, stamp

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    runs.recover(db.engine)
    work.recover(db.engine)
    if not settings.demo:
        interviews.import_safely(db.engine)
        # Before the migration below: the log's real dates land first, and the
        # migration's guessed ones only fill what is still empty. The JSON's
        # people get only dates here; the import after the migration adds the rest.
        people.import_safely(db.engine)
        # Mail stored before sorting existed, or before a rule changed.
        with Session(db.engine) as session:
            mail.sort_safely(session)
    else:
        import asyncio

        from . import demo

        # In a thread: seeding prints real PDFs, and Playwright's sync API
        # refuses to run inside the event loop this lifespan is running on.
        await asyncio.to_thread(demo.seed, db.engine)
    # Expand-migrate-contract: Application.outreach is copied, never changed (docs/adr/0006).
    people.migrate_safely(db.engine)
    if not settings.demo:
        people.import_safely(db.engine)
    # After both: people linked to an application that was already rejected.
    people.stop_rejected_safely(db.engine)
    stop = threading.Event()
    if gmail.background and not settings.demo:
        threading.Thread(target=gmail.every, args=(stop, db.engine), name="gmail-sync", daemon=True).start()
    if work.background:
        threading.Thread(target=work.every, args=(stop, db.engine), name="job-worker", daemon=True).start()
    yield
    stop.set()
    work.wake()
    runs.cancel_all(db.engine)


# No /docs or /openapi.json: they would expose the API map without auth.
app = FastAPI(title="hired", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="hired_session",
    max_age=settings.session_max_age,
    same_site=settings.cookie_samesite,
    https_only=settings.cookie_secure,
)
app.add_middleware(
    CORSMiddleware,
    # Credentialed CORS forbids a "*" origin.
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/demo")
def demo_mode() -> dict[str, bool]:
    """Unprotected, because the banner has to render before anyone signs in."""
    return {"demo": settings.demo}


@app.get("/api/health")
def health() -> dict[str, str]:
    # No session needed, so health probes work.
    return {"status": "ok"}


# Auth on the router so new routes cannot forget it.
api = APIRouter(prefix="/api", dependencies=[Depends(auth.require_session)])


class Badge(BaseModel):
    count: int = Field(ge=0)
    # Needs action now: the badge turns orange. See GLOSSARY.md.
    hot: bool = False


@api.get("/nav/counts")
def nav_counts(session: SessionDep) -> dict[str, Badge]:
    """Menu badges by page key (core/pages.ts). Each page feature adds its own key here."""
    body = today.queue(session, today.local_day())
    header = body["header"]
    # PRs needing a ping are Today's open ping rows, so Done and Dismiss clear them here too.
    open_rows = [r for g in body["groups"] for r in g["rows"] if not r["done"]]
    pings = sum(r["source"] == "prs" for r in open_rows)
    decide = [r for r in open_rows if r["source"] == "events"]
    prep = [r for r in open_rows if r["source"] == "interviews"]
    reach = [r for r in open_rows if r["source"] == "outreach"]
    board = body["board"]
    # Today's badge counts what waits on him: replies, plus hot company and PR news.
    urgent = len(board["messages"]) + sum(i["tone"] == "hot" for k in ("motion", "oss") for i in board[k])
    return {"today": Badge(count=urgent, hot=urgent > 0),
            # Never hot (Theme A).
            "oss": Badge(count=len(oss.open_picks(session)) + pings),
            "events": Badge(count=len(decide), hot=any(r["hot"] for r in decide)),
            "interviews": Badge(count=len(prep), hot=any(r["hot"] for r in prep)),
            "outreach": Badge(count=len(reach), hot=any(r["hot"] for r in reach)),
            # Never hot: matches to triage can wait.
            "jobs": Badge(count=session.exec(select(func.count()).select_from(JobMatch)).one()),
            # Never hot: open startups can wait.
            "startups": Badge(count=startups.open_count(session))}


@api.get("/profile/template")
def get_template() -> dict[str, str]:
    return {"text": template(), "claude_prompt": claude_prompt()}


@api.get("/profile", response_model=Profile)
def get_profile(session: SessionDep) -> Profile:
    row = _row(session)
    if row is None:
        raise HTTPException(404, "No profile saved yet.")
    return parse_text(row.text)


class SourceBody(BaseModel):
    text: str
    expected_updated_at: str | None = None


class TextBody(BaseModel):
    text: str


class RestoreBody(BaseModel):
    expected_updated_at: str | None = None


class BulletBody(BaseModel):
    text: str
    expected_updated_at: str | None = None


def _row(session: SessionDep) -> ProfileSource | None:
    """The newest version is the current profile."""
    return current_profile(session)


def _prune(session: SessionDep) -> None:
    """Drop versions older than VERSION_DAYS, but always keep the newest VERSIONS_KEPT."""
    keep = {
        row.id
        for row in session.exec(
            select(ProfileSource).order_by(ProfileSource.id.desc()).limit(VERSIONS_KEPT)
        ).all()
    }
    cutoff = now() - timedelta(days=VERSION_DAYS)
    for row in session.exec(select(ProfileSource).where(ProfileSource.updated_at < cutoff)):
        if row.id not in keep:
            session.delete(row)



def _source(row: ProfileSource | None) -> dict:
    return {
        "text": row.text if row else "",
        "exists": row is not None,
        "updated_at": stamp(row.updated_at) if row else None,
        "version": row.id if row else None,
    }


@api.get("/profile/source")
def get_source(session: SessionDep) -> dict:
    return _source(_row(session))


@api.post("/profile/validate")
def post_validate(body: TextBody) -> ValidationResult:
    return validate_text(body.text)


@api.patch("/profile/bullets/{bullet_id}")
def patch_bullet(bullet_id: str, body: BulletBody, session: SessionDep):
    # Reuses put_source so validation and the conflict check still apply.
    row = _row(session)
    if row is None:
        raise HTTPException(404, "No profile saved yet.")
    if not body.text.strip():
        raise HTTPException(422, "A bullet cannot be empty. Delete it in the source instead.")

    try:
        text = replace_bullet_text(row.text, bullet_id, body.text)
    except ProfileError as error:
        raise HTTPException(404, error.message) from error

    return put_source(
        SourceBody(text=text, expected_updated_at=body.expected_updated_at), session
    )


@api.put("/profile/source")
def put_source(body: SourceBody, session: SessionDep):
    result = validate_text(body.text)
    if not result.ok:
        return JSONResponse(
            {
                "detail": "The profile did not parse.",
                "errors": [issue.model_dump() for issue in result.errors],
            },
            status_code=422,
        )

    row = _row(session)
    # Reject saves made against a stale copy.
    if row is not None and body.expected_updated_at != stamp(row.updated_at):
        return JSONResponse(
            {
                "detail": "This profile changed somewhere else since you opened it.",
                **_source(row),
            },
            status_code=409,
        )

    # Append-only: every save is a new version row.
    fresh = ProfileSource(text=body.text, updated_at=now())
    session.add(fresh)
    _prune(session)
    session.commit()
    session.refresh(fresh)
    return _source(fresh)


class Version(BaseModel):
    """A saved version's metadata, without its text."""

    version: int
    updated_at: str
    chars: int
    current: bool


@api.get("/profile/versions")
def list_versions(session: SessionDep) -> list[Version]:
    rows = session.exec(select(ProfileSource).order_by(ProfileSource.id.desc())).all()
    return [
        Version(
            version=row.id,
            updated_at=stamp(row.updated_at) or "",
            chars=len(row.text),
            current=index == 0,
        )
        for index, row in enumerate(rows)
    ]


@api.get("/profile/versions/{version}")
def get_version(version: int, session: SessionDep) -> dict:
    row = session.get(ProfileSource, version)
    if row is None:
        raise HTTPException(404, "No such version. It may have been pruned.")
    return _source(row)


class DiffLine(BaseModel):
    # "+" added, "-" removed, " " unchanged context, "@" a jump between hunks.
    op: str
    text: str


class Diff(BaseModel):
    from_version: int
    to_version: int
    added: int
    removed: int
    lines: list[DiffLine]


@api.get("/profile/versions/{version}/diff")
def diff_version(version: int, session: SessionDep) -> Diff:
    """What restoring this version would change: "-" is lost, "+" comes back."""
    old = session.get(ProfileSource, version)
    current = _row(session)
    if old is None or current is None:
        raise HTTPException(404, "No such version. It may have been pruned.")

    lines = [
        DiffLine(op=line[0], text=line)
        for line in difflib.unified_diff(
            current.text.splitlines(), old.text.splitlines(), lineterm="", n=3
        )
        if not line.startswith(("---", "+++"))
    ]
    return Diff(
        from_version=current.id,
        to_version=version,
        added=sum(1 for line in lines if line.op == "+"),
        removed=sum(1 for line in lines if line.op == "-"),
        lines=lines,
    )


class ProposeBody(BaseModel):
    # A folder on this computer, or a public GitHub repository's link.
    source: str
    # The person's messages, oldest first: what the project is (new, or one
    # already in the profile) and, when revising, what to change.
    notes: list[str] = Field(default=[], max_length=20)
    # The proposal being revised, as {summary, edits}. Absent the first time.
    last: dict | None = None


GITHUB = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")


@contextmanager
def project(source: str):
    """The folder to read: the one named, or a temporary copy of a public GitHub repo."""
    source = source.strip()
    if "github.com" in source:
        match = GITHUB.match(source)
        if not match:
            raise HTTPException(422, "Paste the repository's own link, like https://github.com/owner/repo.")
        url = f"https://github.com/{match[1]}/{match[2]}"
        with tempfile.TemporaryDirectory(prefix="hired-repo-") as temp:
            folder = Path(temp) / match[2]
            try:
                done = subprocess.run(
                    # History without every old file version: git log works,
                    # and only today's files are downloaded.
                    ["git", "clone", "--quiet", "--filter=blob:none", f"{url}.git", str(folder)],
                    # A private repo would ask for a password nobody can type.
                    env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
                    capture_output=True, text=True, timeout=600,
                )
            except subprocess.TimeoutExpired as error:
                raise HTTPException(504, f"Copying {url} took too long. Clone it yourself and choose the folder.") from error
            if done.returncode:
                raise HTTPException(422, f"Could not copy {url}. Check the link, and that the repository is public.")
            yield folder
        return
    folder = Path(source).expanduser().resolve()
    if not folder.is_dir():
        raise HTTPException(422, f"No folder at {folder}.")
    yield folder


@api.post("/profile/pick-folder")
def pick_folder() -> dict:
    """
    The macOS folder picker. A web page cannot learn a folder's path, but the
    server runs on the same Mac. An empty folder means the person cancelled.
    """
    if sys.platform != "darwin":
        raise HTTPException(501, "The folder picker needs macOS. Type the folder's path instead.")
    script = (
        'tell application "System Events" to activate\n'
        'tell application "System Events" to return POSIX path of '
        '(choose folder with prompt "Choose a project folder for Hired")'
    )
    try:
        done = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return {"folder": ""}
    if done.returncode:
        if "-128" in done.stderr:  # cancelled
            return {"folder": ""}
        raise HTTPException(502, "The folder picker would not open. Type the folder's path instead.")
    return {"folder": done.stdout.strip().rstrip("/")}


class ProposeOut(BaseModel):
    summary: str
    edits: list[dict]
    diff: list[DiffLine]
    # The whole profile with the edits applied. Nothing is saved: the screen
    # shows the diff and saves this through PUT /profile/source on approval.
    text: str
    provider: str
    model: str


@api.post("/profile/propose")
def propose(body: ProposeBody, session: SessionDep) -> ProposeOut:
    """Evidence-backed master.md edits from one project. Rules: prompts/profile.md."""
    row = _row(session)
    if row is None:
        raise HTTPException(404, "No profile saved yet.")
    provider = providers.current(session)
    if not provider.reads_files:
        raise HTTPException(
            422,
            f"{provider.label} cannot read a folder. Switch to Claude Code in Settings for this.",
        )
    notes = [note.strip() for note in body.notes if note.strip()]
    with project(body.source) as folder:
        proposal, _notice = tasks.run(
            provider,
            tasks.profile_prompt(row.text, folder, notes, body.last),
            tasks.PROFILE_SCHEMA,
            lambda raw: tasks.check_profile(raw, row.text),
            read_dir=folder,
        )
    return ProposeOut(
        summary=proposal.summary,
        edits=[edit.model_dump() for edit in proposal.edits],
        diff=[DiffLine(op=line[0], text=line) for line in proposal.diff],
        text=proposal.text,
        provider=provider.name,
        model=provider.served,
    )


@api.post("/profile/versions/{version}/restore")
def restore_version(version: int, body: RestoreBody, session: SessionDep):
    """Restore by appending the old text as a new version, via the normal save path."""
    row = session.get(ProfileSource, version)
    if row is None:
        raise HTTPException(404, "No such version. It may have been pruned.")
    return put_source(
        SourceBody(text=row.text, expected_updated_at=body.expected_updated_at), session
    )


api.include_router(applications.router)
api.include_router(artifacts.router)
api.include_router(events.router)
api.include_router(interviews.router)
api.include_router(jobs.router)
api.include_router(startups.router)
api.include_router(oss.router)
api.include_router(outreach.router)
api.include_router(people.router)
api.include_router(providers.router)
api.include_router(fit.router)
api.include_router(generate.router)
api.include_router(runs.router)
api.include_router(skills.router)
api.include_router(work.router)
api.include_router(today.router)

app.include_router(auth.router)
app.include_router(gmail.router)
app.include_router(mail.router)
app.include_router(api)


# Serve the SPA from the same origin so the cookie works with SameSite=Lax.
# Mounted last so it cannot shadow /api; skipped when there is no build.
BUNDLE = Path(__file__).resolve().parents[2] / "frontend/dist/hired/browser"

if BUNDLE.is_dir():

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        # An unknown API path (/api/skills/..%2Fx) is a 404, never the page.
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        # Unknown paths fall back to index.html so deep links work.
        candidate = (BUNDLE / path).resolve()
        # Must stay inside the bundle, or /../../.env becomes readable.
        if path and candidate.is_file() and candidate.is_relative_to(BUNDLE):
            return FileResponse(candidate)
        # The page names the hashed bundles, so a cached copy keeps serving
        # the old app after every build. The bundles themselves may cache.
        return FileResponse(BUNDLE / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/", StaticFiles(directory=BUNDLE), name="bundle")
