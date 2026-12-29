# Projects mode (Claude Code Projects)

Read this file when the session-start rules are titled "Projects mode".
The rest of `SKILL.md` (tool, publish, wait, page format, reading answers)
applies too.

## When a card, text or a page

- One request or fact, no choice: plain text in the reply.
- A simple choice: a decision card (one question, 2-4 options, one marked
  recommended, a one-line reason). A card is for a decision that needs no
  picture and no long context. Several simple questions are several cards.
- Several related questions, options with consequences, mockups, diagrams:
  a nod page. At most 5 open questions per page; a sixth means the topic
  has grown: split it and tell the user in one line.

## Publish at once, post the link

When a page is needed, the thread builds and publishes it right away (do
not wait for permission) with `nod.py publish data.json --thread <this
thread's link>` (the link is in the thread's session context, the
`?thread=` link of the PR attribution line; it is remembered, so a new
version needs no flag). The page then shows "Open thread". `publish` prints
a ready line, `For the reply in the thread: Your answer is needed: <topic>, N questions,
<link>`: use it as the opening of the thread reply. The coordinator puts that request into the project
chat at once (rule 5 of the Projects rules), even when the user is reading the
thread. Then start `nod.py wait` in the background as in "The one way".
Work on that topic waits for the answer; other work goes on. After a card,
add a one-line reply naming the card.

A thread started only to build a page for a topic that has not been
planned yet is still a thread of its own: the coordinator starts it with a
brief, as for any topic.

## Messages in the page chat

A message in the page chat (`wait` exit 4) is not a request for the user and
not a reason for a chat message: answer with `nod.py reply` (or change the page on the user's request), do what it prints,
end the turn with no reply to the project chat (rule 18). Details: "The page chat"
in `SKILL.md`.

## nod unreachable

In a cloud session `nod.py check` often fails because the host is not
allowed. Say so in one line and ask the user to allow the nod service host in the
environment's network settings and to provide the key (put the request in
the reply, as in rule 5; do not put the key anywhere yourself). Meanwhile
ask the open questions by cards.

## After the work

Once answers are given and the work is taken, record them in the thread's
branch as `docs/decisions/YYYY-MM-DD-<slug>.md` (format in the Projects
part of skill `nod:workflow`: what the chosen option promised, and
the page link), not in `docs/DECISIONS.md`. When the work on a page is
finished (every answer recorded, the work they asked for done or merged),
archive the page (`nod.py archive <id>`) without asking and tell the user in
one line which page went. Never delete pages. Never archive a page with
unanswered questions or unrecorded answers.
