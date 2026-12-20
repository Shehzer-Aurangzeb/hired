"""
Demo mode: a fabricated profile, a fabricated history, and canned model answers.

Everything here is invented. The point is to show the app to someone, or take
screenshots, without exposing a real profile or spending a rationed model call.

The database is in memory, so demo mode cannot write to anything that outlives
the process, and every launch starts clean. settings.py refuses to start if the
flag is on and the database URL points at a file.
"""

import hashlib
from datetime import date, timedelta
from pathlib import Path

from sqlmodel import Session, select

from . import events, interviews, jobs, people, work
from .jobs import bare, company_key, source
from .profile_parser import parse_text
from .tables import (
    SENT,
    Application,
    AskedQuestion,
    Event,
    InterviewProcess,
    Job,
    JobMatch,
    Mail,
    OssPick,
    OssPr,
    OssProject,
    Person,
    PrepItem,
    ProfileSource,
    SkillSummary,
    Startup,
    now,
)

# Known, and printed on the way up. A demo nobody can sign into is not a demo.
PASSWORD = "demo"

PROFILE = Path(__file__).resolve().parents[2] / "landing/demo/master.md"

JD = """Senior Front-End Engineer, Payments Dashboard — Fernhill (Toronto, hybrid)

We're looking for a senior front-end engineer to own the merchant dashboard:
the screens where businesses see every payment, refund and payout.

What you'll do
- Build and maintain complex, data-dense React interfaces in TypeScript
- Keep large tables fast: thousands of rows, live updates, filters
- Contribute to and extend our design system
- Make accessibility a default, not an afterthought

What we're looking for
- 5+ years building production React applications
- Strong TypeScript
- Experience with data fetching and caching (React Query, SWR or similar)
- Experience with a design system or component library
- Nice to have: GraphQL, Playwright, React Native for our mobile app
"""

# Line numbers are corrected by the fit check, so only the quotes must be real.
FIT = {
    "company": "Fernhill",
    "role": "Senior Front-End Engineer",
    "location": "Toronto, ON",
    "work_mode": "Hybrid",
    "score": 8,
    "summary": (
        "Five years of React and TypeScript, and the Ledgerline virtualisation work "
        "is close to exactly what this team describes. React Native is listed in your "
        "gaps, but here it is a nice-to-have."
    ),
    "met": [
        {"requirement": "React", "required": True, "line": 98, "evidence": "Rebuilt the invoicing front-end in React and TypeScript"},
        {"requirement": "TypeScript", "required": True, "line": 98, "evidence": "in React and TypeScript"},
        {"requirement": "Large table virtualisation", "required": True, "line": 102, "evidence": "Virtualised the transactions table"},
        {"requirement": "React Query or SWR", "required": True, "line": 110, "evidence": "Moved data fetching to TanStack Query"},
        {"requirement": "Design systems", "required": True, "line": 171, "evidence": "Built a 40-component React library in Storybook"},
        {"requirement": "Accessibility", "required": True, "line": 114, "evidence": "Brought the invoice editor to WCAG 2.2 AA"},
        {"requirement": "GraphQL", "required": False, "line": 140, "evidence": "Built the GraphQL reporting API"},
        {"requirement": "Playwright", "required": False, "line": 179, "evidence": "Added visual regression tests with Playwright"},
    ],
    "gaps": [{"requirement": "React Native", "required": False}],
}

SELECTION = {
    "title_id": "frontend",
    "skills": ["React", "TypeScript", "Table virtualisation", "TanStack Query", "Storybook", "Accessibility"],
    "coverage": [
        {"requirement": "Large table virtualisation", "bullet_ids": ["ledgerline-virtual"]},
        {"requirement": "Design systems", "bullet_ids": ["northwind-ds"]},
    ],
    "sections": [
        {
            "project_id": "ledgerline-app",
            "bullet_ids": [
                "ledgerline-virtual",
                "ledgerline-rebuild",
                "ledgerline-cache",
                "ledgerline-a11y",
            ],
        },
        {
            "project_id": "northwind-design-system",
            "bullet_ids": ["northwind-ds", "northwind-tokens", "northwind-tests", "northwind-docs"],
        },
        {"project_id": "ledgerline-reports", "bullet_ids": ["reports-graphql", "reports-export"]},
        {"project_id": "tidepool", "bullet_ids": ["tidepool-app", "tidepool-offline"]},
    ],
}

