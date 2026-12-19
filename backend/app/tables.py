"""Database tables (profile versions, applications) and UTC timestamp helpers."""

from datetime import date, datetime, timezone

from sqlalchemy import CheckConstraint, Column, LargeBinary, UniqueConstraint
from sqlmodel import JSON, Field, SQLModel

STATUSES = ("saved", "skipped", "applied", "replied", "interview", "rejected", "offer")

RUN_STATUSES = ("running", "done", "failed", "cancelled", "interrupted")

SENT = ("applied", "replied", "interview", "rejected", "offer")

# Mail kinds and who set one. See mail.py.
MAIL_KINDS = (
    "interview", "rejection", "recruiter", "linkedin_message", "linkedin_accept",
    "github_comment", "github_merged", "other",
)
SORTED_BY = ("rule", "model", "you")


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IS NULL OR {column} IN ('" + "', '".join(values) + "')"


def now() -> datetime:
    """Naive UTC, since SQLite drops tzinfo; stamp() adds it back."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def stamp(value: datetime | None) -> str | None:
    """ISO string marked UTC, so browsers do not read it as local time."""
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def local(utc: datetime) -> datetime:
    """A stored UTC time in the machine's local time."""
    return utc.replace(tzinfo=timezone.utc).astimezone()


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


class SkillSummary(SQLModel, table=True):
    """Claude's summary of one skill's SKILL.md, current while `hash` matches the file. See skills.py."""

    __tablename__ = "skill_summary"

    skill: str = Field(primary_key=True)  # the folder name
    hash: str  # sha256 of the SKILL.md the run started from
    summary: str
    reads: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    writes: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    updated_at: datetime = Field(default_factory=now)


class SkillChange(SQLModel, table=True):
    """One open skill change: a read-only chat with Claude about one skill (ADR 0007). See skills.py."""

    __tablename__ = "skill_change"

    id: int | None = Field(default=None, primary_key=True)
    skill: str = Field(unique=True)  # the folder name: one open change per skill
    base_hash: str  # sha256 of SKILL.md when the change started
    session_id: str = ""  # Claude's, for --resume
    messages: list[dict] = Field(default_factory=list, sa_column=Column(JSON))  # [{role, text}]
    proposal: str = ""  # the written-up SKILL.md, empty until Write it up
    run_id: int | None = None  # the current turn's run
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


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
    # The interview process an interview or rejection mail is about (feature 11).
    process_id: int | None = Field(default=None, foreign_key="interview_process.id", ondelete="SET NULL")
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


class QueueMark(SQLModel, table=True):
    """Shehzar's mark on a Today row, by its key. See today.py."""

    __tablename__ = "queue_mark"
    __table_args__ = (CheckConstraint("state IN ('done', 'dismissed')", name="queue_mark_state"),)

    key: str = Field(primary_key=True)
    state: str
    # The local day it was marked (today.local_day), not a UTC instant: done
    # rows show only on that day, and "day" is the app's local date.
    marked_at: date


PICK_STATES = ("picked", "started", "dropped")


class OssPick(SQLModel, table=True):
    """An open-source issue suggested to work on, written by the oss-picks skill
    through cli.py oss-pick (oss.py). The CLI and the page own every field
    (docs/adr/0008-switched-skills-end-their-import.md)."""

    __tablename__ = "oss_pick"
    __table_args__ = (
        CheckConstraint("state IN ('" + "', '".join(PICK_STATES) + "')", name="oss_pick_state"),
    )

    id: int | None = Field(default=None, primary_key=True)
    # The natural key: the issue URL, bare (no query string or trailing slash).
    url: str = Field(unique=True)
    repo: str  # owner/repo
    number: int
    title: str = ""
    note: str = ""
    minutes: int = 60
    do_today: bool = False
    # Its order on the page: the order picks were added.
    position: int = 0
    state: str = "picked"
    picked_at: datetime = Field(default_factory=now)
    started_at: datetime | None = None
    dropped_at: datetime | None = None


PR_STATES = ("open", "merged", "adapted", "closed", "blocked")
PR_ENDED = ("merged", "adapted")  # terminal: a PR that merged or was adapted stays so
PR_DATED = (*PR_ENDED, "closed")  # the states that carry an ended date


