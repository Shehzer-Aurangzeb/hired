# Hired

The workflow for features is `AI_WORKFLOW.md`.

## This repository is public: never commit real personal data

Everything committed to this repo, including its history, commit messages and PR descriptions, is public on GitHub. Removing something after a push means rewriting history and deleting the repo, which happened once (2026-12-20). So real personal data never enters a commit.

**Personal data** means anything taken from Shehzar's real job search:
- anything from the Job Search folder (`~/Downloads/Projects/Job Search`): trackers, interview answer sheets, the story bank, briefs, outreach lists, match files, `master.md`, voice files;
- anything from the live database (`backend/hired.db` and its backups) or from his real Gmail;
- real company names from his applications, interviews, outreach or volunteering, and the stage, pay, dates or outcome of any of them;
- names, emails, phone numbers or LinkedIn links of real people: recruiters, founders, contacts;
- his salary expectations, notice period, current employer's details beyond his public CV, and his prepared interview answers.

**The rule:** before staging a test, fixture, demo, doc or screenshot built from real data, convert it to fake data:
- Invent companies and people in the style of `backend/tests/fixtures/mail.json` (Globex, Initech, Sam, `you@example.com`, `*.example` domains).
- Keep the structure that the code under test needs: layout, field order, date formats, ATS domains, subject phrasing. Change the names, numbers, links and the words he wrote.
- Keep invented names consistent within a test, and keep the alphabetical order and normalised keys the assertions rely on.
- Never copy a Job Search file into the repo as-is, not even "just for a fixture". Write a short invented file with the same shape.
- Landing page screenshots come only from the invented demo profile (`backend/app/demo.py`, `landing/demo/`).

**Before every commit or push**, check the staged diff (`git diff --cached`) for real names and personal details. Also check the commit message and any PR body. If you find any, replace them with invented ones before committing. If unsure whether something is real, treat it as real and ask.

These stay out of git and must never be force-added: `backend/.env`, `hired.db*`, `backend/backups/`, `issues/`, `docs/cv/`.
