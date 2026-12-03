# Storage and hooks

## Where memory lives

Default root: `~/.claude/chat-memory/` (follows `CLAUDE_CONFIG_DIR` if set). Override with
`CHAT_MEMORY_DIR` — e.g. a synced folder or a private git checkout.

```
chat-memory/
├── index.json                       # one entry per session; the only file read at startup
└── sessions/
    └── <session-id>/
        ├── transcript.jsonl         # byte-for-byte copy of Claude Code's transcript (NOT redacted)
        ├── conversation.md          # readable dialogue: every user request, Claude's replies,
        │                            #   one line per tool call; secrets redacted
        └── summary.md               # optional, written by Claude via `save-summary`
```

The directory is created with mode `0700`. Writes are atomic (temp file + rename) and the index is
guarded by a lock file, so several Claude Code sessions can run at once safely.

### `index.json` entry fields

| Field | Meaning |
|---|---|
| `title` | Claude Code's AI title, a `/rename` title, or the first request; `pinned_title` (set by `save-summary --title`) wins |
| `cwd`, `project`, `git_branch` | where the session ran; `project` is Claude Code's folder slug for `cwd` |
| `started`, `updated` | ISO timestamps of the first and last message |
| `turns`, `user_messages` | size of the dialogue |
| `first_prompt`, `last_prompt` | the opening and most recent user request (truncated) |
| `files_touched`, `commands_sample` | files edited/written and the last Bash commands — an automatic digest |
| `tags`, `has_summary`, `summary_updated` | user/Claude-managed; preserved across re-archiving |
| `source_transcript`, `signature` | original path, and size+mtime used to skip unchanged transcripts |

## What is (and isn't) rendered into `conversation.md`

Kept: user text, slash commands (as `/name args`), Claude's visible replies, a one-line summary of
each tool call (description, file path, URL, or command). Dropped: hidden thinking, tool *results*,
`<system-reminder>` blocks, subagent (sidechain) chatter, and local command output. All assistant
messages between two user requests are merged into a single Claude turn.

## Hook lifecycle

`hooks/hooks.json` at the plugin root registers four hooks. All call
`chat_memory.py hook`, read Claude Code's hook JSON on stdin, and **always exit 0** so a memory
problem can never block or break a session (errors go to stderr only).

| Event | What happens |
|---|---|
| `SessionStart` | Back-fill this project's transcripts that changed since last archived (catches crashed/killed sessions; time-boxed by `CHAT_MEMORY_BACKFILL_SECONDS`, default 4). Print a short note — count, oldest date, current session id, the 5 most recent sessions here — which Claude Code adds to context. |
| `Stop` | After each Claude reply: archive the current transcript (skipped instantly when unchanged). This is what makes memory survive abrupt exits. |
| `PreCompact` | Archive before context compaction, so the full pre-compaction dialogue is kept. |
| `SessionEnd` | Final archive; optional git sync. |

Re-archiving a session overwrites `transcript.jsonl` and `conversation.md` with the newer, longer
version; `summary.md`, tags, and pinned titles are never touched by hooks.

## Environment variables

| Variable | Default | Effect |
|---|---|---|
| `CHAT_MEMORY_DIR` | `~/.claude/chat-memory` | store location |
| `CHAT_MEMORY_KEEP_RAW` | `1` | `0` = don't keep raw transcripts (more private; disables `restore`) |
| `CHAT_MEMORY_REDACT` | `1` | `0` = don't redact secrets in rendered text and summaries |
| `CHAT_MEMORY_STARTUP_LIMIT` | `5` | sessions listed in the startup note |
| `CHAT_MEMORY_BACKFILL_SECONDS` | `4` | time budget for the startup back-fill |
| `CHAT_MEMORY_AUTOSYNC` | off | `1`/`end` = git sync at SessionEnd; `always` = also after replies, rate-limited |
| `CHAT_MEMORY_SYNC_INTERVAL` | `600` | seconds between `always` syncs |

Set them in the shell, or under `"env"` in `~/.claude/settings.json` so hooks see them.

## Redaction

Rendered text and saved summaries are scrubbed of common secret shapes: private-key blocks, AWS
access keys, `sk-…` API keys, GitHub/Slack/Google tokens, `Bearer` tokens, and
`password=` / `api_key:` / `secret=` style assignments. It is pattern-based — a safety net, not a
guarantee. The raw `transcript.jsonl` is **not** redacted (it must stay valid for
`claude --resume`), so treat the store as sensitive.

## Retention

Claude Code deletes its own transcripts after `cleanupPeriodDays` (default 30). The archive keeps
everything until you `forget` it. Storage is modest — typically tens of KB to a few MB per session;
check with `stats`. As a belt-and-braces measure you can also raise `cleanupPeriodDays` in
`~/.claude/settings.json` so native `/resume` keeps working longer without `restore`.

## Native resume

`claude --resume <id>` (and the `/resume` picker) load a transcript from
`~/.claude/projects/<project-slug>/<id>.jsonl`. `restore` copies the archived raw transcript back
to that path for the session's original `cwd` (or `--cwd`), after which native resume works with
the full original context, however old the session.
