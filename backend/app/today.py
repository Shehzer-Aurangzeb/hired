"""
The Today queue: computed on every load from queue sources, never stored
(docs/adr/0001-today-queue-computed-from-sources.md). A source is a function
of (session, day) returning queue rows; adding a domain is one function plus
one entry in SOURCES. See issues/06-today-queue/prd.md.
"""

import re
import zlib
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, col, func, select

from . import people, runs
from .db import SessionDep
from .events import HIDDEN
from .interviews import HOT_DAYS, _chip, _stage
from .jobs import company_key
from .mail import GITHUB_THREAD
from .oss import needing_ping, open_picks, ping_since
from .startups import open_count
from .tables import (RATINGS, Application, Event, GmailAccount, InterviewProcess, Job, JobMatch, Mail, OssPr, Person,
                     PrepItem, QueueMark, local, stamp)

GOAL = 3  # applications a day
MINUTES_PER_APPLICATION = 20
GITHUB_DAYS = 7  # GitHub rows stop showing after a week; replies never do
GROUPS = (("now", "Now"), ("today", "Today"), ("later", "When you have time"))


def local_day() -> date:
    """'Today' is the machine's local date. Tests replace this."""
    return date.today()


def applied_today(session: Session, day: date) -> int:
    """Applications whose applied_at (stored UTC) falls on the local day."""
    start = datetime.combine(day, time()).astimezone(timezone.utc).replace(tzinfo=None)
    end = datetime.combine(day + timedelta(days=1), time()).astimezone(timezone.utc).replace(tzinfo=None)
    return session.exec(select(func.count()).select_from(Application)
                        .where(Application.applied_at >= start, Application.applied_at < end)).one()


def applications(session: Session, day: date) -> list[dict]:
    """One row while fewer than GOAL were applied today. Keyed by day, so never stale."""
    more = GOAL - applied_today(session, day)
    if more <= 0:
        return []
    return [{
        "key": f"apply:{day.isoformat()}",
        "source": "applications",
        "kind": "Apply",
        "title": f"Apply to {more} more today",
        "context": f"Goal: {GOAL} a day",
        "minutes": MINUTES_PER_APPLICATION * more,
        "group": "today",
        "hot": False,
        "since": day,
        "action": {"type": "open", "route": "/generate", "label": "New CV"},
    }]


def mail(session: Session, day: date) -> list[dict]:
    """Every email that needs a reply, hot in Now, however old."""
    rows = []
    for row in session.exec(select(Mail).where(Mail.needs_reply).order_by(Mail.received.desc())).all():
        linkedin = row.kind == "linkedin_message"
        received = local(row.received)
        # An older day shows once, as the page's stale label ("from Tue"), not here too.
        when = f" · {received.strftime('%-I:%M %p')}" if received.date() == day else ""
        rows.append({
            "key": f"mail:{row.gmail_id}",
            "source": "mail",
            "kind": "Message" if linkedin else "Reply",
            "title": row.subject or "(no subject)",
            "context": f"{row.linkedin_person or row.from_name or row.from_address} · "
                       f"{'LinkedIn' if linkedin else 'Gmail'}{when}",
            "minutes": 2,
            "group": "now",
            "hot": True,
            "since": received.date(),
            "action": {"type": "reply", "mail_id": row.id, "label": "Review reply" if row.draft else "Draft reply"},
            "snippet": row.snippet,
            "old": automated(row),
        })
    return rows


# ponytail: senders that write about an application but never need an answer:
# job-board trackers. Add a domain when one shows up as noise.
AUTOMATED = re.compile(r"@(himalayas\.app|[\w.-]*jobalerts?[\w.-]*)$", re.I)


def automated(row: Mail) -> bool:
    return bool(AUTOMATED.search(row.from_address or ""))


def _thread_url(thread: re.Match) -> str:
    path = "pull" if thread["type"] == "PR" else "issues"
    return f"https://github.com/{thread['repo']}/{path}/{thread['number']}"


