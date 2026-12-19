# Seen is per role, and a whole company is blocked only on purpose

The Job Search `search/seen.txt` held one company name per line, and the skill added every company it looked at, kept or dropped. After a few weeks it held 394 companies, and every role at each of them was filtered out forever, so the search kept shrinking. Sorting the list by the reasons written in the match files showed most were dropped for the role (too senior, wrong stack, stale, on-site) or had already been applied to, and only 51 for the company itself.

Hired therefore keeps two different things. A **skipped role** is keyed on the normalised company plus the normalised role, and the posting URL when there is one; it stops that posting (and a repost of it) coming back. A **blocked company** is keyed on the normalised company alone, carries a reason, and is only ever made on purpose ("Skip company"). Applications count as seen the same way a skipped role does, by URL or company plus role. A check refuses a posting when any of these match.

`seen.txt` is not imported as blocks. Only the 51 companies Shehzar confirmed on 2026-12-18 are loaded as blocked companies, with their reasons; the rest of the list is retired. Until feature 15 switches `/job-search` to Hired's check, the skill still filters on the whole `seen.txt`.

## Considered options

- Company key for everything (what `seen.txt` did): simplest, but one skipped role hides every future role at the company.
- Import the 394 names as blocks that lapse after 60 days: rejected, it blocks good companies for two months for no reason.
- URL only: misses the same job reposted at a new link, and the old list has no URLs.
