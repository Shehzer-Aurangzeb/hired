# Hired hub: feature list

Hired grows from a CV tool into the one app for everything Shehzar does to get hired. This file lists the features that ship the hub, in build order. Each one fits in one chat and one PR.

- **Design canvas:** https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug `67ed9e59-cf5e-49f7-9afa-82425df1130d`). Read it with the claude-artifacts tools: `list_files`, then `read_file` on `project/<Artboard>.dc.html`. Artboards: `Main` (Today), `Nav` (side menu), `Jobs`, `OpenSource`, `Events`, `Interviews`, `Outreach`, `Skills`. Where the canvas and this file disagree on looks, the canvas wins. On behaviour, this file wins.
- **Job Search folder:** `~/Downloads/Projects/Job Search`. It holds the trackers (MD files) and the skills (`.claude/skills/`). It is not a git repo, so back up any file there before you change it.
- **Workflow:** `AI_WORKFLOW.md`. Start each feature with `/new-feature`. Specs and tickets go in `issues/<feature-slug>/`.

## Decisions already made

These hold for every feature. Don't reopen them in grilling.

1. **The data lives in Hired's SQLite DB.** Each MD tracker gets a one-time import. It is archived (moved to `Job Search/archive/`) only once its skill writes to Hired. Until then the importer can be rerun safely (an upsert on a natural key).
2. **These stay as MD:** `answer-voice.md`, `voice-learnings.md`, `master.md` (already the profile source), `briefs/`, and the skill files. Hired may show them read-only.
3. **Skills reach Hired through its API or `backend/app/cli.py`, never raw SQL**, so the validation stays in one place. A chat in the Job Search folder sees the same data the dashboard does.
4. **Buttons run skills** with `claude -p "/<skill> …"` in the Job Search folder (Hired already runs `claude -p` in `backend/app/providers.py`). Every run is logged with skill, started, finished, status and output.
5. **Gmail is read-only:** OAuth with the `gmail.readonly` scope, and Shehzar signs in himself. Hired sorts mail and suggests replies. It never sends: the button opens Gmail, with the draft copied.
6. **LinkedIn is reached only through its notification emails in Gmail.** No data export and no logged-in browser automation. To reply, copy the draft and open the conversation on LinkedIn.
7. **Learning is a "soon" item in the menu.** Don't build it.
8. **Commits:** commit nothing until Shehzar says so. No Claude co-author trailer.

## Theme A: olive gray + orange

It replaces the warm-paper theme in `frontend/src/styles.css`. One tinted gray scale (Radix Colors olive, the Linear LCH approach) does nearly all the work, and there is a single accent. Colour appears only where it means something.

**Light**
- Surfaces: page `#F8FAF8`. Card `#FFFFFF` with a 1px `#E3E6E2` ring and shadow `0 1px 2px rgba(29,33,28,.04)`. Side menu `#F1F3F0`. Subtle fills `#EEF1ED` and `#F4F6F3`.
- Text: primary `#1D211C`, secondary `#4B504A`, muted `#60655F`. Quiet dots `#C7CBC6`.
- Accent: `#F76B15` for dots, bars and badges. Accent text `#C44A00`. Soft accent fill `#FFEFD6`. Primary button is the olive moss gradient (`#66763A` to `#475425`) with white text; orange never fills a button.
- Status colours, used only for a real status: green `#E9F6E9` / `#2A7E3B`, blue `#E6F4FE` / `#0D74CE`, amber `#FFF7C2` / `#AB6400`.

**Dark** (a toggle that flips the same tokens)
- Page `#111210`. Card `#1D1E1C` with a `#2A2C28` ring.
- Text `#ECEEEC` / `#AFB5AD`. Quiet dots `#4A4D47`.
- Accent `#F76B15`, with dark text on accent buttons.

**Type**
- Inter variable with optical sizing (Google Fonts `Inter:opsz,wght@14..32,400..700`), so big headings get the Display cut. Tabular numbers for times, dates and counts.
- Geist Mono only for skill commands (`/job-search`, `/oss-contribute`).
- Page title 28px/600 with letter-spacing -0.025em. Body 13.5 to 14.5px. Section labels 13px/600.

