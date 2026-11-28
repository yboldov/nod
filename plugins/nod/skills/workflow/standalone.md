# Standalone mode (sessions outside Claude Code Projects)

Read this file when the session-start rules are the general rules
without "Projects mode" in the title. The sections below are the process
of a main session with threads made by `create_session`. The sections of
`SKILL.md` (roadmap format, decision-log entry, review, incident line, token
economy) apply here too.

## Roles

**The project's main session is a dispatcher.**
- Keeps the roadmap `docs/ROADMAP.md`: what is done, what is in progress
  (with the thread's name), which ideas wait for later.
- Sorts the user's new ideas: a small thing (a few minutes, no questions) it
  does itself; everything else goes into the roadmap and into a thread.
- Does not run large work itself and does not keep its details in context.
- Before creating code-writing threads, checks their "Files" lists with
  `kit-overlap`; overlapping tasks go to one thread or wait. At most 3
  code-writing threads per project (skill `nod:parallel-work`).

**A thread is one topic.** Create a separate thread when a topic has
several steps or its own questions for the user. Small fixes and
clarifications stay in the main session.
- Create it with `create_session` (server `claude-code-remote`): a clear
  `title` ("Project: topic"), the repository (`source_url`), and a `prompt`
  in English with everything needed: the task, what is already decided,
  file paths, "talk to the user in the user's language, in plain words", "every question
  to the user goes on a decision page (skill nod:decision-pages); no
  answer, no work".
  Always add this line: "Your container may lack the nod plugin
  (a known Claude Code bug for sessions created by another session). Then
  the same skills come from the project's copy in `.claude/skills`, named
  without the prefix: `decision-pages`, `workflow`, `task-flow` instead of
  `nod:decision-pages` and so on; the rules are in
  `.claude/nod/RULES.md`. Check with the Skill tool which name
  works and use it. If neither `nod:decision-pages` nor
  `decision-pages` works, STOP: do not make a decision page by hand, do
  not copy another page; send the main session one message saying the
  skills are missing and wait." A hand-made page has no "Done" button
  and the answers get lost. The page command
  `nod.py` lives in that skill's folder and needs a key: if
  `nod.py check` fails, follow the skill's "When the service can't be
  reached".
- A thread created by another session may start without the plugin (no
  skills). Then the main session publishes the thread's decision pages
  itself.
- A thread without the plugin has no hooks: no commit gates, no draft
  autosave, no `kit-*` scripts. It commits and pushes its branch itself
  and checks its commits by hand (no keys, no conflict markers, no shared
  files, nothing over 5 MB).
- The thread publishes the topic's decision page itself and runs
  `nod.py wait` for it in the background.
- It works on its own branch. At the end of each step it reports what was
  done and which pages wait for an answer in its own chat.
- **What a thread sends to the main session** (`send_message`): only what
  that session has to act on — the "branch ready" message, lines for the
  roadmap or a backlog, a handoff note, missing skills. Never its decision pages or step
  reports: the user saw them in the thread, and the main session repeating
  them is a duplicate. The main session sees open
  pages with `nod.py list --status open`.
- When creating a thread, the main session passes
  `extra_allowed_tools: ["mcp__claude-code-remote__send_message"]`, so the
  thread's messages go without a separate confirmation in the thread.
- **Don't archive a thread that waits for "Done"** (an open page of its
  with unanswered questions or a running `wait`): archiving kills its
  background `wait` silently, and the user's presses then reach nobody. If it happened, unarchive the thread and send it
  one message: run `nod.py answers <id>`, then `nod.py wait <id>` again.
- If `create_session` is unavailable (terminal on a computer or server),
  suggest that the user open a new conversation and give them the ready text
  of its first message.

## Shared files: one writer

Files every topic writes to — the roadmap and backlogs
(`docs/ROADMAP.md`, `BACKLOG.md`, a design decisions file and the like)
— break merges when two branches append to them. The decision and
incident logs are not among them: since 2026-11-27 they are one file per
entry (`docs/decisions/`, `docs/incidents/`), written by the thread in
its own branch; the old `docs/DECISIONS.md` and `docs/INCIDENTS.md` are
frozen archives that no topic branch may edit. For the shared files:

- **Never edit them in a topic branch.** A topic branch carries only the
  topic's own work. If a branch already has such edits, move them out
  (see below) before the PR.
- **Only the project's main session writes them**, as a small separate
  commit straight to the default branch: `git pull` first, commit only
  these files, push. The user allowed this for these files only; everything else still goes
  through a branch and a PR.