def github(session: Session, day: date) -> list[dict]:
    """The newest comment per GitHub thread, hot in Now, and each merge, quiet in
    later, both for GITHUB_DAYS. A thread with any merge shows only its Merged
    row, so its comments (even ones after the merge) give none. The thread URL is
    built from the subject."""
    rows, seen = [], set()
    # A merged thread shows only its Merged row: its comments are done with.
    for subject in session.exec(select(Mail.subject).where(Mail.kind == "github_merged")):
        if thread := GITHUB_THREAD.search(subject):
            seen.add(_thread_url(thread))
    query = select(Mail).where(col(Mail.kind).in_(("github_comment", "github_merged"))).order_by(Mail.received.desc())
    for row in session.exec(query).all():
        since = local(row.received).date()
        if since < day - timedelta(days=GITHUB_DAYS):
            break  # newest first, so the rest are older too
        merged = row.kind == "github_merged"
        thread = GITHUB_THREAD.search(row.subject)
        if thread:
            kind, url = thread["type"], _thread_url(thread)
            title, prefix, dedupe = thread["title"], f"{thread['repo']} #{thread['number']} · ", url
        else:  # a kind he set by hand on mail of another shape
            url, title, prefix, kind = "https://github.com/notifications", row.subject, "", "GitHub"
            dedupe = row.thread_id or row.gmail_id
        if not merged:
            if dedupe in seen:
                continue
            seen.add(dedupe)
        rows.append({
            "key": f"mail:{row.gmail_id}",
            "source": "github",
            "kind": "Merged" if merged else kind,
            "title": title or "(no title)",
            "context": f"{prefix}{row.from_name or row.from_address}",
            "minutes": 1 if merged else 10,
            "group": "later" if merged else "now",
            "hot": not merged,
            "since": since,
            "action": {"type": "link", "url": url, "label": "Open on GitHub"},
        })
    return rows


MINUTES_PER_MATCH = 2
MINUTES_PER_POSTING = 3  # open the link, copy, paste


def matches(session: Session, day: date) -> list[dict]:
    """One Review row while job_match has matches to triage (jobs.py imports
    them): Today when any is Strong, later otherwise, never hot."""
    ratings = list(session.exec(select(JobMatch.rating)))
    if not ratings:
        return []
    n = len(ratings)
    return [{
        "key": f"matches:review:{day.isoformat()}",  # per day, like apply: a mark lasts that day only
        "source": "matches",
        "kind": "Triage",
        "title": f"{n} {'match' if n == 1 else 'matches'} to triage",
        "context": " · ".join(f"{ratings.count(r)} {r}" for r in RATINGS if r in ratings),
        "minutes": MINUTES_PER_MATCH * n,
        "group": "today" if "Strong" in ratings else "later",
        "hot": False,
        "since": day,  # waiting matches are about today, never stale
        "action": {"type": "open", "route": "/jobs", "label": "Triage"},
    }]


def postings(session: Session, day: date) -> list[dict]:
    """One row while kept matches' jobs wait for their posting text (work.py).
    The action opens the run log, where each one has its paste box."""
    waiting = session.exec(select(Job).where(Job.status == "waiting")).all()
    if not waiting:
        return []
    n = len(waiting)
    return [{
        "key": f"postings:paste:{day.isoformat()}",  # per day, like the matches row
        "source": "postings",
        "kind": "Paste",
        "title": f"{n} {'posting' if n == 1 else 'postings'} to paste",
        "context": "Kept matches wait for their posting text",
        "minutes": MINUTES_PER_POSTING * n,
        "group": "today",
        "hot": False,
        "since": day,
        "action": {"type": "log", "label": "Paste"},
    }]


def picks(session: Session, day: date) -> list[dict]:
    """Open OSS picks from oss_pick (written through cli.py oss-pick), by
    position: do-today ones in Today, the rest later. The key is the bare issue
    URL; the MD parser it replaced used the raw link, the same for plain GitHub
    issue links, so old marks still apply."""
    return [{
        "key": f"pick:{row.url}",
        "source": "picks",
        "kind": "OSS",
        "title": f"{row.repo} #{row.number}: {row.title}" if row.title else f"{row.repo} #{row.number}",
        "context": "OSS pick",
        "minutes": row.minutes,
        "group": "today" if row.do_today else "later",
        "hot": False,
        "since": local(row.picked_at).date(),
        "action": {"type": "run", "skill": "oss-contribute", "args": row.url, "label": "Contribute"},
    } for row in open_picks(session)]


