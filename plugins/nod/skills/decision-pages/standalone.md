# Standalone mode (sessions outside Claude Code Projects)

Read this file when the session-start rules are the general rules
without "Projects mode" in the title. The rest of `SKILL.md` applies too.

## When a page is too much

A plain yes/no or pick-one confirmation that
needs no explanation or picture ("delete it?", "pick A or B?") is asked with
buttons (AskUserQuestion), or in one line in chat if the session has no
button tool. Anything that needs context, options with consequences,
mockups or a diagram goes on a page.


## A new topic gets its own thread and its own page

When a new large topic appears (not a clarification of the current task):
**a separate thread + a decision page published by that thread**.

1. The main session creates the thread: `create_session` (server
   `claude-code-remote`) with a clear `title` ("Project: diagrams in the description"),
   the same repository (`source_url`), and an English `prompt` with
   everything the thread needs: the task, what is decided, file paths,
   "talk to the user in the user's language, in plain words", and the last line "Every
   question to the user goes on a decision page (skill
   nod:decision-pages, the nod.py command); no answer, no work".
2. The **thread itself** publishes the decision page and runs its `wait`
   in the background: then "Done" wakes that thread.
3. The main session does not work on that topic or keep it in context: in
   chat, one line "Topic X went to its own thread: <name>".
4. At the end of each step the thread reports what was done and which pages
   wait for an answer **in its own chat**. It does not send its decision
   pages to the main session: the user would get the same link twice; the main session sees open pages with `nod.py list`. The
   thread messages the main session only when that session has work to do
   (skill `nod:workflow`, "What a thread sends to the main
   session"). If sending a message to the main session (`send_message`) is
   not allowed, don't work around it — tell the user.
5. If `create_session` is unavailable (terminal on a computer or server),
   suggest that the user open a new conversation and give them the ready text
   of its first message.


## Mini-thread questions

A question from a mini-thread (`wait` exit 4) goes to the thread that runs
that page's `wait`: it answers with `nod.py reply` and restarts `wait`; the
main session is not involved ("Mini-threads" in `SKILL.md`).

## After the work

Once all questions on a page are answered and the work is taken, record the
answers in a new file `docs/decisions/YYYY-MM-DD-<slug>.md` in your own
branch (format in skill `nod:workflow`; one file per entry, no
shared file), with the page URL in the entry. As soon as the work
on a page is finished (every answer recorded and the work they asked for
done: merged, or finished if there is no PR), **archive** the page
(`nod.py archive <id>`) without asking and tell the user in one line which
page went. Never delete pages; archived ones stay readable in the inbox.
Never archive a page with unanswered questions or unrecorded answers.
`nod.py list --status open` shows pages still open.

