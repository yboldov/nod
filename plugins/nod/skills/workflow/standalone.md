# Standalone mode (sessions outside Claude Code Projects)

Read this file when the session-start rules are the general rules without
"Projects mode" or "T3 Code mode" in the title. The sections below are the
process of a main session with threads made by `create_session`. The
sections of `SKILL.md` (roadmap format, decision-log entry, review,
incident line, token economy) apply here too.

## Roles

**The project's main session is a dispatcher.**
- Keeps the roadmap `docs/ROADMAP.md`: done, in progress (with the thread's
  name), ideas for later.
- Sorts new ideas: a small thing (a few minutes, no questions) it does
  itself; the rest goes to the roadmap and a thread. It does not run large
  work itself or keep its details in context.
- When two or more code-writing threads would run at once, runs
  `kit-overlap` on their "Files" lists first; at most 3 code-writing
  threads (skill `nod:parallel-work`).

**A thread is one topic.** Create one when a topic has several steps or its
own questions for the user; small fixes stay in the main session.
- Create it with `create_session` (server `claude-code-remote`): a clear
  `title` ("Project: topic"), the repository (`source_url`), and a `prompt`
  in English with everything needed: the task, what is already decided,
  file paths, "talk to the user in the user's language, in plain words",
  "every question to the user goes on a decision page (skill
  nod:decision-pages); no answer, no work".
  Always add this line: "Your container may lack the nod plugin (a known
  Claude Code bug for sessions created by another session). Then do not
  make a decision page by hand: send the main session one message and wait;
  it publishes the page." A hand-made page has no "Done" button and the
  answers get lost. The page command `nod.py` lives in the
  `decision-pages` skill's folder and needs a key: if `nod.py check`
  fails, follow the skill's "When the service can't be reached".
- A thread created by another session may start without the plugin and
  has no hooks (no gates, no `kit-*`): the main session publishes its
  decision pages, and the thread commits and pushes itself and checks its
  commits by hand (no keys, conflict markers, shared files, files over
  5 MB).
- The thread publishes the topic's decision page itself and runs
  `nod.py wait` for it in the background. It works on its own branch and
  reports each step in its own chat.
- **What a thread sends to the main session** (`send_message`): only what
  it has to act on — the "branch ready" message, lines for the roadmap or a
  backlog, a handoff note, missing skills. Never its decision pages or step
  reports. Open pages: `nod.py list --status open`.
- When creating a thread, the main session passes
  `extra_allowed_tools: ["mcp__claude-code-remote__send_message"]` so its
  messages go without confirmation (works only if the main session has the
  tool pre-approved).
- **Don't archive a thread that waits for "Done"** (an open page with
  unanswered questions or a running `wait`): archiving kills its `wait`
  silently. If it happened, unarchive it and send one message: run
  `nod.py answers <id>`, then `nod.py wait <id>` again.
- If `create_session` is unavailable (terminal on a computer or server),
  suggest that the user open a new conversation and give them the ready
  text of its first message.

## Shared files: one writer

Files every topic writes to — the roadmap and backlogs (`docs/ROADMAP.md`,
`BACKLOG.md`, a design decisions file) — break merges when two branches
append to them. The decision and incident logs are not among them: they are
one file per entry, written by the thread in its own branch; the old
`docs/DECISIONS.md` and `docs/INCIDENTS.md` are frozen archives. For the
shared files:

- **Never edit them in a topic branch.** A topic branch carries only the
  topic's own work. If a branch already has such edits, move them out
  (see below) before the PR.
- **Only the main session writes them** (the user allowed this for these
  files only), as a small commit straight to the default branch (`git
  pull` first, commit only these files, push). Everything else goes
  through a branch and a PR.
- **A thread sends its lines to the main session** with `send_message` of
  the `claude-code-remote` server (its parent; `get_session` shows
  `parent_session_id`) — not the built-in `SendMessage`, which talks to
  subagents. The main session names the tool and its id in the thread's
  prompt. Send ready-to-paste text in the user's language, saying which
  file and section.
