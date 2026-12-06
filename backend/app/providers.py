"""
The engines that answer Hired's tasks, and the setting that picks one.

Every provider takes a prompt and a JSON schema and returns one JSON object.
None of them validates the answer: tasks.py does that, the same way for all of
them, so swapping the engine never changes what may be saved.

  ollama       a model on this machine. Free, private, slower, weaker.
  claude_code  `claude -p` with the user's own Claude Code login.

An Anthropic API key provider would be a third class here with the same run().
"""

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .db import SessionDep
from .settings import get_settings
from .tables import AppSetting

PROVIDERS = ("ollama", "claude_code")

# A local call generates at about 10 tokens a second, and a fit wants ~1,500.
LOCAL_TIMEOUT = 600.0
# claude -p on a 20k-token profile answers in about a minute; the profile task
# reads a whole repository first.
CLAUDE_TIMEOUT = 300
CLAUDE_READ_TIMEOUT = 900

# A loaded 8B model is itself about a third of 16GB, so the floor is what is
# left beyond it.
MIN_FREE_PCT = 15
MIN_BATTERY_PCT = 30

_LOCAL = httpx.Client(timeout=LOCAL_TIMEOUT)


class Unreadable(Exception):
    """The provider answered, but not with JSON. Worth one more ask."""


class Provider:
    name = ""
    label = ""
    # Small models cannot hold the whole profile, so tasks.py sends them only
    # the sections a posting needs.
    small = False
    # Whether it can read a folder on disk, which the profile task needs.
    reads_files = False

    def __init__(self, model: str = ""):
        self.model = model

    def run(self, prompt: str, schema: dict[str, Any], read_dir: Path | None = None) -> dict:
        raise NotImplementedError

    @property
    def served(self) -> str:
        """The model name saved on a row: the model, or the provider when it picks."""
        return self.model or self.name


class Ollama(Provider):
    name = "ollama"
    label = "Local model (Ollama)"
    small = True

    def run(self, prompt: str, schema: dict[str, Any], read_dir: Path | None = None) -> dict:
        settings = get_settings()
        if not self.model:
            raise HTTPException(503, "No local model is chosen. Pick one in Settings.")
        # The floor is about loading a model, not using one already resident.
        if (reason := unhealthy()) and not loaded(self.model):
            raise HTTPException(503, f"Not running a local model right now: {reason}")

        body = {
            "model": self.model,
            "stream": False,
            "format": schema,
            # Generation is the whole expense locally, and reasoning tokens
            # cost the same as useful ones.
            "think": False,
            # temperature 0: the same posting read twice gives the same answer.
            "options": {"num_ctx": settings.ollama_ctx, "temperature": 0},
            "messages": [{"role": "user", "content": prompt}],
        }
        try:
            response = _LOCAL.post(f"{settings.ollama_url}/api/chat", json=body)
            if response.status_code >= 400:
                body.pop("think")  # the model has no thinking mode to turn off
                response = _LOCAL.post(f"{settings.ollama_url}/api/chat", json=body)
        except httpx.TimeoutException as error:
            raise HTTPException(504, "The local model took too long.") from error
        except httpx.HTTPError as error:
            raise HTTPException(503, "Could not reach Ollama. Start it with `ollama serve`.") from error

        if response.status_code == 404:
            raise HTTPException(502, f"No model called {self.model}. Pull it with `ollama pull`.")
        if response.status_code >= 400:
            raise HTTPException(502, f"The local model refused the request. HTTP {response.status_code}.")
        try:
            return _json(response.json()["message"]["content"])
        except (KeyError, TypeError, ValueError) as error:
            raise Unreadable(f"{self.model} returned something that is not JSON.") from error


class ClaudeCode(Provider):
    name = "claude_code"
    label = "Claude Code"
    reads_files = True

    def run(self, prompt: str, schema: dict[str, Any], read_dir: Path | None = None) -> dict:
        binary = claude_binary()
        command = [
            binary, "-p",
            "--output-format", "json",
            "--json-schema", json.dumps(schema),
            "--no-session-persistence",
            # None of the user's own hooks, plugins, MCP servers or CLAUDE.md
            # files: they would change the answer and slow every call.
            "--setting-sources", "",
            "--strict-mcp-config",
        ]
        if self.model:
            command += ["--model", self.model]
        if read_dir:
            # Read-only, and only inside the folder it was given.
            command += ["--tools", "Read,Grep,Glob", "--add-dir", str(read_dir),
                        "--permission-mode", "dontAsk"]
        else:
            # A posting is text from a stranger. With no tools, an instruction
            # hidden in one can change an answer, which validation then checks,
            # but cannot touch this machine.
            command += ["--tools", ""]

        with tempfile.TemporaryDirectory() as empty:
            try:
                done = subprocess.run(
                    command,
                    input=prompt,
                    capture_output=True,
                    text=True,
                    cwd=read_dir or empty,
                    timeout=CLAUDE_READ_TIMEOUT if read_dir else CLAUDE_TIMEOUT,
                )
            except subprocess.TimeoutExpired as error:
                raise HTTPException(504, "Claude Code took too long.") from error

        try:
            out = json.loads(done.stdout)
        except ValueError:
            reason = (done.stderr or done.stdout).strip().splitlines()
            raise HTTPException(502, f"Claude Code failed. {reason[-1] if reason else ''}".strip())
        if out.get("is_error"):
            message = str(out.get("result") or "unknown error")
            if "authenticat" in message.lower() or "login" in message.lower():
                message += " Run `claude` in a terminal and sign in again."
            raise HTTPException(502, f"Claude Code refused: {message}")

        if isinstance(out.get("structured_output"), dict):
            return out["structured_output"]
        try:
            return _json(str(out.get("result") or ""))
        except ValueError as error:
            raise Unreadable("Claude Code answered in prose, not JSON.") from error


