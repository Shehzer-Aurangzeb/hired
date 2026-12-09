---
name: fit
description: Score a saved Hired application against master.md and save the result. Use for "/fit <id>".
argument-hint: <application id>
---

Score Hired application `$ARGUMENTS`. You are the model here: the rules are
`prompts/fit.md`, the same file the app sends to Ollama and to `claude -p`.

1. From `backend/`, print the prompt:
   `.venv/bin/python -m app.cli context fit $ARGUMENTS`
   It is `prompts/fit.md`, the posting, and master.md with every line numbered.
2. Follow those rules exactly. Write the JSON answer to a temporary file. Every
   `met` item quotes one line of master.md character for character.
3. Save it through the same checks the app uses:
   `.venv/bin/python -m app.cli save fit $ARGUMENTS < answer.json`
4. If it is rejected, read the reason, fix the answer, and save once more. If
   it is rejected again, stop and show the user the reason. Never edit the
   database another way.
5. Tell the user the score, the two or three most important gaps, and that it
   is saved on the row (provider `claude_chat`).
