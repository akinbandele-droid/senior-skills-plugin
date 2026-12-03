# Routing rubric

## Signals by tier

**quick (Haiku, low effort)** — the answer is verifiable and the path is obvious.
- Lookups: "where is X defined", "which files import Y", "list/count the …"
- Bulk reading with a condensed output: summarise these logs, skim these 40 files for Z
- Mechanical edits: rename, typo, formatting, import order, remove unused code, add comments
- Conversions: JSON↔YAML↔CSV, unit/date/format transforms, boilerplate from a template
- Routine text: commit messages, changelog lines, PR titles

**standard (Sonnet, medium effort)** — a clear goal; competent execution is what matters.
- Implement a specified feature, endpoint, component, CLI, script
- Write or fix tests; fix a bug whose failure points at its cause
- Contained refactors, SQL queries, CI/Docker config, documentation

**deep (Opus, high effort)** — judgement dominates; mistakes are expensive.
- Architecture, system/schema/API design, choosing between approaches
- Intermittent or non-deterministic bugs, concurrency, leaks, root-cause analysis
- Security reviews, auth flows, crypto, threat models
- Risky migrations (production data, frameworks), performance diagnosis
- Reviewing substantial designs or PRs; plans that many later steps depend on

**frontier (Fable, high effort)** — user asked for it, or `deep` failed on something high-stakes.

**Volume modifier:** anything that reads a lot (whole-repo scans, big logs, many files) should
have its *reading* done by `quick-worker` regardless of the task's final tier.

**Stakes modifier:** if being wrong would hit production, security, money, or data integrity,
go one tier up — or at least have a stronger tier review the cheap result.

## Worked examples

| Request | Route |
|---|---|
| "Where do we set the JWT expiry?" | quick (inline if session is already cheap; delegate if it's Opus and the search is broad) |
| "Rename `getUser` to `fetchUser` across the repo" | quick-worker does it; lead spot-checks the diff |
| "Add `POST /refunds` with validation and tests" | standard-worker, with the spec and acceptance criteria |
| "The job queue deadlocks under load sometimes" | deep — inline on Opus, or deep-reasoner from a cheaper session |
| "Find every payments API call and assess the security risk" | split: quick-worker collects call sites + context → deep judges |
| "Summarise these 3 MB of logs and tell me why checkout failed" | quick-worker condenses (errors, timestamps, ids verbatim) → standard/deep diagnoses |
| "Design the multi-tenant billing schema" | deep |
| "Still failing after two fixes; race in the distributed lock" | escalate one tier from whatever tried last; frontier only if deep already failed |
| "Use haiku for this" | quick — the user decided |

## Delegation brief template

```
Goal: <one sentence — what success looks like>
Scope: <files/dirs/commands it may touch; what is off-limits>
Context: <facts already established that it must not re-derive>
Constraints: <conventions, versions, performance/security requirements>
Done when: <acceptance criteria / tests that must pass>
Return: <exact format — e.g. "paths with line numbers, ≤15 lines", "diff summary + test output">
```

A good brief is the biggest token saver in delegation: vague briefs make workers explore,
re-read, and return bloated results.

## Escalation ladder

1. Worker returns `NEEDS_ESCALATION:` → re-run one tier up, passing its findings verbatim.
2. Result fails verification (tests, spot-check, contradiction with evidence) → fix inline if
   trivial; otherwise one tier up.
3. Two failures at the same tier → one tier up; never loop at a tier.
4. `frontier` only with high stakes or the user's request; tell the user before using it.

De-escalate too: once a hard design is settled, implementation of the agreed plan usually goes
back down to standard, and mechanical follow-ups to quick.

## When not to delegate
- The whole job is a handful of tool calls.
- The task depends on rich conversational context that would be expensive to brief.
- Tight edit–test loops where a handoff would break flow.
- The user is actively steering step by step.

## Why the cheap tier still needs a check
Smaller models are fast and accurate on well-specified tasks, but more likely to miss subtle
issues. The lead model owns the final answer: verify anything a cheap worker produced that the
outcome depends on, proportionate to the stakes.
