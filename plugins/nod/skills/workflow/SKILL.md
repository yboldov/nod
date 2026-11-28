---
name: workflow
description: the user's working process across all projects, in two modes (Claude Code Projects, or a main session with threads) — roles, the roadmap docs/ROADMAP.md, the decision log, subagents and token economy, review before a PR, PR and merge, "merge it" and closing a topic. Use when starting work in a project, taking a new topic or idea, creating a thread or subagent, preparing a PR, receiving "merge it", or closing a topic.
---

# Working process

Talk to the user in the user's language, in plain words. Documents for agents (this
skill, CLAUDE.md, prompts for threads and subagents) are in English;
anything the user reads (chat, commits, README, roadmap, decision log,
decision pages) is in the user's language.

How a single task goes (brief, plan file, helper briefs, verification):
skill `nod:task-flow`. Several threads in one project (overlap
check, at most 3 code-writing threads, hot files, merge queue): skill
`nod:parallel-work`.

## Which mode

If the session-start rules are titled "Projects mode" (the session runs in
a Claude Code Project: a coordinator in the project chat and one thread
per topic), read `projects.md` in this folder: it holds the roles, requests
for the user, PR and merge, logs and context rules for that mode. Otherwise
read `standalone.md`: roles of a main session and its threads, shared
files with one writer, PR buttons, "merge it", handoff at 300k tokens. The
sections below apply in both modes.

**Subagents** (Agent tool) — for searching, reading many files, summaries,
review. They return conclusions, not file contents. Prompts in English.
- Search, reading, summaries: light model, `model: "haiku"`.
- Writing code: the brief's execution model; brief, plan and pre-PR
  review: `opus` (see "Model by stage" below).
- A subagent continues only approved work and review fixes.

## Roadmap `docs/ROADMAP.md`

A plain file in the project repository (in the user's language, the user reads it):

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
Create the file on first write if it doesn't exist.

## Decision log (one file per entry, both modes)

Once a decision page has answers and work on them has started, the thread
writes a file in its own branch, `docs/decisions/YYYY-MM-DD-<slug>.md`
(in the user's language; template in `projects.md`, "Logs: one file per entry"):

```
## <Page topic>
- <Question> → <chosen option>: what it promised to build (the user's comment, if any)
- Page or card: <link>
```

The old `docs/DECISIONS.md` is a frozen archive: read
it, never edit it (the gate blocks that).

Write what the chosen option promised, not only its label, and put the
page URL in the entry (the page is archived later; the entry stays the
record of what was agreed).
Before closing a topic, go through the entry and check that each promised
thing was built; anything not built is said to the user plainly and goes to
the roadmap or is dropped on their word.

As soon as the work on a page is finished (answers recorded here, the
work they asked for done or merged), archive the page (`nod.py archive
<id>`) without asking and tell the user in one line. Never archive a page with unanswered
questions or answers not yet in the log.

## Review before the default branch

Before code reaches the default branch: one review by a subagent at
medium strictness (the `code-review` skill at `medium` if available,
otherwise a reviewer agent asked to "find bugs in this branch's
changes"). Fix what it finds; anything debatable becomes a question on
a decision page. This covers every PR with code and also projects that
commit code straight to the default branch (e.g. server settings in
infra): there, do the work on a branch, get it reviewed, and only then
put it on the default branch.
**Small changes are reviewed by the session itself**. Small means at most 20 changed
lines of code, or only texts and docs. The session re-reads its own
diff, runs the tests and writes "checked myself" in the step report.
**Sensitive changes always get the subagent, whatever their size:**
access rights, keys and secrets, login, server settings, the kit's
hooks and gates, deleting data. When unsure whether a change is small
or sensitive, use the subagent. Never review the same diff twice: a
second review is only for new changes made after the first.

## Incident log, `docs/incidents/`

When something went wrong and needed a fix (a broken commit in main, a
lost answer, a wrong merge, a wasted hour), tell the user plainly right away,
not buried in a long report. Then the thread
writes `docs/incidents/YYYY-MM-DD-<slug>.md` in its branch (in the user's language, both
modes; the old `docs/INCIDENTS.md` is a frozen archive). Content:

```
- what happened · what it cost · what was done so it does not happen again
```

Fresh lines show up in the morning digest (skill `nod:digest`).
A repeated kind of mistake is a reason to propose a new gate (skill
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

**Filtered calls.** Never pull big lists: session lists with
`mine: true` and `limit` ≤ 20; GitHub lists with `perPage` ≤ 10 and
`minimal_output` where offered; no `git diff`/`--stat` across old
branches (use `kit-status`); `add_repo` only for a repository the task
needs. Don't read large files whole — search (`Grep`, partial reads).

**Model by stage**.
- `opus`: the task brief, the plan and the questions to the user; the review
  before a PR; execution only for tasks with real uncertainty (e.g. image
  recognition, PDF import, non-trivial canvas geometry) — and then the
  brief says why.
- `sonnet`: executing a written plan (forms, pages, texts, small server
  code following existing patterns, tests); the project's main session
  (dispatcher); routine threads (docs, small fixes, sorting branches,
  moving lines).
- `haiku`: subagents for search, reading, summaries and mechanical edits.
- The task brief names the execution model. Pass it to the tool that creates
  the thread; for helper subagents, the Agent tool's `model`.
- Projects: `start_thread` takes full model IDs (`claude-opus-5-5`,
  `claude-sonnet-5-5`, `claude-haiku-5-5`), not `opus`/`sonnet`. If it
  refuses, retry with the full ID; never conclude a model is unavailable
  from one refusal. Always pass a model: an omitted one inherits the
  coordinator's, so every thread would run on its model. Recommend that
  the user sets the project's default model for new threads to Sonnet in the
  project settings.
- Trial: the next 3–4 execution threads in Petlya run on `sonnet`. Compare
  with `opus` threads: reviewer findings, rework after the user's comments,
  cost. If clearly worse, go back to `opus`. The user accepts the risk.

**Other habits.**
- Broad searches go to a `haiku` subagent; keep only its conclusion.
- Don't work on open questions.
- Waiting for something: end the turn and let the event wake you; never
  sleep-poll.
