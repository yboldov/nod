---
name: parallel-work
description: Running several threads in one project without merge conflicts — planned "Files" list per task, overlap check before launching threads (kit-overlap), at most 3 code-writing threads, hot files (kit-hotspots) and patterns that remove them, one doc file per feature, and the main session's merge queue with integration branches (kit-check-conflicts --pairs). Use before launching or queueing threads, when a task brief is written, when several branches are ready to merge, when branches keep conflicting, or when setting up a project's hot-file list.
---

# Parallel work without conflicts

**Projects mode** (session-start rules titled "Projects mode"): the
coordinator does the overlap check before starting threads. Each thread
merges its own PR on the user's card after `kit-check-conflicts`, and tells
any open thread whose branch would now conflict. Two threads that keep
conflicting are folded into one thread by the coordinator.

Why: in Petlya 9 threads ran at once and all edited the same files
(`web/index.html`, `app.js`, `lang/en.js`, `worker/index.mjs`, shared
docs, migration numbers). Each merge broke the other branches; each
thread re-merged main, waited minutes for CI, and by then another PR had
merged — a loop (one branch re-merged main 3 times).

Conflicts are caught in three places; the earlier, the cheaper:
before launching threads, while working, and when merging.

## 1. Before launching threads (main session)

- **Every task brief has "Files"**: the files and folders the task will
  probably touch (paths, folders like `db/migrations/`, or globs like
  `web/*.css`; new files too). The thread that writes the brief fills it
  from exploring the code; a rough list is fine — the check needs the
  shared ones, not every file. It goes in `brief.files` on the decision
  page (skill `nod:task-flow`).
- **Run the check** before creating code-writing threads (the `kit-*`
  scripts are in the nod scripts directory printed at session
  start; call them by full path):
  `kit-overlap plan.md` (one `## task` block per task with its files) or
  `kit-overlap task-a=web/index.html,web/app.js task-b=...`. It compares
  the tasks with each other, with branches already in work, and with the
  project's hot files, and prints which tasks may run in parallel.
- **Overlapping tasks don't run in parallel**: give them to one thread
  (one branch, one after another) or queue them in the roadmap
  ("Next", with "after <topic>"). A task overlapping a branch in work
  waits for that branch to merge, or goes to that branch's thread.
- **At most 3 code-writing threads per project at once.** Threads that
  only explore and ask questions on a decision page don't count; they
  start writing code only when a slot is free. The rest wait in the
  roadmap. The project's CLAUDE.md may set another number.
- A task brief written before the files are known (pure questions) gets
  its "Files" list after the answers, before code starts — check again then.

## 2. While working: hot files and docs

**Hot files** are files most tasks touch. They are the per-project part:

1. Find them: `kit-hotspots` (last 40 changes on the default branch +
   branches in work now). `kit-hotspots --claude-md` prints a ready block.
2. Put the list in the project's `CLAUDE.md` under `## Hot files`, one
   bullet per file: ``- `web/index.html` — why``. `kit-overlap` reads it;
   two threads must not edit a hot file at the same time.
3. Propose removing them on a decision page of the project
   ("<Project>: hot files", skill `nod:decision-pages`): per
   file, what it is, how many changes touched it, the fix from the
   patterns below, the cost. The user decides; the rework is a normal topic
   in that project's roadmap. Never restructure a project without answers.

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

A sorted one-line-per-feature list still conflicts when two branches add
neighbouring lines, but such a conflict is trivial (keep both lines) and
the main session resolves it while merging.

**Docs: one file per feature.** A branch documents its feature in its own
file `docs/features/<topic>.md` (what it does, data it stores, endpoints,
UI notes). It does not edit shared docs (`docs/architecture/*.md`,
`docs/design/*.md` and the like) — if they need a link or a sentence, the
thread sends that text to the main session with the "ready" message, and
the main session adds it after the merge (small commit to the default
branch, as with the roadmap; rule 15). A project rule like "update docs in
the same PR" is satisfied by the feature file. If a project's CLAUDE.md
lists other shared docs, treat them the same way.

## 3. Merging (main session)

Merging still needs the user's "Merge" (or "Open PR and merge right away");
this is about order and who fixes what.

1. **One at a time, as soon as checks are green.** Never merge two PRs
   in parallel; never let a green, approved PR wait for others.
2. **Order:** `kit-check-conflicts --pairs` (after `git fetch`) checks every
   open branch against the default branch and against each other and
   prints the order: clean branches first, then groups that conflict with
   each other.
3. **After each merge, the main session updates the remaining PR branches
   itself** — no thread does this: `git fetch`, then if `kit-check-conflicts
   <branch>` says it merges cleanly, use GitHub's update branch
   (`update_pull_request_branch`, or merge the default branch into it and
   push). CI then runs on the updated branch; merge when green. If that
   branch's thread is still working, send it one line: "branch updated,
   run git pull before the next push".
4. **Two or more branches conflict with each other → one integration
   branch.** Create `claude/integrate-<topics>` from the default branch,
   merge the branches into it one by one, resolve each conflict once
   (in the main session if small; otherwise one integration thread on
   `sonnet` with the branch list and what each one does), run the checks.
   Then the usual PR buttons for the integration branch ("<topics>: the integration
   branch is ready. Open PR?") — it replaces the separate PRs, so the user's
   "Merge" is asked for it once more; after it merges, close the separate
   PRs with a link to it. Tell those threads to stop pushing to their
   branches. Don't send conflicts back to each thread — that is the loop.
5. **A branch conflicting only with the default branch** (no other branch
   involved): small and mechanical → the main session resolves it while
   updating; real decisions in the code → back to that branch's thread.
6. Threads never re-merge main on their own to chase other merges.
   They fix failing checks and review comments the main session sends.

## Checklist for the main session

- New tasks: "Files" in each brief → `kit-overlap` → parallel / one thread /
  queue; at most 3 code-writing threads.
- Weekly or when conflicts repeat: `kit-hotspots`; list changed → update
  `## Hot files` in CLAUDE.md and propose fixes on a decision page.
- Several PRs ready: `kit-check-conflicts --pairs` → merge in that order,
  update the rest after each merge, fold mutual conflicts into one
  integration branch.