def prs(session: Session, day: date) -> list[dict]:
    """Open PRs past the 21-day flag (oss.ping_since), quiet in later. Since is
    the day the flag started."""
    return [{
        "key": f"pr:{row.url}:{ping_since(row, day)}",  # versioned (ADR 0001): a new quiet spell pings again
        "source": "prs",
        "kind": "PR",
        "title": f"{row.repo} #{row.number}: {row.title}" if row.title else f"{row.repo} #{row.number}",
        "context": f"Open {(day - row.opened).days} days · Consider a polite ping",
        "minutes": 2,
        "group": "later",
        "hot": False,
        "since": ping_since(row, day),
        "action": {"type": "link", "url": row.url, "label": "Open on GitHub"},
    } for row in needing_ping(session, day)]


DECIDE_FIT = 7  # a suggestion this good asks for a join or skip
WEEK_DAYS = 7  # This week, and how soon an event's start makes its Decide row hot


def events(session: Session, day: date) -> list[dict]:
    """One Decide row per undecided, not yet past event (not volunteering) with
    fit >= DECIDE_FIT and status suggested or confirm date; hot when it starts
    within This week."""
    query = select(Event).where(Event.kind != "volunteering", col(Event.decision).is_(None),
                                Event.fit >= DECIDE_FIT, col(Event.status).in_(("suggested", "confirm date")))
    rows = []
    for row in session.exec(query.order_by(Event.start)):
        first, last_day = row.start or row.deadline, row.end or row.deadline or row.start
        if last_day and last_day < day:
            continue
        rows.append({
            "key": f"event:{row.key}",
            "source": "events",
            "kind": "Decide",
            "title": f"{row.name}, fit {row.fit}",
            "context": " · ".join(filter(None, (row.dates, row.where, "join or skip"))),
            "minutes": 1,
            "group": "later",
            "hot": bool(first and day <= first < day + timedelta(days=WEEK_DAYS)),
            "since": day,  # a pending decision is about today, never stale
            "action": {"type": "open", "route": "/events", "label": "Open"},
        })
    return rows


MINUTES_PER_STARTUP = 3


def startups(session: Session, day: date) -> list[dict]:
    """One quiet later row while open startups wait to be looked at (startups.py)."""
    if not (n := open_count(session)):
        return []
    return [{
        "key": f"startups:look:{day.isoformat()}",  # per day, like the matches row
        "source": "startups",
        "kind": "Startups",
        "title": f"Look at {n} {'startup' if n == 1 else 'startups'}",
        "context": "Reach out or skip",
        "minutes": MINUTES_PER_STARTUP * n,
        "group": "later",
        "hot": False,
        "since": day,
        "action": {"type": "open", "route": "/jobs/startups", "label": "Open"},
    }]


MINUTES_PER_PREP = 15


def _dated_interviews(session: Session, day: date) -> list[InterviewProcess]:
    """Active processes with next_date from today to 6 days ahead; a past date is dropped."""
    return list(session.exec(select(InterviewProcess).where(
        col(InterviewProcess.closed_reason).is_(None), InterviewProcess.next_date >= day,
        InterviewProcess.next_date < day + timedelta(days=WEEK_DAYS)).order_by(InterviewProcess.next_date)))


def interviews(session: Session, day: date) -> list[dict]:
    """One Prep row per active process dated within This week with prep left;
    hot (Now) at HOT_DAYS or less."""
    rows = []
    for row in _dated_interviews(session, day):
        left = session.exec(select(func.count()).select_from(PrepItem)
                            .where(PrepItem.process_id == row.id, ~col(PrepItem.done))).one()
        if not left:
            continue
        hot = (row.next_date - day).days <= HOT_DAYS
        rows.append({
            "key": f"interview:{row.id}:{row.next_date.isoformat()}",  # versioned (ADR 0001): a new date, a new row
            "source": "interviews",
            "kind": "Prep",
            "title": f"Prep for {row.company}: {_stage(row)}",
            "context": f"{row.next_date:%a %b} {row.next_date.day} · {left} prep {'item' if left == 1 else 'items'} left",
            "minutes": MINUTES_PER_PREP * left,
            "group": "now" if hot else "today",
            "hot": hot,
            "since": day,
            # /interviews?p=<id>: the page selects the process from ?p.
            "action": {"type": "open", "route": "/interviews", "query": {"p": str(row.id)}, "label": "Open"},
        })
    return rows


CHANNELS = {"email": "Email", "linkedin": "LinkedIn"}  # "other" gets no label


