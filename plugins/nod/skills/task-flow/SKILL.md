---
name: task-flow
description: How a task goes from the user's request to a PR — explore, task brief (goal, in/out of scope, done-when, assumptions), questions, plan file and mockups, helper briefs, parallel work in worktrees, verification with evidence per done-when item. Use when taking any new task or topic that needs more than a few minutes, before planning, before launching helper subagents, and before saying a task is done.
---

# Working on a task

**Projects mode** (session-start rules titled "Projects mode"): the
checklist shows the steps. When no
question is open there is no approval stop: post the brief and the plan
and go on (rule 3). The PR is opened by the thread itself and merged on
the user's card, as in the Projects part of `nod:workflow`, instead
of a "branch ready" message.

The path of a task, with the stops where work waits for the user:

1. **Task** — the user writes it in any form, even one line.
2. **Explore** — read before asking. `haiku` subagents read code, docs and
   history and return short conclusions; nothing is changed. Ask the user only
   what the code can't answer.
3. **Brief + questions** on the topic's decision page (stop 1).
4. **Plan + mockups** (stop 2).
5. **Helpers do the work** under the plan.
6. **Verify** against the brief's "done when" list; failures go back to 5.
7. **Result with evidence**, then the PR buttons (stop 3, as in skill
   `nod:workflow`). A thread doesn't show them: it sends the
   "branch ready" message to the main session, which shows the buttons.

Sources behind this: Claude Code best practices
(code.claude.com/docs/en/best-practices), Anthropic's multi-agent research
system and long-running-agent harness write-ups, GitHub Spec Kit.

## How many stops: by task size

- **Small task** (about a day or less, little unknown): one decision page
  carries the brief, the questions, the plan summary and the mockups — one
  stop before work. Make plan options per question if an answer would
  change the plan.
- **Large task** (several days, many unknowns, or answers would reshape the
  plan): first a page with the brief and questions; after the answers, add
  the plan and mockups to the same page (republish the same file) — second
  stop.
- Small things with no questions (a few minutes) need no page and no brief.
- When unsure, treat the task as large.

**When a question turns into work.** A conversation that started as a
question ("is my … reliable?") and now needs something built or changed
is a task from that moment: write the brief, with "Out of scope", before
building. A request that widens an open task ("automate it", "do
everything", a new sub-topic that appeared on the way) is not more of the same
task: it becomes a roadmap line or its own brief, and the current task
keeps its "Done when" list.

## The task brief

The first block of the decision page (`brief` in `data.json`, skill
`nod:decision-pages`), in the user's language, short:

- **Goal** — one sentence: what changes for whom.
- **In scope** / **Out of scope** — scope; "out of scope" stops scope creep, and new
  ideas from it go to the roadmap.
- **Done when** — 2–6 checkable items. Each must be checkable by an
  agent: a test, a command, a screenshot, a measured number. "Works well"
  is not an item; "the page opens on a 390 px wide phone without
  horizontal scroll (screenshot)" is.
- **Files** — the files and folders the task will probably touch (new
  ones too; folders and globs are fine). The main session checks them
  with `kit-overlap` (nod scripts directory, printed at session start) before launching code-writing threads (skill
  `nod:parallel-work`). If they are unknown until the answers,
  fill them in with the plan, before code starts.
- **Execution model** — which model executes the plan (skill
  `nod:workflow`, "Model by stage"): `sonnet` by default for a
  written plan; `opus` only with a stated reason (real uncertainty).
- **Assumptions** — things decided without asking because they don't change
  the result much. The user corrects them with a note on the brief; silence means
  accepted. Before starting work, read the page's notes
  (`nod.py answers`: notes at the brief) for such corrections.

Ask a question (instead of writing an assumption) when the answer changes
what gets built, costs real rework if wrong, or is a matter of the user's
taste. Everything else is an assumption.

## The plan file

After the answers, write `docs/plans/<topic>.md` in the topic branch, in
English (it is for agents). It is the source of truth that survives context
compaction; re-read it when resuming. It is not a shared file (one topic,
one file), but it is temporary: remove it in the last commit before the PR
(the PR description keeps the verification table).

```
# Plan: <topic>
Brief: <goal in one line>. Decision page: <url>
## Done when
- [ ] D1 <item from the brief> — check: <how>
## Steps
1. <step> — files: <paths> — check: <how> — parallel with: <step ids or none>
## Progress
- <date> step 1 done (<commit>)
```

Docs for the topic go in its own file `docs/features/<topic>.md`, not
into shared docs; text for shared docs goes to the main session with the
"ready" message (skill `nod:parallel-work`).

Rules for steps: one step = one change that can be checked on its own;
order steps so each leaves the branch working; mark which steps are
independent (different files, no shared state) — only those may run in
parallel.

## Helper briefs

A helper subagent sees nothing of the conversation; its brief is all it
knows. Every brief (English) has:

```
Goal: <one sentence, and why it matters>
Context: plan file docs/plans/<topic>.md, step N; decisions that bind you: <...>
Files: <paths to read / to change>
Do not touch: <files, shared docs, other steps' files>
Check before returning: <command / test / screenshot>
Return: <format, ≤ 200 words: what changed, check output, open problems>
```

- Model by stage (skill `nod:workflow`): `haiku` for reading and
  mechanical edits; the brief's execution model for code; `opus` for the
  review before the PR.
- Scale to the task: one helper for a lookup, 2–4 for a comparison or
  independent parts; don't spawn helpers for work of a few tool calls.
- **Parallel code changes only in separate worktrees** (Agent tool
  `isolation: "worktree"`): each helper gets its own copy of the repository
  and its own branch; afterwards the session merges those branches into the
  topic branch and runs the checks again. A worktree may start from the
  default branch, not the topic branch: tell the helper to check out the
  topic branch first (`git checkout <topic-branch>` then its own branch),
  and paste the plan steps it needs into the brief instead of relying on
  the plan file being there. Reading and research can run in
  parallel without worktrees.
- Sequential when one step needs another's result or both touch the same
  files.
- Large outputs go to files; the helper returns the path and a summary.

## Verification before "done"

Before the PR buttons, check every "done when" item and show the
evidence. In the final step report (in the user's language), a table:

```
| Item | Checked by | Result |
| The PDF matches the screen | screenshots on the decision page | ✅ |
| file ≤ 5 MB | 3.1 MB on the longest summary | ✅ |
| the button is visible on a phone | not checked: no phone in the environment | ⚠️ |
```

- Evidence, not claims: command output, test names, screenshots (UI
  screenshots go on the decision page), measured numbers.
- An item that wasn't checked is marked so, with the reason — never
  reported as done.
- Run the app or page as a user would (skill `run` or Playwright) when the
  task changes behaviour a user sees.
- The review by a subagent (skill `nod:workflow`) is in addition
  to this, not instead of it.
- Put the same table in the PR description.
