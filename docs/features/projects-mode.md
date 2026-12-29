# Projects mode

The kit works in three modes (the third is T3 Code, see `t3-mode.md`). A
session learns which one at start.

**How the mode is chosen.** If the session has
`CLAUDE_CODE_PROJECTS_SESSION=1` or `CLAUDE_CODE_ENTRYPOINT=remote_projects`
(threads and the coordinator of a Claude Code Project), the
`session_start.py` hook prints `rules/PROJECTS.md`. Otherwise it prints
`rules/RULES.md`. If the machine has no Python, the fallback in
`hooks/run.sh` does the same. A Remote Control session started from a
thread doesn't get the variable: its instructions say "Projects mode: follow
rules/PROJECTS.md".

**What differs in Projects.**
- No `create_session`, `send_message`, `archive_session` or handoff at 500k
  tokens: the coordinator creates threads, and the plugin loads by itself.
- Any request to the owner from a thread lands in the shared chat: text, a
  decision card or a nod page. The thread publishes the page at once and
  posts the link.
- With no open questions, work goes on without asking "shall I start?".
- The thread opens its PR itself and merges it on the card's "Merge" button.
- Decisions and incidents are one file per entry: `docs/decisions/` and
  `docs/incidents/`.
- What goes into the shared chat (rule 18 in PROJECTS.md, rule 25 in
  RULES.md): only what waits on the owner, a 2–3 line result, a failure the
  thread can't get past, a digest on request; no "starting" lines, progress,
  acknowledgements or technical details.

**Skills.** `workflow` and `decision-pages` are split into a shared
`SKILL.md` plus `projects.md` / `standalone.md`; `task-flow`,
`parallel-work` and `digest` carry short notes for Projects.

**New project setup (1.0.2).** Once per project the coordinator checks
access to nod and shows a card "Write the model rule into the project?":
on "Write" the rule goes into the project instructions and the `exec`
model (Opus in the recommended set) becomes the default thread model. If nod is unreachable, the coordinator
reminds the owner to pick the Default environment (it can't pick it
itself). Details: `skills/workflow/projects.md`, section "New project
setup".
