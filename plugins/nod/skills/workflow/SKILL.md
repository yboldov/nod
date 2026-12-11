---
name: workflow
description: the user's working process across all projects, in three modes (Claude Code Projects, T3 Code threads, or a main session with threads) — roles, the roadmap docs/ROADMAP.md, the decision log, subagents and token economy, review before a PR, PR and merge, "merge it" and closing a topic. Use when starting work in a project, taking a new topic or idea, creating a thread or subagent, preparing a PR, receiving "merge it", or closing a topic.
---

# Working process

How a single task goes (brief, optional plan file for large tasks, helpers, verification):
skill `nod:task-flow`. Several threads in one project (overlap
check, at most 3 code-writing threads, hot files, merge queue): skill
`nod:parallel-work`.

## Which mode

If the session-start rules are titled "Projects mode" (the session runs in
a Claude Code Project: a coordinator in the project chat and one thread
per topic), read `projects.md` in this folder: it holds the roles, requests
for the user, PR and merge, logs and context rules for that mode. If they
are titled "T3 Code mode" (the session runs in T3 Code: one thread per
topic, opened by the user), read `t3.md`. Otherwise read `standalone.md`:
roles of a main session and its threads, shared files with one writer, PR
buttons, "merge it", handoff at 500k tokens. The sections below apply in
every mode.

**When to delegate** (Agent tool). A subagent pays for a broad search or
reading many files where only the conclusion matters, for independent parts
in parallel, and for a review with fresh eyes on a sensitive change. It does
not pay for a few tool calls, or when it would re-read what you already
know (forced delegation cost +55% in the "Unhobbling agent harnesses"
article, because the second agent redid the search). Always pass `model`
(a hook requires it): search model for reading, exec model for code, plan
model for review. Prompts in English. A subagent continues only approved
work and review fixes.

## Roadmap `docs/ROADMAP.md`

A plain file in the project repository, in the user's language (the user
reads it); create it on first write:

```
# Roadmap
## In progress
- Topic — thread "Project: topic", branch claude/…, decision page: link
## Next
- Idea — one line, where it came from
## Done
- 2026-11-24 — topic: the outcome in one or two lines (PR #N)
```

New ideas outside the current task go to "Next", not into the work.

## Decision log (one file per entry, every mode)

Once a decision page has answers and work on them has started, the thread
writes `docs/decisions/YYYY-MM-DD-<slug>.md` in its own branch (in the
user's language):

```
## <Page topic>
- <Question> → <chosen option>: what it promised to build (the user's comment, if any)
- Page or card: <link>
```

Write what the option promised, not only its label, and the page URL (the
page is archived later). The old `docs/DECISIONS.md` is a frozen archive:
never edit it (the gate blocks that). Before closing a topic, check that
each promised thing was built; anything not built is said to the user
plainly and goes to the roadmap or is dropped on their word.

Once the work on a page is finished (answers recorded, work done or
merged), archive it (`nod.py archive <id>`) without asking and say so in
one line. Never archive a page with unanswered questions or answers not yet
in the log.

## Review before the default branch

Rule 10 (Projects) / rule 9 (T3) / rule 8 (standalone): checking every
"done when" item and re-reading your own diff is the review; write
"checked myself" in the step report. A subagent review (the `code-review`
skill at `medium` if available, otherwise a reviewer agent asked to "find
bugs in this branch's changes"; plan model, once per diff) is added only
when the change touches access, keys, login, server settings, the kit's
hooks and gates, or deletes data. When unsure, use the subagent; it costs
3–4 ordinary requests even when it finds nothing, so it is kept for what
is worth that. Fix what it finds; anything debatable becomes a question on
a decision page. This covers PRs and projects that commit straight to the
default branch (e.g. infra): work on a branch, review if sensitive, then
the default branch. Never review the same diff twice: a second review is
only for new changes made after the first.

## Incident log, `docs/incidents/`

When something went wrong and needed a fix (a broken commit in main, a lost
answer, a wrong merge, a wasted hour), tell the user plainly right away.
Then the thread writes `docs/incidents/YYYY-MM-DD-<slug>.md` in its branch
(in the user's language; the old `docs/INCIDENTS.md` is a frozen archive):

```
- what happened · what it cost · what was done so it does not happen again
```

Fresh lines show up in the morning digest (skill `nod:digest`). A repeated
kind of mistake is a reason to propose a new gate (skill
`nod:quality-gates`).

## Token economy

**Scripts instead of reasoning.** These scripts are in the nod scripts directory printed at
session start (they are not on the PATH); call each by full path, e.g.
`python3 <that dir>/kit-status`:
- `kit-status [--fetch]` — current branch, uncommitted files, every
  unmerged branch with ahead/behind, age, shared files touched, conflicts.
- `kit-check-conflicts [BRANCH...] [--pairs]` — would it merge cleanly
  into the default branch (in memory, touches nothing); `--pairs` also
  checks branches against each other and prints the merge order.
- `kit-overlap PLAN | NAME=FILES...` — do planned tasks touch the same
  files (each other, open branches, hot files); run before launching threads.
- `kit-hotspots [--claude-md]` — files most changes touch; the project's
  `## Hot files` list.
- `kit-shared-lines [BRANCH] [--restore]` — the lines a branch added to
  shared files, ready to send to the main session; `--restore` puts the
  files back to the version the branch started from.
If the scripts are missing (plugin not loaded), fall back to git, but
keep outputs short.

**Filtered calls.** Never pull big lists: session lists with `mine: true`
and `limit` ≤ 20; GitHub lists with `perPage` ≤ 10 and `minimal_output`; no
`git diff`/`--stat` across old branches (use `kit-status`); `add_repo` only
for a repository the task needs. Search (`Grep`, partial reads) instead of
reading large files whole.

**Enforced by hooks:** an Agent call without `model` is blocked; a
standalone session gets a reminder at ~500k context, and a standalone or
T3 session after a break over an hour.

**Model by task**. Rule 8 (Projects) / rule 7 (T3) / rule 6 (standalone)
has the logic: a routine task in one thread on `exec`, real uncertainty in
one thread on `plan`, only a large task split into a plan thread and an
exec thread. In Projects, a `Models (nod): plan=…; exec=…; coord=…;
search=…` line in the project instructions wins: `plan` for brief, plan,
questions and the subagent review, `exec` for execution and routine
threads, `search` for search and reading subagents (short names, `fable`
as `opus`). No line: the table.
- `opus`: brief, plan and questions of a large task; the subagent review;
  execution only for tasks with real uncertainty (e.g. image recognition,
  PDF import, non-trivial canvas geometry).
- `sonnet`: routine work and executing a written plan (forms, pages,
  texts, small server code following existing patterns, tests); the
  project's main session (dispatcher).
- `haiku`: subagents for search, reading, summaries and mechanical edits.
- A split task's brief names the execution model. Pass it to the tool that
  creates the thread; for helper subagents, the Agent tool's `model`.
- Projects: `start_thread` takes full model IDs (`claude-opus-5-5`,
  `claude-sonnet-5-5`, `claude-haiku-5-5`), not `opus`/`sonnet`. If it
  refuses, retry with the full ID; never conclude a model is unavailable
  from one refusal. Always pass a model: an omitted one inherits the
  coordinator's. The project's default model for new threads is the `exec`
  model (set at project setup; Sonnet if no line).

**Other habits.**
- Waiting for something: end the turn and let the event wake you; never
  sleep-poll.
