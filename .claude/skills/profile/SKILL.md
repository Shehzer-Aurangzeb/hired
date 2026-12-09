---
name: profile
description: Propose evidence-backed master.md edits from one project folder or public GitHub repository, show the diff, and save only after the user approves. Use for "/profile <folder or repo link> [what it is]".
argument-hint: <project folder or GitHub link> [what it is, e.g. "new personal project"]
---

Update the Hired master profile from the project in `$ARGUMENTS`. The first
word is a folder or a public GitHub link; anything after it is what the user
says about the project (new, or already in the profile with new work). The
rules are `prompts/profile.md`, the same file the app uses.

1. If it is a GitHub link, copy it to a temporary folder first:
   `git clone --quiet --filter=blob:none <link> "$(mktemp -d)/repo"`
   and use that folder below. Delete it when done.
2. From `backend/`, print the prompt, passing what the user said as a note:
   `.venv/bin/python -m app.cli context profile <folder> --note "<what they said>"`
   (leave `--note` out if they said nothing).
3. Read the folder: code, README, docs, and `git log` there. Only read; do not
   change anything in that folder.
4. Follow the rules exactly. Every edit carries evidence (file:line, a commit,
   or a count). Write the JSON answer to a temporary file.
5. Check it and show the diff, without saving:
   `.venv/bin/python -m app.cli save profile < answer.json`
   If it is rejected, fix it and check once more; a second rejection stops here.
6. Show the user the summary and the diff. If they ask for changes, revise
   the answer and check it again. Only after they say yes:
   `.venv/bin/python -m app.cli save profile --write < answer.json`
   That saves a new, restorable profile version.
