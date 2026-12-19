# Skills change only through a Claude conversation that Hired applies

The Skills page has no SKILL.md editor. Shehzar changes a skill by talking it through with Claude first, so a misread request never lands in the file: a **skill change** is a chat where each message is a `claude -p --resume <session>` run with only `Read`, `Glob` and `Grep`, so Claude can look but never write. When they agree, Claude writes up the full new SKILL.md, Hired shows the diff, and only Approve writes it: Hired backs the old file up to `Job Search/archive/skill-backups/<name>/`, then writes the new one atomically (temp file and `os.replace`). Approve is refused with a 409 when the file's hash differs from the one the change started from. Approving or discarding deletes the change; nothing of the chat is kept beyond the run log. Revert is the one other write: it puts one of those backups back over SKILL.md through the same backup-then-atomic-write step, so a revert can itself be undone. It takes only a backup name from the skill's own listing, is refused while the skill has an open change or a run going, and starts no summary run; the summary is simply stale until Summarize. Each skill's one-line summary, Reads and Writes are also written by Claude and stored with the hash of the file they describe, so they are redone only when the file changes.

## Considered options

- An in-app editor that saves on Save (the original spec): rejected, Shehzar wants every change argued out with Claude first.
- One long-lived streaming `claude` process per conversation: tied to the server's lifetime and needs idle cleanup; resume needs no process between messages.
- Resending the whole transcript each turn: the prompt grows every turn and Hired would have to store the chat.
- Reads and Writes as a hand-kept map in Hired's code, or as frontmatter keys in each SKILL.md: a map drifts when a skill changes, and frontmatter would mean editing every skill by hand.
