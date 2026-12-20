---
description: Review the current branch diff against the project review checklist before opening/updating a PR.
argument-hint: "[base branch or PR number — optional]"
---

Pre-review this branch the way the manager would, BEFORE we open or update the PR,
so we catch issues first.

1. Find the base and diff:
   - Base is `main` unless `$ARGUMENTS` overrides it (a branch name).
   - Diff with `git diff $(git merge-base HEAD <base>)`, plus untracked files.
2. Launch the `pr-reviewer` subagent (fresh context) and give it: the diff, and
   tell it to read `AI_WORKFLOW.md` → Phase 4 (and `docs/REVIEW_CHECKLIST.md` if it exists) as the rules.
3. Relay its findings grouped by severity (HIGH → LOW), each as
   `path:line — [category] — problem — suggested fix`.
4. Do NOT auto-fix. For each finding wait for my go-ahead, then fix.
5. If nothing material: say "clean" and stop.

The checklist (`docs/REVIEW_CHECKLIST.md`) is the source of project-specific rules;
keep using `/review-learn` to grow it from real reviewer comments.
