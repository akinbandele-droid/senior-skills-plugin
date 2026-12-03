# Writing session summaries

The hooks capture *everything* automatically, but a raw transcript is slow to re-read. A summary
is what makes resuming **instant**: the next session reads 30 lines instead of 3,000. Write it for
a reader who has zero context — a future you.

## When to save

- The user asks ("save this", "remember this", "we'll continue tomorrow").
- A milestone lands: a decision is made, a feature works, a root cause is found.
- Before ending a session that leaves unfinished work, and before a long break in a big task.
- When resuming an old session that has no summary: reconstruct one from the resume brief and save
  it, so the next resume is faster.

Saving replaces the previous summary — **rewrite it cumulatively**, don't append diary entries.

## Template

```markdown
## Goal
One or two sentences: what the user is trying to achieve and why.

## Status
Where things stand right now (done / in progress / blocked) — the single most useful line.

## Decisions (and why)
- Chose X over Y because Z. (Rejected: W — reason.)

## Facts learned
- Non-obvious things discovered: constraints, gotchas, root causes, versions, user preferences.

## Artifacts
- Files: path/to/file.py (what changed) · Branch: feature/x · PR: #123 · Commit: abc1234
- Commands that matter: `make test-integration`

## Open threads
- Questions still unanswered, known bugs, things the user said to do "later".

## Next steps
1. The concrete next action, specific enough to start immediately.
2. …
```

Omit empty sections. Keep it under ~60 lines; link to files rather than pasting code.

## Saving it

```bash
$CM save-summary --title "Stripe checkout: idempotency + webhooks" <<'EOF'
## Goal
...
EOF
```

`save-summary` with no id targets the **current** session (it archives it first if needed). Pass
an id/prefix/`last` to summarise a different one. Use a heredoc with a quoted delimiter (`'EOF'`)
so the shell doesn't expand `$` or backticks in the text.

## Good vs. weak

| Weak | Strong |
|---|---|
| "Worked on auth." | "Moved session auth from JWT-in-localStorage to httpOnly cookies (XSS risk). Login + refresh done; logout still clears only the client." |
| "Fixed the bug." | "Root cause: timezone-naive `datetime.now()` in `billing/cycle.py:88` → invoices dated a day early for UTC+ users. Fixed with `now(tz=UTC)`; regression test added." |
| "Next: continue." | "Next: implement `POST /refunds` reusing `IdempotencyKey` middleware; Stripe test key is in `.env.test`." |

Specific nouns (files, functions, errors, names) also make the session easier to **find** later,
because search matches them.

## Never put in a summary
Secrets, tokens, passwords, or personal data that isn't needed to resume the work. Redaction
catches common token shapes, but don't rely on it.
