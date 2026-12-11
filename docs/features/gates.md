# Checks before commit and push

The hook `hooks/gates.py` runs before any Claude command that contains
`git commit` or `git push`, from both command tools: **Bash** and
**PowerShell**. It stops merge conflict markers, anything that looks like a
key, shared files in a topic branch, forbidden plugin paths and files over
5 MB.

## How it reads a command

The hook parses the command text: it finds `git` and the folder it will run
in.

- Bash: `cd`, `git -C`; on Windows it understands Git Bash paths like
  `/c/…`.
- PowerShell: `git`, `git.exe` and its full path; `cd`, `Set-Location`,
  `Push-Location` / `Pop-Location`; `{ }` blocks (including
  `if ($?) { … }`), backtick line continuation, here-strings `@' … '@`.

If the folder can't be worked out, only that command is skipped; the others
on the same line are still checked. If a PowerShell `cd` goes to a folder
that doesn't exist, the previous folder is checked, since the next command
runs there.

## What it doesn't catch

It parses text; it doesn't intercept git itself:

- `git` started from a script or through another shell (`cmd /c`,
  `powershell -Command`);
- a folder given by a variable (`git -C $repo commit`);
- special Git Bash paths like `/tmp`;
- in Bash, a `cd` to a missing folder followed by `;`
  (`cd typo; git commit`);
- custom aliases.

## Allowed bypass

Only with the owner's permission: `KIT_ALLOW=<check>` in the command. In
PowerShell, as a trailing comment (`git commit -m x # KIT_ALLOW=size`) or
`$env:KIT_ALLOW='size'; git commit …`.

## Token guards

Two hooks turn text rules into reminders. They only advise, except that a
subagent without a model is blocked.

- **`agent_model.py`** (PreToolUse, `Agent|Task`). A subagent call without
  `model` is blocked with a hint: `haiku` for search and reading, `sonnet`
  for executing a plan, `opus` for a pre-PR review or real uncertainty.
  `fork` and named subagent types (their definition sets the model) pass.
  Works in every mode. If the project instructions hold a
  `Models (nod): …` line (written by the setup in Projects mode), the hint
  names that project's models.
- **`context_guard.py`** (UserPromptSubmit, not in Projects mode). Reads the
  tail of the session transcript. At 500k tokens of context or more it
  reminds Claude to offer a handoff note and a fresh session (repeated only
  every +100k). If the last answer is over an hour old and the context is
  150k or more, it warns that the prompt cache has expired and this turn
  re-reads the whole context. In T3 Code mode only the second reminder
  runs: the platform compacts context.

Any internal error lets the call through silently.