class OssPr(SQLModel, table=True):
    """A pull request Shehzar opened on an open-source repo, written by the oss
    skills through cli.py oss-pr (oss.py). The CLI and the page own every field
    (docs/adr/0008-switched-skills-end-their-import.md)."""

    __tablename__ = "oss_pr"
    __table_args__ = (
        CheckConstraint("state IN ('" + "', '".join(PR_STATES) + "')", name="oss_pr_state"),
    )

    id: int | None = Field(default=None, primary_key=True)
    # The natural key: the PR URL, bare (no query string or trailing slash).
    url: str = Field(unique=True)
    repo: str  # owner/repo
    number: int
    issue: int | None = None
    title: str = ""
    opened: date | None = None
    state: str = "open"
    ended: date | None = None  # merged, adapted or closed
    last_review: datetime | None = None  # a person's newest comment (the mail hook)
    # The interview write-up, from oss-contributions.md.
    problem: str = ""
    fix: str = ""
    tech: str = ""
    angle: str = ""
    story: str = ""


PROJECT_STATUSES = ("suggested", "active", "paused", "dropped")


class OssProject(SQLModel, table=True):
    """An open-source repo looked at as a place to contribute (GLOSSARY.md: OSS
    project), with MD notes. Watched ones are the watch list /oss-picks scans.
    Written through cli.py oss-project (oss.py); docs/adr/0008."""

    __tablename__ = "oss_project"
    __table_args__ = (
        CheckConstraint("status IN ('" + "', '".join(PROJECT_STATUSES) + "')", name="oss_project_status"),
    )

    id: int | None = Field(default=None, primary_key=True)
    repo: str = Field(unique=True)  # owner/repo, the natural key
    status: str = "suggested"
    watched: bool = False
    notes: str = ""  # MD
    added: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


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
        "process_id": "INTEGER REFERENCES interview_process(id) ON DELETE SET NULL",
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


EVENT_KINDS = ("hackathon", "meetup", "volunteering")
DECISIONS = ("joined", "skipped")


class Event(SQLModel, table=True):
    """A hackathon, meetup or volunteering role, written by the hackathons and
    volunteer-search skills through cli.py event (events.py). The CLI and the
    page own every field (docs/adr/0008-switched-skills-end-their-import.md)."""

    __table_args__ = (
        CheckConstraint("kind IN ('" + "', '".join(EVENT_KINDS) + "')", name="event_kind"),
        CheckConstraint(_one_of("decision", DECISIONS), name="event_decision"),
    )

    id: int | None = Field(default=None, primary_key=True)
    kind: str
    # The natural key: the name, lower case, no parentheses, whitespace collapsed.
    key: str = Field(unique=True)
    name: str
    where: str = ""
    dates: str = ""  # the raw dates text; start, end and deadline are parsed from it
    start: date | None = None
    end: date | None = None
    deadline: date | None = None
    fit: int | None = None  # 0 to 10
    status: str = ""
    decision: str | None = None
    committed: bool = False  # volunteering only
    link: str = ""
    note: str = ""
    details: str = ""  # the write-up, MD
    log: str = ""  # the event log, MD
    updated_at: datetime = Field(default_factory=now)


class Lesson(SQLModel, table=True):
    """One hackathon lesson: a bullet of hackathons/lessons.md, or an Event notes
    section that matches no event (events.py). Only ever added, never deleted."""

    __table_args__ = (UniqueConstraint("day", "text", name="lesson_day_text"),)

    id: int | None = Field(default=None, primary_key=True)
    day: date
    event: str  # the event's name as written, or the notes heading
    text: str


# A match's rating and the fit score Keep gives it (the job-search skill's mapping), best first.
RATING_SCORES = {"Strong": 8, "Good": 6, "Stretch": 4}
RATINGS = tuple(RATING_SCORES)


class JobMatch(SQLModel, table=True):
    """A posting a /job-search round found, added with cli.py add-match
    (jobs.py); triage deletes the row (GLOSSARY.md: Match). A field the skill
    didn't give is None."""

    __tablename__ = "job_match"
    __table_args__ = (CheckConstraint("rating IN ('" + "', '".join(RATINGS) + "')", name="job_match_rating"),)

    id: int | None = Field(default=None, primary_key=True)
    url: str = Field(unique=True)  # the natural key, as jobs.bare: tracking parameters and trailing slash dropped
    company: str
    role: str
    rating: str
    source: str  # the board, from the URL's host
    where: str | None = None
    pay: str | None = None
    posted: str | None = None  # free text, as written
    why_fits: str | None = None
    watch_out: str | None = None
    how_to_apply: str | None = None
    details: str | None = None  # the whole facts line, so nothing parsed is lost
    posting: str = ""  # empty for imported matches
    found: date  # from the file name
    created_at: datetime = Field(default_factory=now)


