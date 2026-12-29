# Sync: the GitHub check hook

A "hook" is a command Claude Code runs by itself, here at session start. It
lives in the `nod` plugin (`plugins/nod/hooks/sync_report.py`) and calls no
model; tokens are spent only on its short messages.

## What happens

| When | What is done |
|---|---|
| Session start | The general rules are printed. For the current repository (or repositories directly inside the current folder, up to 20): one `git fetch` and a line if the branch is behind GitHub, has diverged, or the default branch has uncommitted changes. **Nothing is pulled and no files change.** If git has no identity (name and email), Claude is warned so it says so at once. If all is fine, it stays silent. |

Drafts are not saved for you: sessions commit and push their `claude/*`
branch themselves at the end of each step. The old draft autosave was
removed in 1.3.0 (last version: `plugins/nod/hooks/autosave.py` in 1.2.1).

## Where the hook does nothing

- protected server folders (`/data/projects`, `/data/work` by default, see
  `hooks/kitsafe.py`);
- a repository owned by another system user;
- the repository's own git config has an entry that runs a program or
  rewrites an address (filters, `sshCommand`, `insteadOf` and so on).

The repository's own hooks **don't run** during the check.

## Git identity

Every commit is signed with a name and email. If they aren't set, the hook
says so at session start and shows the two setup commands. It never changes
git settings itself.

## What the computer needs

- Git 2.31 or newer; on Windows, Git for Windows (hooks run through its
  `sh`);
- Python 3.7 or newer. The launcher `hooks/run.sh` tries `python3`,
  `python`, `py -3` and skips the Microsoft Store stub. Without Python the
  rules still print, but checks are off, with a warning.

## Tests

```
python3 -m unittest discover -s tests
```
