"""Stand-in for the `claude` CLI in tests (set CHAT_MEMORY_CLAUDE_BIN to this file).

FAKE_CLAUDE_MODE: ok (default) | nologin | garbage
FAKE_CLAUDE_LOG:  file that receives one JSON line per call (argv, selected env, stdin size/excerpt)
"""
import json
import os
import sys

prompt = sys.stdin.read()
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "argv": sys.argv[1:],
            "env": {k: os.environ.get(k) for k in ("CHAT_MEMORY_DISABLE", "MODEL_ROUTER_HINTS", "CLAUDE_CODE_SIMPLE", "CLAUDECODE")},
            "has_transcript": "<transcript>" in prompt and "</transcript>" in prompt,
            "has_instructions": "## Goal" in prompt,
            "chars": len(prompt),
        }) + "\n")
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
if mode == "nologin":
    print(json.dumps({"type": "result", "is_error": True, "result": "Not logged in · Please run /login"}))
    sys.exit(1)
if mode == "garbage":
    print(json.dumps({"type": "result", "is_error": False, "result": "I cannot help with that."}))
    sys.exit(0)
print(json.dumps({"type": "result", "is_error": False, "total_cost_usd": 0.0012,
                  "result": "## Goal\nFake goal for the test.\n## Status\nDone; token ghp_" + "a" * 36 + " was used.\n"}))