**Rules**
- One primary (olive) button per view. Every other button is a white outline button.
- No rainbow chips. A row's type is a 6px dot plus a muted label. Both turn orange only when the row needs Shehzar now.
- A button that runs a skill shows the command in mono, so it's clear when Claude will run.
- Radius: 8px for controls, 12px for lists, 14px for detail panels. A list is one card with divided rows, not a card per row.

---

## Build order

| # | Feature | Depends on |
|---|---|---|
| 01 | Theme A, Inter and dark toggle | none |
| 02 | App shell, side menu and ⌘K | 01 |
| 03 | Skill runs: table, run button, run log | 02 |
| 04 | Gmail connection and sync | 02 |
| 05 | Mail sorting, linking and reply drafts | 03, 04 |
| 06 | Today queue | 03, 05 |
| 07 | Open source | 03, 06 |
| 08 | Events | 03, 06 |
| 09 | Jobs triage (Matches) | 03, 06 |
| 10 | Startups and Boards tabs | 09 |
| 11 | Interviews | 05, 06 |
| 12 | Outreach | 05, 06 |
| 13 | Skills page | 03 |
| 14 | Switch skills: open source and events | 07, 08 |
| 15 | Switch skills: jobs and startups | 09, 10 |
| 16 | Switch skills: interviews, outreach, answer-writer | 11, 12 |
| 17 | CV jobs in the run log (Keep runs the fit and the CV) | 03, 09 |

Features 07, 08 and 13 are independent of each other and can run in any order once their dependencies land.

**Every page feature (07 to 12) does the same four things:**
- adds its rows to the Today queue (the source contract from 06);
- adds its count badge to the side menu;
- ships an importer for its MD trackers, as a `cli.py` command that can be rerun;
- adds the `cli.py` commands its skill will need later.

The skill itself switches over in 14 to 16.

---

## 01: Theme A, Inter and dark toggle

**Goal:** the whole existing app wears Theme A in light and dark, with no layout changes.

**Depends on:** none.

**In scope**
- Replace the tokens in `frontend/src/styles.css` with Theme A's light and dark values, as CSS custom properties.
- Load Inter (opsz) and Geist Mono.
- Add tabular numbers and the button styles: primary, outline, and a mono skill-command button.
- Add the dark toggle (follows the system by default, and remembers a manual choice).
- Repoint every existing page and component at the new tokens.

**Out of scope:** the new shell and menu (02), any new page, and layout changes.

**Done when**
- [ ] No hard-coded colour is left in components. `grep` finds hex values only in `styles.css`.
- [ ] Applications, application detail, New CV, Profile and Settings render correctly in light and dark.
- [ ] The toggle remembers its choice across reloads.
- [ ] `pnpm ng build` and `pytest` pass.

**Prompt for a new chat**
```
Build feature 01 "Theme A, Inter and dark toggle" from docs/hub-features.md in this repo (Hired). Read that file first: the "Decisions already made" and "Theme A" sections are the spec for the look, and feature 01's scope and "Done when" are the target.
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). Read project/Nav.dc.html and project/Main.dc.html with the claude-artifacts tools for how the tokens are used. Don't build those pages yet.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 02: App shell, side menu and ⌘K

**Goal:** the new shell with the side menu from the canvas wraps every page, and ⌘K finds any page.

**Depends on:** 01.

**In scope**
- The side menu exactly as the `Nav` artboard draws it: logo, the "Search or run" box, groups (Today / Find: Jobs, Startups, Events / Pipeline: Applications, New CV, Interviews, Outreach / Grow: Open source, Learning "soon" / You: Profile, Skills, Settings), the active state, and the footer card.
- Badge slots (orange when something needs Shehzar), fed by one counts endpoint that returns nothing yet.
- Empty placeholder routes for pages that don't exist yet.
- The ⌘K palette: jump to any page. It has room for "run" entries, which 03 adds.
- Mobile: the menu collapses.

**Out of scope:** real badge counts (each page feature adds its own), running skills from ⌘K (03), and the footer's live Gmail and run state (03, 04).

**Done when**
- [ ] Every existing page renders inside the shell, with the active item highlighted.
- [ ] ⌘K opens, filters, and navigates with the keyboard alone.
- [ ] Learning shows "soon" and isn't clickable.
- [ ] Works at 375px wide.
- [ ] `pnpm ng build` passes.

**Prompt for a new chat**
```
Build feature 02 "App shell, side menu and ⌘K" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made", "Theme A", and feature 02's scope and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). The artboard you build is project/Nav.dc.html. Read it, and Main.dc.html for how the shell sits around a page, with the claude-artifacts tools (list_files, then read_file).
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 03: Skill runs: table, run button, run log

