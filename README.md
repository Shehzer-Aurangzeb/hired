# hired

Paste a job posting, get a tailored one-page CV as a PDF, saved next to the
posting it was made for.

The app never invents a claim. Your experience lives in one master profile: a
fixed pool of bullets, each project with an explicit list of what can and
cannot be claimed. The model picks bullet ids, not prose, and the page is built
from your own sentences after the call. Every answer is checked before it is
saved: a requirement the fit calls met must quote the line of your profile that
proves it, and an id that does not exist is never printed.

You choose the engine: a free local model through Ollama, or Claude Code with
your own subscription. Both follow the same rules, kept in [prompts/](prompts).

## What it does

- **Fit check.** Reads the posting, scores it 1 to 10, lists what you meet
  (each citing a line of your master profile) and what you lack, and flags
  postings you have already applied to.
- **Generate.** Picks the title, projects and bullets that fit the posting,
  lets you swap any of them or regenerate, keeps it to one page, previews it and
  exports a PDF.
- **Applications.** Every CV you send is saved with its posting. Track status,
  follow-ups, notes and a daily target, and re-download any PDF.
- **Profile.** Edit the master profile as a form or as raw source, or point
  Claude Code at a project folder and review the evidence-backed edits it
  proposes. Every save is a version, with diffs and one-click restore.

## Stack

| Part | Tech |
| --- | --- |
| `backend/` | FastAPI, SQLModel on SQLite, Jinja + Playwright (Chromium) for the PDF |
| `frontend/` | Angular 20, standalone components, signals, Tailwind 4 |
| `landing/` | Astro, deployed separately on Vercel |
| Models | your choice in Settings: a local model through Ollama, or Claude Code (`claude -p`) |
| Run | `bin/hired` launcher, locally or in Docker |

The profile is Markdown headings around YAML, parsed with `yaml.safe_load`, no
model involved. The grammar is in [docs/parser_contract.md](docs/parser_contract.md)
and a full example in [docs/master_template.md](docs/master_template.md).

## Run it

You need either Docker, or Python 3, Node 20+ and pnpm. The `hired` command
works the same with both: with `backend/.venv` present it runs locally,
otherwise it runs in Docker.

```bash
git clone https://github.com/Shehzer-Aurangzeb/hired && cd hired
ln -s "$PWD/bin/hired" ~/.local/bin/hired   # any folder on your PATH works

hired setup    # creates backend/.env: secret key and password
hired          # builds, starts, opens http://127.0.0.1:8000
```

The first Docker start builds the image (about 1.4GB, a few minutes). Your
data lives in the `hired-data` Docker volume, so it survives rebuilds.

### Choosing the engine

Open **Settings** and pick one. **Test connection** makes one tiny call so a
broken setup shows there rather than mid-application. Each fit and CV is saved
with the provider and model that made it.

| | Local model (Ollama) | Claude Code |
| --- | --- | --- |
| Cost | free | your existing Claude Code subscription, no API key |
| Privacy | nothing leaves the machine | the posting and profile go to Anthropic under your account's terms |
| Speed | about 1 to 2 minutes a fit | about 30 to 90 seconds |
| Reads | only the profile sections the posting needs | the whole profile |
| Profile updates from a folder | no | yes |