class Startup(SQLModel, table=True):
    """A company the startup scout found, saved through `cli.py add-startup`
    (startups.py; GLOSSARY.md: Startup; docs/adr/0004, 0008)."""

    id: int | None = Field(default=None, primary_key=True)
    company_key: str = Field(unique=True)  # jobs.company_key of the name
    name: str
    city: str | None = None
    team_size: str | None = None  # free text, as written
    what: str  # what they make, the one-liner
    raised: str | None = None
    raised_link: str | None = None  # the first URL on the Raised line
    fit: str | None = None
    contribution: str | None = None
    person: str | None = None
    jobs_page: str | None = None  # split out of the Person line
    open_source: str | None = None
    rank: int  # its number in the file
    found: date  # from the file name
    reached_out_at: datetime | None = None
    created_at: datetime = Field(default_factory=now)


STARTUP_SEEN_KINDS = ("looked", "skipped")


class StartupSeen(SQLModel, table=True):
    """A company the startup scout must not find again (startups.py; GLOSSARY.md:
    Looked-at startup, Skipped startup; docs/adr/0004). Keyed on the company
    alone, and separate from the jobs Seen table: only `skipped` hides a startup."""

    __tablename__ = "startup_seen"
    __table_args__ = (
        CheckConstraint("kind IN ('" + "', '".join(STARTUP_SEEN_KINDS) + "')", name="startup_seen_kind"),
        UniqueConstraint("kind", "company_key", name="startup_seen_key"),
    )

    id: int | None = Field(default=None, primary_key=True)
    company_key: str  # jobs.company_key
    company: str  # as written, for display
    kind: str
    created_at: datetime = Field(default_factory=now)


BOARD_STATUSES = ("use", "sometimes", "dead")


class Board(SQLModel, table=True):
    """A place job search looks for postings (GLOSSARY.md: Board). Added in the
    Boards tab or with cli.py board add; Hired owns it (docs/adr/0004)."""

    __table_args__ = (CheckConstraint(_one_of("status", BOARD_STATUSES), name="board_status"),)

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    url: str | None = None
    notes: str
    status: str
    enabled: bool
    last_searched: date | None = None
    created_at: datetime = Field(default_factory=now)


SEEN_KINDS = ("skipped", "blocked", "dropped")


class Seen(SQLModel, table=True):
    """A posting that must not come back as a match (jobs.py; GLOSSARY.md: Seen,
    docs/adr/0003, 0009). A skipped or dropped role is keyed on company + role (and
    its URL), a dropped one with the skill's reason; a blocked company on the
    company alone, with role_key empty and a reason."""

    __tablename__ = "seen"
    __table_args__ = (
        CheckConstraint("kind IN ('" + "', '".join(SEEN_KINDS) + "')", name="seen_kind"),
        # One blocked row per company (role_key ""), one skipped or dropped row per company + role.
        UniqueConstraint("kind", "company_key", "role_key", name="seen_key"),
    )

    id: int | None = Field(default=None, primary_key=True)
    company_key: str  # jobs.company_key
    role_key: str = ""  # jobs.role_key; empty for a blocked company
    url: str | None = None  # bare, as jobs.bare
    kind: str
    reason: str | None = None
    company: str  # as written, for display
    role: str | None = None
    created_at: datetime = Field(default_factory=now)


JOB_KINDS = ("keep",)
JOB_STATUSES = ("waiting", "queued", "running", "done", "failed")


class Job(SQLModel, table=True):
    """Work Hired does in the background for one application, one step at a
    time (work.py; docs/adr/0005; GLOSSARY.md: Job). `steps` names the steps,
    `at` is the index of the current one; `waiting` means it waits for Shehzar."""

    __table_args__ = (
        CheckConstraint("kind IN ('" + "', '".join(JOB_KINDS) + "')", name="job_kind"),
        CheckConstraint("status IN ('" + "', '".join(JOB_STATUSES) + "')", name="job_status"),
    )

    id: int | None = Field(default=None, primary_key=True)
    kind: str
    # No foreign key: Delete it removes the job with its application, and a job
    # for an application deleted from its page fails at its next step.
    application_id: int | None = None
    steps: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    at: int = 0
    status: str = "queued"
    error: str = ""
    created_at: datetime = Field(default_factory=now)
    started_at: datetime | None = None
    finished_at: datetime | None = None


NEXT_LABELS = ("time pending", "not booked")