**Goal:** any button can run a Job Search skill with `claude -p`, and every run is logged and visible.

**Depends on:** 02.

**In scope**
- A `skill_run` table: skill, args, started, finished, status, output, and a pid or exit code.
- Start a run in the background, in the Job Search folder, reusing `providers.claude_binary()`.
- List runs and show one run's output. Cancel a running run.
- A reusable run-button component that shows the command in Geist Mono.
- The menu footer shows the running skill. ⌘K gets "Run /…" entries.
- A small Runs list component, which Today (06) and Skills (13) will use.

**Out of scope:** Morning sweep (06), the Skills page (13), and changing any skill.

**Senior calls to settle:** one run at a time or several; what tools and permission mode the headless run gets; what happens to a run that is still going when Hired restarts.

**Learn:** how `claude -p` behaves headless (permissions, exit codes, streaming its output); subprocess lifetime versus the web server's.

**Done when**
- [ ] A button starts `/my-skills` and its output appears in the run log.
- [ ] Cancel stops the run.
- [ ] A failed run shows as failed with its error.
- [ ] pytest covers starting, finishing, failing and cancelling a run, with `claude` faked.
- [ ] `pnpm ng build` passes.

**Prompt for a new chat**
```
Build feature 03 "Skill runs: table, run button, run log" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made" (4 is about this feature), "Theme A", and feature 03's scope, senior calls and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). Read project/Main.dc.html (the Runs panel) and project/Nav.dc.html (the footer) with the claude-artifacts tools.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 04: Gmail connection and sync

**Goal:** Shehzar connects Gmail read-only once, and Hired keeps a local copy of his recent mail.

**Depends on:** 02.

**In scope**
- Google OAuth with the `gmail.readonly` scope (Shehzar creates the Google Cloud client and signs in himself).
- Token storage and refresh.
- Connect and Disconnect in Settings.
- A `mail` table: Gmail id, thread id, from, subject, snippet, body text, received.
- Incremental sync (Gmail history id), run manually and on an interval while Hired is up.
- The menu footer shows "Gmail synced N min ago".

**Out of scope:** sorting and linking (05), drafts (05), and any send scope.

**Senior calls to settle:** where the refresh token lives and how it's protected; how far back the first sync goes; how sync is scheduled inside the app.

**Learn:** the OAuth installed-app flow, scopes and refresh tokens; why `readonly` and not `modify`; Gmail history ids for incremental sync.

**Done when**
- [ ] Connect opens Google's consent screen and comes back connected.
- [ ] Mail rows appear, and a second sync adds only new ones.
- [ ] Disconnect deletes the token.
- [ ] pytest covers sync with the Gmail client faked.
- [ ] No token appears in logs or API responses.

**Prompt for a new chat**
```
Build feature 04 "Gmail connection and sync" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made" (5 and 6 are about this feature), "Theme A", and feature 04's scope, senior calls and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). Read project/Nav.dc.html (the footer sync line) with the claude-artifacts tools. Settings has no artboard, so match the existing Settings page in Theme A.
I do the Google sign-in and create the OAuth client myself; tell me exactly what to create.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 05: Mail sorting, linking and reply drafts

**Goal:** each synced email gets a kind and a link to what it's about, and the emails that need an answer get a draft in Shehzar's voice.

**Depends on:** 03, 04.

**In scope**
- Kinds: interview, rejection, recruiter, LinkedIn message, LinkedIn accept, other.
- LinkedIn notification emails parsed for the person, company and message text.
- Links to an application (by company or sender domain). Interview and outreach links come in 11 and 12, through the same hook.
- A suggested reply from `/answer-writer`, run through 03, saved on the mail row.
- "Open in Gmail" (the thread URL, with the draft on the clipboard). For LinkedIn: "Copy and open LinkedIn".

