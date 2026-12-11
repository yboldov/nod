# Question formats on a decision page

Read this when you write `data.json`. Every format keeps the comment field
and screenshots. `nod.py publish` checks the fields and refuses with a clear
line when one is wrong; a missing "recommended" is only a warning, but fix
it. Answers keep `choice` as a readable summary (old tools still read it)
and add exact fields: `choices`, `value`, `inputs`, `items`, `ratings`,
`text`, `positions`. Write titles, labels and texts in the user's language.

## choice (default): pick one

```json
{"id": "where", "title": "Where should the diagram go?", "context": "…",
 "options": [
   {"label": "A: on the right", "desc": "Recommended: visible at once.", "recommended": true},
   {"label": "B: below the text", "desc": "Simpler, but needs scrolling."}]}
```
Exactly one option is recommended. 2–4 options that really differ.

## multi: several at once

```json
{"id": "agents", "title": "Which agents should we connect?", "type": "multi", "max": 3,
 "options": [
   {"label": "Codex", "desc": "Already installed.", "recommended": true},
   {"label": "Claude Code", "desc": "The main one.", "recommended": true},
   {"label": "Gemini CLI", "desc": "Needs a key."}]}
```
"recommended" on every option of the set you advise; "Accept all
recommendations" ticks
that set. Optional `min` and `max`. Answer: `choices` (in option order).

## number: a quantity

```json
{"id": "lines", "title": "After how many lines should an answer fold?", "type": "number",
 "number": {"min": 1, "max": 20, "step": 1, "unit": ["line", "lines"],
   "presets": [{"value": 3}, {"value": 6, "recommended": true}, {"value": 12}],
   "previews": [{"value": 3, "image": "img/l3.png"}, {"value": 6, "image": "img/l6.png"},
                {"value": 12, "image": "img/l12.png"}]}}
```
`min`, `max` required; `step` 1 by default. `unit` is one word or two
forms, singular and plural. 2–3 `presets`, one recommended; a
preset may have its own `label`. `previews` (optional) are pictures of the
result at some values: the page shows the one nearest the chosen value.
Give them when the result is visible (size, length, density, colour).
Answer: `value`.

## input on an option: a value inside the answer

```json
{"label": "From episode", "input": "episode number", "recommended": true}
{"label": "Other", "input": "your own option"}
```
`input` is the field's hint. Works in `choice` and `multi`. Typing in the
field picks its option. Add "Other" only when your list may miss the
user's answer; otherwise the comment field covers it. Answer: `inputs`
{option label: text}.

## triage: a verdict per item

```json
{"id": "scope", "title": "What goes into version 0.5?", "type": "triage",
 "context": "\"Later\" goes to the roadmap as a line.",
 "items": [
   {"id": "voice", "label": "Voice from the button", "desc": "Records on a long press.", "recommended": "take"},
   {"id": "chute", "label": "Parachute", "desc": "2 days of work.", "recommended": "later"}]}
```
Up to 40 items; each `id` unique (Latin letters, digits, `-`, `_`),
`recommended` is `take`, `later` or `no`. Each item has its own note field.
The question counts as answered once every item has a verdict. Answer:
`items` {id: {verdict, note}}. After "Done", items marked `later` go to
the roadmap (SKILL.md, "How to read answers"). One triage replaces several
"what do we take" questions and counts as one question of the five.

## audio and video: listen and watch on the page

```json
{"id": "music", "title": "Farm music",
 "media": [{"src": "vid/now.mp4", "caption": "How the game looks now"}],
 "options": [
   {"label": "A: Fingerpickin'", "audio": "snd/a.mp3", "desc": "Recommended: calm.", "recommended": true},
   {"label": "B: Hoedown", "audio": "snd/b.mp3"}]}
```
Only files uploaded with the page: mp3, ogg, m4a, wav, mp4, webm, together
with the pictures at most 30 MB. Get the file yourself (download it, record
it, cut a short piece); never a link to another site. `audio` or `video` on
an option puts a player under it; `media` on the question shows players
under the context. Starting one player pauses the others.

## rate and again: rounds of variants

```json
{"id": "icon", "title": "Icon: which variant?", "rate": true, "again": true,
 "options": [{"label": "V3: wave", "image": "img/v3.png", "recommended": true},
             {"label": "V1: button", "image": "img/v1.png"}]}
```
For `choice` and `multi`. `rate` adds 👍/👎 under every option (answer:
`ratings` {label: up|down}). `again` adds "↻ None of these fit: show more" with
a field for what to change. Pressing it wakes you at once: `wait` exits 5 and
prints "ANOTHER ROUND", the question id and the user's words. Then make the
next round: keep 👍 options, drop 👎 ones, add new ones in the spirit of
those words, publish the same `data.json` again with the same question id,
and start `wait` again. The other questions keep waiting for "Done".

## text: the user edits your draft

```json
{"id": "desc", "title": "Game description on the store page", "type": "text",
 "draft": "Wash muddy pigs, cows and sheep on your own farm! …"}
```
Up to 20 000 characters. The page shows the draft in a field and a tab
"What changed" with the difference. "Accept all recommendations" and "Keep as is" take the
draft unchanged. Answer: `text`; `nod.py answers` prints each edit ("old"
→ "new", added, removed) and the final text. Learn from the edits: they
show what the user did not like, and apply that to similar texts.

## layout: the user drags elements over a picture

```json
{"id": "buttons", "title": "Where should the buttons go?", "type": "layout",
 "layout": {"image": "img/screen.png", "items": [
   {"id": "jump", "label": "Jump", "x": 0.8, "y": 0.75},
   {"id": "coins", "label": "Coins", "x": 0.1, "y": 0.08}]}}
```
`image` is a screenshot or mockup; up to 20 items. `x` and `y` are the
centre of the element as a share of the picture's width and height from the
top left corner (0–1); put the elements where you propose them. Answer:
`positions` {id: {x, y}}; `nod.py answers` prints old and new positions and
the direction ("higher and to the left").
