# The job search records the roles it drops, apart from the roles Shehzar skips

Before feature 15, `/job-search` appended every company it looked at to `seen.txt`, so a run never re-opened a posting an earlier run had already turned down. ADR 0003 retired that company-level list, and once the skill switches to Hired's seen check, nothing would remember the 30 to 80 postings each run rejects for the role (too senior, wrong stack, stale, on-site abroad). Every run would open them again.

So the skill records each role it drops as a **dropped role**: a third seen kind, keyed like a skipped role (normalised company + role, and the bare URL), with the skill's reason. The seen check refuses it the same way. It stays apart from a skipped role because a skipped role is Shehzar's own choice and a dropped role is the skill's verdict: the reasons read differently, and a wrong verdict can be found and removed without touching his choices.

## Considered options

- Record nothing and let each run re-check: simplest, but it wastes most of each run on postings already judged.
- Record dropped roles as skipped roles: no new kind, but it mixes the skill's guesses with Shehzar's decisions.
- Go back to company-level seen: rejected for the reasons in ADR 0003.

The cost: a role dropped as stale and later reposted as genuinely open at the same company and title stays hidden.
