# One job queue in the database, with named steps

Keeping a match now does the work New CV used to wait for: get the posting, check the fit, make the CV. Shehzar wants the same mechanism for other work later, so the work is a **job**: a row in one `job` table with a kind, the application it is for, a list of step names (`["posting", "fit", "cv"]`), the index of the current step, and a status (`waiting`, `queued`, `running`, `done`, `failed`). Each step name maps to one function in `backend/app/work.py`. `posting` has no function: it is the step where a job waits for Shehzar to paste the posting. New work later is a new kind and new step functions, not a new table.

The status column is the queue. One worker thread in the server takes the oldest `queued` job and runs its steps to the end before the next, so jobs run one at a time with the engine chosen in Settings, and a reload loses nothing. A job left `running` when Hired stops is marked `failed` at startup with Retry, never re-run by itself, the same rule skill runs follow, because a re-run would spend money nobody asked for. Retry resumes at the failed step, since every finished step is committed before the next starts.

Delete it, for a dead link, is offered only while a job waits for the posting. No fit or CV exists then, so deleting the application never loses a CV. It records a skipped role, so the next import doesn't bring the posting back (ADR 0003).

## Considered options

- A table per kind of work (`cv_job`): simplest today, but every later kind would be a new table and a new run log section.
- A generic params JSON column on the job: left out until a second kind needs data an application doesn't hold.
- Several workers, or a job per thread: the engine (Ollama on this machine, or Claude Code) is one resource, and two fit checks at once only slow each other down.
- Re-queueing a job interrupted by a restart: rejected, see above.