class InterviewProcess(SQLModel, table=True):
    """Everything with one company from the first interview step on, imported
    from interview/tracker.md (interviews.py). The tracker owns company, role and
    the stage and next text; Hired owns stages, current, next_date, next_label
    and the prep items (docs/adr/0002, "Interview processes")."""

    __tablename__ = "interview_process"
    __table_args__ = (CheckConstraint(_one_of("next_label", NEXT_LABELS), name="interview_next_label"),)

    id: int | None = Field(default=None, primary_key=True)
    # The normalised company: lower case, no parentheses or punctuation, whitespace collapsed.
    key: str = Field(unique=True)
    company: str
    role: str = ""
    stage_text: str = ""
    next_text: str = ""
    closed_reason: str | None = None  # None while active
    closed_on: date | None = None
    # Hired-owned: a re-import never writes these.
    stages: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    current: int | None = None  # index into stages
    next_date: date | None = None
    next_label: str = "not booked"  # shown when there's no next_date
    application_id: int | None = Field(default=None, foreign_key="application.id", ondelete="SET NULL")
    updated_at: datetime = Field(default_factory=now)


class PrepItem(SQLModel, table=True):
    """One thing to get ready before a process's next stage. Hired-owned only."""

    __tablename__ = "prep_item"

    id: int | None = Field(default=None, primary_key=True)
    process_id: int = Field(foreign_key="interview_process.id", ondelete="CASCADE")
    text: str
    done: bool = False
    position: int = 0


class AnswerSheet(SQLModel, table=True):
    """An interview/<slug>-answers.md file. The file owns it until ticket 06 ends the import; cli.py writes it too."""

    __tablename__ = "answer_sheet"

    id: int | None = Field(default=None, primary_key=True)
    process_id: int = Field(foreign_key="interview_process.id", ondelete="CASCADE")
    file: str = Field(unique=True)
    text: str = ""  # MD


class AskedQuestion(SQLModel, table=True):
    """A question asked in a process, imported or logged; one copy per process."""

    __tablename__ = "asked_question"
    __table_args__ = (UniqueConstraint("process_id", "question", name="asked_question_process_question"),)

    id: int | None = Field(default=None, primary_key=True)
    process_id: int = Field(foreign_key="interview_process.id", ondelete="CASCADE")
    question: str
    answer: str = ""
    asked_on: date | None = None
    # Logged through the API or cli.py (Hired-owned, keeps its process); False for one
    # imported from interview/*-asked-questions.md, which the file owns.
    logged: bool = False


class Story(SQLModel, table=True):
    """One section of interview/story-bank.md. The file owns it until ticket 06 ends the import; cli.py writes it too."""

    id: int | None = Field(default=None, primary_key=True)
    key: str = Field(unique=True)
    title: str
    body: str = ""
    position: int = 0


class InterviewPlatform(SQLModel, table=True):
    """One section of the interview platform files. The files own it until ticket 06 ends the import; cli.py writes it too."""

    __tablename__ = "interview_platform"

    id: int | None = Field(default=None, primary_key=True)
    key: str = Field(unique=True)  # the name before its parenthesis, normalised
    name: str
    body: str = ""
    position: int = 0


CHANNELS = ("linkedin", "email", "other")
STOPPED_REASONS = ("by_hand", "no_reply")


class Person(SQLModel, table=True):
    """Someone Shehzar reached out to (GLOSSARY.md: Person), with or without an
    application. Progress is dates; the status is derived (people.state), never
    stored. Every import only fills what is empty (docs/adr/0006)."""

    __table_args__ = (
        CheckConstraint(_one_of("channel", CHANNELS), name="person_channel"),
        CheckConstraint(_one_of("stopped_reason", STOPPED_REASONS), name="person_stopped_reason"),
    )

    id: int | None = Field(default=None, primary_key=True)
    name: str
    key: str = Field(unique=True)  # people.name_key(name)
    company: str = ""
    title: str = ""
    channel: str = "linkedin"
    link: str = ""  # a LinkedIn URL or email, only when a public page showed it
    application_id: int | None = Field(default=None, foreign_key="application.id", ondelete="SET NULL")
    notes: str = ""
    # Shape: outreach.Message. Nothing queries across messages.
    messages: list[dict] = Field(default_factory=list, sa_column=Column(JSON))
    legacy_id: str | None = None  # the id of its contact in Application.outreach
    sent_on: date | None = None
    accepted_on: date | None = None
    messaged_on: date | None = None  # the longer message
    followed_up_on: date | None = None
    replied_on: date | None = None
    stopped_on: date | None = None
    stopped_reason: str | None = None
    follow_up_due: date | None = None  # set by the skill, the log or Sent; wins over the computed date
    created_at: datetime = Field(default_factory=now)