**Out of scope:** the Today page itself (06), and sending.

**Senior calls to settle:** rules first and Claude only for what rules can't sort, or Claude for everything; what counts as "needs a reply".

**Learn:** why a cheap deterministic classifier goes before an LLM; how to make it testable on real emails, with the fixtures anonymised.

**Done when**
- [ ] A fixture set of real-shaped emails (LinkedIn message, LinkedIn accept, interview invite, rejection, newsletter) sorts correctly in pytest.
- [ ] A rejection links to its application and offers to mark it rejected.
- [ ] A reply email gets a draft.

**Prompt for a new chat**
```
Build feature 05 "Mail sorting, linking and reply drafts" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made" (4, 5 and 6), "Theme A", and feature 05's scope, senior calls and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). Read project/Main.dc.html (the reply row's inline draft) with the claude-artifacts tools.
The answer-writer skill is in ~/Downloads/Projects/Job Search/.claude/skills/answer-writer. Read it, and don't change it.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 06: Today queue

**Goal:** one prioritised queue tells Shehzar what to do today, with replies drafted inline.

**Depends on:** 03, 05.

**In scope**
- The `Main` artboard: the header (date, "N things today, about X hours", applications today 0/3, how many need him now, inbox sync time).
- Three groups: Now, Today, When you have time.
- Each row has a done circle, a type dot and label, title, context line, time estimate and one action.
- Opening a reply row shows the draft inline (Open in Gmail, Edit, Redraft).
- A right column with This week and Runs. Morning sweep runs job-search, oss-picks and hackathons in a row.
- A **queue source contract**: each domain registers a function that returns its rows. This feature ships the mail source and applications (e.g. "applied 0/3 today").
- A done/dismiss state that persists.
- The Today badge.

**Out of scope:** the rows of other domains (each page feature adds its own), and the This week entries from interviews and events (11, 08).

**Senior calls to settle:** how priority and grouping are computed (rules versus stored); what "done" means for a row whose source still says it's open.

**Learn:** why a source contract beats one big query (open/closed principle in practice).

**Done when**
- [ ] With mail present, Today shows reply rows in Now with working drafts.
- [ ] Done hides a row and the reload keeps it hidden.
- [ ] Morning sweep starts three runs, which show in Runs.
- [ ] pytest covers grouping and the source contract.
- [ ] The page matches the artboard in light and dark.

**Prompt for a new chat**
```
Build feature 06 "Today queue" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made", "Theme A", and feature 06's scope, senior calls and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). The artboard you build is project/Main.dc.html. Read it with the claude-artifacts tools (list_files, then read_file).
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 07: Open source

**Goal:** the open-source work lives in Hired: picks, PRs waiting on review, shipped work and the watch list.

**Depends on:** 03, 06.

**In scope**
- Tables: picks (repo, issue, title, note, estimate, state picked, started, dropped), contributions/PRs (repo, PR number, opened, state open, merged, adapted or closed, last human review), and watched repos.
- An importer for `oss-tracker.md`, `search/oss-watchlist.txt`, `daily/*.md` and `oss-contributions.md`, rerunnable.
- `cli.py` commands to add picks, update PR state and manage the watch list.
- The `OpenSource` artboard: a raised "Start next" card, Other picks (Start runs `/oss-contribute <issue>`, Drop), Waiting on review (PR age, orange after 21 days), Shipped, the Watch list, and `/oss-picks`.
- Today rows (OSS picks, and PRs over 21 days), plus the menu badge.

**Out of scope:** changing the oss skills (14), and calling the GitHub API (the skills already do that).

**Done when**
- [ ] The import of the real trackers shows the same picks and PRs as the MD files, and a second import adds no duplicates.
- [ ] Start launches `/oss-contribute` with the issue.
- [ ] Drop removes the pick.
- [ ] pytest covers the importer on copies of the real files.

