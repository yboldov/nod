---
name: task-flow
description: How a task goes from the user's request to a PR — goal and done-when instead of fixed steps: task brief (goal, in/out of scope, done-when, assumptions), questions, optional plan file for large tasks, helpers, verification with evidence per done-when item. Use when taking any new task or topic that needs more than a few minutes, and before saying a task is done.
---

# Working on a task

Describe the goal and the "done when" list, not the steps. The order of
work is yours unless a plan file says otherwise. Read before asking; ask
the user only what the code can't answer.

**Projects mode** (session-start rules titled "Projects mode"): the
checklist shows the steps. With no question open there is no approval stop:
post the brief and go on (rule 3). The PR is opened by the thread itself and
merged on the user's card, as in the Projects part of `nod:workflow`,
instead of a "branch ready" message.

**T3 Code mode** (session-start rules titled "T3 Code mode"): no approval
stop either when no question is open. The thread shows the PR buttons
itself, as in `t3.md` of `nod:workflow`; large parts go to subagents or
child tasks inside the thread, never to a new thread unasked.

## Size

- **A few minutes, no questions:** no brief; do it and report.
- **Normal task:** a brief (in the thread reply, or on the nod page together
  with the questions), then work, then verification.
- **Large task** (several days, many unknowns, or answers would reshape the
  work): brief and questions first, then a plan file, carried out on the
  same model. When unsure, treat it as large.
- **Standalone stops** for the user before work: one for a task with
  questions (the page carries brief, questions and mockups), two for a
  large one (brief and questions; after the answers the plan on the same
  page, republished). Then the PR buttons, as in `nod:workflow`; a thread
  sends the "branch ready" message to the main session instead.

**When a question turns into work.** A conversation that started as a
question ("is my … reliable?") and now needs something built or changed
is a task from that moment: write the brief, with "Out of scope", before
building. A request that widens an open task ("do everything", a new
sub-topic) becomes a roadmap line or its own brief; the current task keeps
its "Done when" list.

## The task brief

Short, in the user's language; on a decision page it is the first block
(`brief` in `data.json`, skill `nod:decision-pages`):

- **Goal** — one sentence: what changes for whom.
- **In scope** / **Out of scope** — scope; new ideas from "out of scope" go
  to the roadmap.
- **Done when** — 2–6 checkable items, each checkable by an agent: a
  test, a command, a screenshot, a measured number. "Works well" is not an
  item; "the page opens on a 390 px wide phone without horizontal scroll
  (screenshot)" is.
- **Files** — files and folders the task will probably touch (new ones too;
  globs are fine), for `kit-overlap` (skill `nod:parallel-work`). If unknown
  until the answers, fill them in before code starts.
- **Execution model** — only when it is not the default one, with the
  reason (skill `nod:workflow`, "Model by task").
- **Assumptions** — things decided without asking because they don't change
  the result much. The user corrects them with a note on the brief; silence
  means accepted. Before work, read the page's notes (`nod.py answers`).

Ask (instead of assuming) when the answer changes what gets built, costs
real rework if wrong, or is the user's taste. Everything else is an
assumption.

## The plan file

Only for a large task, or work that will outlive the context. In
English (for agents); it survives context compaction, so re-read it when
resuming. In Projects the plan lives in the project files
(`/mnt/project-files/plans/<topic>.md`); otherwise `docs/plans/<topic>.md`
in the topic branch, removed in the last commit before the PR (the PR
description keeps the verification table).

```
# Plan: <topic>
Brief: <goal in one line>. Decision page: <url>
## Done when
- [ ] D1 <item from the brief> — check: <how>
## Steps
1. <step> — files: <paths> — check: <how>
## Progress
- <date> step 1 done (<commit>)
```

Docs for the topic go in `docs/features/<topic>.md`, not shared docs; text
for shared docs goes to the main session with the "ready" message (in T3
mode the thread adds it itself after the merge; skill
`nod:parallel-work`). One step = one change that can be checked on its own.

## Helpers

Delegate only when it pays (`nod:workflow`, "When to delegate"). A helper
sees nothing of the conversation; its brief (English) is all it knows:

```
Goal: <one sentence, and why it matters>
Context: plan file or brief; decisions that bind you: <...>
Files: <paths to read / to change>
Do not touch: <files, shared docs, other steps' files>
Check before returning: <command / test / screenshot>
Return: <format, ≤ 200 words: what changed, check output, open problems>
```

**Parallel code changes only in separate worktrees** (Agent tool
`isolation: "worktree"`), only for steps that touch different files and
share no state; each step leaves the branch working. A worktree may start
from the default branch: tell the helper to check out the topic branch
first, and paste the plan steps it needs into the brief. Afterwards merge
the branches and run the checks again. Sequential when one step needs
another's result. Large outputs go to files; the helper returns path and
summary.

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
- Enough is enough: how much to check is in `nod:workflow`, "How much to
  check".
- Run the app or page as a user would (skill `run` or Playwright) when the
  task changes behaviour a user sees.
- This is the review; a subagent review is added only for sensitive changes
  (`nod:workflow`).
- Put the same table in the PR description.

Background: https://claude.dev/blog/unhobbling-agent-harnesses/