def outreach(session: Session, day: date) -> list[dict]:
    """One row per due person (people.state): MESSAGE when accepted and the
    longer message is due, FOLLOW-UP otherwise; hot (Now) when overdue, most
    overdue first. Then SEND for each never-sent person with a drafted message,
    unless they have a reminder for a later day. The linked application's role leads
    the context."""
    roles = dict(session.exec(select(Application.id, Application.role)
                              .join(Person, Person.application_id == Application.id)).all())
    due = [(p, st) for p in session.exec(select(Person).order_by(Person.id)) if (st := people.state(p, day))["is_due"]]
    rows = []
    for p, st in sorted(due, key=lambda d: -d[1]["overdue"]):
        message = st["draft"] == "message"
        channel = CHANNELS.get(p.channel, "")
        hot = st["overdue"] > 0
        rows.append({
            # Versioned (ADR 0001): a new due date, a new row. The kind is in the key
            # so an accept due on the follow-up's date doesn't inherit its mark.
            "key": f"outreach:{p.id}:{st['draft']}:{st['due'].isoformat()}",
            "source": "outreach",
            "kind": "Message" if message else "Follow-up",
            "title": f"{p.name} accepted, {st['why_tail']}" if message
                     else ", ".join(filter(None, (p.name, p.company))),
            "context": " · ".join(filter(None, (p.company, roles.get(p.application_id), channel, st["why_lead"]) if message
                                     else (roles.get(p.application_id), st["why_lead"], channel))),
            "minutes": 3 if message else 2,
            "group": "now" if hot else "today",
            "hot": hot,
            "since": day,  # the context says how overdue; a stale label would repeat it
            "person_id": p.id,
            "action": {"type": "open", "route": "/outreach", "label": "Open"},
        })
    # A drafted first note or email (a message with no sent date on a person never sent) waits to be sent.
    for p in session.exec(select(Person).where(Person.sent_on.is_(None), Person.stopped_on.is_(None),
                                               Person.replied_on.is_(None)).order_by(Person.id)):
        draft = next((m for m in p.messages if not m.get("sent_at") and not m.get("from_them")), None)
        if draft is None or (p.follow_up_due and p.follow_up_due > day):
            continue
        what = {"connection_note": "Note", "email": "Email"}.get(draft.get("kind"), "Message")
        rows.append({
            # Versioned by the draft (ADR 0001), so a redraft comes back after a dismiss; sending ends the row.
            "key": f"outreach:{p.id}:send:{zlib.crc32(draft.get('text', '').encode()):08x}",
            "source": "outreach",
            "kind": "Send",
            "title": ", ".join(filter(None, (p.name, p.company))),
            "context": " · ".join(filter(None, (roles.get(p.application_id), f"{what} drafted", CHANNELS.get(p.channel, "")))),
            "minutes": 2,
            "group": "today",
            "hot": False,
            "since": day,
            "person_id": p.id,
            "action": {"type": "open", "route": "/outreach", "label": "Open"},
        })
    return rows


# ---------- the board: Today as a status page (what is in motion) ----------

MOTION_DAYS = 14  # company mail and closed processes this recent show In motion
MOTION_KINDS = ("interview", "recruiter", "rejection")


def _first(text: str, limit: int = 110) -> str:
    """The tracker's next text is notes; its first sentence is the status."""
    first = re.split(r"(?<=[.!?])\s", (text or "").strip(), maxsplit=1)[0]
    return first if len(first) <= limit else first[: limit - 1].rstrip() + "…"


