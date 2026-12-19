---
name: implement
description: 'Implement a whole feature (or one ticket) through fresh master sessions that code, review and stage each ticket, starting the next as soon as one is done.'
disable-model-invocation: true
---

This session is the **launcher**. It runs a feature's tickets to the end without waiting for the user between them. Fresh master sessions do the tickets; this session never writes ticket code.

## 1. Plan the run

The argument names a feature folder (`07` or `07-open-source`), or one ticket (`07/03`). A ticket is **done** when its file says `**Status:** done`.

- **Feature:** list every ticket in `issues/<feature>/` that isn't done, with its "Blocked by".
- **One ticket:** run just that ticket. If its blockers aren't done, say so and stop.

If the argument matches more than one folder or ticket, ask. Then state the run plan in a few lines (which tickets, in which waves) and start at once.

## 2. Start each ready ticket

A ticket is **ready** when every ticket it is blocked by is done.

- **One at a time by default**, in ticket order. All masters share this checkout and branch, so two masters editing the same file overwrite each other.
- **In parallel, at most two**, only when both tickets are ready and their "What to build" sections touch clearly separate files (say, a backend CLI ticket and a page-only ticket). If unsure, run them one after the other.

Start each master with `start_session`, `initiation: "user_asked"`, `context: "fresh"`, `use_worktree: false`. Its brief:
- "You are the master for ticket `<path>`. Read and follow `.claude/skills/implement/MASTER.md` step by step. Your launcher is session `<this session's id>`."
- the branch name, the staged work from earlier tickets it builds on, and any decision from this conversation that the ticket and `prd.md` don't already hold.

A session, not a subagent: the master launches its own subagents, and only a session can.

Note each master's start time (`date`). If `start_session` is refused, propose the same session instead (`own_initiative`) and stop as in step 4.

## 3. On each note from a master

- **A progress note** (it is still waiting on subagents): one line to the user. If the ticket has run longer than **45 minutes**, stop as in step 4.
- **A question** from the master: stop as in step 4, with its question.
- **The final report:** ask the master with `SendMessage` for the full report if the note is cut. Then check:
  - `git status --short` shows the ticket's files staged and nothing committed;
  - the report ends with `Skills called:` naming `ponytail:ponytail`, `tdd`, `code-review` and `review`;
  - the ticket file says `**Status:** done`.

  If a check fails, send the master back once with what is missing. If it fails again, stop as in step 4.

  When the checks pass, relay a short version of the report (summary, checks, anything left for the user), then go back to step 2 for the next ready tickets.

## 4. Stop for the user

Stop as soon as something needs the user: a master's question, a failed check after one send-back, a ticket over its time, a refused start, or a report that says checks are red or something could not be done. Stopping means:
- start no new master (one already running may finish);
- send a push notification (`PushNotification`) naming the ticket and the problem;
- end your turn with one plain question.

Pick up from step 2 when the user answers.

## 5. Feature done

When every ticket is done, give the final report:
- each ticket's summary, review fixes, and findings left;
- what the user must do (sign-ins, env vars, imports to run);
- one commit message per ticket, plus one for the whole feature, in the repo's style (one plain sentence, no prefix, no co-author trailer).
