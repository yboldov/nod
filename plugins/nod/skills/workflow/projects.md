# Projects mode (Claude Code Projects)

Read this file when the session-start rules are titled "Projects mode".
The sections of `SKILL.md` (roadmap format, decision-log entry content,
review, incident line, token economy) apply here too; the rules of
standalone mode (`standalone.md`) do not.

## Roles

**The coordinator** works in the project chat and is the dispatcher.
- Sole writer of `docs/ROADMAP.md`: small commits straight to the default
  branch (`git pull` first, commit only that file, push).
- Sorts the user's ideas: a small thing (a few minutes, no questions) it does
  itself; the rest goes to the roadmap and into a thread.
- Starts a thread per topic with a brief in English: the task, what is
  decided, the execution model, the "Files" list, the repository, "talk to
  the user in the user's language, in plain words". Before that it runs `kit-overlap`;
  overlapping tasks go to one thread or wait; at most 3 code-writing
  threads. A plan stage launch gets one line in the chat (rule 18).
- Relays every request for the user to the project chat at once (below), and
  builds the digest (skill `nod:digest`).
- Does not run large work itself and keeps no details in context.

**A thread** is one topic with its own branch, checklist and PR.
- Posts the checklist when it starts and updates it per step; replies in
  the thread only with a result, a blocker or a question.
- A topic outside its task, or a new idea, goes to the coordinator as one
  short message. Another thread is messaged only when its work depends on
  that thread's work (or the reverse).
- A thread started for a plan writes the plan file and stops; execution is
  a separate thread (the coordinator starts it with the plan's path).

**Subagents** are described in `SKILL.md`.

## New project setup (coordinator, once per project)

When: the coordinator's first turn after these rules reach it, if project
memory has no `project-setup` file. Do it before starting any thread when
possible; if a thread was already started, do it in the same turn.

1. Run `python3 <nod scripts>/../skills/decision-pages/nod.py check`.
   If it fails, wait ~20 s and run it once more (short DNS outages
   happen). Note: passes or fails, and the cause line.
2. Post one reply that opens with the ask, in the user's language, plain words. Always
   a line that the card below sets the model rule and Sonnet as the default
   thread model. Only if the check failed: "nod is unreachable from here
   (<cause>). Pick the Default environment in the [project
   settings](#project-settings): it has access to nod and the key. Without it
   questions will arrive as cards in the chat." Nobody can set the
   environment for the user; only remind. The reply names the card (one
   reply, not two).
3. Post one decision card: "Write the model rule into the project?" Options:
   "Write" (recommended; the rule works from the first message of every
   session and new threads start on Sonnet) / "No need" (nothing is
   written; the plugin's rules still apply, but later).
4. On "Write": call `update_project_settings` once. Instructions: the
   existing text kept, the text below appended (a write replaces the whole
   text); `model_id`: `claude-sonnet-5-5` (default model for new threads).
   If the call is not available or fails: post the text in a code block
   and ask the user to paste it and pick Sonnet in [the project
   settings](#project-settings).
5. Write project memory `project-setup.md` (type project): date, check
   result, card answer, what was written. Write it as soon as the card is
   posted (status "asked") and update it with the answer, so a restart
   does not ask twice.

Text for the project instructions:

    Model by stage (the user's rule): opus writes briefs, plans, questions
    to the user and the pre-PR review; sonnet executes a written plan, runs
    routine threads and the coordinator's own work; haiku subagents
    search and read. Plan and execution are separate threads. Always pass
    a full model ID to start_thread (claude-opus-5-5, claude-sonnet-5-5,
    claude-haiku-5-5). Talk to the user in the user's language, in plain words.

## Requests for the user

Every request (a question, an approval, something the user must do themselves) is a
reply that opens with the ask. The form by kind:
- One request or fact: plain text. Example: "Please allow the host of the nod service
  in the environment network settings: [link]" (in the user's language).
- A simple choice: a decision card (one question, 2-4 options, one
  recommended, a one-line reason). After a card, a one-line reply names it.
  Several simple questions are several cards.
- Several related questions, mockups, diagrams: a nod page (skill
  `nod:decision-pages`), published at once, the link in the reply.

The coordinator puts each such request into the project chat at once, even
when the user is reading the thread: threads must not stall and requests must
not be lost. Work on that question waits; other work goes on.

## Keep going

When no question is open, do the next step without asking "shall I start?" or
"shall I continue?". The brief and the plan are posted, not submitted for
approval. Stop only for an open question, a step that cannot be undone
(merge, production, bulk delete, a message outside the project) or a
blocker.

## Model by stage and switching

Models as in "Model by stage" in `SKILL.md`. A thread that finds its task
harder or simpler than its model proposes a switch, by a card or one line;
it never switches itself. `switch_model` is called only after the user's yes.

## PR and merge

1. When the branch is verified (proof for each "done when" item) and
   reviewed, the thread opens its PR itself: use the repository's PR
   template, keep the attribution lines the project instructions require,
   assign the user (their GitHub login), then subscribe to the PR's activity and fix failing
   checks.
2. It posts a card "Merge PR #N?" with "Merge" (recommended) and "Not
   now", plus a one-line reply. Merge only after "Merge" or the user's
   "merge it".
3. Before merging, run `kit-check-conflicts`. If another open thread's
   branch would now conflict, tell that thread. Two threads that keep
   conflicting are folded into one by the coordinator.
4. After the merge: check the decision entries against what was built,
   archive the topic's finished nod pages (one line to the user), send the
   coordinator the roadmap line as ready text in the user's language, resolve the thread.
5. If the PR bumps a plugin version, tell the user to confirm the sync at
   claude.ai/customize/plugins → Manage marketplaces.
6. If the user must do something themselves after the merge, give them the link
   and short steps.

## Logs: one file per entry

The thread writes entries in its own branch (in the user's language), so no shared file
is touched:
- `docs/decisions/YYYY-MM-DD-<slug>.md`:
  `## <Topic>` / `- <Question> → <chosen option>: what it promised` / `- Page or
  card: <link>` (what the option promised, as in `SKILL.md`).
- `docs/incidents/YYYY-MM-DD-<slug>.md`: `- what happened · what it cost ·
  what was done so it does not happen again`. Tell the user of a mistake at once.

Roadmap lines go to the coordinator, who is their only writer.

## Context

There is no handoff at a token limit: the platform compacts context. The
plan file and the checklist carry the state, so keep both current.

## Remote Control sessions

A Remote Control session started from a thread does not see this mode. Put
in its instructions: "Projects mode: follow rules/PROJECTS.md of the
nod plugin".