def motion(session: Session, day: date) -> list[dict]:
    """One row per company with something going on: each active interview
    process, each process closed in the last MOTION_DAYS, and the newest
    interview, recruiter or rejection mail per application (or thread) in that
    time that no process already covers. Rejections and closings are old: Clear
    takes them."""
    rows, covered = [], set()
    cutoff = day - timedelta(days=MOTION_DAYS)
    for p in session.exec(select(InterviewProcess).order_by(InterviewProcess.id.desc())):
        if p.closed_reason is not None and not (p.closed_on and p.closed_on >= cutoff):
            continue
        if p.application_id:
            covered.add(p.application_id)
        covered.add(p.key)
        if p.closed_reason is not None:
            chip, tone, old = f"Closed {p.closed_on:%b} {p.closed_on.day}", "no", True
        else:
            chip, hot = _chip(p, day)
            chip = f"Next {chip}" if p.next_date else chip.capitalize()
            tone, old = ("hot" if hot else "info" if p.next_date else "wait"), False
        rows.append({
            "key": f"motion:process:{p.id}:{p.closed_reason is not None}",
            "company": p.company, "role": p.role,
            "note": p.closed_reason or " · ".join(filter(None, (_stage(p), _first(p.next_text)))),
            "chip": chip, "tone": tone, "old": old, "since": p.closed_on or p.next_date or day,
            "route": "/interviews", "query": {"p": str(p.id)},
        })
    start = datetime.combine(cutoff, time()).astimezone(timezone.utc).replace(tzinfo=None)
    mails = session.exec(select(Mail).where(col(Mail.kind).in_(MOTION_KINDS), Mail.received >= start, ~Mail.from_me)
                         .order_by(Mail.received.desc())).all()
    for m in mails:
        if automated(m):
            continue
        app = session.get(Application, m.application_id) if m.application_id else None
        company = app.company if app else (m.linkedin_company or m.from_name or m.from_address)
        group = m.application_id or m.thread_id or m.gmail_id
        said = f"{company} {m.subject}".casefold()
        if group in covered or any(isinstance(k, str) and k in said for k in covered):
            continue  # a process's own mail: its row says more
        covered.add(group)
        rejected = m.kind == "rejection"
        when = local(m.received)
        rows.append({
            "key": f"motion:mail:{m.gmail_id}",
            "company": company, "role": app.role if app else "",
            "note": m.subject or "(no subject)",
            "chip": f"{'Rejected' if rejected else 'Reply needed' if m.needs_reply else 'Email'} {when:%b} {when.day}",
            # Never hot: a reply it needs is a Waiting on you row, so it is counted once.
            "tone": "no" if rejected else "info" if m.needs_reply else "wait",
            "old": rejected, "since": when.date(),
            "route": f"/applications/{app.id}" if app else "", "query": None,
        })
    order = {"hot": 0, "info": 1, "ok": 1, "wait": 2, "no": 3}
    return sorted(rows, key=lambda r: (r["old"], order.get(r["tone"], 2), -r["since"].toordinal()))


def oss_board(session: Session, day: date, github_rows: list[dict]) -> list[dict]:
    """One row per PR: every open one, and ones that ended or merged within
    GITHUB_DAYS, with its newest news from GitHub mail. A comment thread on no
    recorded PR (an issue, an unrecorded PR) gets its own row. Merged ones are old."""
    by_url: dict[str, dict] = {}
    for pr in session.exec(select(OssPr).order_by(OssPr.opened, OssPr.id)):
        if pr.state != "open" and not (pr.ended and pr.ended >= day - timedelta(days=GITHUB_DAYS)):
            continue
        age = (day - pr.opened).days if pr.opened else None
        if pr.state != "open":
            chip, tone, note = f"{pr.state.capitalize()} {pr.ended:%b} {pr.ended.day}", "ok", "Done"
        elif ping_since(pr, day):
            chip, tone, note = "Quiet", "wait", f"Open {age} days · no reply from maintainers · consider a ping"
        else:
            chip, tone, note = "Open", "wait", f"Open {age} days" if age is not None else "Open"
        by_url[pr.url] = {"ref": f"{pr.repo} #{pr.number}", "title": pr.title, "url": pr.url, "chip": chip,
                          "tone": tone, "note": note, "old": pr.state != "open", "since": pr.ended or pr.opened or day}
    for g in github_rows:  # newest first, one comment row per thread, plus merges
        url = g["action"]["url"]
        merged = g["kind"] == "Merged"
        row = by_url.get(url)
        if row is None:
            ref, _, who = g["context"].rpartition(" · ")
            row = by_url[url] = {"ref": ref, "title": g["title"], "url": url, "chip": "", "tone": "wait",
                                 "note": "", "old": False, "since": g["since"]}
        if merged:
            row.update(chip=f"Merged {g['since']:%b} {g['since'].day}", tone="ok", note="Done", old=True, since=g["since"])
        elif not row["old"] and row["tone"] != "hot":
            who = g["context"].rpartition(" · ")[2]
            row.update(chip="New comment", tone="hot", note=f"{who} commented {g['since']:%b} {g['since'].day}",
                       since=g["since"])
    rows = [{**r, "key": f"oss:{r['url']}:{r['chip']}"} for r in by_url.values()]  # new news, new key
    order = {"hot": 0, "wait": 1, "ok": 2}
    return sorted(rows, key=lambda r: (r["old"], order[r["tone"]], -r["since"].toordinal()))