# What an email looks like when the facts arrive already decided: the posting's
# own role, two bullets from the CV, and the gap, with none of the register.
ARTIFACT = {
    "subject": "Senior Front-End Engineer, React and TypeScript",
    "body": (
        "I saw the Senior Front-End Engineer role at Fernhill and have attached my CV.\n\n"
        "Most of my five years has been on data-heavy React and TypeScript interfaces: "
        "I virtualised a transactions table so 50,000-row ledgers scroll smoothly, "
        "cutting p75 load time by 40%, and built a 40-component library in Storybook "
        "that six client projects now use.\n\n"
        "React Native is on my list rather than behind me, so the mobile work would be "
        "a first. Happy to talk through any of it."
    ),
}

# (company, role, score, status, days ago, gaps)
#
# The four marked with a CV go through the real generate and export path at seed
# time, so the detail pages show an actual PDF rather than "no CV was generated".
# A demo whose main screen is empty is showing the wrong thing.
HISTORY = [
    # Today, so the target shows one slot filled rather than an empty row.
    ("Vantage Point", "Senior Front-End Engineer", 9, "applied", 0, []),
    ("Copperline", "Front-End Engineer", 9, "interview", 3, []),
    ("Halcyon Health", "Senior React Developer", 7, "applied", 5, ["HIPAA experience"]),
    ("Brightwater", "UI Engineer, Design Systems", 8, "replied", 8, []),
    ("Ostara Labs", "Full-Stack Engineer", 6, "applied", 11, ["Go", "Kafka"]),
    ("Pinecrest", "Mobile Engineer", 3, "skipped", 12, ["React Native", "Swift"]),
    ("Kestrel Bank", "Front-End Developer", 7, "rejected", 16, ["Angular"]),
    ("Larkspur", "Senior Front-End Engineer", 8, "applied", 19, []),
    ("Tessellate", "Platform Engineer", 2, "skipped", 21, ["Kubernetes", "Terraform"]),
    ("Northgate", "Product Engineer", 7, "saved", 1, ["Rails"]),
]


def answer(schema: dict, prompt: str = "") -> dict:
    """Which canned reply a call wants, told apart by the schema it was given."""
    properties = schema.get("properties", {})
    if "met" in properties:
        return FIT
    if "sections" in properties:
        return SELECTION
    if "ids" in properties:  # choosing what a small model reads; never a demo path
        return {"ids": []}
    if "body" in properties:  # an email or a form answer
        return ARTIFACT
    if "edits" in properties:
        return {"summary": "Nothing to change in a demo.", "edits": []}
    return {"ok": True}


def _attach_cv(session, row, profile) -> None:
    """
    Build and attach a real CV, the same way /api/export does. Nothing is faked
    below the model call: the selector's answer is canned, the page is rendered
    by the template and printed by Chromium, so the PDF is the genuine artefact.
    """
    from .generate import _assemble
    from .render import filename, render_html, to_pdf

    cv, _ = _assemble(profile, SELECTION, None)
    pdf, _pages = to_pdf(render_html(profile, cv))

    row.pdf = pdf
    row.filename = filename(profile.identity.name, row.company)
    row.title_variant = cv.title
    row.summary_text = cv.summary
    row.selected_bullet_ids = [b.id for s in cv.sections for b in s.bullets]
    row.selected_bullets = [
        {"id": b.id, "text": b.text, "project_name": s.project_name}
        for s in cv.sections
        for b in s.bullets
    ]
    row.coverage = [item.model_dump() for item in cv.coverage]
    row.cv_provider, row.model = "claude_code", "claude-sonnet-5-5"
    session.add(row)


