# Hired AI Feature Workflow

How features get built in this repo with AI agents. The `/new-feature` skill reads it.

Hired is one person's full stack: FastAPI + SQLite in `backend/app/`, Angular in `frontend/src/app/`, Claude skills in `.claude/skills/` and in the Job Search folder. The user owns every decision; agents decide the small ones themselves (see the `grilling` skill).

---

### COMPLEXITY TRIAGE

Decide the track before writing code. When unsure, pick **Major**.

1. **TRIVIAL CHANGE**: bypass the pipeline.
   - Examples: copy or label changes, a style tweak using existing tokens, a one-file bug fix with an obvious cause, typos.
   - Action: make the change, run the checks below, stage it, hand the user a summary and a commit message. Never run `git commit`.
2. **MAJOR FEATURE**: run the 5-phase pipeline below.
   - Examples: a new table or route, a new page, a new skill or a skill's data source, anything touching auth, Gmail, `claude -p` runs, or importing/archiving the user's Job Search files.

---

### 5-PHASE FEATURE PIPELINE

Phases run back to back. The agent stops for the user only on a gated question (senior call or [Learn], see `grilling`) and before Phase 4.

**PHASE 1: ALIGNMENT (`/grill-with-docs`)**

- Settle the gated questions; decide and list everything else.
- Read the design canvas for UI questions instead of asking.
- New domain terms go into `GLOSSARY.md`, real decisions into `docs/adr/`, both created lazily.

**PHASE 2: SPECIFICATION (`/to-spec`)**

- Output: `issues/<feature-slug>/prd.md`, with user stories, schema and API decisions, test seams, acceptance criteria, out of scope, and the [Learn] notes.

**PHASE 3: TICKET SLICING (`/to-tickets`)**

- Output: one file per ticket at `issues/<feature-slug>/<NN>-<slug>.md`, blockers first.
- A vertical slice here: table/migration → model + route (+ `cli.py` command if skills need it) → service in `core/` → page or component in `features/`.

**PHASE 4: IMPLEMENTATION (`/implement`)**

- `/implement <feature>` runs every ticket on its own: blockers first, one fresh master session per ticket, test-first via `tdd`, and it stops to ask the user when a ticket fails, stalls or needs a decision.
- Backend routes and data logic always get pytest tests (prior art: `backend/tests/`). Frontend has no unit tests; `ng build` is the type check, and UI is checked in the browser.
- Colors and type only from tokens in `frontend/src/styles.css`. Reuse `core/` services and `shared/` pieces before adding new ones.
- Skills read and write Hired through its API or `backend/app/cli.py`, never raw SQL.

**PHASE 5: REVIEW & WRAP (`/code-review`, `/review`, `/retro`)**

1. Checks pass.
2. `/code-review` against `main`: spec axis against `prd.md` and tickets, standards axis via the `pr-reviewer` agent.
3. Fix findings, re-run checks.
4. `/retro` for lessons worth keeping.
5. **Human-only:** committing, pushing, opening PRs. The agent stops at a clean staged change with a summary and a commit message: one plain sentence in the repo's style, no prefix, no co-author trailer.

---

### Tracker

Local files: `issues/<feature-slug>/prd.md` plus one `<NN>-<slug>.md` per ticket (gitignored). Decisions worth keeping move to `docs/adr/` before the folder is deleted.

### Quick reference

| Need              | Where                                                                 |
| ----------------- | --------------------------------------------------------------------- |
| Design tokens     | `frontend/src/styles.css`                                             |
| Design canvas     | artifact `67ed9e59-cf5e-49f7-9afa-82425df1130d`, `project/*.dc.html`  |
| Specs and tickets | `issues/<feature-slug>/`                                              |
| Run locally       | `bin/hired dev` (backend 8000, `ng serve` 4200)                       |
| Checks            | `cd backend && .venv/bin/python -m pytest`; `cd frontend && pnpm ng build` |
