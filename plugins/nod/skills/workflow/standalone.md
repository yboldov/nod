# Standalone mode (sessions outside Claude Code Projects and T3 Code)

Read this file when the session-start rules are the user's general rules
without a mode in the title: mostly cloud sessions, where a main session has
threads made by `create_session`. The sections of `SKILL.md` apply here too.

## Roles

**The main session is a dispatcher.** It keeps the roadmap, sorts ideas (a
few minutes and no questions: does it itself; the rest: roadmap and a
thread), and keeps no details of large work in its context. Before two
code-writing threads run at once: `kit-overlap`, at most 3 (skill
`nod:parallel-work`).

**A thread is one topic** with several steps or its own questions.
- Create it with `create_session` (server `claude-code-remote`): `title`
  "Project: topic", `source_url`, the model, `extra_allowed_tools:
  ["mcp__claude-code-remote__send_message"]`, and an English `prompt`: the
  task, what is decided, file paths, the main session's id and the tool to
  message it, "talk to the user in the user's language, in plain words", "every question to
  the user goes on a decision page (skill nod:decision-pages); no answer, no
  work".
- Always add: "Your container may lack the nod plugin (a known Claude Code
  bug for sessions created by another session). Then do not make a decision
  page by hand: send the main session one message and wait; it publishes the
  page." Such a thread also has no hooks: it checks its commits by hand (no
  keys, conflict markers, shared files, files over 5 MB).
- The thread works on its own branch, publishes its own decision page, runs
  `nod.py wait`, and reports steps in its own chat.
- **It messages the main session** (`send_message`, not the built-in
  `SendMessage`) only with what that session must act on: "branch ready",
  lines for the roadmap, a handoff note, missing skills.
- **Don't archive a thread that waits for "Done"**: that kills its `wait`
  silently. If it happened, unarchive it and have it run `nod.py answers
  <id>`, then `nod.py wait <id>`.
- No `create_session` (a terminal): suggest that the user open a new
  conversation and give them its first message ready to paste.

## Shared files: one writer

The roadmap and backlogs (`docs/ROADMAP.md`, `BACKLOG.md`) break merges when
two branches append to them.

- **Never edit them in a topic branch.** Only the main session writes them,
  as a small commit to the default branch (`git pull` first, only these
  files). Everything else goes through a branch and a PR.
- A thread sends its lines ready to paste, in the user's language, naming the file and
  section. If `send_message` is not available: in the PR description under
  "For shared files".
- Edits already in a branch: `kit-shared-lines` prints them for the main
  session, `kit-shared-lines --restore` takes them out; then commit.

## Pull requests

Open and merge only on the user's word, asked with buttons **in the main
session**, which runs the merge queue.

- **A thread** never asks about PRs or merging. When its branch is ready it
  sends one message: repository, branch, what is inside in one line, the
  proof table, the roadmap line. It then fixes the failing checks the main
  session reports. Not delivered: it tells the user in its own chat.
- **The main session** shows AskUserQuestion: "<Topic>: the branch is ready — <what is
  inside>. Open PR?" with "Open PR and merge right away (recommended)",
  "Open PR", "Not now". It opens the PR, subscribes to it, and
  merges when checks are green with no conflicts: at once for "merge right
  away", otherwise after "Merge". Several PRs: `nod:parallel-work`.
- A session the user started themselves, working alone, shows the same buttons.
  No button tool: one line in chat.

**After the merge:** the "Done" line in the roadmap; decisions recorded;
the topic's finished pages archived; the thread archived
(`archive_session`) once it has no open PRs, pages or running `wait`. If
the PR bumps a plugin version, ask the user to confirm the sync at
claude.ai/customize/plugins → Manage marketplaces. Anything the user must do
themselves: a direct link and short steps.

## Fresh sessions and context

Every request re-reads the whole context, so its cost grows with the size.
A thread lives for one topic. The main session is replaced weekly or at
about 500k tokens.

- **Main session:** at a step boundary it writes a note (in progress, open
  threads, pages, branches and PRs, what is next) at the top of "In progress"
  in the roadmap and tells the user in one line to start a fresh one, which
  reads it first.
- **Thread** at about 500k, only right after a finished step, and not when
  little is left: it sends the main session a note (done, next, branches,
  page ids, files). The main session creates a fresh thread on the same
  model with that note; the new one starts `nod.py wait <id>` for the open
  pages; then the old one is archived.