# What the detail page shows for the application that went out. Invented, like the rest.
DEMO_INFO = {
    "posted": "2026-12-01",
    "seen_on": "LinkedIn, then the Fernhill careers page",
    "confirmed": "Yes, still open on the company's own board",
    "recruiter": "Dana Whitfield, Talent Partner",
    "pay": "CAD 130,000-155,000 a year",
    "work_mode": "Hybrid, 2 days a week in Toronto",
    "hours": "Full-time",
    "years": "5+",
    "company": "Payments company, about 120 people, Series B",
    "stack": ["React", "TypeScript", "React Query", "GraphQL", "Playwright"],
    "interview": [
        "Recruiter screen, 30 min, video",
        "Take-home: a data-dense table, about 3 hours",
        "Pairing session on the take-home, 60 min, with two engineers",
        "Final round with the head of engineering, 45 min",
    ],
    "apply": "Fernhill careers page, then email Dana with the CV",
    "flags": ["Posting asks for a cover letter in the form"],
    "angle": "Ledgerline table virtualisation and the TanStack Query move; be honest about React Native.",
}

DEMO_OUTREACH = [
    {
        "id": "a1b2c3d4",
        "name": "Dana Whitfield",
        "title": "Talent Partner at Vantage Point",
        "channel": "linkedin",
        "link": "https://www.linkedin.com/in/dana-whitfield-demo",
        "status": "replied",
        "follow_up_on": None,
        "notes": "Replied the same day and asked for a good time to talk.",
        "messages": [
            {
                "kind": "connection_note",
                "text": "Hi Dana, I applied for the Senior Front-End role. I rebuilt a 50,000-row ledger table in React and TypeScript. Would be glad to connect.",
                "sent_at": "2026-12-02",
                "from_them": False,
            },
            {
                "kind": "reply",
                "text": "Thanks for applying. Your table work is close to what the team needs. Are you free Thursday for a short call?",
                "sent_at": "2026-12-03",
                "from_them": True,
            },
        ],
        "created_at": "2026-12-02T09:00:00+00:00",
    },
    {
        "id": "e5f6a7b8",
        "name": "Marcus Hale",
        "title": "Head of Engineering",
        "channel": "email",
        "link": "marcus@vantagepoint.example",
        "status": "sent",
        "follow_up_on": "2026-12-09",
        "notes": "Address from the team page.",
        "messages": [
            {
                "kind": "email",
                "text": "Hi Marcus, I applied for the Senior Front-End role and wanted to put a face to it. I cut p75 load time by 40% on a 50,000-row ledger table at my last job. Happy to share how if useful.",
                "sent_at": "2026-12-02",
                "from_them": False,
            },
            {
                "kind": "follow_up",
                "text": "Hi Marcus, a short follow-up on my note last week. I can send the profiling write-up if that helps the team.",
                "sent_at": None,
                "from_them": False,
            },
        ],
        "created_at": "2026-12-02T09:30:00+00:00",
    },
]


# Jobs: what a /job-search round left to triage. Strong first on the page.
MATCHES = [
    {"company": "Globex", "role": "Senior Front-End Engineer, Billing", "rating": "Strong",
     "url": "https://jobs.ashbyhq.com/globex/a1b2", "where": "Remote, Canada", "pay": "CAD 140,000-165,000",
     "posted": "2 days ago",
     "why_fits": "Data-dense billing tables in React and TypeScript, the Ledgerline work almost line for line.",
     "watch_out": "Wants some Node on the backend.",
     "how_to_apply": "Ashby form, with a short note on the table work.",
     "details": "Series C · about 300 people · React, TypeScript, GraphQL"},
    {"company": "Initech", "role": "Front-End Engineer, Design Systems", "rating": "Strong",
     "url": "https://boards.greenhouse.io/initech/jobs/4410", "where": "Toronto, hybrid", "pay": "CAD 125,000-145,000",
     "posted": "today",
     "why_fits": "Owns the component library; the Northwind Storybook work is the same job.",
     "how_to_apply": "Greenhouse form, then a message to the design-systems lead.",
     "details": "Public · design system team of 6 · React, Storybook"},
    {"company": "Umbrella Health", "role": "UI Engineer", "rating": "Good",
     "url": "https://umbrella.example/careers/ui-engineer", "where": "Remote, North America",
     "posted": "4 days ago",
     "why_fits": "Accessibility-first patient portal; the WCAG 2.2 work fits.",
     "watch_out": "HIPAA experience preferred.",
     "details": "Series B · about 150 people · React, TypeScript"},
    {"company": "Hooli", "role": "Full-Stack Engineer, Payments", "rating": "Stretch",
     "url": "https://jobs.lever.co/hooli/77c1", "where": "Vancouver, on-site", "pay": "CAD 150,000-180,000",
     "posted": "1 week ago",
     "why_fits": "Payments front end matches; the backend half is Go.",
     "watch_out": "Go and Kafka are required, not nice-to-have.",
     "details": "Late stage · about 900 people · React, Go, Kafka"},
]

