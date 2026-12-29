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
3. The agent reads the answers with `nod.py answers` and starts work. If
   every question is answered it stops waiting; if some are left open, it
   waits again at once.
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
- Accept the recommendations: one button picks the recommended option
  wherever there is no answer. It does not send the answers and, in the new
  editor, skips questions with serious consequences.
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

Accepting the recommendations works in every format. The agent picks the
format from a table in the skill; fields and examples are in
`plugins/nod/skills/decision-pages/formats.md`.

## The page chat

Pages in the new editor (`new-editor.md`) have a chat with the agent, one
conversation per page. On a screen 1100 pixels or wider it is open on the
right and can be collapsed; on a narrower one the "Chat" button opens it, on
a phone it takes the whole screen.

- **A question about a place.** Select text or mark a spot on a picture and
  press "Ask": the question goes to the chat with the quote. "Save" still
  leaves an ordinary note.
- **The agent changes the page on request.** `nod.py publish data.json --chat
  "what changed"`: the open page updates without reloading; answers to
  unchanged questions stay, a changed question is asked again.
- **Sending.** On a computer Enter sends and Shift+Enter starts a new line.
  On a phone or tablet Enter starts a new line and the button sends.
- **Pictures.** Up to 5 per message: paste, the "+" button or drag and drop.
  `wait` downloads the pictures of new messages and prints their paths.
- **Status.** Waiting for the agent, thinking, answered. If nobody listens for
  90 seconds, the page says so and keeps the message.
- **The end.** Once everything is answered and sent, the chat closes and
  points to where the agent works. An archived page keeps it readable.

Inside: messages live in the page's `chat.json`; `wait` exits with code 4 and
returns all new messages with up to 20 last ones for context. Limits: 500
messages, 5000 characters each. Browser test: `tests/e2e/chat.py`.

## Mini-threads in notes (classic editor and older pages)

In the classic editor "Ask" in a note starts a mini-thread: the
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

## Limited keys

`NOD_LIMITED_KEYS="helper=/secrets/helper-key"` on the server gives an agent
its own key that sees and changes only the pages it published. Any other page
looks missing to it, and project memory is not shown. `NOD_KEY_FILE` tells
`nod.py` where its key is; `NOD_AGENT` adapts the waiting hint to an agent
that is not Claude Code (`codex`).

## Where it lives

`plugins/nod/skills/decision-pages/nod.py` is the CLI (Python 3.9+, standard
library only; on Windows run it as `python` or `py -3`). The service is in
`service/nod/`.