**Prompt for a new chat**
```
Build feature 07 "Open source" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made", "Theme A", the shared rules for page features, and feature 07's scope and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). The artboard you build is project/OpenSource.dc.html. Read it with the claude-artifacts tools.
The trackers to import are in ~/Downloads/Projects/Job Search (oss-tracker.md, search/oss-watchlist.txt, daily/*.md, oss-contributions.md). Read them, and don't move or change them.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 08: Events

**Goal:** hackathons and meetups live in Hired as a month-by-month timeline with a fit meter.

**Depends on:** 03, 06.

**In scope**
- An events table: kind (hackathon, meetup or volunteering), name, where, start, end or deadline, note, fit 0 to 10, status (suggested, watching, building, submitted, skipped, or a date to confirm), and a link.
- Lessons as rows or as one text field.
- An importer for `hackathons/tracker.md`, `hackathons/events/`, `hackathons/lessons.md` and `volunteer-leads.md`.
- `cli.py` commands.
- The `Events` artboard: filters (All, Hackathons, Meetups), months, a 10-bar fit meter (green at 7 or more), Join and Skip, `/hackathons`. Volunteering appears only as the header line.
- Today "Decide" rows for high-fit suggestions, and This week entries.

**Out of scope:** changing the hackathons and volunteer-search skills (14).

**Done when**
- [ ] The real tracker imports, and rerunning it adds no duplicates.
- [ ] Join and Skip change the status.
- [ ] A fit-9 suggestion appears on Today.
- [ ] pytest covers the importer.

**Prompt for a new chat**
```
Build feature 08 "Events" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made", "Theme A", the shared rules for page features, and feature 08's scope and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). The artboard you build is project/Events.dc.html. Read it with the claude-artifacts tools.
The trackers to import are in ~/Downloads/Projects/Job Search (hackathons/tracker.md, hackathons/events/, hackathons/lessons.md, volunteer-leads.md). Read them, and don't move or change them.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 09: Jobs triage (Matches)

**Goal:** new job matches are triaged in Hired. Keep moves a match into Applications (optionally making a CV), and Skip remembers it so it never comes back.

**Depends on:** 03, 06.

**In scope**
- A matches table: company, role, rating (Strong, Good or Stretch), source board, where, pay, posted, why it fits, watch out, how to apply, URL, and the posting text.
- A seen table (normalised key) that replaces `search/seen.txt`.
- An importer for `job-matches-*.md`, `search/candidates-us.md` and `search/seen.txt`.
- `cli.py` commands to add a match and check seen.
- The `Jobs` artboard, Matches tab: the list and detail. Keep and make CV (K) creates the application and opens New CV. Keep only. Skip (D) deletes the match and adds it to seen. Open posting. Paste a posting. `/job-search`.
- A Today "Review" row and the menu badge.

**Out of scope:** the Startups and Boards tabs (10), and changing the job-search skill (15).

**Senior calls to settle:** the seen key (URL, or company + role normalised); whether a match is its own table or an Application with status "match".

**Learn:** dedup keys and normalisation; why Skip deletes the match but keeps the key.

**Done when**
- [ ] The real match files import.
- [ ] K and D work from the keyboard.
- [ ] Keep creates an application with the posting text and fit notes.
- [ ] A skipped job re-added through the CLI is refused as seen.
- [ ] pytest covers Keep, Skip and seen.

**Prompt for a new chat**
```
Build feature 09 "Jobs triage (Matches)" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made", "Theme A", the shared rules for page features, and feature 09's scope, senior calls and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). The artboard you build is project/Jobs.dc.html (the Matches tab). Read it with the claude-artifacts tools.
The files to import are in ~/Downloads/Projects/Job Search (job-matches-*.md, search/candidates-us.md, search/seen.txt). Read them, and don't move or change them.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 10: Startups and Boards tabs

**Goal:** the Jobs page's other two tabs: funded startups worth reaching out to, and the boards job-search searches.

**Depends on:** 09.

**In scope**
- A startups table and its seen list.
- An importer for `startups/startups-*.md` and `startups/seen.txt`.
- A boards table (name, URL, last searched, notes), seeded from the platform list in the job-search skill.
- `cli.py` commands.
- The Startups tab: the list and detail, with "Reach out" handing off to Outreach later and Skip, plus `/startup-scout`.
- The Boards tab: the list, last searched, add, edit and disable.
- The Startups menu item points at this tab.

**Out of scope:** changing startup-scout or job-search (15).

**Done when**
- [ ] The real startup files import.
- [ ] Boards lists the platforms from the skill.
- [ ] Skip adds the startup to seen.
- [ ] pytest covers the importer.

**Prompt for a new chat**
```
Build feature 10 "Startups and Boards tabs" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made", "Theme A", the shared rules for page features, and feature 10's scope and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). Read project/Jobs.dc.html with the claude-artifacts tools. These tabs reuse the Matches list and detail pattern.
The files are in ~/Downloads/Projects/Job Search (startups/, and the platform list in .claude/skills/job-search). Read them, and don't move or change them.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 11: Interviews