# Mail that keeps Today's Now group and In motion honest. Invented senders.
MAIL = [
    {"gmail_id": "demo-m1", "thread_id": "demo-t1", "company": "Copperline", "kind": "interview", "needs_reply": True,
     "from_name": "Sam Ortega", "from_address": "sam@copperline.example", "hours": 3,
     "subject": "Next step: technical interview with the dashboard team",
     "snippet": "Thanks for the call on Monday. Could you share two or three times next week for a 60-minute technical interview?"},
    {"gmail_id": "demo-m2", "thread_id": "demo-t2", "company": "Brightwater", "kind": "recruiter", "needs_reply": False,
     "from_name": "Jo Park", "from_address": "jo@brightwater.example", "hours": 30,
     "subject": "Re: UI Engineer, Design Systems",
     "snippet": "The team liked your Storybook write-up. I'll come back to you by Friday with next steps."},
]


def _hub(session: Session, apps: dict[str, Application]) -> None:
    """Matches, mail and two run-log jobs, so Today, Jobs and the run log are
    filled. The worker only claims queued jobs, and startup recovery runs before
    the seed, so the running job stays on its CV step and the waiting one keeps
    asking for its posting."""
    for m in MATCHES:
        session.add(JobMatch(**m | {"url": bare(m["url"]), "source": source(m["url"]), "found": date.today()}))
    for mail in MAIL:
        fields = {k: v for k, v in mail.items() if k not in ("company", "hours")}
        session.add(Mail(**fields, to="you@example.com", received=now() - timedelta(hours=mail["hours"]),
                         sorted_by="rule", application_id=apps[mail["company"]].id))
    # A kept match whose posting is being turned into a CV right now.
    session.add(Job(kind="keep", application_id=apps["Northgate"].id, steps=work.KEEP_AND_CV, at=2,
                    status="running", created_at=now() - timedelta(minutes=4),
                    started_at=now() - timedelta(minutes=3)))
    # And one kept with no posting text, through the real Keep: the run log asks for it.
    url = "https://vandelay.example/jobs/fe"
    waiting = JobMatch(company="Vandelay Industries", role="Front-End Engineer", rating="Good",
                       url=bare(url), source=source(url), found=date.today(), why_fits="React dashboards for a logistics team.")
    session.add(waiting)
    session.commit()
    jobs.keep(session, waiting.id, make_cv=True)


# The invented skills the Skills page lists in demo mode (skills.py). Runs stay off.
SKILLS = Path(__file__).parent / "demo_skills"

SUMMARIES = {
    "job-search": ("Searches the boards for new postings, rates each against the profile and saves the matches to Jobs.",
                   ["master.md", "boards"], ["Jobs matches"]),
    "startup-scout": ("Finds small funded startups worth a direct note and adds them to Startups.",
                      ["master.md"], ["Startups"]),
    "oss-pick": ("Picks a few open issues in projects you use, sized to an evening, for Open source.",
                 ["Open source projects"], ["Open source picks"]),
    "hackathons": ("Looks for hackathons and meetups that fit, and adds them to Events.",
                   ["master.md"], ["Events"]),
    "outreach": ("Drafts a short note to the people behind an application, with one fact from the CV.",
                 ["master.md", "the application"], ["Outreach people"]),
}


