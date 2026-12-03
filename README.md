# Senior Skills — Claude Code plugin

A single installable plugin bundling **27 senior-level, cross-linked skills** that cover the
full lifecycle of designing, building, shipping, securing, and verifying software and data —
plus **persistent chat memory**, so Claude can recall and resume any past session, and
**automatic model routing**, so each task runs on the best-suited (and cheapest adequate) model.

This repository is also a **plugin marketplace** (one plugin: `senior-skills`).

## What's inside (27 skills)

**Build & engineer:** `software-engineering` · `data-engineering` · `data-analyst` · `ai-engineering`
**Databases:** `database-design` · `sql-development` · `database-administration` · `database-security`
**Design:** `ui-ux-design` · `web-design` · `graphic-design`
**Ship & operate:** `devops-infra` · `cloud-security`
**Quality & docs:** `qa-testing` · `advanced-software-testing` · `technical-writing`
**Secure, defend & govern:** `security-review` · `cyber-security-analyst` · `grc-analyst` · `incident-response` · `osint-recon` · `pentest` · `web-pentest` · `api-pentest` · `mobile-pentest`
**Memory, continuity & efficiency:** `chat-memory` · `model-router`

Each skill is a lean `SKILL.md` (core workflow + principles) plus `references/*.md` loaded on
demand. They auto-trigger when a task matches, or you can invoke one with `/<skill-name>`.
See `plugins/senior-skills/README.md` for the full index and how they fit together.

> `chat-memory` ships **hooks** (`plugins/senior-skills/hooks/hooks.json`) that archive every
> Claude Code session to `~/.claude/chat-memory/` automatically (needs Python 3.8+). After
> installing, run its `import` command once to capture existing sessions — see
> `plugins/senior-skills/skills/chat-memory/references/setup-and-sync.md`. It also writes automatic
> summaries (sign the `claude` CLI in once: `claude auth login`), can keep encrypted copies of raw
> transcripts for syncing (`backup-key init`), and imports claude.ai chat exports (`import-claude-ai`).
> Tests: `python -m unittest discover -s tests`.
>
> `model-router` ships **four subagents** (`plugins/senior-skills/agents/`: `quick-worker` = Haiku,
> `standard-worker` = Sonnet, `deep-reasoner` = Opus, `frontier-reasoner` = Fable) and a prompt
> hook that suggests which tier should handle each request. Tip: set `"model": "opusplan"` in
> settings. See `plugins/senior-skills/skills/model-router/references/setup-and-tuning.md`.

> The security-testing skills (`pentest`, `web-pentest`, `api-pentest`, `mobile-pentest`,
> `osint-recon`) are **authorization-gated**: they require confirmed authorization and an agreed
> scope before any active testing.

## Install

From Claude Code, add this folder as a marketplace, then install the plugin:

```bash
/plugin marketplace add C:\Users\EMAT MSI\NexoraWork\senior-skills-plugin
```

```bash
/plugin install senior-skills@nexora-skills
```

Then restart Claude Code if prompted. The skills become available across all your projects.

To update after editing skills, bump the versions in `.claude-plugin/marketplace.json` and
`plugins/senior-skills/.claude-plugin/plugin.json`, then:

```bash
/plugin marketplace update nexora-skills
```

## Share it

Push this folder to a Git repository, then others can install with:

```bash
/plugin marketplace add <owner>/<repo>
```

```bash
/plugin install senior-skills@nexora-skills
```

## Layout

```
senior-skills-plugin/
├── .claude-plugin/
│   └── marketplace.json          # marketplace manifest (lists the plugin)
├── plugins/
│   └── senior-skills/
│       ├── .claude-plugin/
│       │   └── plugin.json        # plugin manifest
│       ├── agents/                # model-router's tiered subagents (haiku/sonnet/opus/fable)
│       ├── hooks/
│       │   └── hooks.json         # chat-memory + model-router hooks (auto-enabled with the plugin)
│       ├── skills/                # the 27 skill folders (SKILL.md + references/ [+ scripts/])
│       └── README.md              # full skills index & how they fit together
└── README.md                      # this file
```

## Notes

- `author` / `owner` are set to a neutral placeholder (`Nexora`) — edit them in the two manifest
  files to your name/handle before sharing.
- License is set to MIT in `plugin.json`; change if you prefer.
- The skills are a **copy** taken from `~/.claude/skills`. The originals there still work on their
  own; this plugin makes the set installable/shareable as one unit. If you keep editing the
  originals, re-copy them into `plugins/senior-skills/skills/` to refresh the plugin.
