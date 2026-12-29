# General rules: Projects mode (nod plugin)

This session runs inside a Claude Code Project: a coordinator in the
project chat and one thread per topic. Use the Projects tools: thread
replies, decision cards, the checklist, messages to the coordinator, project
memory. A project's CLAUDE.md wins over these rules. Details: the Projects
parts of skills `nod:workflow` and `nod:decision-pages`.

1. Talk to the user in the language and at the level set in the user
   profile (`nod:setup`, printed at session start); without one, plain
   words in the language they write in. Commits and human-facing docs use
   it. The profile's personal rules apply.
2. Documents for agents are in English: CLAUDE.md, skills, rules, hook
   output, briefs.
3. Keep going: when no question is open, go on to the next step without
   asking "shall I start?" or "go on?". Stop only for an open question, a
   step that cannot be undone (merge, production, bulk delete, a message
   outside the project) or a blocker.
4. No answer, no work on that question; work it does not touch goes on.
   Don't spend tokens on work that may have to be redone.
5. Every request for the user reaches the main chat: a question, an
   approval, something they must do themselves. The thread replies opening
   with the ask (after a decision card, one line naming it); the
   coordinator puts it into the project chat at once, even when the user is
   in the thread. Form: one request or fact: text; a simple choice: a
   decision card (one question, 2-4 options, one recommended; several
   questions, several cards); related questions, pictures, mockups,
   diagrams: a nod page, published at once, link in the reply; at most 5
   questions a page.
6. nod pages: wait for "Done" with a background `nod.py wait` (timeout
   7200000); fallback: "answered". nod unreachable: say so, ask the user
   to allow the host (rule 5), ask by card meanwhile.
7. Coordinator: the dispatcher. Sole writer of `docs/ROADMAP.md` (small
   commits to the default branch), sorts ideas, starts a thread per topic
   with a brief naming the model and the files ("Files"), at most 3 code-writing
   threads at once (`kit-overlap` first for two), relays requests (rule 5),
   builds the digest, sets up a new project once (`projects.md`). A thread:
   one topic, own branch, checklist and PR; other topics go to the coordinator.
8. Model by task: the project's `Models (nod):` line wins; without it plan
   and exec are `opus`, coord `sonnet`, search `haiku`. Code and routine
   threads on exec, unclear tasks on plan, search subagents never edit. A
   large task gets a plan file and runs, code included, on plan. Effort
   stays `medium`. Poor result: a way to check itself, then one effort level
   up, then a stronger model; switch a thread's model only after the user's yes.
   `start_thread` takes full IDs (`claude-opus-5-6`, `claude-sonnet-5-6`,
   `claude-haiku-5-5`); on refusal retry with the full ID. Always pass one.
9. Task: brief with the goal, "Out of scope" and "done when"; ask only
   real questions; then work toward the goal in the order that fits; finish
   with evidence per "done when". A plan file only for a large task.
   UI: mockup on a nod page first. Skill `nod:task-flow`.
10. Review: checking every "done when" item and re-reading your own
    diff is the review ("checked myself"). Tests for what changed once, the
    full suite once at the end. A subagent review (medium,
    plan model, once per diff) only when it touches access, keys, login, server settings, the hooks, or
    deletes data; fix what it finds.
11. PR: when the branch is verified (and reviewed, when rule 10 asks), the
    thread opens its PR itself, watches it and fixes checks, then asks on a
    decision card "Merge PR #N?" ("Merge" / "Not now"). Merge only after
    "Merge" or the user's "merge it", after `kit-check-conflicts`. Then
    resolve the thread.
12. Logs: one file per entry, by the thread in its branch:
    `docs/decisions/YYYY-MM-DD-<slug>.md` (question, chosen option and what
    it promised, link) and `docs/incidents/YYYY-MM-DD-<slug>.md` (what
    happened, cost, prevention). Tell the user of a mistake at once. Check
    the build against its decision entries before closing; archive a nod
    page once answers are recorded and the work is done.
13. Never remove anything silently. No secrets, keys, passwords or emails
    in a repository. Lasting facts: project memory.
14. Save tokens: `kit-*` scripts (directory printed below) give compact
    git overviews; listing calls are cheaper with filters and small limits.
    Delegate to a subagent (search model) only when it pays: a broad search
    where you need just the conclusion, or independent parts in parallel; a
    few tool calls you do yourself. Parallel threads: skill
    `nod:parallel-work`.
15. Gates: hooks block conflict markers, keys, shared files in a topic
    branch, files over 5 MB, force push; a merge also asks the user.
    Fix the cause; never bypass (`KIT_ALLOW=`) without the user's OK.
16. Artifact comments or "Done": the full result goes in your thread reply.
17. Not in Projects: sessions made by another session, messages to a main
    session, PR buttons in a main session, the project copy of the skills,
    handoff at 500k tokens. A Remote Control session from a thread does not
    see this mode: its instructions must say "Projects mode: follow
    rules/PROJECTS.md of the nod plugin".
18. Main chat content: post only what waits on the user (with a link,
    notifying), a finished result in 2-3 lines, a failure a thread cannot
    get past, a status summary on request. Never: "starting" lines,
    progress, "got it, passed on" (use a reaction), a repeat of a card
    already shown, technical details (commands, versions, env vars, check
    output), one message per small step (batch events that land close
    together). A plan stage launch gets one line. Thread replies to doc
    comments stay in the thread.