def _pages(session: Session, apps: dict[str, Application]) -> None:
    """A little on every other page of the side menu, so no screen is empty.
    Dates are relative to today, so upcoming things stay upcoming."""
    # These rows set the nav badge counts, which landing/src/pages/index.astro types by hand: update both.
    today = date.today()

    def day(n: int) -> date:
        return today + timedelta(days=n)

    # Interviews: one booked soon, one waiting on a time, one closed.
    copper = InterviewProcess(key=interviews.key("Copperline"), company="Copperline", role="Front-End Engineer",
                              stages=["Recruiter screen", "Technical interview", "Team chat", "Offer call"], current=1,
                              next_date=day(2), application_id=apps["Copperline"].id)
    bright = InterviewProcess(key=interviews.key("Brightwater"), company="Brightwater",
                              role="UI Engineer, Design Systems", stages=["Recruiter screen", "Design systems deep dive", "Final"],
                              current=0, next_label="time pending", application_id=apps["Brightwater"].id)
    session.add_all([copper, bright, InterviewProcess(
        key=interviews.key("Kestrel Bank"), company="Kestrel Bank", role="Front-End Developer",
        stages=["Recruiter screen", "Take-home"], current=1, closed_reason="Rejected after the take-home",
        closed_on=day(-5), application_id=apps["Kestrel Bank"].id)])
    session.flush()
    for n, (text, done) in enumerate([("Reread the ledger table write-up", True),
                                      ("Two questions about their dashboard's data fetching", False),
                                      ("Practise a virtualised list from scratch", False)]):
        session.add(PrepItem(process_id=copper.id, text=text, done=done, position=n))
    session.add(AskedQuestion(process_id=copper.id, asked_on=day(-3), question="Why leave a payments team now?",
                              answer="I want to own a product's front end, not a client's."))

    # Events: two meetups and a hackathon ahead, and one volunteering lead.
    def event(kind, name, start, end=None, **fields):
        span = f"{start:%b} {start.day}" + (f" – {end:%b} {end.day}" if end else "") + f", {(end or start).year}"
        return Event(kind=kind, key=events.key(name), name=name, dates=span, start=start, end=end or start, **fields)

    session.add_all([
        event("meetup", "Front-End Night Toronto", day(6), where="Toronto, in person", fit=7, status="suggested",
              link="https://frontendnight.example",
              details="- **What it is:** lightning talks on design systems."),
        event("hackathon", "Accessible Web Hackathon", day(20), day(21), where="Online", fit=8, status="watching",
              decision="joined", link="https://a11yhack.example",
              details="- **What it is:** 36 hours to fix accessibility in an open-source app.\n"
                      "- **Why it fits:** the WCAG 2.2 work on the invoice editor."),
        event("meetup", "Design Systems Coffee", day(34), where="Toronto, in person", fit=6, status="suggested",
              link="https://dscoffee.example"),
        Event(kind="volunteering", key=events.key("Open Pantry"), name="Open Pantry", status="acted",
              note="Open Pantry, volunteer front-end developer (remote, a few hours a month). Fix the donation form."),
    ])

    # Open source: a pick for today, one more, a PR waiting on review, one merged.
    repo = "tablekit-demo/tablekit"
    gh = f"https://github.com/{repo}"
    session.add_all([
        OssPick(url=f"{gh}/issues/412", repo=repo, number=412, title="Focus jumps to the top when virtual rows recycle",
                note="Close to the Ledgerline table bug.", minutes=90, do_today=True, position=0),
        OssPick(url=f"{gh}/issues/388", repo=repo, number=388, title="Document the keyboard shortcuts",
                minutes=30, position=1),
        OssPr(url=f"{gh}/pull/401", repo=repo, number=401, issue=377, title="Announce sort changes to screen readers",
              opened=day(-9)),
        OssPr(url=f"{gh}/pull/366", repo=repo, number=366, issue=350, title="Keep the sticky header in sync on resize",
              opened=day(-30), state="merged", ended=day(-16)),
        OssProject(repo=repo, status="active", watched=True, notes="A React table library; the maintainers review in a week."),
    ])

    # Outreach: one overdue, one accepted (due today), one in flight.
    def person(name, company, title, **dates):
        return Person(name=name, key=people.name_key(name), company=company, title=title, channel="linkedin",
                      link=f"https://www.linkedin.com/in/{people.name_key(name).replace(' ', '-')}-demo",
                      application_id=apps[company].id, **dates)

    session.add_all([
        person("Priya Raman", "Copperline", "Engineering Manager", sent_on=day(-9)),
        person("Leo Marsh", "Larkspur", "Head of Front End", sent_on=day(-4), accepted_on=today),
        person("Ana Silva", "Halcyon Health", "Technical Recruiter", sent_on=day(-2)),
    ])

    # Startups: what a scout round left.
    for rank, (name, city, size, what, raised) in enumerate([
        ("Pied Piper", "Toronto", "12 people", "Compression for video teams' review tools", "Seed, $4M"),
        ("Massive Dynamic", "Montreal", "25 people", "Scheduling for home-care nurses", "Series A, $11M"),
        ("Aperture Data", "Remote, Canada", "8 people", "Dashboards for small warehouses", "Pre-seed, $1.5M"),
    ], 1):
        session.add(Startup(company_key=company_key(name), name=name, city=city, team_size=size, what=what,
                            raised=raised, rank=rank, found=day(-1),
                            fit="Their product is a data-heavy React front end.",
                            person="The CTO, on LinkedIn"))

    # Skills: their summaries, so the page reads as summarised.
    for name, (summary, reads, writes) in SUMMARIES.items():
        raw = (SKILLS / name / "SKILL.md").read_bytes()
        session.add(SkillSummary(skill=name, hash=hashlib.sha256(raw).hexdigest(),
                                 summary=summary, reads=reads, writes=writes))