- If `send_message` is not available, put the lines in the PR description
  under a heading "For shared files"; the main session moves them in after
  the merge. Don't write the files yourself.
- Moving existing edits out of a branch: `kit-shared-lines` prints the
  lines it added; send them to the main session, then run
  `kit-shared-lines --restore` (or `git checkout origin/<default> --
  <files>`) and commit. The commit gate accepts either.

## Review and PR (items 2-4; the review is in SKILL.md)

2. Open a PR only when the user asks, and ask with buttons, never in words.
   **The PR and merge buttons live in the main session**, because it runs
   the merge queue (threads use AskUserQuestion only for plain yes/no
   questions inside their topic, rule 3).
   - **A thread** never asks the user about opening or merging a PR and
     never mentions "merge it". When its branch is ready (checks done,
     proof table from task-flow), it sends the main session one
     `send_message`: repository, branch, what is inside in one line, the
     proof table, the roadmap line. Only if the message was not delivered
     does it tell the user in its own chat. Then it waits, and fixes
     failing checks the main session reports.
   - **The main session** shows AskUserQuestion: "<Topic>: the branch is
     ready — <what is inside>. Open PR?" with "Open PR and merge right away
     (recommended)", "Open PR" and "Not now". It opens the PR (description
     from the thread's message), subscribes to its activity, and merges
     when checks are green with no conflicts: at once for "merge right
     away", otherwise after "Merge" / "Not now". Failing checks or review
     comments go back to the thread. Several PRs: skill
     `nod:parallel-work`, "Merging".
   - A session the user started themselves, working alone, shows the same
     buttons. Without the tool at all, ask in one line in chat.
3. Nothing gets lost: a replaced main session's handover note lists
   branches and PRs waiting for the user; the morning digest shows open
   PRs.
4. If the user must do something themselves after the merge, give them the
   direct link and short steps.

## After "merge it"

1. Merge the PR.
2. "Done" summary in the roadmap (1–2 lines): the main session writes it,
   a thread sends it (see "Shared files: one writer").
3. Record decisions in the log if missing; archive the topic's finished
   pages (`nod.py archive`) and say which.
4. Archive the thread (`archive_session`) once its work is done (PR
   merged, no open PRs, no open pages or running `wait`) without asking;
   one line in chat.
5. If the PR bumps a plugin version, ask the user to open
   claude.ai/customize/plugins → Manage marketplaces and confirm the new
   version is synced, no "skipped".

## Fresh sessions and context limits

**Fresh sessions.** Every reply re-reads the whole history, so long sessions
get expensive. A thread lives for one topic and is archived when it ends.
The main session is replaced at least weekly, or sooner when it has grown
long: it writes a handoff note (what is in progress, which threads and pages
are open, what is next) at the top of "In progress" in `docs/ROADMAP.md`,
and the new main session reads it first.

**Context limit for the main session.** At about 500k tokens, at a step
boundary, it writes that note and tells the user in one line to start a
fresh one. A main session that finds itself writing the code of a large
topic stops and hands it to a thread.

**Context limit for threads.** A thread whose context has reached about
500k tokens hands its work over to a fresh thread, but only at a step
boundary: right after it finished a step (for example, made a commit),
never in the middle of one. If little work remains before the task ends,
the thread finishes it itself and does not hand over. The handover goes
like this:
1. The thread writes a short note: what is done, what is next, open
   branches, open decision pages (ids), files touched. It sends the
   note to the main session with `send_message`.
2. The main session creates a fresh thread (`create_session`, the same
   model) whose prompt carries that note.
3. The fresh thread starts `nod.py wait <id>` in the background for the
   open decision pages and tags itself again on the threads page.
4. Once the new thread confirms, the main session archives the old one
   and marks its card done on the threads page.

Known downsides, said plainly: the new thread knows only the note; the
handover itself costs tokens; the thread can only estimate its own size
roughly, so "about 500k" is a guide, not an exact line. The limit is set
by cost: every request re-reads the whole context, so a request costs in
proportion to the context size.