- **A thread sends its lines to the main session** with `send_message`
  of the `claude-code-remote` server (the main session's id is the
  thread's parent; `get_session` shows `parent_session_id`). Not the
  built-in `SendMessage` tool: that one talks to subagents and never
  reaches the parent session. The main session
  names the tool and its own session id in the thread's prompt. What is
  sent: the roadmap line, backlog
  ideas — as ready-to-paste text in the user's language, saying which file and section.
  The main session writes them and replies when done.
- If `send_message` is not available, put the lines in the PR description
  under a heading "For shared files"; the main session moves them in after
  the merge. Don't write the files yourself.
- Moving existing edits out of a branch: `kit-shared-lines` prints the
  branch's added lines; send them to the main session (it commits them to
  the default branch), then in the branch run `kit-shared-lines --restore`
  (back to where the branch started) or
  `git checkout origin/<default> -- <files>` (the default branch's current
  version) and commit. The commit gate accepts either.

## Review and PR (items 2-4; the review is in SKILL.md)

2. Open a PR only when the user asks, and ask with buttons, never in words.
   **The PR and merge buttons live in the main session**, because it runs
   the merge queue and sees every branch. So:
   - **A thread** never asks the user about opening or merging a PR and never
     mentions "merge it" to the user. When its branch is ready (review done,
     findings fixed, proof table from task-flow), it sends the main
     session one message with `send_message`: repository, branch, what is
     inside in one line, the proof table, the roadmap line. It checks the
     result: if the message was not delivered, and only then, it tells
     the user in its own chat that the branch is ready. Then it stops and
     waits; if the main session reports failing checks, it fixes them.
   - **The main session** shows AskUserQuestion: "<Topic>: the branch is ready —
     <what is inside>. Open PR?" with "Open PR and merge right away
     (recommended)", "Open PR" and "Not now". It opens the PR itself
     (PR description from the thread's message), subscribes to its
     activity, and merges when checks are green with no conflicts — at
     once for "merge right away", otherwise after the "Merge" / "Not now"
     buttons. Failing checks or review comments go back to the thread.
     Several PRs: one at a time in the order of `kit-check-conflicts
     --pairs`; after each merge the main session updates the other PR
     branches itself; branches that conflict with each other go into one
     integration branch, resolved once — never bounced back to each thread
     (skill `nod:parallel-work`, "Merging").
   - A session the user started themselves and that works alone (no main
     session above it) shows the same buttons itself.
   - Without the tool at all (headless run, no main session), ask in one
     line in chat.
3. Nothing gets lost: when the main session is replaced, its handover
   note lists branches and PRs waiting for the user; the morning digest shows
   open PRs with green checks.
4. If the user must do something themselves after the merge (e.g. enable the
   plugin on claude.ai), give them the direct link and short steps.

## After "merge it"

1. Merge the PR.
2. One or two lines of summary for "Done" in the roadmap: the main
   session writes them itself; a thread sends them to the main session
   (see "Shared files: one writer").
3. Record decisions in the log if not yet there; archive the topic's
   finished pages (`nod.py archive`) and say which.
4. Archive the thread (`archive_session`) as soon as its work is done —
   PR merged, no open PRs, open pages or running `wait` left — without asking the user; say it in one line in chat.
5. If the merged PR bumps a plugin version, the main session asks the user
   to open claude.ai/customize/plugins → Manage marketplaces and confirm
   there is no "skipped" and the new version is synced.

## Fresh sessions and context limits

**Fresh sessions.** Every reply re-reads the whole history, so long
sessions get expensive. A thread lives for one topic and is archived when
it ends. The main session is replaced by a fresh one at least weekly, or
sooner when it has grown long or the user archives it: before that, it writes
a short handoff note (what is in progress, which threads and pages are
open, what is next) at the top of "In progress" in `docs/ROADMAP.md`, and the
new main session starts by reading it.

**Context limit for the main session.** The same limit applies to the
main session. At about
300k tokens, at a step boundary, it writes its handoff note at the top of
"In progress" in `docs/ROADMAP.md` and tells the user in one line that it is time
to start a fresh main session. A main session that finds itself writing
the code of a large topic stops and hands that topic to a thread.

**Context limit for threads.** A thread whose context has reached about
300k tokens hands its work over to a fresh thread, but only at a step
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
roughly, so "about 300k" is a guide, not an exact line. The limit was higher
until 2026-11-27; it was lowered because every request re-reads the
whole context, so a request costs in proportion to the context size.
