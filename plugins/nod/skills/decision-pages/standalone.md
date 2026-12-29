# Standalone mode (sessions outside Claude Code Projects and T3 Code)

Read this file when the session-start rules are the user's general rules
without a mode in the title. The rest of `SKILL.md` applies too.

- **Buttons instead of a page:** a plain yes/no or pick-one that needs no
  explanation or picture (AskUserQuestion; without the tool, one line in
  chat). Anything with context, consequences, mockups or a diagram goes on
  a page.
- **A new large topic** gets its own thread, and that thread publishes the
  page and runs its `wait`, so "Done" wakes it. How to create it: skill
  `nod:workflow`, `standalone.md`. The main session writes one line in chat
  ("Topic X went to its own thread: <name>") and leaves the topic alone.
- **Pages are not relayed:** the thread names its waiting pages in its own
  chat, or the user gets the same link twice. The main session sees them with
  `nod.py list --status open`. If `send_message` is not allowed, tell the user,
  don't work around it.
- **Messages in the page chat** (`wait` exit 4) are answered by the thread that
  runs that page's `wait`.
- **After the work:** answers go into `docs/decisions/YYYY-MM-DD-<slug>.md`
  in your branch, with the page URL (format in `nod:workflow`). Once every
  answer is recorded and the work is done or merged, archive the page
  (`nod.py archive <id>`) without asking and say so in one line. Never
  delete pages, never archive one with unanswered or unrecorded answers.
