# The Today queue is computed from sources; only done and dismiss are stored

The Today queue is not a table of rows. Each queue source (mail, applications, job matches, OSS picks, and later events, interviews and outreach) returns its rows on every load, deciding group, hot and age from its own data, and `today.py` only merges them, groups them and hides what is done or dismissed. The one table, `queue_mark`, holds a row's key, whether it was done or dismissed, and when. We chose this over storing queue rows because stored rows go stale against their source and need syncing, and a new domain would need to write into the queue instead of just answering it. A row's key is versioned so a new obligation comes back on its own: a reply row is keyed by the mail id, the applications row by the date.

## Consequences

- Rows can't be reordered or moved between groups by hand: the source's rules decide.
- Until features 07 and 09 add their tables, the job-match and OSS-pick sources parse the Job Search MD files read-only. Those features replace the parser with a table-backed source; nothing else in `today.py` changes.
