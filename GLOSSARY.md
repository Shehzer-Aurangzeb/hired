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

**Skill**:
A Claude Code command in the Job Search folder (`/job-search`, `/oss-picks`), defined by its SKILL.md. Shehzar never edits one by hand; it changes only through a skill change.
_Avoid_: Command, plugin, prompt

**Skill change**:
A conversation with Claude about one skill that ends, once Shehzar and Claude agree, in a proposed new SKILL.md he approves or discards. Approving keeps the old version so it can be reverted.
_Avoid_: Edit, suggestion, patch

**Job**:
Work Hired does for one application in the background, shown in the run log beside skill runs: keeping a match starts one that gets the posting, checks the fit and, for Keep and make CV, makes the CV. Jobs run one at a time.
_Avoid_: Task, run (a run is a skill run), job posting (that is a match or an application)

**Needs the posting**:
The step where a job waits for Shehzar to paste the posting text, because the match had none. From there he can also Delete it, for a dead link.
_Avoid_: Blocked, pending

**Job Search folder**:
The folder holding the Job Search Claude skills that skill runs execute in; set by `HIRED_JOB_SEARCH_DIR`.
_Avoid_: Skills repo, workspace

**Synced mail**:
An email copied from Shehzar's Gmail into Hired so the hub can sort it and suggest replies. Hired only reads mail; it never sends or changes it.
_Avoid_: Message, inbox item

**Sync**:
One pass that copies new Gmail mail into Hired, picking up where the last pass stopped.
_Avoid_: Fetch, poll, import

**Mail kind**:
What a synced mail is about: interview, rejection, recruiter, LinkedIn message, LinkedIn accept, or other.
_Avoid_: Category, label, type

**Reply draft**:
A suggested answer to a synced mail, written in Shehzar's voice by answer-writer only when he asks, and refined in a draft chat. Shehzar always sends it himself.
_Avoid_: Auto-reply, response, suggestion

**Draft chat**:
The popover where Shehzar talks to answer-writer to reshape a reply draft before using it.
_Avoid_: Editor, feedback box

**Today queue**:
The one prioritised list on the Today page of everything Shehzar should do today, drawn from every part of the hub.
_Avoid_: Inbox, feed, dashboard, to-do list

**Queue row**:
One item in the Today queue: one thing to do, with one action.
_Avoid_: Task, card, item

**Queue source**:
One part of the hub (mail, applications, job matches, open source…) that supplies its own queue rows to the Today queue.
_Avoid_: Provider, plugin, feed

**Stale row**:
A queue row from an earlier day that Shehzar neither did nor dismissed. It stays in the Today queue, marked with the day it appeared, for up to a week.
_Avoid_: Overdue, old, backlog

**Done** (of a queue row):
Shehzar says he handled the row. It stays visible but ticked for the rest of the day. Done never changes the source: marking a reply row done does not mark the mail sent.
_Avoid_: Complete, resolved, closed

**Dismiss** (of a queue row):
Shehzar says he won't do the row. It leaves the Today queue for good, and nothing in its source is deleted.
_Avoid_: Delete, skip, remove

**Tracker**:
A markdown file in the Job Search folder where a skill records its work (picks, PRs, matches, events). Trackers move into Hired one feature at a time, then get archived.
_Avoid_: Log, notes file, database

**Import**:
Copying a tracker's contents into Hired's database. It can run any number of times: a rerun adds nothing twice and never undoes a choice Shehzar made in Hired.
_Avoid_: Sync, migration, load

**Switched skill**:
A skill that reads and writes Hired instead of its trackers. Once a skill is switched, its trackers are archived and no longer imported.
_Avoid_: Migrated skill, ported skill

**OSS pick**:
An open-source issue suggested for Shehzar to work on. It is picked, started, or dropped.
_Avoid_: Task, suggestion, ticket

**OSS project**:
An open-source repo Shehzar has looked at as a place to contribute, with what was learned about it (stack, maintainers, claim rule, hiring) and a status: suggested, active, paused or dropped.
_Avoid_: Repo (for the whole record), target, company

**Watch list**:
The OSS projects that the picks skill scans for fresh issues.
_Avoid_: Favourites, followed repos

**Event**:
A hackathon or meetup Shehzar might go to. It has dates (or only a deadline), a place, a fit and a status.
_Avoid_: Hackathon (for all of them), competition, listing

**Fit** (of an event):
How worth going an event is, out of 10: skills 4, getting in 2, time 2, payoff 2. Seven or more is a good fit.
_Avoid_: Score, rating, match

**Join** / **Skip** (of an event):
Shehzar's own choice on an event in Hired. A skipped event leaves the Events page; a joined one stays and shows as joined.
_Avoid_: Enroll, register, dismiss

**Dead** (of an event or lead):
A status a skill sets on a meetup, hackathon or volunteering lead that is past or not worth it. Like a skipped event it leaves the Events page, but it is the skill's call, not Shehzar's, and it is never suggested again.
_Avoid_: Closed (that is an interview process), expired, skipped

