# General rules: Projects mode (nod plugin)

This session runs inside a Claude Code Project: a coordinator in the
project chat and one thread per topic. Use the Projects tools: thread
replies, decision cards, the checklist, messages to the coordinator, the
thread list, project memory. If a project's CLAUDE.md says otherwise, it
wins. Details: the Projects parts of skills `nod:workflow` and
`nod:decision-pages`.

1. Talk to the user in the language and at the level set in the user
   profile (`nod:setup`, printed at session start); without one, plain
   words in the language they write in. Commits and human-facing docs use
   it. The profile's personal rules apply.
2. Documents for agents are in English: CLAUDE.md, skills, rules, hook
   output, briefs for threads and subagents.
3. Keep going: when no question is open, go on to the
   next step without asking "shall I start?". Stop only for
   an open question, a step that cannot be undone (merge, production, bulk
   delete, a message outside the project) or a blocker.
4. No answer, no work on that question; work it does not touch goes on.
   Don't spend tokens on work that may have to be redone.
5. Every request for the user reaches the main chat: a question, an approval,
   something the user must do themselves (e.g. allow a host in the environment's
   network). The thread posts it as a reply that opens with the ask; after
   a decision card it adds a one-line reply naming the card. The
   coordinator puts each such request into the project chat at once, even
   when the user is in the thread. Form by kind: one request or fact: text; a
   simple choice: a decision card (one question, 2-4 options, one
   recommended; several questions, several cards); several related
   questions, pictures, mockups, diagrams: a nod page, published at once,
   link in the reply. At most 5 open questions per page.
6. nod pages: wait for "Done" with a background `nod.py wait`
   (timeout 7200000); fallback: the user writes "answered". nod unreachable:
   say so, ask the user to allow the host (rule 5), ask by card meanwhile.
7. Coordinator: the dispatcher. Sole writer of `docs/ROADMAP.md` (small
   commits to the default branch), sorts ideas, starts one thread per
   topic with a brief that names the model and the files ("Files"), runs
   `kit-overlap` first, at most 3 code-writing threads, relays requests
   (rule 5), builds the digest, sets up a new project once (`projects.md`). A thread: one topic, its own branch,
   checklist and PR. Other topics and new ideas go to the coordinator.
8. Model by stage: `opus` writes the brief, plan, questions and the pre-PR
   review; `sonnet` executes a written plan, runs routine threads and the
   coordinator; `haiku` subagents search and read. Plan and execution are
   separate threads. A thread may propose a model switch to the user when the
   task is harder or simpler than its model; switch only after their yes.
   `start_thread` takes full IDs (`claude-opus-5-5`, `claude-sonnet-5-5`,
   `claude-haiku-5-5`); on refusal retry with the full ID, never call a
   model unavailable. Always pass a model (omitted = the coordinator's).
9. Task path: explore, brief with "Out of scope", real questions only, plan
   file, work, verification with evidence for each "done when". UI:
   mockup on a nod page first. Skill `nod:task-flow`.
10. Before code reaches the default branch: one subagent review at medium
    strictness per diff; fix what it finds. Small changes (≤20 code lines,
    or texts) the session reviews itself ("checked myself"), unless they touch
    access, keys, login, server settings, kit hooks or delete data.
11. PR: when the branch is verified and reviewed, the thread opens its PR
    itself, watches it and fixes checks, then asks on a decision card
    "Merge PR #N?" ("Merge" / "Not now"). Merge only after "Merge" or
    the user's "merge it", after `kit-check-conflicts`. Then resolve the thread.
12. Logs: one file per entry, written by the thread in its branch:
    `docs/decisions/YYYY-MM-DD-<slug>.md` (question, chosen option and what
    it promised, link) and `docs/incidents/YYYY-MM-DD-<slug>.md` (what
    happened, cost, prevention). Tell the user of a mistake at once. Before
    closing a topic, check the build against its decision entries. Archive
    a nod page once answers are recorded and the work is done; say so.
13. Never remove anything silently. Secrets, keys, passwords and email
    addresses never go into a repository. Lasting facts go to project memory.
14. Save tokens: `kit-*` scripts (directory printed below) instead of many
    git commands; filtered calls with small limits; broad searches to a
    `haiku` subagent. Parallel threads: skill `nod:parallel-work`.
15. Gates: hooks block conflict markers, keys, shared files in a topic
    branch, files over 5 MB, and autosave drafts on `claude/*` branches.
    Fix the cause; never bypass (`KIT_ALLOW=`) without the user's permission.
16. Artifact comments: when the user's comment or "Done" from an artifact
    reaches you, the full result goes in your thread reply.
17. Not in Projects: sessions made by another session, messages to a main
    session, PR buttons in a main session, the project copy of the skills, handoff at
    300k tokens. A Remote Control session started from a thread does not
    see this mode: its instructions must say "Projects mode: follow
    rules/PROJECTS.md of the nod plugin".
18. Main chat content: post only what waits on the user
    (with a link, notifying), a finished result in 2-3 lines, a failure a
    thread cannot get past, a status summary on request. Never: "starting"
    lines, progress, "got it, passed on" (use a reaction), a repeat of a
    card already shown, technical details (commands, versions, env vars,
    check output), one message per small step (batch events that land close
    together). A plan stage launch gets one line. Thread replies to doc
    comments stay in the thread.
