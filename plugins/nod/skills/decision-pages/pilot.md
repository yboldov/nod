# The new editor: extra fields

Write in the user's language. Keep the existing question formats, including
`label`, `desc` and `recommended`. Use a consistent `project`. Prefer short,
plain context. Match the saved level (beginner, builder, expert). Add alternate
explanations only if a technical question needs them. Use a prototype only
when trying the flow helps. Don't duplicate a static mockup in every format.

For consequential options, name the concrete effect and who pays or is
affected. Distinguish development tokens from recurring runtime tokens.
Mention new infrastructure, security, access and data handling. Do not invent
numbers. Set the question risk even when the option also has an impact.

## Explanations, consequences and clickable previews

Add this field to a question. The device starts on the saved explanation
level and lets the user switch in place. Each string is at most 500 characters.

```json
{"explanations":{"beginner":"Pick a time of day first, like choosing an aisle before a product.","builder":"Grouping shortens the list at the cost of a tap.","expert":"Filter slots by local hour before rendering."}}
```

Add these fields to an option. All text is plain text. Use up to 12 screens
and 12 actions per screen. Each action goes to a zero-based screen index.
The first screen is 0. No script, URL, form submission or external resource
is supported. A prototype click never submits an answer.

```json
{
  "prototype":[
    {"title":"Time of day","actions":[{"label":"Evening","to":1}]},
    {"title":"Evening","actions":[{"label":"18:00","to":2}]},
    {"title":"18:00 selected","body":"This preview does not reserve a place."}
  ]
}
```

Use an optional `impact` object only for consequences likely to change the decision.
Give each consequence one short, concrete sentence. Prefer one or two fields.
Highlight the delta from the current product. Skip ordinary pros and cons.
For example, if the proposed feature sends every document for summarization:

```json
{"impact":{"tokens":"Every edit resends the full document, including unchanged sections.","privacy":"A third-party model receives the full document."}}
```

Other fields include `security` (broader permissions), `loss` (irreversible data
loss), `cost` (fees with assumptions and period), `architecture` (new background
jobs, queues or services to operate), `reliability` (outages or latency),
`lock_in` (a costly migration) and `risk` (another concrete material risk).
These warnings require a personal decision even when risk was marked routine.
Use plain language. Avoid vague statements like “more complex” or “high usage”.
For trivial changes omit timing. Only for meaningful differences in expected
agent runtime set `compare_agent_time: true` on the question and provide
`impact.agent_time` as a localized range on each option. The UI hides incomplete
or identical comparisons. Legacy `time` strings are accepted but hidden.

## Screening

Use `always_ask: true` to force a fresh decision. For an intentional duplicate
in one page, set `duplicate_of` to the earlier question ID. Only exact,
routine, reversible matches can be collapsed. Distinct question IDs alone
never imply duplication. The connectors send `screen: true` on publish.
Read the returned `omitted` list. A `duplicate_of` entry references the
remaining question, and a `preference` entry is prior guidance only.
A response with `no_page: true` has no page ID to wait on.
