# T3 Code mode

The third mode of the kit, next to plain sessions and Projects mode.

**How the mode is chosen.** If the session has the variable
`T3CODE_THREAD_ID` (T3 Code sets it in each of its threads), the
`session_start.py` hook prints `rules/T3.md` (and the user profile, as in
the other modes). Projects mode wins: if both variables are set, the
Projects rules are printed. Without Python, `hooks/run.sh` does the same.

**What differs in T3.**
- The user opens the threads. A session never creates a thread unless the
  user asks in their own words. A new topic becomes a roadmap line and one
  sentence to the user.
- Large or parallel parts of a topic go to child work inside the thread:
  subagents (always with an explicit model) or child tasks
  (`delegate_task`).
- There is no dispatching main session: each thread keeps its own brief,
  questions, PR and logs, and writes its roadmap line straight to the
  default branch.
- The thread shows the PR and merge buttons itself; the PR is opened,
  watched and merged with T3's tools.
- No handoff at 500k tokens: the platform compacts context. The
  `context_guard.py` hook stays silent about the handoff but still reminds
  about an expired prompt cache after a break of over an hour.

Details for agents: `plugins/nod/skills/workflow/t3.md` and
`plugins/nod/skills/decision-pages/t3.md`.
