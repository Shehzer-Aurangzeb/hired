---
name: new-feature
description: Entry point for building a feature, bug fix, or idea with the team's AI workflow. Triages complexity, then either does the change directly or starts the 5-phase pipeline.
disable-model-invocation: true
---

1. Read `AI_WORKFLOW.md` at the repo root. It is the source of truth for this workflow.

2. Triage the user's request with its **COMPLEXITY TRIAGE** section. If the request is too vague to triage, ask one question to settle it, then triage.

3. **Trivial:** say in one line that it's trivial and why. Then make the change, run the checks in `AI_WORKFLOW.md` → Quick reference, stage the change, and give the user a summary plus a commit message in the repo's style (one plain sentence, no prefix, no co-author trailer). Never run `git commit`.

4. **Major:**
   - Announce the 5 phases in one short list: Alignment, Specification, Tracer-bullet slicing, TDD execution, Review & retro.
   - Call the Skill tool with `grill-with-docs`.
   - Post the first round in this same turn.
   - When a phase ends, say in one line which phase comes next and start it. Stop and wait only before Phase 4 (implementation), or when a phase turned up a gated question (see the `grilling` skill).
