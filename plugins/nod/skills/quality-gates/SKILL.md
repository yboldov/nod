---
name: quality-gates
description: Set up quality gates (automatic checks) for a project — inspect what the project is built with, propose a gate set to the user on a decision page, then write the GitHub Actions CI workflow and a short note in CLAUDE.md. Use when the user asks for checks/CI/tests for a project, when a project has no CI yet, or when the incident log shows a mistake a check would have caught.
---

# Quality gates for a project

Gates come in four layers. Catch a
mistake as early and as cheaply as possible:

1. **Plugin hooks** — already on in every project, nothing to set up:
   before `git commit` / `git push` the nod hook blocks conflict
   markers, things that look like keys, shared files in a topic branch,
   files over 5 MB (`hooks/gates.py`); a force push is blocked and a merge
   asks the user (`hooks/irreversible.py`).
2. **Review**: the "done when" check, plus a subagent for sensitive
   changes (skill `nod:workflow`).
3. **CI on GitHub** — per project. This skill sets it up.
4. **The user's own look** — screenshots in the PR description for UI changes.

## Step 1. Inspect the project (cheap)

A few `Glob` calls are usually enough; read only manifest files.
Look for:

| Found | Stack | Candidate checks |
|---|---|---|
| `package.json` | JS/TS web | install (`npm ci`), `lint`/`test`/`build` scripts that exist, typecheck if `tsconfig.json` |
| `build.gradle(.kts)`, `gradlew` | Android | `./gradlew lint testDebugUnitTest assembleDebug` |
| `project.godot` | Godot | headless import/parse (`godot --headless --import`), GUT tests if `addons/gut` |
| `pyproject.toml`, `requirements.txt` | Python | `pip install`, `ruff check`, `pytest` if `tests/` |
| mostly `*.md` | documents | Markdown links (lychee), spelling optional |
| `.github/workflows/` | — | existing CI: extend it, never duplicate |
| any | all | conflict markers, files over 5 MB (same as the hook, but also for the user's own pushes) |

Also check: do tests already exist? How long does the build take? A gate
that takes 20 minutes or fails randomly is worse than none.

## Step 2. Propose on a decision page

Skill `nod:decision-pages`. One page "<Project>: quality checks".
In plain words, in the user's language: what each check catches, how long it runs, what it costs
(GitHub Actions minutes: free for public repositories, a monthly allowance
for private ones). Questions usually:
- which checks (one option per sensible set: minimal / recommended / full;
  recommend the set that catches real past mistakes — read
  `docs/incidents/` and the old archive `docs/INCIDENTS.md`, if they exist);
- should a red check block merging. First see if GitHub allows it:
  `gh api repos/<owner>/<repo>/branches/<default>/protection`. 404 "Branch
  not protected": available, the user turns it on themselves at
  `https://github.com/<owner>/<repo>/settings/branches`. 403 "Upgrade to
  GitHub Pro": a private repository on the free plan can't have it; don't
  offer it, say that a red check only warns and that agents must not merge
  on red;
- for UI projects: screenshots in every PR with UI changes (recommended).

A diagram of the layers helps: four rows, layers 1–2 shared by every
project, 3–4 set up per project.

No answer, no work.

## Step 3. Write the CI workflow

After the answers, on a topic branch:
- `.github/workflows/quality.yml`, triggered on `pull_request` and `push` to
  the default branch. Pin action versions (`actions/checkout@v4`,
  `actions/setup-node@v4`, ...). Cache dependencies. One job per stack;
  steps named in plain words so the user can read a red check
  (`name: Tests`, `name: Build`).
- Always include the cheap repository check (works without the plugin):
  ```yaml
  - name: Conflict markers and large files
    run: |
      base="${{ github.event.pull_request.base.sha || github.event.before }}"
      files=$(git diff --name-only --diff-filter=d "$base" HEAD 2>/dev/null || git ls-files)
      bad=0
      for f in $files; do
        [ -f "$f" ] || continue
        if grep -nE '^(<{7}|>{7})( |$)' "$f"; then echo "::error file=$f::conflict marker"; bad=1; fi
        if [ $(stat -c %s "$f") -gt 5242880 ]; then echo "::error file=$f::file larger than 5 MB"; bad=1; fi
      done
      exit $bad
  ```
  (needs `fetch-depth: 0` in checkout).
- Run every command locally once before committing; if a check fails on
  the current default branch, tell the user — don't add a gate that is red
  from day one without the user's OK.
- Add 3–5 lines to the project's `CLAUDE.md` (English): which checks exist
  and the commands to run them locally before a PR.

## Step 4. PR

Usual flow (review as in `nod:workflow`, PR buttons). In the PR description,
in the user's language: which checks were added and what each catches. Watch the PR until
the new checks are green.

## Later

When an incident shows a mistake that no gate caught, propose a new gate
(a line in the roadmap under "Next", or a question on a page).
