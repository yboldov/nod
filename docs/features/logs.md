# Decision and incident logs

Since 2026-11-27 the logs are kept **one file per entry**, in every mode
(plain sessions, Projects and T3 Code).

**Where things live.**
- Decisions: `docs/decisions/YYYY-MM-DD-topic.md` (question → chosen option
  and what it promised to build; link to the page or card).
- Incidents: `docs/incidents/YYYY-MM-DD-topic.md` (what happened · what it
  cost · what was done so it doesn't happen again).
- Old shared files `docs/DECISIONS.md` and `docs/INCIDENTS.md`, where a
  project has them, are frozen archives. Nothing is appended to them; new
  entries go to the folders above.

**Who writes.** The thread itself, in its own branch, together with the
work. So two branches no longer conflict on a shared log, and the thread
doesn't send lines to the main session. Mistakes are still reported to the
owner at once, in plain words.

**What keeps a single writer.** `docs/ROADMAP.md` and idea lists
(`BACKLOG.md`): only the coordinator (main session) writes them, directly
on the default branch.

**How it's enforced.** The pre-commit and pre-push hook:
- a new file in `docs/decisions/` or `docs/incidents/` in a topic branch
  passes;
- editing `docs/ROADMAP.md` or idea lists in a topic branch is blocked;
- editing the archives `docs/DECISIONS.md` and `docs/INCIDENTS.md` in a
  topic branch is blocked with a hint to write a new file.

**Digest.** Fresh incidents come from `docs/incidents/` (entries since the
previous digest). The morning page across all projects has no threads
block; on request ("digest", "what's going on") the project coordinator
posts a digest in the shared chat, with threads.
