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