CONTACT_DAYS = 14  # applications this recent and this good show by default; the rest are older
CONTACT_FIT = 7


def uncontacted(session: Session, day: date) -> list[dict]:
    """One row per application still at applied with nobody saved for it or its
    company, best fit first. The key has no date, so a dismiss is permanent.
    ponytail: SQLite can reuse the id of a deleted newest application, and its
    dismiss with it; drop the mark on delete if that ever hides one."""
    linked, companies = set(), set()
    for app_id, own, applied_to in session.exec(
            select(Person.application_id, Person.company, Application.company)
            .join(Application, Person.application_id == Application.id, isouter=True)):
        linked.add(app_id)
        companies |= {company_key(name) for name in (own, applied_to) if name}
    rows = []
    for app_id, company, role, fit, applied_at in session.exec(
            select(Application.id, Application.company, Application.role, Application.fit_score, Application.applied_at)
            .where(Application.status == "applied")):
        if app_id in linked or company_key(company) in companies:
            continue
        on = local(applied_at).date() if applied_at else None
        recent = on is not None and on >= day - timedelta(days=CONTACT_DAYS)
        rows.append({"key": f"contact:{app_id}", "application_id": app_id, "company": company, "role": role,
                     "fit_score": fit, "applied_on": on, "older": not (recent and fit >= CONTACT_FIT)})
    return sorted(rows, key=lambda r: (-r["fit_score"], -(r["applied_on"] or date.min).toordinal()))


def backlog(session: Session, day: date, rows: list[dict]) -> list[dict]:
    """Counts only: work that waits on its own page, not on Today."""
    def of(source: str) -> list[dict]:
        return [r for r in rows if r["source"] == source and not r["done"]]

    picks, decide = of("picks"), of("events")
    ratings = list(session.exec(select(JobMatch.rating)))
    waiting = session.exec(select(func.count()).select_from(Job).where(Job.status == "waiting")).one()
    found = [
        (len(ratings), "Matches to triage", f"{ratings.count('Strong')} Strong" if "Strong" in ratings else "", "/jobs"),
        (waiting, "Postings to paste", "", "/jobs"),
        (len(picks), "OSS picks", f"{sum(r['group'] == 'today' for r in picks)} for today" if picks else "", "/open-source"),
        (len(decide), "Events to decide", "", "/events"),
        (open_count(session), "Startups to look at", "", "/jobs/startups"),
    ]
    return [{"count": n, "label": label, "note": note, "route": route} for n, label, note, route in found if n]


def board(session: Session, day: date, rows: list[dict], marks: dict) -> dict:
    """The status board from the queue's rows plus motion and PRs. A dismissed
    item never shows again; its key changes when there is news."""
    def keep(items: list[dict]) -> list[dict]:
        return [i for i in items if i["key"] not in marks]

    return {
        "motion": keep(motion(session, day)),
        "messages": [r for r in rows if r["source"] == "mail" and not r["done"]],
        "outreach": [r for r in rows if r["source"] == "outreach" and not r["done"]],
        "uncontacted": keep(uncontacted(session, day)),
        # GitHub rows before marks: a dismissed queue row must not hide its PR's news.
        "oss": keep(oss_board(session, day, github(session, day))),
        "backlog": backlog(session, day, rows),
    }


SOURCES = [mail, github, applications, matches, postings, picks, prs, events, interviews, outreach, startups]


def week(session: Session, day: date) -> list[dict]:
    """This week: events starting and active interviews dated from today to 6
    days ahead, by date. Skipped means by Shehzar or the tracker."""
    query = select(Event).where(Event.kind != "volunteering", col(Event.status).not_in(HIDDEN),
                                col(Event.decision).is_distinct_from("skipped"),
                                Event.start >= day, Event.start < day + timedelta(days=WEEK_DAYS))
    found = [(row.start, row.name, " · ".join(filter(None, (row.where, f"fit {row.fit}" if row.fit is not None else ""))))
             for row in session.exec(query.order_by(Event.start, Event.name))]
    found += [(row.next_date, row.company, _stage(row)) for row in _dated_interviews(session, day)]
    return [{"date": when, "dow": when.strftime("%a").upper(), "day": when.day, "what": what, "note": note}
            for when, what, note in sorted(found, key=lambda f: f[0])]


