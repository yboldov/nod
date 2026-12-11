---
name: parallel-work
description: Running several threads in one project without merge conflicts — "Files" list per task, at most 3 code-writing threads, and, when needed, the overlap check (kit-overlap) when two or more threads run at once, hot files (kit-hotspots) when conflicts repeat, and the main session's merge order with integration branches (kit-check-conflicts --pairs) when several PRs are ready. Use before launching two or more threads at once, when several branches are ready to merge, when branches keep conflicting, or when setting up a project's hot-file list.
---

# Parallel work without conflicts

**Projects mode** (session-start rules titled "Projects mode"): the
coordinator does the overlap check before starting threads. Each thread
merges its own PR on the user's card after `kit-check-conflicts`, and tells
any open thread whose branch would now conflict. Two threads that keep
conflicting are folded into one by the coordinator.

**T3 Code mode** (session-start rules titled "T3 Code mode"): the user opens
the threads; each thread checks overlap itself before touching shared
files and merges its own PR on the user's buttons after `kit-check-conflicts`
(`t3.md` of `nod:workflow`). Below, jobs given to "the main session"
(migration renumbering, version bumps, shared-doc lines) fall to the
thread that merged, on the default branch.

Why: when many threads edit the same files (entry points, string files,
shared docs, migration numbers), each merge breaks the other branches;
each thread re-merges main and waits for CI while another PR merges — a
loop.

## 1. Before launching threads

- **Every task brief has "Files"**: files and folders the task will
  probably touch (new ones too; folders and globs are fine). A rough list
  is fine; it goes in `brief.files` (skill `nod:task-flow`). Unknown until
  the answers: fill it in before code starts.
- **`kit-overlap`**: run it when two or more code-writing threads would run
  at once, or a new one starts while branches are in work; skip it for a
  single thread. The `kit-*` scripts are in the nod scripts directory
  printed at session start (full path): `kit-overlap plan.md` (one
  `## task` block per task) or `kit-overlap task-a=web/index.html task-b=...`.
- **Overlapping tasks don't run in parallel**: one thread, or a queue in
  the roadmap ("Next", "after <topic>"). A task overlapping a branch in
  work waits for its merge or goes to that branch's thread.
- **At most 3 code-writing threads per project.** Explore-only threads
  don't count; the rest wait in the roadmap. A project's CLAUDE.md may set
  another number.

## 2. While working: hot files and docs

**Hot files** are files most tasks touch. Look at them when conflicts
repeat, or when the project regularly runs 2–3 threads:

1. `kit-hotspots` (`--claude-md` prints a ready block) finds them.
2. List them in the project's `CLAUDE.md` under `## Hot files`
   (``- `web/index.html` — why``); `kit-overlap` reads it; two threads must
   not edit a hot file at once.
3. Propose removing them on a decision page ("<Project>: hot files",
   skill `nod:decision-pages`): per file, the fix from the patterns below
   and its cost. The user decides; never restructure a project without answers.

**Patterns that remove hot files** (the idea: each feature adds its own
file or its own line instead of editing a shared block):

| Hot spot | Fix |
|---|---|
| shared markup / entry point (`index.html`, `app.js`, router, `worker/index.mjs`) | one file per feature (`web/features/<name>.js`) that mounts itself; the entry point loads a list — one line per feature, sorted, append-only |
| numbered DB migrations (`0009_…`, clash when two branches take the same number) | name by timestamp `20261124_1530_<name>.sql`, or number at merge time (main session renames) |
| one strings file (`lang/en.js`) | strings per feature (`lang/en/<feature>.js` or inside the feature file); or one key per line, sorted |
| one stylesheet | `<feature>.css` per feature, imported from the list |
| screenshot/test scripts with a shared list | a per-feature config the script reads (`scripts/screens/<feature>.json`) |
| version fields (`package.json`, `plugin.json`) | bumped once by the main session after merging, not in every branch |
| shared docs (architecture, design) | see "Docs" below |

**Docs: one file per feature.** A branch documents its feature in its own
`docs/features/<topic>.md`, not in shared docs (`docs/architecture/*.md`
and the like). If they need a sentence, the thread sends it to the main
session with the "ready" message, which adds it after the merge (small
commit to the default branch, rule 15). A project rule like "update docs in
the same PR" is satisfied by the feature file.

## 3. Merging (main session, standalone; Projects threads merge their own PR)

Merging still needs the user's "Merge" (or "Open PR and merge right away"); this
is about order and who fixes what.

1. **One at a time, as soon as checks are green.** Never merge two PRs
   in parallel; never let a green, approved PR wait for others.
2. **Order:** when several PRs are ready, `kit-check-conflicts --pairs`
   (after `git fetch`) checks every open branch against the default
   branch and against each other and prints the order: clean branches
   first, then groups that conflict with each other.
3. **After each merge the main session updates the remaining PR branches
   itself** (`git fetch`; if `kit-check-conflicts <branch>` says clean, use
   `update_pull_request_branch` or merge the default branch and push); merge
   when CI is green. Tell a still-working thread: "branch updated, run
   git pull before the next push".
4. **Integration branch, only when two ready branches conflict with each
   other:** `claude/integrate-<topics>` from the default branch, merge them
   one by one, resolve each conflict once (main session, or one `sonnet`
   thread if large), run the checks, then the PR buttons for it (it replaces the separate PRs, so "Merge" is
   asked once more); tell those threads to stop pushing; after it merges,
   close the separate PRs with a link. Never bounce conflicts back
   to each thread — that is the loop.
5. **A branch conflicting only with the default branch:** mechanical → the
   main session resolves it; real code decisions → back to its thread.
6. Threads never re-merge main to chase other merges; they fix failing
   checks and review comments.
