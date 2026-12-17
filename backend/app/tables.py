"""Database tables (profile versions, applications) and UTC timestamp helpers."""

from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Column, LargeBinary
from sqlmodel import JSON, Field, SQLModel

STATUSES = ("saved", "skipped", "applied", "replied", "interview", "rejected", "offer")

RUN_STATUSES = ("running", "done", "failed", "cancelled", "interrupted")

SENT = ("applied", "replied", "interview", "rejected", "offer")

# Mail kinds and who set one. See mail.py.
MAIL_KINDS = ("interview", "rejection", "recruiter", "linkedin_message", "linkedin_accept", "other")
SORTED_BY = ("rule", "model", "you")


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IS NULL OR {column} IN ('" + "', '".join(values) + "')"


def now() -> datetime:
    """Naive UTC, since SQLite drops tzinfo; stamp() adds it back."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def stamp(value: datetime | None) -> str | None:
    """ISO string marked UTC, so browsers do not read it as local time."""
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


# Versions older than VERSION_DAYS are pruned, but the newest VERSIONS_KEPT always stay.
VERSION_DAYS = 60
VERSIONS_KEPT = 5


class ProfileSource(SQLModel, table=True):
    """The master profile as an append-only log; the newest row is current."""

    __tablename__ = "profile_source"
    # AUTOINCREMENT so pruned ids are never reused; a reused id would make
    # restore fetch the wrong version.
    __table_args__ = {"sqlite_autoincrement": True}

    id: int | None = Field(default=None, primary_key=True)
    text: str
    updated_at: datetime = Field(default_factory=now)


class Application(SQLModel, table=True):
    """One saved job posting; CV columns are nullable since skipped ones have none."""

    __table_args__ = (
        CheckConstraint(
            "status IN ('" + "', '".join(STATUSES) + "')", name="application_status"
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    company: str
    role: str
    # jd_text keeps a copy because postings get taken down.
    source: str | None = None
    url: str | None = None

    jd_text: str
    jd_parsed: dict = Field(default_factory=dict, sa_column=Column(JSON))

    fit_score: int
    fit_reasoning: str
    gaps: list[str] = Field(default_factory=list, sa_column=Column(JSON))

    title_variant: str | None = None
    summary_text: str | None = None
    selected_bullet_ids: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    # Snapshot as printed, not linked to the current profile.
    selected_bullets: list[dict] = Field(default_factory=list, sa_column=Column(JSON))
    coverage: list[dict] = Field(default_factory=list, sa_column=Column(JSON))
    # The fit as the provider returned it and validation passed it: score,
    # summary, met (each citing a master.md line) and gaps. fit_score,
    # fit_reasoning and gaps above are copied from it for the list views.
    fit_json: dict = Field(default_factory=dict, sa_column=Column(JSON))
    # Which provider and model scored it, and which chose the CV's bullets.
    # Saved with the row, so a result says what made it rather than what is
    # configured today. Rows from before providers existed are blank.
    fit_provider: str = ""
    fit_model: str = ""
    cv_provider: str = ""
    model: str = ""

    # Emails and form answers written for this posting, newest last. On the row
    # rather than in a table of their own: they are read with their application
    # and never queried across. {kind, question, subject, body, model, created_at}
    artifacts: list[dict] = Field(default_factory=list, sa_column=Column(JSON))

    # Stored as bytes so the database is the only file to back up.
    pdf: bytes | None = Field(default=None, sa_column=Column(LargeBinary, nullable=True))
    filename: str | None = None

    status: str = "saved"
    applied_at: datetime | None = None
    created_at: datetime = Field(default_factory=now)
    notes: str | None = None

    # The posting's facts in separate fields (posted, pay, stack, interview
    # stages...), so the page can show them as sections instead of one block of
    # text. Shape: info.Info. `notes` stays as free text for the person's own.
    info: dict = Field(default_factory=dict, sa_column=Column(JSON))
    # The people messaged about this posting, and what was sent to each and
    # when. On the row, like artifacts: read with their application, never
    # queried across. Shape: outreach.Contact.
    outreach: list[dict] = Field(default_factory=list, sa_column=Column(JSON))


class AppSetting(SQLModel, table=True):
    """One row: the provider chosen in Settings and the model it runs."""

    __tablename__ = "app_setting"

    id: int = Field(default=1, primary_key=True)
    provider: str = "ollama"  # ollama | claude_code
    model: str = ""


class SkillRun(SQLModel, table=True):
    """One headless `claude -p` run of a Job Search skill. See runs.py."""

    __tablename__ = "skill_run"
    __table_args__ = (
        CheckConstraint(
            "status IN ('" + "', '".join(RUN_STATUSES) + "')", name="skill_run_status"
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    skill: str
    args: str = ""
    status: str = "running"
    started_at: datetime = Field(default_factory=now)
    finished_at: datetime | None = None
    exit_code: int | None = None
    # Kept so a later cancel or startup cleanup can kill the process group.
    pid: int | None = None
    # The readable transcript, not the raw stream-json.
    output: str = ""
    error: str = ""
    # Claude's session, from the stream's init event: `claude --resume` continues it.
    session_id: str = ""


class GmailAccount(SQLModel, table=True):
    """One row: the connected Gmail account. See gmail.py."""

    __tablename__ = "gmail_account"

    id: int = Field(default=1, primary_key=True)
    email: str
    # Fernet ciphertext, never the token itself.
    refresh_token: str
    needs_reconnect: bool = False
    last_error: str = ""
    # The sync cursor: Gmail's history id as of the last good sync. A cursor,
    # not a timestamp, because mail does not arrive in date order.
    history_id: str = ""
    last_sync: datetime | None = None


class Mail(SQLModel, table=True):
    """One synced email. Unique on gmail_id, so a sync can run twice safely."""

    # SQLite's ALTER TABLE cannot add a CHECK, so a database made before these
    # columns has none: kinds are only ever written from MAIL_KINDS (mail.py).
    __table_args__ = (
        CheckConstraint(_one_of("kind", MAIL_KINDS), name="mail_kind"),
        CheckConstraint(_one_of("sorted_by", SORTED_BY), name="mail_sorted_by"),
    )

    id: int | None = Field(default=None, primary_key=True)
    gmail_id: str = Field(unique=True)
    thread_id: str = ""
    history_id: str = ""
    from_name: str = ""
    from_address: str = ""
    to: str = ""
    subject: str = ""
    snippet: str = ""
    # The text/plain part, else the HTML reduced to text; capped (gmail.BODY_CAP).
    body: str = ""
    # Gmail's internalDate, when Gmail received it.
    received: datetime
    labels: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    synced_at: datetime = Field(default_factory=now)
    # Set by mail.sort_all: None until sorted; `rule` names the rule that fired.
    kind: str | None = None
    sorted_by: str | None = None
    rule: str = ""
    application_id: int | None = Field(default=None, foreign_key="application.id", ondelete="SET NULL")
    needs_reply: bool = False
    from_me: bool = False
    linkedin_person: str = ""
    linkedin_company: str = ""
    linkedin_url: str = ""
    # Draft chat (mail.py): answer-writer's final text, the reply above a line
    # `---` and the missing facts below it; the Claude session it continues.
    draft: str | None = None
    draft_session: str = ""
    draft_used_at: datetime | None = None
    # The newest answer-writer run for it, so a reopened page rejoins a run still going.
    draft_run_id: int | None = None
    # LinkedIn has no sent mail to see, so Shehzar says so.
    marked_sent_at: datetime | None = None
    # Learning (mail.learn): his reply as sent, quoted history stripped, and
    # when a used draft was compared with it. Each email learns once.
    sent_text: str = ""
    learned_at: datetime | None = None


# Columns added after a database was first created. create_all never alters an
# existing table, so init_db adds these, after a backup.
ADDED_COLUMNS = {
    "application": {
        "fit_json": "JSON NOT NULL DEFAULT '{}'",
        "fit_provider": "VARCHAR NOT NULL DEFAULT ''",
        "cv_provider": "VARCHAR NOT NULL DEFAULT ''",
        "info": "JSON NOT NULL DEFAULT '{}'",
        "outreach": "JSON NOT NULL DEFAULT '[]'",
    },
    "gmail_account": {
        "history_id": "VARCHAR NOT NULL DEFAULT ''",
        "last_sync": "DATETIME",
    },
    "mail": {
        "kind": "VARCHAR",
        "sorted_by": "VARCHAR",
        "rule": "VARCHAR NOT NULL DEFAULT ''",
        "application_id": "INTEGER REFERENCES application(id) ON DELETE SET NULL",
        "needs_reply": "BOOLEAN NOT NULL DEFAULT 0",
        "from_me": "BOOLEAN NOT NULL DEFAULT 0",
        "linkedin_person": "VARCHAR NOT NULL DEFAULT ''",
        "linkedin_company": "VARCHAR NOT NULL DEFAULT ''",
        "linkedin_url": "VARCHAR NOT NULL DEFAULT ''",
        "draft": "VARCHAR",
        "draft_session": "VARCHAR NOT NULL DEFAULT ''",
        "draft_used_at": "DATETIME",
        "draft_run_id": "INTEGER",
        "marked_sent_at": "DATETIME",
        "sent_text": "VARCHAR NOT NULL DEFAULT ''",
        "learned_at": "DATETIME",
    },
    "skill_run": {
        "session_id": "VARCHAR NOT NULL DEFAULT ''",
    },
}


def current_profile(session) -> "ProfileSource | None":
    """
    The profile in use: the newest row. profile_source is an append-only log, so
    an unordered first() returns v1 and silently scores against an old file.
    """
    from sqlmodel import select

    return session.exec(select(ProfileSource).order_by(ProfileSource.id.desc())).first()
