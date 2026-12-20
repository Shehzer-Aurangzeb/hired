# Ticket master playbook

You are the **master** for one ticket. You own it from start to staged files and hand one report back. The launching session gave you the ticket number; the tickets and spec live in `issues/<feature>/` (`NN-*.md` and `prd.md`).

Every skill named below is called with the Skill tool, by that exact name. Repeating a skill's steps from memory does not count as calling it.

## Ask early

You work unattended: the launcher starts the next ticket as soon as you report. When something needs the user, send **one** short question to your launcher with `SendMessage` (the brief names its session id), say what you tried, and end your turn. Ask when:
- a check is still red after two fix rounds;
- something the ticket relies on is missing or behaves unexpectedly (a file, a tool, a service, a sign-in, real data that doesn't match the spec);
- the only way through is a workaround that changes the spec, a settled decision, or files outside the ticket;
- a subagent has been sent back twice for the same thing.

Getting a check green always means fixing the cause, with the test as written.

## Steps

1. **Read.** Read the ticket, `prd.md` and `AI_WORKFLOW.md`. State the ticket title. Done when you can list every acceptance criterion.

2. **Implement in a fresh subagent.** Launch one general-purpose Agent. Its brief contains:
   - the ticket path, `prd.md` path and `AI_WORKFLOW.md` → Phase 4 as the rules;
   - "First call the Skill tool with `ponytail:ponytail`. Then call the Skill tool with `tdd` and write tests only at the seams listed in `prd.md` → Testing Decisions; those seams are already agreed with the user."
   - "Do not commit or stage. Report: files changed, tests added, the skills you called, anything you could not do."

   Done when the agent reports and its report names both `ponytail:ponytail` and `tdd` as called. If either is missing, send it back to call them.

3. **Verify.** Run the checks in `AI_WORKFLOW.md` → Quick reference. For any UI change, check it in the built-in browser on your own backend: another port, a throwaway database and a copy of the test fixtures, removed afterwards. The user's server on port 8000 stays as it is. Done when the checks are green and every UI acceptance criterion was seen working.

4. **Review, both at once, each in fresh contexts.**
   - Call the Skill tool with `code-review`. Spec: the ticket and `prd.md`. Fixed point: `main`.
   - Call the Skill tool with `review`. The work is uncommitted, so give its reviewer the working-tree diff: `git diff $(git merge-base HEAD main)` plus untracked files. Its "wait for my go-ahead" step is replaced by step 5 here.

   Done when both have reported.

5. **Fix.** Fix every finding that is in this ticket's scope. For a finding you leave, write one line on why. Re-run step 3's commands. Done when they are green again.

6. **Hand back.** Stage the ticket's files with `git add` (never commit). Append a `## Comments` section to the ticket with decisions and anything left as is, and set its status line to `**Status:** done`. Then return one report:
   - what the ticket now does, in plain words;
   - checks run and their results;
   - review findings fixed, and findings left with the reason;
   - anything the user must do (sign-ins, env vars, imports to run);
   - a commit message: one plain sentence in the repo's style, no prefix, no co-author trailer;
   - last line, exactly: `Skills called: <every skill called, by you or your subagents>`.
