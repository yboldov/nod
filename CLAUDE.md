# nod: the source of the nod plugin

## Language

This repository is public. Everything committed here is in English: docs
(README, INSTALL, `docs/`), commit messages, PR titles and descriptions,
workflow names, code comments, and the nod interface itself (CLI
messages, web pages, rules, skills). This overrides the general rule that
human-facing docs and commit messages are in the profile's language.
Talking to the user in chat stays in the user's language, and so does the
text an agent writes on a decision page. The only Cyrillic left on purpose: the transliteration
table in `service/nod/server.py` and test inputs that exercise non-ASCII
file names and titles.

## Sessions without the nod plugin

This section applies only when your session has neither the `nod:*`
skills nor the general rules (nod) in its context, for example a
thread created by another session. A session that has the plugin skips it.

This repository is the plugin's source, so it keeps no project copy of the
skills. Use the sources:

1. Before anything else, read `plugins/nod/rules/RULES.md` and follow
   it.
2. When your task matches a line below, read that file and follow it as the
   skill. Where it mentions the skill `nod:<name>`, read
   `plugins/nod/skills/<name>/SKILL.md`; where it means its own skill
   folder, that is the folder of the file.

| When | Read |
|---|---|
| asking the user anything; "answered" or "Done" from a decision page; "Done" or a comment from an artifact page | `plugins/nod/skills/decision-pages/SKILL.md` |
| any task longer than a few minutes, and before saying it is done | `plugins/nod/skills/task-flow/SKILL.md` |
| a new topic or idea, a thread or subagent, a PR, "merge it", closing a topic | `plugins/nod/skills/workflow/SKILL.md` |
| several threads or branches at once | `plugins/nod/skills/parallel-work/SKILL.md` |
| setting up checks (CI) | `plugins/nod/skills/quality-gates/SKILL.md` |
| the digest ("what is going on", "digest" — in the user's language) | `plugins/nod/skills/digest/SKILL.md` |

3. The plugin's hooks (checks before commit and push, draft autosave) do not
   run in such a session. Before each commit, check the staged diff for what
   the gates would block: conflict markers, anything that looks like a key or
   token, changes to the roadmap, backlog or frozen logs outside the default
   branch, and files over 5 MB. Commit and push by hand. The `kit-*` scripts
   are in `plugins/nod/scripts/`.