**Goal:** every interview process lives in Hired: stages, the next step, a prep checklist, answer sheets and what was asked.

**Depends on:** 05, 06.

**In scope**
- Tables: processes (company, role, link to application, stages, current stage, next step and date, closed reason), a prep checklist, answer sheets (MD text per process), questions asked, the story bank, and interview platforms.
- An importer for `interview/tracker.md`, `interview/*-answers.md`, `interview/*-asked-questions.md`, `interview/story-bank.md` and `interview-platforms.md`.
- `cli.py` commands.
- The `Interviews` artboard: a company list with a countdown chip (orange when close), Closed on the side, and the detail with the stage track, Next, prep checklist, `/interview-prep`, Answer sheet (view and edit), Log what was asked, and Story bank.
- Mail links (interview emails attach to their process).
- Today PREP rows and This week entries.

**Out of scope:** changing interview-prep (16), and calendar integration.

**Done when**
- [ ] The real interview files import, with answer sheets readable in the app.
- [ ] Ticking prep persists.
- [ ] Log what was asked saves questions to the process.
- [ ] An interview email links to its process.
- [ ] pytest covers the importer.

**Prompt for a new chat**
```
Build feature 11 "Interviews" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made", "Theme A", the shared rules for page features, and feature 11's scope and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). The artboard you build is project/Interviews.dc.html. Read it with the claude-artifacts tools.
The files to import are in ~/Downloads/Projects/Job Search (interview/, interview-platforms.md). Read them, and don't move or change them.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 12: Outreach

**Goal:** every person Shehzar reaches out to is in one table, with follow-ups due flagged and accepts and replies picked up from LinkedIn emails.

**Depends on:** 05, 06.

**In scope**
- A people table (name, company, title, LinkedIn URL, optional application, sent, accepted, followed up, replied, next follow-up due, stopped, notes, and the message history).
- A migration of the existing outreach JSON on `Application.outreach` into it.
- An importer for `outreach/outreach-log.md`, `outreach/targets-A.md` and `outreach/targets-B.md`.
- `cli.py` commands.
- The `Outreach` artboard: Due now (Draft via `/outreach`, Sent, Stop) and Waiting, plus `/outreach find a person`.
- LinkedIn accept and message emails update the person.
- The application detail's outreach panel reads the new table.
- Today MESSAGE and FOLLOW-UP rows, and the menu badge.

**Out of scope:** changing the outreach skill (16), and sending anything.

**Senior calls to settle:** moving outreach off the Application row (it was "never queried across", and now it is); the follow-up rule (days after sent or accepted, and when to stop).

**Learn:** expand-migrate-contract for moving a JSON column into a table without losing data.

**Done when**
- [ ] Existing application outreach and the MD logs all appear, without duplicates.
- [ ] An overdue person shows in Due now, in orange.
- [ ] A LinkedIn accept email moves its person to "accepted".
- [ ] The application detail still shows its contacts.
- [ ] pytest covers the migration and the due rule.

**Prompt for a new chat**
```
Build feature 12 "Outreach" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made", "Theme A", the shared rules for page features, and feature 12's scope, senior calls and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). The artboard you build is project/Outreach.dc.html. Read it with the claude-artifacts tools.
Existing outreach lives on Application.outreach (backend/app/outreach.py). The MD files are in ~/Downloads/Projects/Job Search/outreach/. Read them, and don't move or change them.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 13: Skills page

