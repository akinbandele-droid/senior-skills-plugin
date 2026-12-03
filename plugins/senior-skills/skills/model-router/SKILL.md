---
name: model-router
description: >-
  Automatically match each task to the best-suited Claude model and effort level — Haiku for
  lookups, searches, summaries and mechanical edits; Sonnet for everyday implementation; Opus
  for architecture, hard debugging and security; Fable only on request or escalation — by
  delegating work to tiered subagents (quick-worker, standard-worker, deep-reasoner,
  frontier-reasoner), escalating when a cheap model struggles, and measuring real token use per
  model. A prompt hook classifies every request and injects a one-line routing hint. Use on
  every non-trivial task to choose who does the work; when the user asks which model to use,
  wants to save tokens or cost, asks to "use the right model", "switch models automatically",
  "use haiku/sonnet/opus/fable for this", or wants a token/cost usage report.
---

# Model Router

**Goal: the cheapest model that will do the job *right the first time*.** A cheap model that needs
three retries, or a wrong answer that ships, costs more than doing it once on a stronger model.
So route by two things together — **how much judgement the task needs** and **how many tokens it
will burn** — and escalate quickly when a cheap attempt struggles.

## What happens automatically
1. **Every prompt is classified** by a `UserPromptSubmit` hook (`scripts/route.py hook`) and a
   one-line hint lands in context, e.g. `[model-router] Task tier: quick … Session runs opus:
   delegate self-contained, token-heavy parts to the quick-worker agent…`. Treat it as a
   **suggestion from a keyword heuristic** — your own judgement of the task wins.
2. **Four tiered subagents** ship with the plugin; their descriptions also let Claude Code pick
   them on its own. Each pins a model and effort level:

| Tier | Agent | Model · effort | Use for |
|---|---|---|---|
| quick | `quick-worker` | haiku · low | find/where/list/count, reading many files or logs → condensed summary, renames, typos, formatting, conversions, commit messages |
| standard | `standard-worker` | sonnet · medium | specified features/endpoints, tests, clear bug fixes, contained refactors, scripts, SQL, docs |
| deep | `deep-reasoner` | opus · high | architecture, trade-offs, races/deadlocks/leaks, root cause, security, risky migrations, perf diagnosis, design/PR review |
| frontier | `frontier-reasoner` | fable · high | **only** when the user asks for the most capable model, or `deep` failed on a high-stakes problem |

Agent names may appear namespaced (e.g. `senior-skills:quick-worker`) — use whatever the Agent
tool lists. If the agents aren't available, call a general-purpose agent with the Agent tool's
`model` (and `effort`, where offered) parameters set to the same values.

## The routing decision (do this silently, every task)

1. **Size the judgement.** Could a careful junior do it from a precise instruction? → quick.
   A solid engineer with a clear spec? → standard. Does it need weighing options, deep
   debugging, or is a mistake expensive (security, data, production)? → deep.
2. **Size the token volume.** Lots of reading/searching/log-crunching is where delegation pays
   off most: send it to `quick-worker` and get back a condensed result, so the expensive model
   never reads the raw material.
3. **Decide inline vs. delegate.**
   - **Inline** when the task is small (a few tool calls) — a subagent starts cold, so delegating
     a 30-second job costs *more* than doing it.
   - **Delegate** when the task is self-contained and token-heavy, or needs a *different* tier
     than the session model.
   - **Split** mixed tasks: cheap scout → expensive decision. "Find every call to the payments
     API and assess the security risk" = `quick-worker` collects call sites with context →
     `deep-reasoner` (or the session, if it's Opus) judges risk.
4. **Brief the worker well** — it has none of your context: goal, exact scope (files/paths),
   constraints, what "done" looks like, and the output format you want back. Run independent
   workers in parallel.
5. **Check and escalate.** Spot-check cheap results that matter. If a worker replies
   `NEEDS_ESCALATION:`, returns something wrong, or fails twice, move **one tier up**, passing
   along its findings so nothing is redone. Never escalate to `frontier` without high stakes or
   the user's request — it costs 2× Opus.

**User overrides always win:** "use haiku/sonnet/opus/fable for this" means that tier, no
argument. If the user says cost doesn't matter, bias up a tier; if they say keep it cheap, bias
down and escalate only on failure.

## Switching the main session model
Neither Claude nor a hook can change the *session's own* model — only the user can, via `/model`.
When the hint says the session model is badly mismatched for a run of work (e.g. Opus doing an
hour of renames, or Haiku facing an architecture question), say so **once** in a single line
(`/model sonnet` would suit this), then carry on with delegation. Recommend `opusplan`
(Opus while planning, Sonnet while executing) to users who want this switch automated.
Settings details: `references/setup-and-tuning.md`.

## Measuring savings
`python3 <this-skill-dir>/scripts/route.py usage [--since YYYY-MM-DD] [--project NAME]` reports
calls, input/cache/output tokens and an estimated list-price cost **per model, main session vs.
subagents**, from Claude Code's transcripts. Use it when the user asks what they're spending or
whether routing helps; compare a period before and after. Subscription plans aren't billed per
token, but the report still shows which model consumed the usage limits.
Other commands: `route.py classify "<task>"` (explain a routing decision) · `route.py tiers`.

## Token-saving habits that apply at every tier
- Read with intent: search first (`Grep`/`Glob`), then read only the relevant ranges.
- Keep worker results condensed; ask for paths + line numbers, not file dumps.
- Lower effort on simple steps; reserve high effort for genuinely hard reasoning.
- Don't re-read files or re-derive facts already established in the conversation.
- Stable prompts and context cache well; don't churn them needlessly.
More in `references/routing-rubric.md`.

## Operating principles
- **Right first time beats cheap per call** — judge cost per *completed task*.
- **Never downgrade a correctness-critical step** (security, data integrity, production changes) to save tokens.
- **Be transparent:** if you delegated or escalated, mention it in a few words in your report.
- **The hint is advice, not a command;** heuristics misread some prompts.

## References
- `references/routing-rubric.md` — detailed signals per tier, worked examples, delegation brief template, escalation ladder.
- `references/model-catalog.md` — models, aliases, prices (dated snapshot), effort levels.
- `references/setup-and-tuning.md` — install, settings (`opusplan`, subagent model env vars, effort), turning hints off, customising tiers, troubleshooting.

## Related skills
- **ai-engineering** — model selection, evaluation and cost/latency trade-offs for LLM *products* (API side).
- **software-engineering** — the engineering discipline each worker applies.
- **chat-memory** — pairs well: resumed sessions can be routed to a cheaper tier for routine follow-up.
