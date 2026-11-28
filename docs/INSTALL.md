# Installing the nod plugin

The plugin is a set of rules (printed at the start of every session) plus
skills such as decision pages. You add it to your claude.ai account once,
and from then on it loads into cloud sessions, Claude Code on your computer
and on a server (see `kit-scheme.svg`).

## 1. claude.ai account (the main step, done once)

1. Open claude.ai/customize/plugins.
2. "Add marketplace" → enter `yboldov/nod`.
3. Enable **nod** in that marketplace's plugin list.
4. Start a **new** session: sessions already open won't get the plugin.

## 2. Cloud sessions (claude.ai/code, the Claude phone app)

Nothing to do: account plugins load into every new cloud session.

## 3. Computer (Claude Code in a terminal or the app)

- Sign in with your **claude.ai account**: `claude auth login` (or `/login`
  inside Claude Code). On start, Claude Code pulls the account plugins once;
  they show up as `nod@…`.
- Claude Code 2.1.273 or newer: `claude --version`, update with
  `claude update`.
- Check: `claude plugin list` should list `nod` with Status: enabled.

## 4. Server

Same as a computer, but it matters **how** Claude Code is signed in:

```
claude auth status --text
```

- Signed in with a claude.ai account → the plugin loads by itself.
- Signed in with an API key (`ANTHROPIC_API_KEY`), a token
  (`ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN`) or `apiKeyHelper` →
  account plugins do **not** load. Either sign in with the account
  (`claude auth login`, remove the key variable) or install manually:

```
claude plugin marketplace add yboldov/nod
claude plugin install nod@nod
```

## First-run setup

After the plugin loads, the first session offers the skill `nod:setup`. It
asks for your name, language and level, personal rules and nod service
address, and writes `~/.config/nod/profile.md` (Windows:
`%USERPROFILE%\.config\nod\profile.md`). For cloud sessions and Claude Code
Projects it gives you the same block to paste into the project instructions
under `nod profile`. Rerun the skill any time to change a field.

## No skill copies in projects

The plugin comes from the account everywhere, so projects keep no copy of
the skills (rule 24 forbids copies).

## What the hooks need

The plugin runs its own commands (checks before commit and push, draft
autosave on `claude/…` branches, a GitHub sync check at session start — see
`features/sync.md`). On a computer or server they need:

- Git 2.31 or newer (`git --version`); on Windows, Git for Windows — without
  its `sh` the hooks won't run and the rules won't print;
- Python 3.7 or newer: `python3`, `python` or `py -3`. On Windows install
  from python.org; the Microsoft Store stub doesn't count;
- a git identity (drafts aren't saved without it), set once:
  `git config --global user.name "NAME"` and
  `git config --global user.email "EMAIL"`.

## Key for decision pages (only with your own nod service)

Without a server, choose `artifacts` in `nod:setup`: decision pages are then
Claude artifacts and this section does not apply.

Decision pages live on a nod service (your own: see `service/nod/`; its address goes into your profile
as `nod_url`, or into `NOD_URL`). To create pages a session
needs a key:

- on a server or laptop: the file `~/.config/nod/key` (on Windows
  `%USERPROFILE%\.config\nod\key`) or the `NOD_KEY` variable;
- in a cloud session: the environment must allow the service's host and
  hold the key. The owner sets this up; the agent never puts a key into an
  environment or a repository.

Check: `python3 plugins/nod/skills/decision-pages/nod.py check`
(on Windows `python` or `py -3`).

## Check that the rules arrived

In a new session ask: "Do you have the nod general rules? Quote rule 6."
`/nod:decision-pages` should also be in the skill list.

## Updating

Rules: `plugins/nod/rules/RULES.md`; skills: `plugins/nod/skills/`. After a
change, bump `version` in `plugins/nod/.claude-plugin/plugin.json` and in
`.claude-plugin/marketplace.json` (otherwise installed copies may not
update). Before committing: `claude plugin validate .` and
`python3 -m unittest discover -s tests`. The plugin must not contain a
`bin/` folder: claude.ai skips such a plugin when syncing.
