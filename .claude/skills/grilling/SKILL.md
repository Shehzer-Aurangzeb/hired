---
name: grilling
description: Grill the user about a plan, decision, or idea, deciding the small things yourself and asking only what needs senior judgement or what the user must understand. Use when the user wants to stress-test their thinking, or uses any 'grill' trigger phrases.
---

Settle a plan with the user fast. Map it as a **design tree**: every decision branches into the decisions that hang off it. Your job is to decide most of the tree yourself and bring the user only the few decisions that are really theirs.

The user owns the whole stack (Hired: FastAPI + SQLite backend, Angular frontend, Claude skills). There is no other team to defer to.

## Decide, don't ask

Default to deciding. Before a question goes to the user, it must pass one of the two gates below. Everything else you decide yourself, by this order of evidence:

1. What the code already does (match the sibling pattern, reuse the helper, follow the existing table/route/component shape).
2. What the design canvas or the user's brief already says.
3. The boring, reversible option.

Finding _facts_ is always your job. Look things up (dispatch a sub-agent for broad searches) instead of asking.

## The two gates: what you may ask

**Gate 1, senior call.** A design decision a senior engineer would want a say in: hard to reverse (schema shape, data ownership, a public API contract, sync vs. async, where state lives, a security or privacy boundary, a new dependency or external service), or a real trade-off with no clear winner from the code. Give your recommendation and the trade-off in two or three lines.

**Gate 2, learn it.** A concept the user should understand before it is built, because they will ship it and may be asked about it in an interview (e.g. OAuth scopes and token storage, idempotent imports, subprocess job runs and their failure modes, deduplication keys, migrations). For these, don't hand over the answer: ask the user to explain how they think it works or what they'd choose, then correct and fill in. Tag these **[Learn]**. Keep it to concepts that matter to this feature, at most two or three per round.

Not questions, ever: naming, copy, layout details, which existing component to reuse, test steps, error messages, file placement, column types with an obvious answer, anything a sibling already settles.

## Rounds

Work the tree in **rounds**. The **frontier** is every gated decision whose prerequisites are settled. Each round:

```
**Decided myself**
- <decision> (<one-line reason>)
- ...

❓ **Q1 [Senior]** - **<title>**: <the decision, the options, the trade-off in 2-3 lines>

➡️ <your recommendation>

---

❓ **Q2 [Learn]** - **<title>**: <what you want them to explain or choose>
```

Word Senior questions so "yes" accepts your recommendation. Learn questions have no recommendation shown until they answer. The **Decided myself** list is how the user can object without being asked; keep each line short.

A round with no gated questions is just the **Decided myself** list: say so and move straight to the end.

If a question can't be settled by talking (layout, feel, flow), don't ask it: build the obvious version and let the user react to it.

## Ending the session

Done when no gated question is left. Close with a short summary:

1. **Decided**: senior calls the user settled, and the bigger ones you decided yourself.
2. **Learned**: each [Learn] concept in one or two lines, as the user could say it in an interview.
3. **Assumed**: anything you assumed without evidence, so it can be checked later.

Then move to the next phase without waiting, unless an answer changed the scope.
