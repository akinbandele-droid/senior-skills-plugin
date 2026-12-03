# Setup, sync, and troubleshooting

## Install as part of the plugin (recommended)

Installing `senior-skills` enables the skill **and** its hooks (`hooks/hooks.json` at the plugin
root) — nothing else to configure. Requires Python 3.8+ on `PATH` as `python3` (or `python`).

Right after installing, capture the sessions Claude Code still has on disk (it deletes them after
30 days by default, so do this once):

```bash
python3 <plugin>/skills/chat-memory/scripts/chat_memory.py import
```

Restart Claude Code; the next session should open with a `[chat-memory] Persistent chat memory is
on…` note in context.

## Standalone install (without the plugin)

1. Copy the `chat-memory` folder to `~/.claude/skills/chat-memory/`.
2. Add the hooks to `~/.claude/settings.json` (absolute path; no `${CLAUDE_PLUGIN_ROOT}` outside
   plugins). Merge into any existing `"hooks"` object:

```json
{
  "hooks": {
    "SessionStart": [{ "hooks": [{ "type": "command", "timeout": 15,
      "command": "python3 ~/.claude/skills/chat-memory/scripts/chat_memory.py hook --event SessionStart" }] }],
    "Stop":         [{ "hooks": [{ "type": "command", "timeout": 30,
      "command": "python3 ~/.claude/skills/chat-memory/scripts/chat_memory.py hook --event Stop" }] }],
    "PreCompact":   [{ "hooks": [{ "type": "command", "timeout": 30,
      "command": "python3 ~/.claude/skills/chat-memory/scripts/chat_memory.py hook --event PreCompact" }] }],
    "SessionEnd":   [{ "hooks": [{ "type": "command", "timeout": 60,
      "command": "python3 ~/.claude/skills/chat-memory/scripts/chat_memory.py hook --event SessionEnd" }] }]
  }
}
```

Don't install both ways at once — sessions would be archived twice (harmless, but wasteful).

## Windows

The plugin hooks try `python3` and fall back to `python`. If neither is on `PATH`, install Python
from python.org with "Add to PATH" ticked. Paths with spaces (e.g. `C:\Users\EMAT MSI\…`) are fine:
the hook commands quote the script path. The store defaults to
`C:\Users\<you>\.claude\chat-memory\`.

## Memory across machines (and ephemeral cloud sessions)

Each machine has its own `~/.claude`, and Claude Code cloud sessions run in throwaway containers.
To share one memory everywhere, keep the store in a **private** git repository:

```bash
# once, on your main machine
git clone git@github.com:<you>/claude-memory.git ~/claude-memory      # a PRIVATE repo
# point chat-memory at it — add to ~/.claude/settings.json:
#   "env": { "CHAT_MEMORY_DIR": "~/claude-memory", "CHAT_MEMORY_AUTOSYNC": "1" }
python3 <skill>/scripts/chat_memory.py import   # seed it
python3 <skill>/scripts/chat_memory.py sync     # commit + pull --rebase + push
```

- `CHAT_MEMORY_AUTOSYNC=1` syncs at the end of each session.
- For **cloud sessions**, where the container can disappear without a clean `SessionEnd`, use
  `CHAT_MEMORY_AUTOSYNC=always` (syncs after replies, at most every `CHAT_MEMORY_SYNC_INTERVAL`
  seconds), have the environment's setup script clone the memory repo, and set `CHAT_MEMORY_DIR`
  in the environment's variables. Or simply ask Claude to run `sync` before you leave.
- When two machines changed `index.json`, `sync` keeps the local version and then rebuilds any
  missing entries from the session folders on disk, so no session is lost (tags made only on the
  other machine for those sessions may need re-adding).

**This repository holds full conversation history, including unredacted raw transcripts.** Keep it
private, restrict who can access it, and prefer `CHAT_MEMORY_KEEP_RAW=0` if you don't need native
`restore` on other machines.

## Troubleshooting

| Symptom | Check |
|---|---|
| No `[chat-memory]` note at startup | Plugin enabled? `/hooks` lists the four hooks? `python3 --version` works in your shell? |
| `list` shows nothing | Run `import`; check `stats` shows the expected memory dir (`CHAT_MEMORY_DIR` set in one place but not another?) |
| A session is missing | It may have had no user messages (empty sessions are skipped), or it was deleted by Claude Code before installation. |
| `restore` says no raw transcript | It was archived with `CHAT_MEMORY_KEEP_RAW=0`; use `show --full` to read it instead. |
| Search misses something | Search is literal substring matching: try the exact error text, file name, or a shorter stem (`migrat` for migrate/migration). |
| Hook seems slow on a huge session | Raise the Stop hook timeout; unchanged transcripts are skipped instantly, so cost is only paid when the session grows. |

Run any command with `--help` for its options.
