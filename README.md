# nod

A Claude Code plugin with working rules and tools for using Claude across
projects: on a laptop, in claude.ai/code cloud sessions, on a phone and on a
server.

nod gives every Claude session the same habits:

- **Decision pages.** Instead of a list of questions in chat, the agent
  publishes a page with options (one marked "recommended"), mockups and a
  "Done" button on your own nod service, and waits for your answer. A chat
  on the page lets you ask about a question or have the page changed.
- **A working process.** Roles (a dispatcher session and one thread per
  topic), a roadmap, a task brief before work, review before a PR, one PR
  merged at a time, logs of decisions and incidents.
- **Git gates.** Hooks block commits and pushes with conflict markers, keys,
  shared files in a topic branch or huge files, block force pushes and ask
  you before every PR merge.
- **Token guards.** A hook blocks a subagent started without an explicit
  model, and reminders arrive when a session's context gets very large or
  its prompt cache has expired.
- **Helper scripts** for branch status, conflict checks and task overlap.

The repository is a Claude Code marketplace with one plugin, **nod**. The
plugin works in three modes, plain sessions, Claude Code Projects (a
coordinator plus threads) and T3 Code threads, and picks the mode by
itself. Diagram:
`docs/kit-scheme.svg`.

## Quick start

1. Install the plugin: add this repository as a marketplace and enable
   **nod** (claude.ai account route or manual, see `docs/INSTALL.md`):

       /plugin marketplace add yboldov/nod
       /plugin install nod@nod

2. Start a new session. With no profile yet, Claude offers the skill
   **`nod:setup`** in its first reply (you can also ask: "run nod setup").
3. Answer a few questions. The skill writes your profile (below).
4. Decision pages: setup asks whether you have your own server. If yes, run
   the nod service (`service/nod/`, standard-library Python) and give its
   address and key to the plugin (`docs/INSTALL.md`, "Key for decision
   pages"). If not, questions go on Claude artifacts and nothing else is
   needed.

## Your profile

The rules and skills are generic. What is personal lives in one file,
`~/.config/nod/profile.md` (Windows: `%USERPROFILE%\.config\nod\profile.md`),
which the session-start hook prints into every session:

| Field | Meaning |
|---|---|
| `name` | how Claude addresses you |
| `language`, `level` | the language of chat, commits and docs, and a line about your background, so explanations fit you |
| personal rules | your own standing rules, one line each (for example "never ask 'shall I start?', just continue") |
| `decision_pages`, `nod_url` | `nod` (your own service, address in `nod_url`, no built-in default) or `artifacts` (Claude artifacts, no server) |
| `github_login`, `timezone` | optional: PR assignment, the schedule of the morning digest |

In cloud sessions and Claude Code Projects there is no home folder that
survives, so paste the same block into the project instructions under the
heading `nod profile`. `nod:setup` prints it for you. Format and details:
`plugins/nod/skills/setup/SKILL.md`.

## What's inside

```
.claude-plugin/marketplace.json        — the plugin list (one plugin)
plugins/nod/
  .claude-plugin/plugin.json           — plugin description and version
  rules/RULES.md                       — the general rules (short)
  rules/PROJECTS.md                    — the same rules for Claude Code Projects mode
  rules/T3.md                          — the same rules for T3 Code mode
  hooks/hooks.json                     — prints the rules and your profile at session start
                                         and runs checks before commit and push
  hooks/gates.py                       — checks: conflict markers, keys, shared files
                                         in a topic branch, files over 5 MB
  hooks/irreversible.py                — blocks a force push and deleting the default branch,
                                         asks before a PR merge
  hooks/agent_model.py                 — blocks a subagent started without a `model`
  hooks/context_guard.py               — reminders on a very large context or an
                                         expired prompt cache
  scripts/kit-status                   — one table with the state of all branches
  scripts/kit-check-conflicts          — will a branch merge cleanly; --pairs shows
                                         which branches conflict and a merge order
  scripts/kit-overlap                  — before launching threads: do their files overlap
  scripts/kit-hotspots                 — "hot" files that almost every task touches
  scripts/kit-shared-lines             — a branch's lines in shared files (for the main session)
  lib/kitgit.py                        — code shared by the hooks and scripts
  skills/setup/SKILL.md                — first-run setup: writes your user profile
  skills/decision-pages/
    SKILL.md                           — how to ask questions with decision pages
    formats.md                         — question formats: checkboxes, number, list
                                         triage, text edit, placement, media, rounds
    nod.py                             — CLI: publish a page to the nod service, wait for
                                         "Done", read the answers
                                         (see docs/features/decision-pages.md)
  skills/workflow/SKILL.md             — the working process: roles, threads, roadmap, PRs,
                                         incident log, token economy
  skills/task-flow/SKILL.md            — how a task goes: brief, plan, helper briefs,
                                         verification with evidence before "done"
  skills/parallel-work/SKILL.md        — several threads without conflicts: task files,
                                         at most 3 code threads, hot files, merge queue
  skills/quality-gates/SKILL.md        — how to set up CI checks for a project
  skills/digest/SKILL.md               — the morning digest across all your projects
service/nod/                           — the decision-page service (server and web UI)
tests/                                 — unit and end-to-end tests
docs/
  INSTALL.md                           — setup on claude.ai, a laptop, a server
  features/                            — one file per feature
  kit-scheme.svg                       — diagram: repository → account → every session
```

Why the rules come through a hook and not CLAUDE.md: Claude Code does not
read a CLAUDE.md inside a plugin (per its documentation), while a
SessionStart hook prints the rules and they land in every session's context.

Before committing: `claude plugin validate .` and
`python3 -m unittest discover -s tests`.

The pre-commit checks stop only Claude; manual commits are not affected. If
a check is in the way for a good reason, Claude asks first and bypasses it
only with permission (`KIT_ALLOW=...` in the command).

## License

MIT, see `LICENSE`.
