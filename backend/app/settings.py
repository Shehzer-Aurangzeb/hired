"""App settings, read from HIRED_* env vars and backend/.env."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="HIRED_",
        env_file=Path(__file__).resolve().parents[1] / ".env",
        extra="ignore",
    )

    database_url: str = "sqlite:///./hired.db"

    # No default: a shipped secret would let anyone forge sessions.
    secret_key: str

    # From `python -m app.hash_password`. Empty refuses every login.
    password_hash: str = ""

    cookie_secure: bool = False
    # Cross-site needs "none", which browsers only honour with cookie_secure.
    cookie_samesite: str = "lax"
    session_max_age: int = 60 * 60 * 24 * 14

    cors_origins: list[str] = ["http://localhost:4200"]

    chrome_path: str = ""

    # The local provider. ollama_model is only the default until a model is
    # chosen in Settings, which is stored in the database.
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "granite3.3:8b"

    # Ollama defaults to 4096 whatever the model was trained for, and silently
    # drops the front of anything longer: the model then scores a candidate it
    # never saw. The local path sends only the profile sections the posting
    # needs, which fits here with room to answer.
    # Costs memory: granite3.3:8b is 5.7GB at 4096, 7.1GB here, 7.8GB at 16384.
    ollama_ctx: int = 12288

    # The Claude Code provider runs this binary with the user's own login.
    # Empty finds `claude` on PATH. Set it when the backend's PATH differs from
    # the terminal's (nvm installs it under ~/.nvm).
    claude_path: str = ""

    # Where the Job Search skills live; runs start `claude -p` there. Missing
    # (as in Docker) means runs are unavailable.
    job_search_dir: str = "~/Downloads/Projects/Job Search"

    # Fabricated profile, fabricated history, canned model answers. The database
    # has to be in memory, checked below, so a demo cannot write over real data.
    demo: bool = False

    # Empty uses the defaults in profile_template.py.
    profile_template: str = ""
    claude_briefing: str = ""

    # The port Hired serves on (bin/hired reads HIRED_PORT too). Gmail's
    # sign-in comes back to http://127.0.0.1:<port>/api/gmail/callback.
    port: int = 8000

    # A Google "Desktop app" OAuth client, for reading Gmail. Either missing
    # means Gmail is not set up; Settings shows the steps.
    google_client_id: str = ""
    google_client_secret: str = ""


@lru_cache
def get_settings() -> Settings:
    settings = Settings()  # pyright: ignore[reportCallIssue]
    # Here rather than only in the launcher, because the launcher can be
    # bypassed and seeding demo applications over real ones cannot be undone.
    if settings.demo and settings.database_url not in ("sqlite://", "sqlite:///:memory:"):
        raise SystemExit(
            f"HIRED_DEMO is set but the database is {settings.database_url}. "
            "Demo mode only runs in memory, so it cannot touch real data."
        )
    return settings
