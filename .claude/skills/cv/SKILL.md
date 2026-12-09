---
name: cv
description: Choose a one-page CV for a saved Hired application, print the PDF and save it on the row. Use for "/cv <id>".
argument-hint: <application id>
---

Build the CV for Hired application `$ARGUMENTS`. You are the model here: the
rules are `prompts/cv.md`, the same file the app sends to Ollama and to `claude -p`.

1. From `backend/`, print the prompt:
   `.venv/bin/python -m app.cli context cv $ARGUMENTS`
   It is `prompts/cv.md`, the rules caps, the titles, the skills rows, every
   project's bullets as `id: text`, and the posting.
2. Follow those rules exactly. You return ids only: the page prints the
   person's own sentences. Write the JSON answer to a temporary file.
3. Save it through the same checks the app uses. This also renders the PDF and
   keeps it to one page:
   `.venv/bin/python -m app.cli save cv $ARGUMENTS < answer.json`
4. If it is rejected, read the reason, fix the answer, and save once more. If
   it is rejected again, stop and show the user the reason.
5. Report the page count, any warnings it printed, and that the PDF is on the
   row (provider `claude_chat`).