class Demo(Provider):
    """Canned answers, so a demo spends nothing and needs no network."""

    name = "demo"
    label = "Demo"

    def run(self, prompt: str, schema: dict[str, Any], read_dir: Path | None = None) -> dict:
        from . import demo

        return demo.answer(schema, prompt)


def claude_binary() -> str:
    configured = get_settings().claude_path
    found = configured or shutil.which("claude")
    if not found or not Path(found).exists():
        raise HTTPException(
            503,
            "Claude Code is not installed where Hired can see it. Install it, or set "
            "HIRED_CLAUDE_PATH to the output of `which claude`.",
        )
    return found


def _json(text: str) -> dict:
    """The object in a reply. Tolerates a ```json fence, which some models add."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    found = json.loads(fenced.group(1) if fenced else text[text.find("{") : text.rfind("}") + 1])
    if not isinstance(found, dict):
        raise ValueError("not an object")
    return found


def current(session) -> Provider:
    """The provider chosen in Settings, or the local default before anything is chosen."""
    if get_settings().demo:
        return Demo("demo")
    row = session.get(AppSetting, 1)
    if row is None:
        return Ollama(get_settings().ollama_model)
    if row.provider == "claude_code":
        return ClaudeCode(row.model)
    return Ollama(row.model or get_settings().ollama_model)


def local_models() -> list[str]:
    try:
        tags = _LOCAL.get(f"{get_settings().ollama_url}/api/tags", timeout=5).json()
        return sorted(m["name"] for m in tags.get("models") or [])
    except Exception:  # noqa: BLE001 — Ollama being down only means no list
        return []


def unhealthy() -> str | None:
    """Why it is a bad moment to load a model on this Mac, or None. macOS only."""

    def sh(*cmd: str) -> str:
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
        except Exception:  # noqa: BLE001
            return ""

    battery = sh("pmset", "-g", "batt")
    charge = re.search(r"(\d+)%", battery)
    if battery and "AC Power" not in battery and charge and int(charge[1]) < MIN_BATTERY_PCT:
        return f"the battery is at {charge[1]}%, plug the charger in"
    # ponytail: pmset reports OS-level throttling only; real temperatures need sudo.
    limit = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", sh("pmset", "-g", "therm"))
    if limit and int(limit[1]) < 100:
        return "the Mac is thermally throttling, let it cool"
    free = sh("sysctl", "-n", "kern.memorystatus_level").strip()
    if free.isdigit() and int(free) < MIN_FREE_PCT:
        return f"only {free}% of memory is free"
    return None


def loaded(model: str) -> bool:
    try:
        running = _LOCAL.get(f"{get_settings().ollama_url}/api/ps", timeout=3).json()
        return any(m.get("name") == model for m in running.get("models") or [])
    except Exception:  # noqa: BLE001
        return False


# ---------- the Settings routes ----------

router = APIRouter(prefix="/settings", tags=["settings"])


class ProviderSetting(BaseModel):
    provider: str
    model: str = ""


class ProviderInfo(ProviderSetting):
    # The models Ollama has pulled, for the picker. Empty when it is not running.
    local_models: list[str] = []
    demo: bool = False


@router.get("/provider")
def get_provider(session: SessionDep) -> ProviderInfo:
    chosen = current(session)
    return ProviderInfo(
        provider=chosen.name,
        model=chosen.model,
        local_models=local_models(),
        demo=get_settings().demo,
    )


@router.put("/provider")
def put_provider(body: ProviderSetting, session: SessionDep) -> ProviderInfo:
    if body.provider not in PROVIDERS:
        raise HTTPException(422, f"Unknown provider {body.provider!r}. One of: {', '.join(PROVIDERS)}.")
    model = body.model.strip()
    # Checked rather than trusted: the name is handed to Ollama or to claude.
    if body.provider == "ollama" and model and model not in local_models():
        raise HTTPException(422, f"Ollama has no model called {model}. Pull it with `ollama pull {model}`.")
    if body.provider == "claude_code" and model and not re.fullmatch(r"[\w.\-\[\]]+", model):
        raise HTTPException(422, "That is not a model name. Leave it empty for Claude Code's default.")

    row = session.get(AppSetting, 1) or AppSetting(id=1)
    row.provider, row.model = body.provider, model
    session.add(row)
    session.commit()
    return get_provider(session)


@router.post("/provider/test")
def test_provider(session: SessionDep) -> dict:
    """One tiny call, so a broken login shows here rather than mid-application."""
    chosen = current(session)
    try:
        answer = chosen.run(
            'Reply with JSON only: {"ok": true}',
            {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
        )
    except Unreadable as error:
        raise HTTPException(502, str(error)) from error
    if answer.get("ok") is not True:
        raise HTTPException(502, f"{chosen.label} answered, but not as asked.")
    return {"ok": True, "provider": chosen.name, "model": chosen.served}