def _parsed() -> dict:
    from .fit import parsed
    from .tasks import FitAnswer

    return parsed(FitAnswer.model_validate(FIT)).model_dump()


def seed(engine) -> None:
    """
    Fill an empty database. Three profile versions, so History has a list and a
    real diff rather than a single row, applications across the stages, and the
    hub's matches, mail and run-log jobs.
    """
    with Session(engine) as session:
        if session.exec(select(ProfileSource)).first():
            return

        text = PROFILE.read_text()
        older = text.replace("level: expert", "level: advanced", 1)
        oldest = older.replace("  - id: ledgerline-a11y\n", "", 1)
        for n, body in enumerate([oldest, older, text]):
            session.add(ProfileSource(text=body, updated_at=now() - timedelta(days=12 - n * 5)))

        session.commit()
        profile = parse_text(text)
        apps = {}

        for company, role, score, status, days, gaps in HISTORY:
            when = now() - timedelta(days=days)
            row = Application(
                company=company,
                role=role,
                source="LinkedIn",
                jd_text=JD if status in SENT else f"{role} at {company}.",
                jd_parsed=_parsed() if status in SENT else {"company": company, "role": role},
                fit_json=FIT if status in SENT else {},
                fit_provider="claude_code",
                fit_model="claude-sonnet-5-5",
                fit_score=score,
                fit_reasoning=FIT["summary"] if status in SENT else "",
                gaps=gaps,
                status=status,
                created_at=when,
                applied_at=when if status not in ("saved", "skipped") else None,
            )
            if company == "Vantage Point":
                row.info, row.outreach = DEMO_INFO, DEMO_OUTREACH
            session.add(row)
            apps[company] = row
            # SENT is already "the application went out, whatever route it
            # took". Hand-listing the statuses missed rejected, and you cannot
            # be rejected from something you never sent.
            if status in SENT:
                session.commit()
                _attach_cv(session, row, profile)
        session.commit()
        _hub(session, apps)
        _pages(session, apps)
        session.commit()
