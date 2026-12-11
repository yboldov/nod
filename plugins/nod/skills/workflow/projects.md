# Projects mode (Claude Code Projects)

Read this file when the session-start rules are titled "Projects mode".
The sections of `SKILL.md` (roadmap format, decision-log entry content,
review, incident line, token economy) apply here too; the rules of
standalone mode (`standalone.md`) do not.

## Roles

**The coordinator** works in the project chat and is the dispatcher.
- Sole writer of `docs/ROADMAP.md`: small commits straight to the default
  branch (`git pull` first, commit only that file, push).
- Sorts the user's ideas: a small thing (a few minutes, no questions) it
  does itself; the rest goes to the roadmap and into a thread.
- Starts a thread per topic with a brief in English: the task, what is
  decided, the execution model, the "Files" list, the repository, "talk to
  the user in the user's language, in plain words". When two code-writing
  threads would run at once, it runs `kit-overlap` first; overlapping tasks
  go to one thread or wait; at most 3 code-writing threads. A plan stage
  launch gets one line in the chat (rule 18).
- Relays every request for the user to the project chat at once (rule 5;
  forms in `decision-pages`), and builds the digest (skill `nod:digest`).
- Does not run large work itself and keeps no details in context.

**A thread** is one topic with its own branch, checklist and PR.
- Posts the checklist when it starts and updates it per step; replies in
  the thread only with a result, a blocker or a question.
- A topic outside its task, or a new idea, goes to the coordinator as one
  short message. Another thread is messaged only when its work depends on
  that thread's work (or the reverse).
- For a split task (rule 8), the plan thread writes the plan file to the
  project files (`/mnt/project-files/plans/<topic>.md`) and stops; the
  coordinator starts the exec thread with its path.

**Subagents** are described in `SKILL.md`.

## New project setup (coordinator, once per project)

When: the coordinator's first turn after these rules reach it, if project
memory has no `project-setup` file. Do it before starting any thread when
possible; if a thread was already started, do it in the same turn.

1. Run `python3 <nod scripts>/../skills/decision-pages/nod.py check`.
   If it fails, wait ~20 s and run it once more (short DNS outages
   happen). Note: passes or fails, and the cause line.
2. Post one reply that opens with the ask, in the user's language, plain
   words. Always a line that the card below sets the models by role and
   the default thread model. Only if the check failed: "nod is unreachable
   from here (<cause>). Pick the Default environment in the [project
   settings](#project-settings): it has access to nod and the key. Without
   it questions will arrive as cards in the chat." Nobody can set the
   environment for the user; only remind. The reply names the card (one
   reply, not two).
3. Post one decision card: "Which models should this project use by
   default?" Options (labels ≤40 bytes, consequence ≤200 bytes; in the
   user's language):

   | Label | plan | exec | coord | search |
   |---|---|---|---|---|
   | "Economy" (recommended) | opus | sonnet | sonnet | haiku |
   | "Stronger" | opus | opus | sonnet | haiku |
   | "Maximum" | fable | opus | opus | sonnet |
   | "By role" | a nod page, below | | | |

   Roles: `plan` = brief, plan, questions to the user, the subagent review
   of sensitive changes; `exec` = executing a written plan, routine
   threads, the project's default thread model; `coord` = the coordinator
   itself; `search` = subagents for search, reading, summaries. Full IDs:
   `claude-fable-5-2`, `claude-opus-5-5`, `claude-sonnet-5-5`,
   `claude-haiku-5-5`.
   "By role": publish a nod page "Models for project <name>" (skill
   `nod:decision-pages`): four questions (`plan`, `exec`, `coord`,
   `search`), options Fable / Opus / Sonnet / Haiku, "recommended" on the
   "Economy" value, "Accept all recommendations" gives that set. Wait for
   "Done". If nod is unreachable (step 1 failed): four cards in a row, one
   per role.
4. On the answer: call `update_project_settings` once.
   - Instructions: the existing text kept, the text below appended (a write
     replaces the whole text), with the `Models (nod):` line filled from the
     answer. If a `Models (nod):` line is already there, replace that one
     line in place. An older "Model by stage" paragraph that names
     models is replaced by the paragraph below; all other text is kept.
   - `model_id`: the `exec` model.
   If the call is not available or fails: post the text in a code block
   and ask the user to paste it and pick the `exec` model in [the project
   settings](#project-settings).
5. Write project memory `project-setup.md` (type project): date, check
   result, the preset or the per-role answers, the line written. Write it
   as soon as the card is posted (status "asked") and update it with the
   answer, so a restart does not ask twice.
6. The coordinator's own model: if it differs from `coord`, call
   `switch_model` to `coord` right after the answer (the card answer is
   the user's own choice). If `switch_model` is not available or refuses:
   one line asking the user to pick that model in the model menu.

Text for the project instructions (`<...>` filled from the answer; the
line is machine-readable, `hooks/agent_model.py` reads it; subagents take
short names, `fable` as `opus`):

    Models (nod): plan=<id>; exec=<id>; coord=<id>; search=<id>. Pass these full IDs to start_thread; subagents use the short name.
    Model by stage (the user's rule): the plan role writes briefs, plans,
    questions to the user and the subagent review of sensitive changes;
    the exec role executes a written plan and runs routine threads; the
    coord role is the coordinator; the search role reads and searches in
    subagents. Split plan and execution into two threads only for large
    tasks; otherwise one thread on the model that fits the task. Always
    pass a full model ID to start_thread, taken from the Models (nod) line.
    Talk to the user in the user's language, in plain words.

## Changing the models

The user writes "models" (or "change the models", in their language) to
the coordinator. It posts the same card as in setup step 3, with "Now:
plan=…, exec=…, coord=…, search=…" in the reason, then does steps 4-6:
rewrites only the `Models (nod):` line (all other instruction text kept),
sets `model_id`, updates `project-setup.md`. Threads already running keep
their model; the reply says so.

## PR and merge

1. When the branch is verified (proof for each "done when" item, and
   reviewed, when rule 10 asks), the thread opens its PR itself: use the
   repository's PR template, keep the attribution lines the project
   instructions require, assign the user (their GitHub login), then
   subscribe to the PR's activity and fix failing checks.
2. It posts a card "Merge PR #N?" with "Merge" (recommended) and "Not
   now", plus a one-line reply. Merge only after "Merge" or the user's
   "merge it".
3. Before merging, run `kit-check-conflicts`. If another open thread's
   branch would now conflict, tell that thread. Two threads that keep
   conflicting are folded into one by the coordinator.
4. After the merge: check the decision entries against what was built,
   archive the topic's finished nod pages (one line to the user), send the
   coordinator the roadmap line as ready text in the user's language,
   resolve the thread.
5. If the PR bumps a plugin version, tell the user to confirm the sync at
   claude.ai/customize/plugins → Manage marketplaces.
6. If the user must do something themselves after the merge, give them
   the link and short steps.

## Logs

Decision and incident entries: one file each, in the thread's branch, as in
`SKILL.md`. Roadmap lines go to the coordinator, who is their only writer.

## Context

There is no handoff at a token limit: the platform compacts context. The
checklist carries the state, and the plan file when there is one; keep
them current.

## Remote Control sessions

A Remote Control session started from a thread does not see this mode. Put
in its instructions: "Projects mode: follow rules/PROJECTS.md of the
nod plugin".
