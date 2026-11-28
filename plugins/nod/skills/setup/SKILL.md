---
name: setup
description: First-run setup of the nod plugin — ask the user for their name, language and level, personal rules and nod service address, and write the user profile. Use when the session start says there is no user profile, when the user asks to set up or change their nod profile, or when `nod.py` reports a missing service address.
---

# Setup: the user profile

The rules and skills of nod are generic. Everything personal lives in one
profile, which the session-start hook prints at the top of every session:

- file: `~/.config/nod/profile.md` (Windows: `%USERPROFILE%\.config\nod\profile.md`);
  `NOD_PROFILE` overrides the path;
- in a cloud session or a Claude Code Project there is no home folder that
  survives: the same block goes into the project instructions (or project
  memory) under the heading `nod profile`, and the rules read it from there.

## Profile format

```
# nod profile
name: <how to address the user>
language: <language for chat, commits and human-facing docs, e.g. English>
level: <one line on the user's background, e.g. "not a developer, knows the field">
decision_pages: <nod | artifacts>
nod_url: <https address of the user's nod service, no trailing slash; only for nod>
github_login: <login to assign on PRs; optional>
timezone: <IANA zone for the digest, e.g. Europe/Berlin; optional>

## Personal rules
- <one rule per line, plain words, no dates needed>
```

How each field is used:

| Field | Used by |
|---|---|
| `name`, `language`, `level` | rule 1: who to talk to, in which language, how much to explain; the language of decision pages, commits, README, logs |
| `decision_pages` | how questions are asked: `nod` (own service, `nod.py`) or `artifacts` (Claude artifacts, no server needed) |
| `nod_url` | `nod.py`, only in `nod` mode; without it and without `NOD_URL` it stops with a pointer to this skill |
| `github_login` | PR assignment in the Projects workflow, the digest |
| `timezone` | the schedule of the morning digest |
| personal rules | apply as if they were written into the general rules; the project's CLAUDE.md still wins |

## Steps

1. Check what exists: read the profile file; in a cloud session look for a
   `nod profile` block in the project instructions. If one exists and the
   user only wants a change, edit just that field and stop.
2. Ask the fields one by one, in plain words, preferring buttons
   (AskUserQuestion, or a decision card in Projects) for choices and plain
   chat for free text: name, language, level, then "Do you have your own
   server for decision pages (nod service, `service/nod/` in this repository)?"
   Yes: `decision_pages: nod` and ask for the address. No: `decision_pages:
   artifacts`, explain in one line that questions will then go on Claude
   artifacts, which need no server; leave `nod_url` out. Then GitHub login
   and time zone if they use PRs or the digest, then "any personal rules?"
   (examples, not defaults: "never ask 'shall I start?', just continue",
   "keep the main chat to what waits on me"). Do not invent answers and do not
   copy example rules the user did not pick.
3. Write the file (create `~/.config/nod/` if needed). Never put a key, a
   password or an email address into it (rule 13).
4. Tell the user where it is, and in a cloud session give them the same block
   to paste into the project instructions under `nod profile`.
5. Only in `nod` mode: `nod.py` needs a key as well (`~/.config/nod/key` or
   `NOD_KEY`, see skill `nod:decision-pages`). Never write it yourself; tell
   the user where it goes. Then run `nod.py check`.

Changing a profile later: the user says what to change; edit only that line.