def queue(session: Session, day: date) -> dict:
    rows, errors = [], []
    for source in SOURCES:
        try:
            rows += source(session, day)
        except Exception as error:  # one broken source never blanks the day
            errors.append({"source": source.__name__, "message": str(error)[:200]})
    try:
        week_rows = week(session, day)
    except Exception as error:  # nor does a broken week
        week_rows = []
        errors.append({"source": "week", "message": str(error)[:200]})
    marks = {m.key: m for m in session.exec(select(QueueMark)).all()}
    # Dismissed never shows again; done shows ticked on its day, then is gone.
    rows = [r for r in rows if r["key"] not in marks
            or (marks[r["key"]].state == "done" and marks[r["key"]].marked_at >= day)]
    for row in rows:
        row["done"] = row["key"] in marks
        row["stale"] = row["since"] < day
    # Open before done, hot first, then newest day. The sort is stable, so a
    # source's own order (mail: newest received first) breaks ties within a day.
    rows.sort(key=lambda r: (r["done"], not r["hot"], -r["since"].toordinal()))
    open_rows = [r for r in rows if not r["done"]]
    try:
        board_body = board(session, day, rows, marks)
    except Exception as error:  # nor does a broken board
        board_body = {"motion": [], "messages": [], "outreach": [], "uncontacted": [], "oss": [], "backlog": []}
        errors.append({"source": "board", "message": str(error)[:200]})
    return {
        "day": day,
        "board": board_body,
        "header": {
            "open": len(open_rows),
            "minutes": sum(r["minutes"] for r in open_rows),
            "hot": sum(r["hot"] for r in open_rows),
            "applied_today": applied_today(session, day),
            "goal": GOAL,
            "synced_at": stamp(account.last_sync) if (account := session.get(GmailAccount, 1)) else None,
        },
        "groups": [{"key": key, "title": title, "rows": [r for r in rows if r["group"] == key]}
                   for key, title in GROUPS],
        "week": week_rows,
        "errors": errors,
    }


router = APIRouter()


@router.get("/today")
def get_today(session: SessionDep) -> dict:
    return queue(session, local_day())


class Mark(BaseModel):
    key: str
    state: Literal["done", "dismissed"] | None


@router.put("/today/marks")
def put_mark(body: Mark, session: SessionDep) -> dict:
    """Mark a row done or dismissed; null clears it. Never touches the source."""
    mark = session.get(QueueMark, body.key)
    if body.state is None:
        if mark:
            session.delete(mark)
    else:
        mark = mark or QueueMark(key=body.key)
        mark.state, mark.marked_at = body.state, local_day()
        session.add(mark)
    session.commit()
    return {"key": body.key, "state": body.state}


SWEEP = ("job-search", "oss-picks", "hackathons")
# Short reasons for the toast; the launcher's own messages repeat the skill and a local path.
SKIP_REASONS = {404: "not found", 409: "already running"}


@router.post("/today/sweep")
def sweep(session: SessionDep) -> dict:
    """Morning sweep: starts each skill without waiting on the others. A missing
    (404) or busy (409) skill is skipped with its reason; the rest still start."""
    started, skipped = [], []
    for skill in SWEEP:
        try:
            started.append(runs.launch(session, skill, f"/{skill}"))
        except HTTPException as error:
            if error.status_code not in SKIP_REASONS:
                raise
            skipped.append({"skill": skill, "reason": SKIP_REASONS[error.status_code]})
    return {"started": started, "skipped": skipped}


@router.post("/today/clear")
def clear(session: SessionDep) -> dict:
    """Dismisses every old item on the board: rejections, closed processes,
    merged PRs and automated mail. Hidden in Hired only; the sources keep them."""
    body = queue(session, local_day())["board"]
    keys = [i["key"] for section in ("motion", "messages", "oss") for i in body[section] if i["old"]]
    for key in keys:
        session.merge(QueueMark(key=key, state="dismissed", marked_at=local_day()))
    session.commit()
    return {"cleared": len(keys)}
