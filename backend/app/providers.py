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
import os
import re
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
# Model ids `claude --model` takes, newest first, as (id, label). "" leaves
# the choice to Claude Code. ponytail: hand-kept list, add new models here
# when Anthropic ships them; a plan without access to one fails at Test.
CLAUDE_MODELS = (
    ("", "Claude Code's default"),
    ("claude-fable-5-2", "Fable 5.2"),
    ("claude-fable-5-1", "Fable 5.1"),
    ("claude-fable-5", "Fable 5"),
    ("claude-opus-5-5", "Opus 5.5"),
    ("claude-opus-5", "Opus 5"),
    ("claude-opus-4-8", "Opus 4.8"),
    ("claude-opus-4-7", "Opus 4.7"),
    ("claude-opus-4-6", "Opus 4.6"),
    ("claude-sonnet-5-5", "Sonnet 5.5"),
    ("claude-sonnet-5", "Sonnet 5"),
    ("claude-sonnet-4-6", "Sonnet 4.6"),
    ("claude-haiku-5-5", "Haiku 5.5"),
    ("claude-haiku-4-5", "Haiku 4.5"),
)
CLAUDE_IDS = [model for model, _ in CLAUDE_MODELS]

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
                raise HTTPException(504, "Claude Code took too long to answer. Try again, or pick a faster model such as Sonnet or Haiku.") from error

        try:
            out = json.loads(done.stdout)
        except ValueError:
            reason = (done.stderr or done.stdout).strip().splitlines()
            raise HTTPException(502, self.plain(reason[-1] if reason else ""))
        if out.get("is_error"):
            raise HTTPException(502, self.plain(str(out.get("result") or "")))

        if isinstance(out.get("structured_output"), dict):
            return out["structured_output"]
        try:
            return _json(str(out.get("result") or ""))
        except ValueError as error:
            raise Unreadable("Claude Code answered in prose, not JSON.") from error


    def plain(self, message: str) -> str:
        """What went wrong and what to do about it, instead of the raw API error."""
        said = message.lower()
        if any(word in said for word in ("authenticat", "login", "oauth", "api key", "401")):
            return ("Claude Code is signed out: its sign-in has expired. Open a terminal, run "
                    "`claude`, type /login and sign in, then press Test connection again.")
        if "newer is required" in said or "claude update" in said:
            return (f"The Claude Code that Hired runs ({claude_binary()}) is too old for this model. "
                    "Run `claude update` in a terminal, then restart Hired with `bin/hired restart`.")
        if any(word in said for word in ("usage limit", "rate limit", "429", "quota")):
            return ("You have used up your Claude allowance for now. Wait until it resets, "
                    "or switch to a smaller model such as Haiku or to the local model.")
        if "model" in said and any(word in said for word in ("not found", "not exist", "access", "invalid", "404")):
            name = dict(CLAUDE_MODELS).get(self.model) or "the default model"
            return (f"Your Claude account cannot use {name}. Pick another model "
                    "and test again.")
        if any(word in said for word in ("overloaded", "529", "500", "503")):
            return "Claude is busy right now. Wait a minute and try again."
        return f"Claude Code could not answer. It said: {message.strip() or 'nothing'}"


class Demo(Provider):
    """Canned answers, so a demo spends nothing and needs no network."""

    name = "demo"
    label = "Demo"

    def run(self, prompt: str, schema: dict[str, Any], read_dir: Path | None = None) -> dict:
        from . import demo

        return demo.answer(schema, prompt)


# Where installers put `claude`, for when Hired was started from a shell whose
# PATH lacks it: with nvm, the active Node version may not be the one claude was
# installed under, and an app launched from Finder or launchd gets a bare PATH.
INSTALL_DIRS = (
    ".nvm/versions/node/*/bin", ".claude/local", ".local/bin", ".npm-global/bin",
    ".volta/bin", ".bun/bin", "/opt/homebrew/bin", "/usr/local/bin",
)

_found: str | None = None


def _candidates() -> list[str]:
    folders = os.environ.get("PATH", "").split(os.pathsep)
    for pattern in INSTALL_DIRS:
        root = Path("/") if pattern.startswith("/") else Path.home()
        folders += sorted(str(p) for p in root.glob(pattern.lstrip("/")))
    found = []
    for folder in folders:
        path = str(Path(folder) / "claude")
        if os.access(path, os.X_OK) and path not in found:
            found.append(path)
    return found


def _newest_claude() -> str | None:
    """
    The newest `claude` on PATH or in a usual install folder. With nvm there is
    one per Node version, and the first found can be an old one that refuses new
    models. A hit is kept until it disappears; a miss is never kept, so
    installing claude works without restarting Hired.
    """
    global _found
    if _found and os.access(_found, os.X_OK):
        return _found

    def version(path: str) -> tuple[int, ...]:
        try:
            out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=10).stdout
        except Exception:  # noqa: BLE001 — a broken install just loses
            return ()
        match = re.match(r"(\d+)\.(\d+)\.(\d+)", out.strip())
        return tuple(map(int, match.groups())) if match else ()

    _found = max(_candidates(), key=version, default=None)
    return _found


def claude_binary() -> str:
    configured = get_settings().claude_path
    if configured:
        if Path(configured).exists():
            return configured
        raise HTTPException(
            503,
            f"HIRED_CLAUDE_PATH is set to {configured}, which does not exist. Fix it to the "
            "output of `which claude` in a terminal, or remove it so Hired finds claude itself, "
            "then run `bin/hired restart`.",
        )
    found = _newest_claude()
    if not found:
        raise HTTPException(
            503,
            "Claude Code isn't installed anywhere Hired looks (your PATH, nvm, ~/.claude/local, "
            "~/.local/bin, Homebrew). Install it with `npm install -g @anthropic-ai/claude-code`, "
            "or set HIRED_CLAUDE_PATH to the output of `which claude`. No restart needed after installing.",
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
    # Claude Code's own aliases, each the latest of its family. "" is
    # whatever Claude Code itself defaults to.
    claude_models: list[tuple[str, str]] = list(CLAUDE_MODELS)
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


def _checked(body: ProviderSetting) -> Provider:
    """The provider a request names, checked: the model is handed to Ollama or to claude."""
    model = body.model.strip()
    if body.provider == "ollama":
        if not model:
            raise HTTPException(422, "Pick a local model.")
        if model not in local_models():
            raise HTTPException(422, f"Ollama has no model called {model}. Pull it with `ollama pull {model}`.")
        return Ollama(model)
    if body.provider == "claude_code":
        if model not in CLAUDE_IDS:
            raise HTTPException(422, f"Hired does not know a Claude model called {model!r}. Pick one from the list.")
        return ClaudeCode(model)
    raise HTTPException(422, f"Unknown provider {body.provider!r}. One of: {', '.join(PROVIDERS)}.")


@router.put("/provider")
def put_provider(body: ProviderSetting, session: SessionDep) -> ProviderInfo:
    chosen = _checked(body)
    row = session.get(AppSetting, 1) or AppSetting(id=1)
    row.provider, row.model = chosen.name, chosen.model
    session.add(row)
    session.commit()
    return get_provider(session)


@router.post("/provider/test")
def test_provider(body: ProviderSetting, session: SessionDep) -> dict:
    """
    One tiny call to the provider on screen, saved or not, so a broken login
    shows here rather than mid-application. Testing the saved one instead
    answered "Connected: granite" for an unsaved Claude Code choice.
    """
    chosen = current(session) if get_settings().demo else _checked(body)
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
