---
name: digest
description: The morning digest — one artifact page across all the user's projects (the repositories listed in the profile) showing what waits for the user, what merged and fresh incidents; and, in a Projects chat, the project digest (threads included) posted by the coordinator. Use when a scheduled task asks for the digest, or when the user asks "what is going on", "digest" or "project status" (in the user's language).
---

# Morning digest

## Two digests

**Project digest, in Projects mode** (session-start rules titled "Projects
mode"; the coordinator only; no artifact page). When: the user asks "what is
going on", "digest" or "status" in the project chat (in the user's language). Sources, all
filtered and small:
- `list_threads` with `limit` about 20 (state and title of each thread);
- `nod.py list --status open` (open decision pages, with links);
- open PRs of the project's repository, `perPage` 10, `state: open`;
- merged PRs: `list_pull_requests` `state: closed`, newest first, first
  page only, those merged since the user's previous digest;
- incidents: `docs/incidents/` entries dated since the previous digest
  (one `get_file_contents` of the folder; the old `docs/INCIDENTS.md` is a
  frozen archive, read it only for older dates).
Order (in the user's language, plain words, rule 18 limits: no commands, no progress
chatter): **Waiting for you** first, each item with its link (decision cards,
pages, PRs to merge, requests relayed from threads); **In progress**, one line
per working thread; **Merged**, titles with links; **Mistakes**, fresh
incident entries as written. Empty blocks are left out. It is posted once,
on request; no morning wake in Projects (the morning page below covers
that).

**Morning page across projects** (everything below): the scheduled task
keeps one artifact page for all projects. Projects threads are not visible
to it, so it has no threads block and makes no `list_sessions` call; one
line on the page says that thread states are in each project's chat.

One page, updated in place (same URL every day), **no push
notifications**. If nothing changed since the last version, don't publish
a new one. Page text in the user's language, plain words.

The scheduled task runs daily at the time and time zone the user chose in
the profile (`CRON_TZ=<zone>`). If the user moves, change the task's
schedule (`update_trigger`), not this skill.

## Keep it cheap

The digest runs every day, so every call must be filtered:
- GitHub: open PRs per repository with `perPage` 10, `state: open`;
  merged yesterday from `list_pull_requests` `state: closed`, sorted by
  `updated`, first page only. No diffs, no file contents.
- Incidents: read only the entries of `docs/incidents/` dated since the
  last digest (`get_file_contents` of that folder per repo, then only the
  new files; skip if absent). The old `docs/INCIDENTS.md` is a frozen
  archive: not read.
- Claude news (once a day, small): the Claude Code changelog — only the
  newest entries, e.g. `gh api repos/anthropics/claude-code/contents/CHANGELOG.md
  -H 'Accept: application/vnd.github.raw' | head -80` — and the newest
  titles on the official news pages (claude.com blog/resources, Anthropic
  news, release notes on support.claude.com) via a web-fetch helper asked
  for "titles and dates since <last digest date>". If a source can't be
  reached, write "not checked" for it, don't guess.
- Decision pages waiting: `nod.py list --status open`
  (skill `nod:decision-pages`; it gives each page's title, link
  and "answered N of M"). If the service is unreachable, say "decision
  pages: not checked".

## Content

1. **Waiting for you** (first, most important): decision pages without answers,
   PRs ready to merge — each with a link.
2. **Merged since yesterday**: PR titles with links, per project.
3. **Mistakes**: fresh lines from the incident logs, as written.
4. **What is new at Claude**: only items that matter for the user's work and
   nod — one line each: what changed, what it means for us, with
   the source link. Matters = it replaces or changes something we built
   (threads via `create_session`, messages to the main session, merge
   buttons through the main session, hooks, decision pages, digest), it is
   on the roadmap (e.g. the new Claude projects reaching the user's account),
   or it changes models, prices or limits we rely on. Skip everything
   else. No relevant news → no block.
5. **Quiet**: projects with no activity — one line listing them.

Keep it to one screen on a phone. Counts in the title area
("waiting for you: 3").

## No-change rule

Store a compact snapshot (the list of item keys: PR numbers, page urls, incident lines, the newest Claude news item seen) in the page's database
(`ArtifactData`, collection `state`, doc `last`). Compare with the new
snapshot: identical → don't publish, end the run with one line "no
changes". Different → publish the same file path / `url` and save the
new snapshot.

## Where the page lives

The scheduled task's prompt carries the page URL. Each run: `Artifact`
`read` that URL, build the new version from it, publish with `url`.
The first page was made by hand when the task was set up; if the URL is
missing or broken, make a new plain page (load `artifact-design`; calm,
dense, phone-first; `capabilities: {"db": {}}`; palette below), and send the
new URL to the nod main session so the task's prompt gets fixed.

## Palette (nod dark theme)

The page is dark-first, same look as the decision pages. Define these as
tokens on bare `:root` with `color-scheme: dark`; give the light theme a
calm inverted set under `prefers-color-scheme: light` guarded
`:root:not([data-theme="dark"])` and `:root[data-theme="light"]`:
background `#141513`, cards `#1d1f1c`, soft blocks `#252824`, lines
`#2f322d`, text `#ecebe6`, secondary text `#9c9a92`, accent (good, links,
focus) `#6cc3a6`, attention (waits for the user, fresh incidents) `#e2ad45`.
Use the attention colour only for things that need the user; everything else
stays neutral. System font stack, no custom fonts.
