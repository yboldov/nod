# Sync: draft and GitHub check hooks

A "hook" is a command Claude Code runs by itself: at session start, after a
file edit, after a reply. These hooks live in the `nod` plugin
(`plugins/nod/hooks/`) and don't call any model; tokens are spent only on
their short messages.

## What happens

| When | What is done |
|---|---|
| Session start | The general rules are printed. For the current repository (or repositories directly inside the current folder, up to 20): one `git fetch` and a line if the branch is behind GitHub, has diverged, or the default branch has uncommitted changes. **Nothing is pulled and no files change.** If git has no identity (name and email), Claude is warned so it says so at once. If all is fine, it stays silent. |
| After a file edit | Remembers which repository was edited. |
| After every Claude reply | Nothing. Draft autosave is off: sessions commit and push their `claude/*` branch themselves at the end of each step. The code (`autosave.py`) stays; the sections below describe it in case it is turned back on in `hooks.json` (a `Stop` hook). |

## When a draft is made

- only on `claude/…` branches;
- only in repositories this session edited, and in the current folder's
  repository;
- the draft takes all changes and new files except those in `.gitignore`
  and nested repositories;
- commits already made but not pushed on that branch are pushed too;
- only the branch of the same name is pushed, never with force.

## When there is no draft

- the default branch (even if it is named `claude/…`): only a reminder once
  per session if it has uncommitted changes;
- any other branch, a detached HEAD, an unfinished merge / rebase /
  cherry-pick / bisect, a busy git (`index.lock`);
- protected server folders (`/data/projects`, `/data/work` by default, see
  `hooks/kitsafe.py`): the hooks do nothing there at all;
- a repository owned by another system user: nothing;
- the repository's own git config has an entry that runs a program or
  rewrites an address (filters, `sshCommand`, `insteadOf`, a credential
  helper command and so on);
- repositories with Git LFS or submodules;
- the push target is a local folder that is protected or owned by another
  user (in other local folders their hooks are disabled during the push).

## Git identity

Every commit is signed with a name and email. If they aren't set, no draft
is saved: once per session the hook says so and shows the two setup
commands. It never changes git settings itself. Commits already made are
still pushed as usual (if the folder has no uncommitted changes).

## Checks before a push

**Every** unpushed commit is checked, not only the end result: a key added
and then removed still stays in history.

- keys and tokens (the pre-commit patterns plus npm keys, new `sk-proj-` API
  keys and AWS secret keys), including in UTF-16 files and commit messages;
- new **and changed** files that usually hold passwords: `.env`, `*.env`,
  `*.pem`, `*.key`, `credentials`, `credentials*.json`, `secrets.yaml`,
  `*.tfstate`, `.pypirc`, `.pgpass` and the like (except `*.example`,
  `*.sample`, `*.template`);
- files over 5 MB;
- merge conflict markers;
- shared files (roadmap, logs) in a topic branch;
- forbidden plugin paths (`bin/`);
- more than 500 new files or more than 100 unpushed commits also stop it.

If something is found: no commit and no push. Claude gets the message once
and must fix the cause; the session isn't stopped again for the same cause.
If only the push failed (no network, the branch moved ahead on GitHub),
that's a warning, and the draft stays on the computer.

The repository's own hooks (`pre-commit`, `pre-push` and others) **don't
run** for drafts and sync checks.

## What it doesn't catch

- passwords and keys that don't match known patterns, in ordinary files.
  This is the main remaining risk: a draft takes everything not listed in
  `.gitignore`, including files put into the folder by someone else;
- keys inside archives and other compressed files;
- edits made by commands (not edit tools) in a repository that isn't the
  current folder: such a repository isn't remembered.

## What the computer needs

- Git 2.31 or newer; on Windows, Git for Windows (hooks run through its
  `sh`);
- Python 3.7 or newer. The launcher `hooks/run.sh` tries `python3`,
  `python`, `py -3` and skips the Microsoft Store stub. Without Python the
  rules still print, but checks are off, with a warning.

On Windows 11 the hook tests pass except one: the no-Python launch test
can't run on Windows (its stripped environment has no `tr`).

## Tests

```
python3 -m unittest discover -s tests
```
