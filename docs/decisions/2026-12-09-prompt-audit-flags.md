## Prompt audit: what to do with the flagged rules
- Review before merge (rule 8) → Only for sensitive changes: a subagent reviews only changes to access, keys, login, server settings, hooks and data deletion; every other change the session checks itself with tests.
- Model roles (rule 6) → Roles as the default: the brief still names the execution model and the roles stay, but a session may deviate and say why (e.g. do a short search itself).
- Context limit (rule 21) → Raise to 500k: fewer handoffs and less lost detail; a reply on a long context costs about $0.04 more.
- "No answer, no work" (rule 4) → As in Projects: standalone mode adds "work the answer cannot change goes on".
- T3 Code mode in the skills → Separate topic: a roadmap line and its own brief with questions (how to create threads, message the main session and wait for "Done" in T3 Code).
- Assumptions accepted without notes: rule 20 stays as is; the same edits go into PROJECTS.md.
- Page: https://nod.boldov.me/p/nod-audit-promptov-chto-delat-s-pometkami-e8dc
