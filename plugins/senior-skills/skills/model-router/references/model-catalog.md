# Model catalog

Aliases in Claude Code (`/model`, `--model`, subagent `model:` frontmatter) always point at the
latest model of each family, so the router uses aliases and never needs editing when models update.

| Alias | Current model (Dec 2026) | List price in / out per MTok* | Best at |
|---|---|---|---|
| `haiku` | Claude Haiku 5.5 (`claude-haiku-5-5`) | $0.10 / $0.50 | speed and volume: lookups, extraction, summaries, mechanical edits |
| `sonnet` | Claude Sonnet 5.5 (`claude-sonnet-5-5`) | $2 / $10 | everyday coding and agent work: speed + capability |
| `opus` | Claude Opus 5.5 (`claude-opus-5-5`) | $4 / $20 | complex reasoning, architecture, hard debugging, high-stakes review |
| `fable` | Claude Fable 5.2 (`claude-fable-5-2`) | $8 / $40 | the most demanding reasoning and long-horizon agentic work |
| `opusplan` | Opus in plan mode, Sonnet when executing | — | automatic plan/execute split for the main session |

\*First-party API list prices, snapshot 2026-11-03; Haiku 5.5's price is for prompts up to 100K
tokens. Cache reads are far cheaper than fresh input (e.g. $0.20/MTok on Opus 5.5, $0.10 on
Sonnet 5.5). Prices change — check Anthropic's pricing page before quoting figures to anyone.
Subscription plans (Pro/Max/Team) are not billed per token, but higher tiers consume usage
limits faster, so routing still stretches what you get.

Relative cost of one output token: Haiku 1× · Sonnet 20× · Opus 40× · Fable 80×.
That spread is why moving bulk reading and mechanical work to Haiku is the single biggest saving.

## Effort levels
`low` · `medium` · `high` · `xhigh` · `max`. Effort trades thoroughness for tokens *within* a
model: lower effort means fewer, more consolidated tool calls and terser output. Before jumping
to a bigger model, consider whether the current one at higher effort suffices — and vice versa:
a strong model at low effort can beat a weaker model at high effort on routine work.
The router's defaults: quick=low, standard=medium, deep=high, frontier=high. Use `xhigh`/`max`
only for problems where correctness clearly outweighs cost.

## Context windows
Current Haiku, Sonnet, Opus and Fable models have 1M-token context windows. A big window is not
a reason to fill it: cost scales with tokens read, and focused context also produces better answers.
