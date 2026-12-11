# Decision pages

Since version 0.12.0 decision pages are made one way in every session kind:
on a dedicated service (your own; the address is `nod_url` in the profile), with a small CLI,
`nod.py`. Earlier there were two ways (a claude.ai artifact page and an HTML
file for server sessions), and neither worked everywhere. Both were removed.

## Without a server

The profile can say `decision_pages: artifacts`. The agent then publishes each
decision page as a Claude artifact (skill `nod:decision-pages`, "Without a
service") and the user's "Done" or comment wakes the session. `nod.py` is not
used.

## How it goes

1. The agent writes `data.json` with questions and pictures and runs
   `nod.py publish`. It gets a link and posts it in chat.
2. The agent starts `nod.py wait` in the background. When "Done"
   is pressed, the session wakes up by itself.
3. The agent reads the answers with `nod.py answers` and starts work.
4. There is always a fallback: write "answered" in chat, and
   the agent reads the answers itself.

## Delivering "Done"

- The wait runs in the background with a 2-hour limit
  (`timeout: 7200000`); otherwise the tool stops it after 30 minutes. On a
  network error `wait` retries at least every 5 seconds.
- A page remembers which session is waiting for it (the last one that ran
  `wait`, by `CLAUDE_CODE_SESSION_ID`). Only that session's read marks the
  answers as taken; if another session (say, the main one) reads them, the
  press stays untaken and the thread still sees it.
- After "Done" the page shows "waiting for the thread to take it" →
  "the thread took the answers"; if nobody takes them within 30 seconds,
  "the thread isn't listening — open it and write "answered"".
- The main session doesn't archive a thread that waits for "Done": an
  archive silently ends the wait.

The service sits behind a login. Without it pages and answers are not
visible; without a key no page can be created.

## What you can do on a page

- Pick an option, including by picture (an option can carry its own image).
- Leave a note at a place: select text or pin a spot on a picture and label
  it "remove", "unclear" or "good". The agent reads notes before starting.
- "Accept all recommendations": one button picks the recommended option
  wherever there is no answer. It does not press "Done".
- See what changed in a new version: one banner on top lists the changes
  with a link to the previous version; the text itself has no marks, and the
  banner disappears on the next visit.
- Paste a screenshot and draw on it (arrow, circle, pen).
- The list of all pages is the service's start page (waiting, answered,
  archive).

## Question formats

Besides picking one of 2–4 options, a question can be:

- **Checkboxes** (`multi`): pick several options; "recommended" marks a
  whole set.
- **Number** (`number`): a slider, a field, 2–3 presets and optional
  preview pictures of the result.
- **A field inside an option** (`input`): "From episode ___" or
  "Other: ___"; typing in the field picks the option.
- **List triage** (`triage`): each item gets "take / later / no" and a note;
  "later" items go to the roadmap.
- **Text edit** (`text`): the agent's draft in a field and a "What changed"
  tab; the agent gets the final text and the list of edits.
- **Placement** (`layout`): drag elements over a screenshot with a finger,
  the mouse or the arrow keys; the agent gets the new positions.
- **Sound and video** in an option or under a question (files uploaded with
  the page).
- **Rating and another round** (`rate`, `again`): 👍/👎 on each option and a
  "None of these fit: show more" button that wakes the agent at once
  (`nod.py wait` exits with code 5) while the other questions keep waiting
  for "Done".

"Accept all recommendations" works in every format. The agent picks the
format from a table in the skill; fields and examples are in
`plugins/nod/skills/decision-pages/formats.md`.

## Mini-threads in notes

Next to "Save", a note has "Ask". The question becomes a mini-thread: the
same background `nod.py wait` that waits for "Done" exits with code 4 and
prints the question with its quote; the session answers with
`nod.py reply <id> <note-id> "text"` and starts `wait` again. The page gets
the reply without reloading. Statuses: "Sent" → "Claude is reading…" → the
reply; if no `wait` listens for 90 seconds, the question is kept and
arrives with "Done". On a wide screen the thread sits in a column on the
right; on a phone it opens as a sheet from the bottom.

## What happens to a page afterwards

When the answers are recorded in `docs/decisions/` and the work is done, the
agent archives the page (doesn't delete it). The log entry links to the
page, so it can be opened later.

## If the service is unreachable

`nod.py check` shows why: no network, the host is closed for the cloud
environment, or no key. The agent then says so plainly and asks the
questions in one chat message (or with buttons). "No answer, no work" still
applies.

## Link to the thread

`nod.py publish data.json --thread <link>` remembers which thread the page
belongs to (only `https://claude.ai/…` links, up to 300 characters; the
server rejects others). The link is kept in `.nod-thread` next to `.nod-id`,
so a new version keeps it. Without the flag, a cloud session uses
`CLAUDE_CODE_REMOTE_SESSION_ID`; with no link nothing is sent. The page
shows "Open thread" in the status line after "Done", and the page list
shows a small "thread" link under the card. In Projects mode `publish`
prints a ready line for the thread's reply: "Your answer is needed: …, N
questions, link".

## What stays an artifact

The digest and prototypes are still published as claude.ai artifacts. For
them the old rule holds: the agent writes its answer to "Done" or a
comment in full in the session, not only in the page's comment thread.

## Where it lives

`plugins/nod/skills/decision-pages/nod.py` is the CLI (Python 3.9+, standard
library only; on Windows run it as `python` or `py -3`). The service is in
`service/nod/`.