**Goal:** every Job Search skill is listed with what it does, reads and writes, its last run and its SKILL.md, and can be edited and run.

**Depends on:** 03.

**In scope**
- Read `Job Search/.claude/skills/*/SKILL.md` from disk: name, description, body. "Reads" and "Writes in Hired" come from a small map kept in Hired, or from frontmatter (decide in grilling).
- Last run from the `skill_run` table.
- The `Skills` artboard: a list and detail, with Run (arguments prompt when the skill takes any) and Edit SKILL.md (an in-app editor that backs up the old file before saving).
- The read-only MD docs (decision 2) shown here or linked.

**Out of scope:** creating or deleting skills.

**Done when**
- [ ] All 13 skills are listed.
- [ ] Run starts a run that shows in the log.
- [ ] Editing saves to disk and keeps a backup.
- [ ] pytest covers reading and saving a skill file in a temp folder.

**Prompt for a new chat**
```
Build feature 13 "Skills page" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made", "Theme A", and feature 13's scope and "Done when".
Design canvas: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d). The artboard you build is project/Skills.dc.html. Read it with the claude-artifacts tools.
The skills are in ~/Downloads/Projects/Job Search/.claude/skills/. Read them, and only change them through the feature you build.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 14: Switch skills: open source and events

**Goal:** oss-picks, oss-contribute, hackathons and volunteer-search read and write Hired instead of MD, and their MD trackers are archived.

**Depends on:** 07, 08.

**In scope**
- Back up each skill folder.
- Rewrite each skill's read and write steps to the `cli.py` commands (add any that are missing, in Hired).
- Run each skill once and check the dashboard shows the result.
- Run the importer a final time, then move the trackers (`oss-tracker.md`, `search/oss-watchlist.txt`, `daily/`, `oss-contributions.md`, `hackathons/tracker.md`, `hackathons/events/`, `hackathons/lessons.md`, `volunteer-leads.md`) to `Job Search/archive/<date>/`.

**Out of scope:** the skills' search logic, and any other skill.

**Done when**
- [x] `grep` finds no tracker path in the four skills.
- [x] One real run of each writes rows that show on Open source and Events.
- [x] The trackers are in the archive.
- [x] The Hired-side CLI changes have pytest coverage.

**Prompt for a new chat**
```
Build feature 14 "Switch skills: open source and events" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made" (1 to 4) and feature 14's scope and "Done when".
The skills are in ~/Downloads/Projects/Job Search/.claude/skills/ (oss-picks, oss-contribute, hackathons, volunteer-search). That folder isn't in git: back up every file before you change it. Use only the cli.py commands from features 07 and 08, adding what is missing on the Hired side.
Design canvas for reference: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d), artboards project/OpenSource.dc.html and project/Events.dc.html.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 15: Switch skills: jobs and startups

**Goal:** job-search and startup-scout write matches, seen keys, boards and startups to Hired, and their MD files are archived.

**Depends on:** 09, 10.

**In scope**
- The same steps as 14, for job-search (matches, seen, boards) and startup-scout.
- The archive covers `job-matches-*.md`, `search/candidates-us.md`, `search/seen.txt`, `startups/startups-*.md` and `startups/seen.txt`.
- The helper scripts in `search/` keep working, or are pointed at the CLI.

**Out of scope:** changing how the skills search or rate.

**Done when**
- [ ] `grep` finds no tracker path in the two skills.
- [ ] A real `/job-search` run fills the Matches tab and respects seen.
- [ ] A `/startup-scout` run fills the Startups tab.
- [ ] The files are archived.

