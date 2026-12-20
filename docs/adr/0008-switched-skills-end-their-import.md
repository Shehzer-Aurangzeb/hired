# A switched skill ends its tracker's import, in a fixed order

When a skill switches to writing Hired through `cli.py` (features 14 to 16), its tracker stops being a source. Under ADR 0002 the tracker owns most fields, and the import deletes event rows the tracker no longer lists. An import that still runs after the switch would therefore delete or overwrite what the skill just wrote through the CLI. So the cutover always runs in this order: a final import, then remove the import hooks (at startup and after each run) and delete that importer, then switch the skill, then move the trackers to `Job Search/archive/<date>/`. After the switch, the CLI and the page own every field, and the database is the only copy.

For open source (feature 14), the per-project research in `oss-tracker.md` (stack, maintainers, claim rule, hiring, dated debugging notes) also moves into Hired as an **OSS project** table with MD notes, and that table replaces the separate watch list: a watched repo is a project flagged as watched. We chose this over keeping the notes as an MD file so that nothing the skills read stays outside the database. The cost is a table and page panel that feature 07 didn't plan.

## Interviews and outreach (feature 16)

The same order applies. After the switch, the fields ADR 0002 gave the interview tracker (company, role, stage text, next text, closed) belong to the CLI and the page, and answer sheets, stories and platforms get CLI writers, since the files that owned them are archived. The free-text stage and next step stay beside the structured stages for now, so the page and Today keep working, and the skill updates both.

answer-writer's email-draft runs read someone else's email, so they still get no general Bash. They may run only named read-only commands (story, sheet, open-source PRs and picks). We chose this over pasting the story bank and the linked answer sheet into every draft prompt, which costs about 150 lines a draft whether or not they are needed. The cost is that an instruction hidden in an email could make a draft quote Shehzar's own notes, which he reads before anything goes out; it can write nothing and reach no web page.
