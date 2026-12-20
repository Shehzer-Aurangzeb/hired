# Outreach people move to their own table, and every writer only fills what is empty

Outreach used to live as a JSON list on each application, because it was never queried across. The Outreach page, Today and the LinkedIn mail all query across it now, and networking people have no application at all, so each person is a row in a `person` table with an optional application. Progress is kept as dates (sent, accepted, longer message sent, followed up, replied, stopped) plus a stored follow-up due date, and the status label is derived from those dates, not stored. Message history stays a JSON list on the person, since nothing queries across messages.

Four writers touch a person: the re-import of `outreach-log.md` (until feature 16 switches the skill), the skill through `cli.py`, the LinkedIn accept and message emails, and the page's Sent and Stop buttons. Unlike the trackers in ADR 0002, no single side owns a field here, so each import only fills a field that is empty and never clears or rewrites a date. Re-imports are safe and can't undo what mail or a button recorded. The cost is that a wrong date in the log isn't corrected by re-importing it; Shehzar fixes it in Hired. (Feature 16 removed the outreach-log import under ADR 0008; the JSON migration still runs at startup.)

The move is expand-migrate-contract. The table is added beside `Application.outreach`, and a startup step copies each JSON contact into it, upserting on the person's name key and keeping the old contact id, so it can run any number of times. At startup the log import runs before the migration and once more after it: the log's real dates land first, so a date the migration has to guess (an accept date taken from when the contact was created) only fills what the log left empty (until feature 16; now only the migration runs). The copy runs once: it is skipped as soon as any person carries an old contact id, so a person deleted or renamed in Hired is never brought back from the JSON. Readers and writers (the application's outreach panel, `cli.py outreach`) then switch to the table. The JSON column stays untouched as a rollback copy and is dropped in a later change, once nothing reads it.

The follow-up rule: due 7 days after a note or message is sent; due the same day a person accepts, for the longer message; due 7 days after the longer message; nothing after the one follow-up, and 7 days later with no reply the person is stopped. A due date the skill or the log sets wins over the computed one.

## Considered options

- Keeping the JSON column and scanning every application: no way to hold networking people, and every page and the mail matcher would load all applications.
- A status enum, as the JSON had: it loses when each step happened, which the due rule needs.
- A table for messages: nothing queries them across people.
- Importing `targets-A.md` and `targets-B.md` as people: about 15 people who were never contacted would fill the page. Their research is added to the notes of people who were messaged instead.
