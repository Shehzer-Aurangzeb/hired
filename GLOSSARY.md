# Hired

Hired is one person's job-search hub: it tracks applications, tailors CVs, and runs the Claude skills that find and work job leads.

## Language

**Hub page**:
A top-level page reached from the side menu (Today, Jobs, Applications, Profile and so on).
_Avoid_: Screen, section, tab

**Badge**:
The count shown beside a hub page in the side menu: how many items on that page are waiting.
_Avoid_: Counter, notification count

**Hot**:
Said of a badge or a row that needs Shehzar now, not just eventually. Hot is the only thing that turns orange.
_Avoid_: Urgent, flagged, priority

**Soon page**:
A hub page that is listed in the side menu but not built yet, so it can't be opened.
_Avoid_: Disabled page, coming-soon page

**Command palette**:
The ⌘K dialog that finds a hub page by typing and opens it from the keyboard.
_Avoid_: Quick switcher, spotlight, search modal

**Skill run**:
One headless `claude -p` run of a Job Search skill started from Hired, logged with its output and status.
_Avoid_: Job, task, execution

**Run log**:
The drawer, opened from the menu footer, that lists recent skill runs and shows one run's output.
_Avoid_: Console, terminal, activity feed

**Job Search folder**:
The folder holding the Job Search Claude skills that skill runs execute in; set by `HIRED_JOB_SEARCH_DIR`.
_Avoid_: Skills repo, workspace
