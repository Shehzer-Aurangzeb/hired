---
name: profile
description: Propose evidence-backed master.md edits from one project folder, show the diff, and save only after the user approves. Use for "/profile <folder>".
argument-hint: <project folder>
---

Update the Hired master profile from the project in `$ARGUMENTS`. The rules are
`prompts/profile.md`, the same file the app's Claude Code provider uses.

1. From `backend/`, print the prompt:
   `.venv/bin/python -m app.cli context profile $ARGUMENTS`
2. Read the folder: code, README, docs, and `git log` there. Only read; do not
   change anything in that folder.
3. Follow the rules exactly. Every edit carries evidence (file:line, a commit,
   or a count). Write the JSON answer to a temporary file.
4. Check it and show the diff, without saving:
   `.venv/bin/python -m app.cli save profile < answer.json`
   If it is rejected, fix it and check once more; a second rejection stops here.
5. Show the user the summary and the diff, and ask whether to save. Only after
   they say yes:
   `.venv/bin/python -m app.cli save profile --write < answer.json`
   That saves a new, restorable profile version.
