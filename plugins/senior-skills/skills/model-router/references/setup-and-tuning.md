# Setup and tuning

## What the plugin installs
- `agents/quick-worker.md`, `standard-worker.md`, `deep-reasoner.md`, `frontier-reasoner.md` —
  subagents pinned to haiku/sonnet/opus/fable with low/medium/high/high effort.
- A `UserPromptSubmit` hook in `hooks/hooks.json` running `route.py hook` (stdlib Python 3.8+;
  falls back from `python3` to `python`). It adds roughly 40–60 tokens per prompt and never
  blocks a prompt — on any error it stays silent.

Check with `/agents` (the four workers should be listed) and `/hooks`.

## Recommended settings (`~/.claude/settings.json`)

```json
{
  "model": "opusplan"
}
```
`opusplan` uses Opus while planning and Sonnet while executing — the closest thing to automatic
*main-session* switching that Claude Code offers. Alternatives: `"model": "sonnet"` as an
economical default (the router hands hard parts to `deep-reasoner`), or `"opus"` when quality
matters most (the router hands bulk and mechanical work down to the cheaper workers).

You can also set the session effort with `/effort` or `--effort` (e.g. `medium` for routine days).

## Environment variables

| Variable | Effect |
|---|---|
| `MODEL_ROUTER_HINTS=0` | turn the per-prompt hint off (agents and skill still work) |
| `CLAUDE_CODE_SUBAGENT_MODEL` | Claude Code setting that overrides the model of subagents — **leave it unset**, or every tier runs on that one model and routing stops working |
| `ANTHROPIC_DEFAULT_HAIKU_MODEL` / `…_SONNET_MODEL` / `…_OPUS_MODEL` | pin what an alias resolves to (e.g. on Bedrock/Vertex model IDs); the tiers follow |

## Customising tiers
- **Different model or effort for a tier:** edit the `model:`/`effort:` lines in the agent file
  (or copy it to `~/.claude/agents/` under a new name to override per-user).
- **Restrict a worker's tools:** add a `tools:` line, e.g. `tools: Read, Grep, Glob` to make
  `quick-worker` read-only.
- **Classifier rules:** the keyword rules live at the top of `scripts/route.py` (`DEEP`,
  `STANDARD`, `QUICK`, `FRONTIER`). Test changes with
  `python3 route.py classify "your example prompt"`.

## Standalone install (without the plugin)
Copy the four agent files to `~/.claude/agents/`, the `model-router` folder to
`~/.claude/skills/`, and add to `~/.claude/settings.json`:

```json
{
  "hooks": {
    "UserPromptSubmit": [{ "hooks": [{ "type": "command", "timeout": 10,
      "command": "python3 ~/.claude/skills/model-router/scripts/route.py hook" }] }]
  }
}
```

## Honest limits
- Claude cannot switch the **main session's** model by itself; only `/model`, `--model`,
  settings, or `opusplan` do that. Routing works by **delegating** to pinned subagents.
- Delegation has overhead: each subagent starts without the conversation's context. It saves
  tokens on self-contained, read-heavy or mechanical work — not on tiny tasks.
- The prompt classifier is a keyword heuristic, fast and free but fallible. Claude treats its
  hint as a suggestion.
- Your organisation may restrict which models are available; a tier whose model isn't allowed
  will fail or fall back. Adjust that agent's `model:`.
- The `usage` report estimates cost at list prices from a dated snapshot.

## Troubleshooting

| Symptom | Check |
|---|---|
| No `[model-router]` line in context | `/hooks` shows UserPromptSubmit? `python3 --version` works? `MODEL_ROUTER_HINTS` not `0`? |
| Workers missing from `/agents` | plugin enabled and Claude Code restarted after install/update |
| Every worker runs the same model | `CLAUDE_CODE_SUBAGENT_MODEL` is set — unset it |
| A worker errors on its model | model not enabled for your account/org — change that agent's `model:` |
| Routing feels wrong for your work | tune the rules in `route.py`, or tell Claude your preference ("keep it cheap", "quality first") |