**Local model.** Install [ollama](https://ollama.com), then:

```bash
ollama pull granite3.3:8b      # once, 4.9GB; any pulled model can be chosen
```

`hired` starts ollama if it is not already running and unloads the model when
you stop. A small model cannot hold a 20k-token profile, so for it Hired first
asks which projects matter to the posting, then sends only those plus your
identity, skills, education and gaps. Calls run at temperature 0 with an
explicit context window, `HIRED_OLLAMA_CTX` (12288 by default; Ollama otherwise
uses 4096 and silently drops the front of a longer prompt).

**Claude Code.** If `claude` works in your terminal, Hired can use it: it runs
`claude -p` with the login you already have, whether personal or a company
seat. Fit and CV calls run with no tools at all, since a posting is text from a
stranger; profile updates may only read the folder you name. If the server
cannot find `claude` on its PATH (nvm installs it under `~/.nvm`), set
`HIRED_CLAUDE_PATH` to the output of `which claude`. Docker cannot see your
login, so use Claude Code with a local run.

**Skill runs.** ⌘K "Run /<skill>" runs a Job Search skill with `claude -p` in
the background, in the folder `HIRED_JOB_SEARCH_DIR` names
(`~/Downloads/Projects/Job Search` by default), and the run log in the menu
footer shows its output. A run may use only an allowlist of tools, and may
write only inside that folder, never its `search/` helpers or `.claude/`;
`gh` is limited to read-only calls. Anything else is refused and the refusal
shows in the log. Runs need a local run, not Docker, and are off in
`hired demo`.

In Docker the app is containerised but ollama is not, because Docker Desktop
has no access to the Mac's GPU. Start it yourself with `ollama serve`; compose
points the container at `host.docker.internal` for you.

### Gmail

Settings → Gmail connects your Gmail with a read-only Google sign-in: Hired can
read mail, never send, change or delete it. The refresh token is stored
encrypted with a key derived from `HIRED_SECRET_KEY`; the short-lived access
token stays in the backend's memory and never reaches the browser. Disconnect
revokes Hired's access at Google and forgets the token. Gmail is off in
`hired demo`.

It needs a Google OAuth client you create once:

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project (for example, "Hired").
2. APIs & Services → Library → enable the **Gmail API**.
3. Google Auth Platform → Branding and Audience: user type **External**, app
   name "Hired", your email as support and developer contact. Under Data
   access, add the scope `https://www.googleapis.com/auth/gmail.readonly`.
   Leave publishing status at **Testing** and add your Gmail address under
   **Test users**.
4. Clients → Create client → application type **Desktop app**, name "Hired".
   Copy the client ID and client secret.
5. Put them in `backend/.env` as `HIRED_GOOGLE_CLIENT_ID=…` and
   `HIRED_GOOGLE_CLIENT_SECRET=…`, then run `bin/hired restart`.

Google sends you back to `http://127.0.0.1:<port>/api/gmail/callback`, on the
port Hired serves on (`HIRED_PORT`, 8000 by default). While the app is in
Testing, Google expires the sign-in after 7 days and Settings asks you to
reconnect; publishing it (unverified, for personal use) removes that limit but
shows an "unverified app" warning you click through.

### The rules, in one place

| File | Task |
| --- | --- |
| [prompts/fit.md](prompts/fit.md) | score a posting; every met item quotes a profile line |
| [prompts/cv.md](prompts/cv.md) | choose title, projects, bullets and skill order, as ids |
| [prompts/profile.md](prompts/profile.md) | propose master.md edits from a project folder, with evidence |
| [prompts/sections.md](prompts/sections.md) | for a small model, choose which projects to read |
| prompts/voice.md, email.md, answer.md | emails and application-form answers |

Every provider gets the same file, and every answer goes through the same
checks in `backend/app/tasks.py`. One that fails is asked for once more with the
reason; a second failure is shown as an error and nothing is saved.

The same rules work from a Claude Code chat in this repository:
`/fit <id>`, `/cv <id>` and `/profile <folder>` read the same prompt files and
save through the same checks (`python -m app.cli`), recorded as `claude_chat`.

Before each local call `hired` checks the machine: it declines when the battery
is under 30% and unplugged, when macOS reports thermal throttling, or when less
than 15% of memory is free. A loaded 8B model is about a third of 16GB, so that
floor is what is left beyond it.

```bash
hired stop | restart | status | log | backup | doctor | help
```

It listens on `127.0.0.1` only. `hired doctor` lists anything missing and how
to fix it. `hired backup` copies the database and your profile into
`backend/backups`.

On first run you land on `/setup`: paste an existing profile, upload a file,
or start from the template. The profile is stored in the database, not on disk.

### Without Docker

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cd .. && hired setup && hired
```

`hired` installs Chromium and the frontend packages on first run. To force
Docker even with a local setup, use `HIRED_DOCKER=1 hired`.

### Frontend development

```bash
bin/hired dev      # backend on 8000, ng serve on 4200 with a proxy
```

### Landing page

```bash
cd landing && pnpm install && pnpm dev
```

Its screenshots come from an invented profile, never a real one. To refresh
them after a UI change:

```bash
cd backend && .venv/bin/python ../landing/demo/capture.py
```

That builds a throwaway in-memory database, fills it from `backend/app/demo.py`,
and writes `landing/src/assets/shots/`. `bin/hired demo` serves the same data on
port 8001 if you want to click around it. Both need the local setup rather than
Docker, and neither can reach a real database: demo mode refuses to start
against anything but an in-memory one.

## Tests

```bash
cd backend && .venv/bin/python -m pytest
```

## Docs

- [docs/master_template.md](docs/master_template.md): every profile field, with examples
- [docs/master_interview_prompt.md](docs/master_interview_prompt.md): a prompt that interviews you and writes your profile
- [docs/parser_contract.md](docs/parser_contract.md): the profile grammar
- [docs/profile-editing.md](docs/profile-editing.md): how editing by sentence works
- [docs/artifacts.md](docs/artifacts.md): the email and the answer, and why a model writes them
- [docs/PROGRESS.md](docs/PROGRESS.md): build log