**Lesson**:
One or two lines learned at an event that change how the next one goes.
_Avoid_: Retro, takeaway, note

**Volunteering lead**:
A volunteer role Shehzar found or applied for. It isn't an event: it has no single date and runs for weeks or months. It becomes **committed** once Shehzar has the role.
_Avoid_: Volunteer event, gig

**Match**:
A job posting a search found and rated Strong, Good or Stretch, waiting for Shehzar to triage. It isn't an application until he keeps it.
_Avoid_: Lead, candidate, suggestion

**Triage** (of a match):
Deciding a match: **Keep** turns it into an application (optionally going on to make a CV), **Skip** throws it away for good.
_Avoid_: Review, sort

**Seen**:
What stops a search from bringing a posting back. A posting is seen when it is a match, an application, a skipped role, a dropped role, or at a blocked company.
_Avoid_: Blacklist, history

**Skipped role**:
One posting Shehzar skipped: that company and role (and link) never come back, but other roles at the company still do.
_Avoid_: Skipped company, dismissed match

**Dropped role**:
One posting the job search looked at and turned down, with its reason (too senior, wrong stack, stale, on-site abroad). Like a skipped role it never comes back, but the search decided it, not Shehzar.
_Avoid_: Skipped role, rejected match

**Blocked company**:
A company Shehzar never wants to work for (an agency, an AI-training gig, French-only, doesn't hire from Canada), with the reason. No role there ever comes back.
_Avoid_: Seen company, skipped company

**Startup**:
A small, recently funded company whose product fits Shehzar's work, found by the startup scout as someone to reach out to. No job posting is needed. It is judged as a company, not as a role.
_Avoid_: Lead, prospect, match

**Looked-at startup**:
A company the scout already considered, kept or dropped. It only keeps later scouting from finding it again; it never hides a startup from the Startups tab.
_Avoid_: Skipped startup, seen startup

**Skipped startup**:
A startup Shehzar decided not to reach out to. It leaves the Startups tab and never comes back. It doesn't affect job matches at that company.
_Avoid_: Blocked company

**Reached out** (of a startup):
Shehzar chose to contact the startup. The startup stays on the tab, marked as reached out, until Outreach picks up its person.
_Avoid_: Contacted, messaged

**Board**:
A place job search looks for postings (a job board, an API, a VC portfolio page), with how to check it and when it was last searched. A disabled board is kept for the record but not searched.
_Avoid_: Source, platform, site

**Interview process**:
Everything that happens with one company from the first interview step to an offer, a rejection or a signed role. A company has one process; if it comes back later, the same process reopens.
_Avoid_: Interview (for the whole process), pipeline, loop

**Stage**:
One step of an interview process (forms, a test, a recorded video, a live round, an offer). A process has its stages in order and is on one of them.
_Avoid_: Round (for the list), phase, step

**Next step**:
What Shehzar is waiting for or must do next in a process, with its date when one is known, or "time pending" or "not booked" when it isn't.
_Avoid_: Next action, follow-up

**Closed** (of an interview process):
A process that ended without going further, such as a rejection, a filled role or a withdrawal, with the reason in a few words.
_Avoid_: Archived, dead, finished

**Prep item**:
One thing to get ready before a process's next stage, ticked off when done.
_Avoid_: Task, to-do

**Answer sheet**:
The approved answers Shehzar prepared for one company's interviews, in his own voice.
_Avoid_: Script, notes, cheat sheet

**Asked question**:
A question an interviewer really asked in a process, logged after the round, with the answer given when known.
_Avoid_: Interview question (for a predicted one), FAQ

**Story**:
One of Shehzar's approved interview stories, kept together in the story bank and reused across companies.
_Avoid_: Anecdote, example, answer

**Interview platform**:
A service companies use to run an interview or test (Spark Hire, HireVue, Test Partnership, a Zoom screen), with how it works and what that means for prep.
_Avoid_: Tool, board (a board is where postings are found)

**Person** (in outreach):
Someone Shehzar reached out to, or drafted a message for, at a company: after applying there, or for networking with no application. Each person is one row however many messages they get.
_Avoid_: Contact, target, lead

**Target**:
A person found in research who was never messaged. Targets are not people in Outreach; their research only adds to the notes of a person who was messaged.
_Avoid_: Prospect, lead

**Longer message**:
The message sent once a person accepts a connection request, longer than the note that went with the request.
_Avoid_: DM, intro

**Follow-up** (in outreach):
The one extra message to a person who hasn't replied. There is never a second one unless they reply.
_Avoid_: Nudge, reminder, next step (that is an interview term)

**Due** (of a person):
A person whose next message should go out today or earlier: the longer message after an accept, or the follow-up. Overdue when the date has passed.
_Avoid_: Pending, open

**Stopped** (of a person):
A person Shehzar no longer messages: he chose Stop, the application they were messaged about was rejected before they replied, or a week passed after the follow-up with no reply.
_Avoid_: Closed (that is an interview process term), dropped
