# Trackers are re-imported with each field owned by one side

Until a skill is switched to write Hired directly (features 14 to 16), its MD tracker stays the place the skill writes, and Hired holds a copy. Hired re-imports the tracker at startup and after each run of that skill. Each import is an upsert on a natural key: the issue URL for a pick, the PR URL for a PR, `owner/repo` for a watched repo, and the normalised name for an event (lower case, parentheses dropped), because event rows often have no link or share one. An event that disappears from its tracker is deleted on import unless Shehzar joined or skipped it, so a renamed row leaves no orphan. From feature 14 the skills write through the CLI using Hired's own id, so a rename no longer depends on the name. A unique constraint backs the key.

Every field has one owner:
- The tracker owns what the skill writes, such as a pick's title, note and size, or a PR's state and write-up.
- Hired owns what only Hired does: Start and Drop on a pick.

A rerun therefore never brings back a dropped pick, and never moves a started one back to picked. We chose this over letting Hired also write the MD files, because the Job Search files stay unchanged and each file keeps a single writer. The cost is that an edit only Hired makes, such as a watch-list change, waits for the skill switch.

GitHub mail is a second writer for two PR fields. A merge email marks its PR merged, and a person's comment email sets the PR's last human review. Merged and adapted are terminal, whichever side sets them first, so a tracker that still says open can't reopen a PR the mail marked merged.

## Interview processes (feature 11)

An interview process is keyed by the normalised company name, because `interview/tracker.md` keeps one row per company. A company that comes back reopens its process, so earlier answer sheets and asked questions stay attached to it. The tracker owns company, role, and the stage and next text. Hired owns the structured fields the tracker doesn't have: the stage list, the current stage, the next date and the prep items. Shehzar sets them with Edit on the Interviews page, and a skill sets them through `cli.py`. We chose this over parsing dates and stages out of free text, which breaks on lines like "Jan 4 to 8 except Tuesday", and over a Claude run on each import, which costs money and can't be tested. Answer sheets, the story bank and platforms are imported read-only. Editing them belongs to the later interview-preparation feature, so for now each sheet keeps the file as its only writer. Asked questions have two writers: a question from an `*-asked-questions.md` file belongs to the file, which updates or removes it, while one logged on the page or through `cli.py` belongs to Hired. The import never changes a logged question, and a process holding one stays when its tracker row goes, like one with stages, a date or prep.
