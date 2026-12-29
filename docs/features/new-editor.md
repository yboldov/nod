# The new editor

Since 1.3.0 new pages open in a new editor with its own inbox: one question
at a time, a review step before sending, the page chat, project memory,
impact warnings and clickable previews. Pages created before the update keep
opening in the classic editor. A page keeps the editor it was created with.

- **Try it without an agent:** "Try demo" in the inbox creates a practice
  page.
- **Settings:** when the agent should ask, how it should explain things, what
  it should take into account, the theme. Per project or for all projects.
- **Project memory:** on the review step you can offer reversible routine
  choices as preferences. Nothing is remembered until you approve it in
  Settings. The agent reads approved preferences with
  `nod.py preferences "Project"`; an exact repeat of a routine question can
  then be skipped. Memory is context, never a permission.
- **Impact:** an option can warn about money, tokens, personal data, security,
  data loss and so on. Questions with such options or with a `risk` other than
  routine are never answered by "Use suggestions".
- **Delivery:** the agent sees the answers only after you send them. Notes and
  chat messages reach it at once.

## Going back to the classic editor

Settings → "Use the classic editor" switches the inbox and all **new** pages
on all devices; the link in the classic inbox leads back. A server started
with `--classic` has no new editor at all, and that link does nothing. The choice is kept in `editor.json` next to
the `pages` folder. The page chat, memory and previews exist only in the new
editor: `nod.py publish --chat` on a classic page is refused.

Fields for agents: `plugins/nod/skills/decision-pages/pilot.md`.
