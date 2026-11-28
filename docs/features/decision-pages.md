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