**Prompt for a new chat**
```
Build feature 15 "Switch skills: jobs and startups" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made" (1 to 4) and feature 15's scope and "Done when".
The skills are in ~/Downloads/Projects/Job Search/.claude/skills/ (job-search, startup-scout), and the helper scripts are in Job Search/search/. That folder isn't in git: back up every file before you change it. Use only the cli.py commands from features 09 and 10, adding what is missing on the Hired side.
Design canvas for reference: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d), artboard project/Jobs.dc.html.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 16: Switch skills: interviews, outreach, answer-writer

**Goal:** interview-prep, outreach and answer-writer read and write Hired, and the interview and outreach MD files are archived.

**Depends on:** 11, 12.

**In scope**
- The same steps as 14, for interview-prep (processes, prep, answer sheets, questions asked, story bank, platforms), outreach (people, follow-ups) and answer-writer (it reads mail and context from Hired; `answer-voice.md` and `voice-learnings.md` stay MD).
- The archive covers `interview/` (except `raw-notes.md` if Shehzar wants to keep it), `interview-platforms.md` and `outreach/`.

**Out of scope:** voice files, `briefs/` and `master.md` (they stay MD).

**Done when**
- [x] `grep` finds no tracker path in the three skills.
- [x] A real `/interview-prep` run updates an Interviews detail.
- [x] A real `/outreach` draft shows on Outreach and Today.
- [x] The files are archived.

**Prompt for a new chat**
```
Build feature 16 "Switch skills: interviews, outreach, answer-writer" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made" (1 to 4) and feature 16's scope and "Done when".
The skills are in ~/Downloads/Projects/Job Search/.claude/skills/ (interview-prep, outreach, answer-writer). That folder isn't in git: back up every file before you change it. Use only the cli.py commands from features 11 and 12, adding what is missing on the Hired side.
Design canvas for reference: https://claude.ai/artifact/DqLtFHnAAitt26bQPoB7B2 (slug 67ed9e59-cf5e-49f7-9afa-82425df1130d), artboards project/Interviews.dc.html and project/Outreach.dc.html.
Start with /new-feature and follow AI_WORKFLOW.md. Commit nothing until I say so, and add no Claude co-author trailer.
```

---

## 17: CV jobs in the run log (Keep runs the fit and the CV)

**Goal:** keeping a match does the work instead of opening an empty New CV. Keep only runs the fit; Keep and make CV runs the fit and then the CV. Both show as a job in the run log panel, and the Jobs page moves straight on to the next match.

**Depends on:** 03, 09.

**In scope**
- A job, stored on the server so it survives a reload, for one application, with steps: needs the posting, queued, checking fit, making CV, done or failed. Jobs run one at a time with the engine chosen in Settings, through the same fit and CV code New CV uses.
- The run log panel (it stays a right-side modal) lists jobs beside skill runs, opens by itself when one starts, and shows each job's live step. Use the UI UX Pro Max skill to decide how jobs look in it.
- No posting text (every imported match today): the job waits at "Needs the posting", with Open posting ↗, a box to paste the posting into, and Start.
- Delete it, for a dead link: removes the application and records the role as skipped, so the next import doesn't bring it back.
- A failed fit or CV shows the error and Retry. Finished jobs stay in the panel for 7 days, like runs.
- While the panel is closed: a count on the run log button and a Today row, "N postings to paste", for jobs waiting on a posting.
- Keep only: posting, then fit, no CV. Keep and make CV: posting, fit, then CV. A weak fit still gets a CV.

**Out of scope:** fetching the posting page automatically (try later, maybe as a Claude run with WebFetch); changing New CV, which stays for postings pasted by hand.

**Senior calls to settle:** the job table's shape and whether it is meant for other work later ("we want to do this moving forward with other stuff as well"); how one-at-a-time is enforced; what Delete it does to an application that already has a CV.

**Done when**
- [x] Keep and make CV on a match with no posting shows the job in the run log waiting for the posting; pasting it runs the fit and then the CV, and the application ends with a score and a PDF.
- [x] Keep only does the same, stopping after the fit.
- [x] Delete it removes the application and the role stays skipped after a re-import.
- [x] A failed step can be retried; two Keeps in a row run one after the other.
- [x] pytest covers the job steps, Delete it and the queue.

**Prompt for a new chat**
```
Build feature 17 "CV jobs in the run log" from docs/hub-features.md in this repo (Hired). Read that file first: "Decisions already made", "Theme A", and feature 17's scope, senior calls and "Done when". Feature 09 (Jobs triage) is the base: read issues/09-jobs-triage/prd.md and the tickets' Comments, and docs/adr/0003.
Start with /new-feature and follow AI_WORKFLOW.md. Use the ui-ux-pro-max skill for how jobs show in the run log. Commit nothing until I say so, and add no Claude co-author trailer.
```
