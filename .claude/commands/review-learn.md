---
description: Fold new reviewer-comment patterns from a PR into docs/REVIEW_CHECKLIST.md (with my confirmation).
argument-hint: "[PR number — defaults to this branch's PR]"
---

The manager reviewed a PR. Pull what we missed into the checklist so we catch it
next time.

1. Resolve the PR: `$ARGUMENTS` if given, else the current branch's PR
   (`gh pr view --json number`).
2. Fetch the reviewer's inline comments:
   `gh api "repos/{owner}/{repo}/pulls/<N>/comments?per_page=100"`
   (ignore bots).
3. For each comment, identify the underlying PATTERN, not the literal text.
4. Compare each pattern against `docs/REVIEW_CHECKLIST.md`. Already covered → skip
   (that's expected for ones we caught).
5. For each NEW pattern, show me a short line:
   `<pattern> → rule: <imperative> — verdict: LEGIT | CONTEXT-MISSING (why)`.
   CONTEXT-MISSING = the reviewer (or their agent) lacked the context of what we're
   building, so the comment isn't worth a standing rule. Be honest; don't add noise.
6. Discuss. Only after I confirm which are LEGIT, append them to
   `docs/REVIEW_CHECKLIST.md` (create it on first use) under the right category (concise rule + one-line why).

Never add a rule to the checklist without my explicit confirmation.
