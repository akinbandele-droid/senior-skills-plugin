#!/usr/bin/env python3
"""chat-memory: permanent, searchable memory of every Claude Code session.

Stdlib only; works on Linux, macOS and Windows (Python 3.8+).

Storage (default ~/.claude/chat-memory, override with CHAT_MEMORY_DIR):
    index.json                      one entry per session (metadata + digest)
    sessions/<id>/transcript.jsonl  raw copy of the session transcript (permanent)
    sessions/<id>/conversation.md   readable rendering of the dialogue (secrets redacted)
    sessions/<id>/summary.md        Claude-written digest (decisions, facts, next steps)

Commands (run with --help for details):
    hook            entry point for Claude Code hooks (reads hook JSON on stdin)
    archive         archive one transcript (or the current session)
    import          backfill every transcript Claude Code still has on disk
    list            list archived sessions (this project by default)
    search          full-text search across all sessions
    show            print one session's summary, digest and recent turns
    resume          print a resume brief to continue a past session
    restore         put an archived transcript back so `claude --resume <id>` works
    save-summary    store a summary for a session (text from --file or stdin)
    tag             add tags to a session
    forget          permanently delete a session from memory
    stats           storage statistics
    sync            git commit/pull/push the memory dir (if it is a git repo)
    whoami          print the current session id for this working directory
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

VERSION = "1.0.0"

# --------------------------------------------------------------------------- paths


def claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude")).expanduser()


def memory_root() -> Path:
    env = os.environ.get("CHAT_MEMORY_DIR")
    root = Path(env).expanduser() if env else claude_home() / "chat-memory"
    (root / "sessions").mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def projects_dir() -> Path:
    return claude_home() / "projects"


def io_path(path) -> Path:
    """Path to hand to open/stat/copy. On Windows, Claude Code's project folder names can push a transcript
    past the 260-character MAX_PATH limit (deep working folders); unless the LongPathsEnabled policy is on,
    those files then fail with WinError 3. The extended-length prefix (\\\\?\\) lifts the limit. Paths shown
    to the user and stored in the index stay in the normal form."""
    p = str(path)
    if os.name != "nt" or p.startswith("\\\\?\\"):
        return Path(p)
    full = os.path.abspath(p)
    if len(full) < 240:
        return Path(p)
    if full.startswith("\\\\"):  # UNC share: \\server\share\... -> \\?\UNC\server\share\...
        return Path("\\\\?\\UNC\\" + full[2:])
    return Path("\\\\?\\" + full)


def project_slug(cwd: str) -> str:
    """Claude Code's folder name for a working directory under ~/.claude/projects."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd or "")


def env_flag(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() not in ("0", "false", "no", "off", "")


# --------------------------------------------------------------------------- locking / io


class Lock:
    """Portable advisory lock (O_EXCL lock file) so concurrent sessions don't clobber index.json."""

    def __init__(self, root: Path, timeout: float = 10.0):
        self.path = root / ".lock"
        self.timeout = timeout
        self.held = False

    def __enter__(self):
        deadline = time.time() + self.timeout
        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                self.held = True
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 30:  # stale lock
                        self.path.unlink()
                        continue
                except OSError:
                    continue
                if time.time() > deadline:
                    return self  # best effort: proceed without the lock
                time.sleep(0.05)

    def __exit__(self, *exc):
        if self.held:
            try:
                self.path.unlink()
            except OSError:
                pass


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-%d" % os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def load_index(root: Path) -> dict:
    path = root / "index.json"
    if not path.exists():
        return {"version": 1, "sessions": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data.setdefault("sessions", {})
        return data
    except (OSError, ValueError):
        # Corrupt index: keep a copy and rebuild lazily from what we archive next.
        try:
            shutil.copy2(path, root / ("index.corrupt-%d.json" % int(time.time())))
        except OSError:
            pass
        return {"version": 1, "sessions": {}}


def save_index(root: Path, index: dict) -> None:
    atomic_write(root / "index.json", json.dumps(index, indent=1, ensure_ascii=False, sort_keys=True))


# --------------------------------------------------------------------------- redaction

_SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED PRIVATE KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED AWS KEY]"),
    (re.compile(r"\b(sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,})"), "[REDACTED API KEY]"),
    (re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b"), "[REDACTED GITHUB TOKEN]"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), "[REDACTED SLACK TOKEN]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"), "[REDACTED GOOGLE KEY]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]{20,}=*"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b((?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token)\s*[=:]\s*)(['\"]?)[^\s'\"]{6,}\2"), r"\1[REDACTED]"),
]


def redact(text: str) -> str:
    if not env_flag("CHAT_MEMORY_REDACT", True):
        return text
    for pat, repl in _SECRET_PATTERNS:
        text = pat.sub(repl, text)
    return text


# --------------------------------------------------------------------------- transcript parsing

_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_CMD_NAME = re.compile(r"<command-name>(.*?)</command-name>", re.S)
_CMD_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
_NOISE_TAGS = re.compile(r"</?(?:command-message|command-name|command-args|local-command-stdout|local-command-stderr)>")


def _clean_user_text(text: str) -> str:
    text = _REMINDER.sub("", text)
    name = _CMD_NAME.search(text)
    if name:
        args = _CMD_ARGS.search(text)
        return ("%s %s" % (name.group(1).strip(), args.group(1).strip() if args else "")).strip()
    if text.lstrip().startswith("<local-command-stdout>"):
        return ""
    return _NOISE_TAGS.sub("", text).strip()


def _tool_summary(name: str, inp: dict) -> str:
    if not isinstance(inp, dict):
        return name
    for key in ("description", "file_path", "notebook_path", "pattern", "url", "query", "command", "prompt", "skill"):
        val = inp.get(key)
        if isinstance(val, str) and val.strip():
            val = " ".join(val.split())
            return "%s: %s" % (name, val[:140] + ("…" if len(val) > 140 else ""))
    return name


def parse_transcript(path: Path) -> dict:
    """Turn a Claude Code JSONL transcript into turns + metadata."""
    turns = []  # dicts: role, ts, text, tools
    meta = {
        "session_id": path.stem, "title": "", "cwd": "", "git_branch": "", "started": "", "updated": "",
        "claude_version": "", "entrypoint": "",
    }
    files_touched, commands = [], []

    with open(io_path(path), encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            t = d.get("type")
            if d.get("sessionId") and meta["session_id"] == path.stem:
                meta["session_id"] = d["sessionId"]
            if t in ("ai-title", "custom-title", "summary"):
                title = d.get("customTitle") or d.get("aiTitle") or d.get("summary") or ""
                if title and (t == "custom-title" or not meta["title"] or t == "ai-title"):
                    meta["title"] = str(title).strip()
                continue
            if t not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta"):
                continue
            ts = d.get("timestamp") or ""
            if ts:
                meta["started"] = meta["started"] or ts
                meta["updated"] = ts
            meta["cwd"] = d.get("cwd") or meta["cwd"]
            meta["git_branch"] = d.get("gitBranch") or meta["git_branch"]
            meta["claude_version"] = d.get("version") or meta["claude_version"]
            meta["entrypoint"] = d.get("entrypoint") or meta["entrypoint"]
            msg = d.get("message") or {}
            content = msg.get("content")

            if t == "user":
                texts = []
                if isinstance(content, str):
                    texts.append(content)
                elif isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "text":
                            texts.append(block.get("text", ""))
                        # tool_result blocks are tool output, not the user speaking: skip
                text = _clean_user_text("\n".join(texts))
                if text:
                    turns.append({"role": "user", "ts": ts, "text": text, "tools": []})
                continue

            # assistant: streamed as several entries (one per block, and one per tool round-trip);
            # everything between two user prompts becomes a single Claude turn.
            if not turns or turns[-1]["role"] != "assistant":
                turns.append({"role": "assistant", "ts": ts, "text": "", "tools": []})
            cur = turns[-1]
            if isinstance(content, str):
                cur["text"] = (cur["text"] + "\n\n" + content).strip()
            elif isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    bt = block.get("type")
                    if bt == "text" and block.get("text", "").strip():
                        cur["text"] = (cur["text"] + "\n\n" + block["text"]).strip()
                    elif bt == "tool_use":
                        name = block.get("name", "tool")
                        inp = block.get("input") or {}
                        cur["tools"].append(_tool_summary(name, inp))
                        if isinstance(inp, dict):
                            fp = inp.get("file_path") or inp.get("notebook_path")
                            if name in ("Edit", "Write", "NotebookEdit", "MultiEdit") and fp and fp not in files_touched:
                                files_touched.append(fp)
                            if name == "Bash" and isinstance(inp.get("command"), str):
                                commands.append(" ".join(inp["command"].split())[:200])
    # drop assistant turns that were pure thinking with nothing to show
    turns = [t for t in turns if t["text"] or t["tools"]]
    user_prompts = [t["text"] for t in turns if t["role"] == "user"]
    meta.update({
        "turns": len(turns),
        "user_messages": len(user_prompts),
        "first_prompt": _short(user_prompts[0], 300) if user_prompts else "",
        "last_prompt": _short(user_prompts[-1], 300) if user_prompts else "",
        "files_touched": files_touched[:200],
        "commands_sample": commands[-25:],
    })
    if not meta["title"]:
        meta["title"] = _short(meta["first_prompt"], 80) or "(untitled session)"
    return {"meta": meta, "turns": turns, "user_prompts": user_prompts}


def _short(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def render_markdown(parsed: dict) -> str:
    m = parsed["meta"]
    out = [
        "# %s" % m["title"],
        "",
        "- Session: `%s`" % m["session_id"],
        "- Project: `%s`%s" % (m["cwd"] or "?", ("  (branch `%s`)" % m["git_branch"]) if m["git_branch"] else ""),
        "- When: %s → %s" % (fmt_ts(m["started"]), fmt_ts(m["updated"])),
        "- Turns: %d (%d from the user)" % (m["turns"], m["user_messages"]),
    ]
    if m["files_touched"]:
        out.append("- Files changed: " + ", ".join("`%s`" % f for f in m["files_touched"][:40]))
    out += ["", "## What the user asked (in order)", ""]
    for i, p in enumerate(parsed["user_prompts"], 1):
        out.append("%d. %s" % (i, _short(p, 400)))
    out += ["", "## Conversation", ""]
    for t in parsed["turns"]:
        who = "User" if t["role"] == "user" else "Claude"
        out.append("### %s — %s" % (who, fmt_ts(t["ts"])))
        out.append("")
        if t["text"]:
            out.append(t["text"])
            out.append("")
        if t["tools"]:
            out.append("<details><summary>%d tool call(s)</summary>\n" % len(t["tools"]))
            out += ["- `%s`" % s.replace("`", "'") for s in t["tools"]]
            out.append("\n</details>\n")
    return redact("\n".join(out).rstrip() + "\n")


def fmt_ts(ts: str) -> str:
    if not ts:
        return "?"
    try:
        dt = _dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ts[:16]


# --------------------------------------------------------------------------- archiving


def _signature(path: Path) -> str:
    st = io_path(path).stat()
    return "%d:%d" % (st.st_size, int(st.st_mtime))


def archive_transcript(root: Path, transcript: Path, force: bool = False) -> tuple:
    """Archive one transcript. Returns (session_id, status) with status in {archived, unchanged, empty}."""
    transcript = Path(transcript)
    sig = _signature(transcript)
    index = load_index(root)
    sid_guess = transcript.stem
    prev = index["sessions"].get(sid_guess)
    if prev and prev.get("signature") == sig and not force and (root / "sessions" / sid_guess / "conversation.md").exists():
        return sid_guess, "unchanged"

    parsed = parse_transcript(transcript)
    meta = parsed["meta"]
    sid = meta["session_id"]
    if not parsed["turns"]:
        return sid, "empty"

    sdir = root / "sessions" / sid
    sdir.mkdir(parents=True, exist_ok=True)
    if env_flag("CHAT_MEMORY_KEEP_RAW", True):
        try:
            if io_path(transcript).resolve() != io_path(sdir / "transcript.jsonl").resolve():
                shutil.copy2(io_path(transcript), io_path(sdir / "transcript.jsonl"))
        except OSError:
            pass
    atomic_write(sdir / "conversation.md", render_markdown(parsed))

    with Lock(root):
        index = load_index(root)
        entry = index["sessions"].get(sid, {})
        user_fields = {k: entry[k] for k in ("tags", "has_summary", "summary_updated", "pinned_title") if k in entry}
        entry = {k: v for k, v in meta.items() if k != "session_id"}
        entry.update(user_fields)
        if entry.get("pinned_title"):
            entry["title"] = entry["pinned_title"]
        entry["source_transcript"] = str(transcript)
        entry["project"] = project_slug(meta["cwd"]) if meta["cwd"] else transcript.parent.name
        entry["signature"] = sig
        entry["archived_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
        entry["has_summary"] = (sdir / "summary.md").exists()
        index["sessions"][sid] = entry
        save_index(root, index)
    return sid, "archived"


def iter_project_transcripts(project_filter: str = None):
    pdir = projects_dir()
    if not pdir.exists():
        return
    for proj in sorted(pdir.iterdir()):
        if not proj.is_dir() or (project_filter and proj.name != project_filter):
            continue
        for f in proj.glob("*.jsonl"):  # top level only: skips subagent transcripts
            yield f


def current_session_transcript(cwd: str = None):
    cwd = cwd or os.getcwd()
    proj = projects_dir() / project_slug(cwd)
    files = sorted(proj.glob("*.jsonl"), key=lambda p: io_path(p).stat().st_mtime, reverse=True) if proj.exists() else []
    return files[0] if files else None


# --------------------------------------------------------------------------- lookup helpers


def resolve_id(index: dict, ref: str, cwd: str = None) -> str:
    sessions = index["sessions"]
    if not sessions:
        die("Memory is empty. Run `import` to backfill existing sessions.")
    if ref in ("last", "latest", "previous", "prev"):
        here = project_slug(cwd or os.getcwd())
        current = current_session_transcript(cwd)
        cur_id = current.stem if current else None
        ordered = sorted(sessions.items(), key=lambda kv: kv[1].get("updated", ""), reverse=True)
        for sid, e in ordered:  # prefer the most recent *other* session in this project
            if e.get("project") == here and sid != cur_id:
                return sid
        for sid, _ in ordered:
            if sid != cur_id:
                return sid
        return ordered[0][0]
    if ref in ("current", "this"):
        cur = current_session_transcript(cwd)
        if cur and cur.stem in sessions:
            return cur.stem
        die("Current session is not archived yet; run `archive` first.")
    if ref in sessions:
        return ref
    matches = [s for s in sessions if s.startswith(ref)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        die("Ambiguous id prefix %r matches: %s" % (ref, ", ".join(m[:12] for m in matches[:10])))
    # fall back to a title match
    low = ref.lower()
    titled = [s for s, e in sessions.items() if low in (e.get("title") or "").lower()]
    if len(titled) == 1:
        return titled[0]
    if titled:
        die("Several sessions have %r in the title: %s" % (ref, ", ".join("%s (%s)" % (s[:8], sessions[s]["title"]) for s in titled[:10])))
    die("No session matches %r. Try `search`." % ref)


def die(msg: str):
    print("chat-memory: " + msg, file=sys.stderr)
    sys.exit(1)


def line_for(sid: str, e: dict) -> str:
    tags = (" [" + ", ".join(e.get("tags", [])) + "]") if e.get("tags") else ""
    summ = " ✎" if e.get("has_summary") else ""
    return "%s  %s  %-28s  %s%s%s" % (
        fmt_ts(e.get("updated", ""))[:10], sid[:8], _short(Path(e.get("cwd") or "?").name, 28),
        _short(e.get("title", ""), 70), summ, tags)


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def last_turns_text(conv_md: str, n_turns: int) -> str:
    parts = re.split(r"(?m)^(?=### (?:User|Claude) — )", conv_md.split("## Conversation", 1)[-1])
    parts = [p.strip() for p in parts if p.strip().startswith("### ")]
    return "\n\n".join(parts[-n_turns:])


# --------------------------------------------------------------------------- commands


def cmd_hook(args):
    """Claude Code hook entry point. Never fails loudly: memory must not break a session."""
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        data = {}
    event = data.get("hook_event_name") or args.event or ""
    try:
        root = memory_root()
        tpath = data.get("transcript_path")
        if event == "SessionStart":
            _backfill_project(root, data.get("cwd") or os.getcwd(), budget=float(os.environ.get("CHAT_MEMORY_BACKFILL_SECONDS", "4")))
            print(startup_context(root, data))
        elif tpath and io_path(tpath).exists():
            archive_transcript(root, Path(tpath))
            _maybe_autosync(root, event)
    except Exception as exc:  # pragma: no cover - defensive
        print("chat-memory hook error: %s" % exc, file=sys.stderr)
    return 0


def _maybe_autosync(root: Path, event: str):
    """CHAT_MEMORY_AUTOSYNC: off (default) | end/1/true (sync at SessionEnd) | always (also after
    replies, at most every CHAT_MEMORY_SYNC_INTERVAL seconds — for throwaway cloud containers)."""
    mode = (os.environ.get("CHAT_MEMORY_AUTOSYNC") or "").strip().lower()
    if mode in ("", "0", "false", "no", "off") or not (root / ".git").exists():
        return
    if event == "SessionEnd":
        git_sync(root, quiet=True)
        return
    if mode == "always":
        stamp = root / ".last-sync"
        interval = float(os.environ.get("CHAT_MEMORY_SYNC_INTERVAL", "600"))
        try:
            last = stamp.stat().st_mtime
        except OSError:
            last = 0
        if time.time() - last >= interval:
            stamp.touch()
            git_sync(root, quiet=True)


def _backfill_project(root: Path, cwd: str, budget: float):
    """Archive transcripts in this project that changed since last archived (catches crashed sessions)."""
    deadline = time.time() + budget
    for f in iter_project_transcripts(project_slug(cwd)):
        if time.time() > deadline:
            break
        try:
            archive_transcript(root, f)
        except Exception:
            continue


def startup_context(root: Path, data: dict) -> str:
    index = load_index(root)
    sessions = index["sessions"]
    sid = data.get("session_id", "")
    here = project_slug(data.get("cwd") or os.getcwd())
    limit = int(os.environ.get("CHAT_MEMORY_STARTUP_LIMIT", "5"))
    others = [(s, e) for s, e in sessions.items() if s != sid]
    if not others:
        return ("[chat-memory] Persistent chat memory is on (this is the first archived session). "
                "Current session id: %s." % sid)
    oldest = min((e.get("started") or e.get("updated") or "") for _, e in others)
    local = sorted([(s, e) for s, e in others if e.get("project") == here], key=lambda kv: kv[1].get("updated", ""), reverse=True)
    lines = [
        "[chat-memory] Persistent chat memory is on: %d earlier sessions archived (oldest %s). Current session id: %s."
        % (len(others), fmt_ts(oldest)[:10], sid),
    ]
    if local:
        lines.append("Most recent sessions in this project (date, id, title, last request):")
        for s, e in local[:limit]:
            lines.append('- %s %s "%s" — last: "%s"' % (fmt_ts(e.get("updated", ""))[:10], s[:8],
                                                       _short(e.get("title", ""), 60), _short(e.get("last_prompt", ""), 90)))
    lines.append("If the user refers to an earlier conversation, asks what was decided before, or wants to "
                 "continue/resume one, use the chat-memory skill (search / resume) before answering — "
                 "do not claim you cannot remember.")
    return "\n".join(lines)


def cmd_archive(args):
    root = memory_root()
    if args.transcript:
        path = Path(args.transcript)
    elif args.session:
        hits = [f for f in iter_project_transcripts() if f.stem.startswith(args.session)]
        if not hits:
            die("No transcript on disk for session %s." % args.session)
        path = hits[0]
    else:
        path = current_session_transcript()
        if not path:
            die("No transcript found for %s." % os.getcwd())
    sid, status = archive_transcript(root, path, force=args.force)
    print("%s %s" % (status, sid))


def cmd_import(args):
    root = memory_root()
    counts = {"archived": 0, "unchanged": 0, "empty": 0, "error": 0}
    for f in iter_project_transcripts():
        try:
            _, status = archive_transcript(root, f, force=args.force)
        except Exception as exc:
            status = "error"
            print("error %s: %s" % (f, exc), file=sys.stderr)
        counts[status] += 1
    print("Imported from %s: %s" % (projects_dir(), ", ".join("%s=%d" % kv for kv in counts.items())))


def _filtered(index, args):
    items = list(index["sessions"].items())
    if not getattr(args, "all", False) and getattr(args, "project", None) is None:
        here = project_slug(os.getcwd())
        local = [(s, e) for s, e in items if e.get("project") == here]
        items = local or items  # nothing here yet → show everything
    elif getattr(args, "project", None):
        p = args.project.lower()
        items = [(s, e) for s, e in items if p in (e.get("cwd") or "").lower() or p in (e.get("project") or "").lower()]
    if getattr(args, "since", None):
        items = [(s, e) for s, e in items if e.get("updated", "") >= args.since]
    if getattr(args, "until", None):
        items = [(s, e) for s, e in items if (e.get("started") or "") <= args.until + "T99"]
    if getattr(args, "tag", None):
        items = [(s, e) for s, e in items if args.tag in e.get("tags", [])]
    return sorted(items, key=lambda kv: kv[1].get("updated", ""), reverse=True)


def cmd_list(args):
    index = load_index(memory_root())
    items = _filtered(index, args)
    if not items:
        print("No sessions archived yet.")
        return
    for sid, e in items[: args.limit]:
        print(line_for(sid, e))
    if len(items) > args.limit:
        print("… %d more (use --limit)" % (len(items) - args.limit))


_HEADER_LINE = re.compile(r"^(?:# |- (?:Session|Project|When|Turns|Files changed):|_Last updated)")


def cmd_search(args):
    root = memory_root()
    index = load_index(root)
    query = " ".join(args.query).strip()
    if not query:
        die("Empty query.")
    phrases = [p.lower() for p in re.findall(r'"([^"]+)"', query)]
    terms = [t.lower() for t in re.sub(r'"[^"]*"', " ", query).split() if len(t) > 1]
    needles = phrases + terms
    args.all = not args.here
    results = []
    for sid, e in _filtered(index, args):
        sdir = root / "sessions" / sid
        title = (e.get("title") or "").lower()
        summary = read_text(sdir / "summary.md")
        conv = read_text(sdir / "conversation.md")
        hay_s, hay_c = summary.lower(), conv.lower()
        score, hit_terms = 0.0, 0
        for n in needles:
            c = hay_c.count(n) + hay_s.count(n) * 3 + title.count(n) * 5
            if c:
                hit_terms += 1
                score += 1 + min(c, 50) ** 0.5 * (2 if n in phrases else 1)
        if not hit_terms or (args.all_terms and hit_terms < len(needles)):
            continue
        score *= hit_terms / len(needles)  # reward sessions matching more of the query
        snippets = []
        for line in (summary + "\n" + conv).splitlines():
            low = line.lower()
            if any(n in low for n in needles) and not _HEADER_LINE.match(line):
                snip = _short(re.sub(r"^\d+\.\s+", "", line.strip("#-* ")), 200)
                if snip in snippets:
                    continue
                snippets.append(snip)
                if len(snippets) >= args.snippets:
                    break
        results.append((score, sid, e, snippets))
    results.sort(key=lambda r: (r[0], r[2].get("updated", "")), reverse=True)
    if not results:
        print("No matches for %r across %d sessions." % (query, len(index["sessions"])))
        return
    for score, sid, e, snippets in results[: args.limit]:
        print(line_for(sid, e))
        for s in snippets:
            print("      › " + s)
    if len(results) > args.limit:
        print("… %d more matches (use --limit)" % (len(results) - args.limit))


def cmd_show(args):
    root = memory_root()
    index = load_index(root)
    sid = resolve_id(index, args.id)
    sdir = root / "sessions" / sid
    if args.full:
        print(read_text(sdir / "conversation.md"))
        return
    _print_brief(sid, index["sessions"][sid], sdir, args.turns, resume=False)


def cmd_resume(args):
    root = memory_root()
    # make sure the newest state of every transcript in this project is archived first
    _backfill_project(root, os.getcwd(), budget=5)
    index = load_index(root)
    sid = resolve_id(index, args.id)
    sdir = root / "sessions" / sid
    _print_brief(sid, index["sessions"][sid], sdir, args.turns, resume=True)


def _print_brief(sid, e, sdir, n_turns, resume):
    conv = read_text(sdir / "conversation.md")
    summary = read_text(sdir / "summary.md").strip()
    head = "RESUME BRIEF" if resume else "SESSION"
    print("=" * 78)
    print("%s — %s" % (head, e.get("title", "")))
    print("=" * 78)
    print("Session id : %s" % sid)
    print("Project    : %s%s" % (e.get("cwd", "?"), ("  (branch %s)" % e["git_branch"]) if e.get("git_branch") else ""))
    print("When       : %s → %s   (%d turns)" % (fmt_ts(e.get("started", "")), fmt_ts(e.get("updated", "")), e.get("turns", 0)))
    if e.get("tags"):
        print("Tags       : %s" % ", ".join(e["tags"]))
    if e.get("files_touched"):
        print("Files      : %s" % ", ".join(e["files_touched"][:25]))
    print()
    if summary:
        print("--- Saved summary " + "-" * 60)
        print(summary)
        print()
    else:
        print("(No saved summary for this session yet — reconstruct one from the turns below"
              " and store it with `save-summary %s`.)\n" % sid[:8])
    prompts = conv.split("## What the user asked (in order)", 1)[-1].split("## Conversation", 1)[0].strip()
    if prompts:
        print("--- Everything the user asked " + "-" * 48)
        print(prompts)
        print()
    print("--- Last %d turns " % n_turns + "-" * 60)
    print(last_turns_text(conv, n_turns) or "(no turns)")
    print()
    if resume:
        native = Path(e.get("source_transcript", ""))
        print("--- How to continue " + "-" * 58)
        print("* In this chat: carry on from the brief above (state where things stood, then the next step).")
        print("* Native resume with full original context: run `/resume` in Claude Code and pick it, or start")
        print("  `claude --resume %s` from %s" % (sid, e.get("cwd", "the original project folder")))
        if not io_path(native).exists():
            print("  (Claude Code has already deleted its own copy — first run: restore %s)" % sid[:8])
        print("* Full transcript: %s" % (sdir / "conversation.md"))


def cmd_restore(args):
    root = memory_root()
    index = load_index(root)
    sid = resolve_id(index, args.id)
    e = index["sessions"][sid]
    src = root / "sessions" / sid / "transcript.jsonl"
    if not src.exists():
        die("No raw transcript stored for %s (CHAT_MEMORY_KEEP_RAW was off)." % sid)
    cwd = args.cwd or e.get("cwd") or os.getcwd()
    dest = projects_dir() / project_slug(cwd) / ("%s.jsonl" % sid)
    if io_path(dest).exists() and not args.force:
        print("Already available to Claude Code: %s" % dest)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(io_path(src), io_path(dest))
        print("Restored %s → %s" % (sid, dest))
    print("Resume it with:  cd %s && claude --resume %s" % (_shell_quote(cwd), sid))


def _shell_quote(s: str) -> str:
    return '"%s"' % s if re.search(r"\s", s) else s


def cmd_save_summary(args):
    root = memory_root()
    index = load_index(root)
    if args.id in ("current", "this"):
        cur = current_session_transcript()
        if cur and cur.stem not in index["sessions"]:
            archive_transcript(root, cur)
            index = load_index(root)
    sid = resolve_id(index, args.id)
    text = Path(args.file).read_text(encoding="utf-8") if args.file and args.file != "-" else sys.stdin.read()
    text = redact(text.strip())
    if not text:
        die("Empty summary; nothing saved.")
    sdir = root / "sessions" / sid
    stamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    atomic_write(sdir / "summary.md", "%s\n\n_Last updated: %s_\n" % (text, stamp))
    with Lock(root):
        index = load_index(root)
        e = index["sessions"][sid]
        e["has_summary"] = True
        e["summary_updated"] = stamp
        if args.title:
            e["title"] = e["pinned_title"] = args.title
        save_index(root, index)
    print("Saved summary for %s (%s)" % (sid, sdir / "summary.md"))


def cmd_tag(args):
    root = memory_root()
    with Lock(root):
        index = load_index(root)
        sid = resolve_id(index, args.id)
        e = index["sessions"][sid]
        tags = set(e.get("tags", []))
        tags.update(t.strip().lower() for t in args.tags if t.strip())
        tags.difference_update(t.strip().lower() for t in (args.remove or []))
        e["tags"] = sorted(tags)
        save_index(root, index)
    print("%s tags: %s" % (sid[:8], ", ".join(e["tags"]) or "(none)"))


def cmd_forget(args):
    root = memory_root()
    with Lock(root):
        index = load_index(root)
        sid = resolve_id(index, args.id)
        if not args.yes:
            die("Refusing to delete %s without --yes (this is permanent)." % sid)
        index["sessions"].pop(sid, None)
        save_index(root, index)
    shutil.rmtree(root / "sessions" / sid, ignore_errors=True)
    print("Forgot %s. (Claude Code's own copy, if any, is untouched.)" % sid)


def cmd_stats(args):
    root = memory_root()
    index = load_index(root)
    s = index["sessions"]
    size = sum(f.stat().st_size for f in root.rglob("*") if f.is_file())
    projects = {e.get("cwd") for e in s.values()}
    dates = sorted(e.get("updated", "") for e in s.values() if e.get("updated"))
    print("Memory dir : %s" % root)
    print("Sessions   : %d across %d projects (%d with saved summaries)" % (len(s), len(projects), sum(1 for e in s.values() if e.get("has_summary"))))
    if dates:
        print("Span       : %s → %s" % (fmt_ts(dates[0])[:10], fmt_ts(dates[-1])[:10]))
    print("Disk       : %.1f MB" % (size / 1e6))
    print("Native transcripts still on disk: %d (Claude Code deletes these after cleanupPeriodDays)"
          % sum(1 for e in s.values() if e.get("source_transcript") and io_path(e["source_transcript"]).exists()))


def git_sync(root: Path, quiet: bool = False):
    if not (root / ".git").exists():
        if not quiet:
            die("%s is not a git repository. See references/setup-and-sync.md." % root)
        return
    def run(*cmd):
        return subprocess.run(["git", "-C", str(root)] + list(cmd), capture_output=True, text=True, timeout=60)
    gi = root / ".gitignore"
    if not gi.exists():
        gi.write_text(".lock\n.last-sync\n*.tmp-*\nindex.corrupt-*.json\n", encoding="utf-8")
    run("add", "-A")
    run("commit", "-q", "-m", "chat-memory sync %s" % _dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
    pull = run("pull", "-q", "--rebase", "-X", "theirs")
    push = run("push", "-q")
    if not quiet:
        print("pull: %s" % ("ok" if pull.returncode == 0 else pull.stderr.strip()))
        print("push: %s" % ("ok" if push.returncode == 0 else push.stderr.strip()))
    # A pulled index may lack sessions archived only here; rebuild entries from disk if needed.
    _reconcile_index(root)


def _reconcile_index(root: Path):
    with Lock(root):
        index = load_index(root)
        changed = False
        for sdir in (root / "sessions").iterdir():
            raw = sdir / "transcript.jsonl"
            if sdir.is_dir() and sdir.name not in index["sessions"] and raw.exists():
                meta = parse_transcript(raw)["meta"]
                meta.pop("session_id", None)
                meta.update({"project": project_slug(meta.get("cwd", "")), "source_transcript": str(raw),
                             "signature": _signature(raw), "has_summary": (sdir / "summary.md").exists()})
                index["sessions"][sdir.name] = meta
                changed = True
        if changed:
            save_index(root, index)


def cmd_sync(args):
    git_sync(memory_root())


def cmd_whoami(args):
    cur = current_session_transcript()
    print(cur.stem if cur else "unknown")


# --------------------------------------------------------------------------- cli


def main(argv=None):
    p = argparse.ArgumentParser(prog="chat_memory", description="Permanent memory of Claude Code sessions.")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("hook", help="Claude Code hook entry (reads JSON on stdin)")
    s.add_argument("--event", help="override hook_event_name")
    s.set_defaults(fn=cmd_hook)

    s = sub.add_parser("archive", help="archive a transcript (default: current session)")
    s.add_argument("--session"); s.add_argument("--transcript"); s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_archive)

    s = sub.add_parser("import", help="backfill every transcript Claude Code still has")
    s.add_argument("--force", action="store_true"); s.set_defaults(fn=cmd_import)

    def filters(sp):
        sp.add_argument("--project", help="substring of the project path")
        sp.add_argument("--since", help="YYYY-MM-DD"); sp.add_argument("--until", help="YYYY-MM-DD")
        sp.add_argument("--tag"); sp.add_argument("--limit", type=int, default=20)

    s = sub.add_parser("list", help="list sessions (this project by default)")
    filters(s); s.add_argument("--all", action="store_true", help="all projects"); s.set_defaults(fn=cmd_list)

    s = sub.add_parser("search", help='full-text search; quote phrases: search "rate limit" redis')
    s.add_argument("query", nargs="+"); filters(s)
    s.add_argument("--here", action="store_true", help="only this project (default: all projects)")
    s.add_argument("--all-terms", action="store_true", help="require every term")
    s.add_argument("--snippets", type=int, default=3); s.set_defaults(fn=cmd_search, limit=10)

    s = sub.add_parser("show", help="show a session (id, id prefix, title words, or 'last')")
    s.add_argument("id"); s.add_argument("--turns", type=int, default=6); s.add_argument("--full", action="store_true")
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("resume", help="print a resume brief for a session")
    s.add_argument("id", nargs="?", default="last"); s.add_argument("--turns", type=int, default=10)
    s.set_defaults(fn=cmd_resume)

    s = sub.add_parser("restore", help="restore the native transcript so `claude --resume` works")
    s.add_argument("id"); s.add_argument("--cwd"); s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_restore)

    s = sub.add_parser("save-summary", help="store a summary (from --file or stdin)")
    s.add_argument("id", nargs="?", default="current"); s.add_argument("--file"); s.add_argument("--title")
    s.set_defaults(fn=cmd_save_summary)

    s = sub.add_parser("tag", help="tag a session"); s.add_argument("id"); s.add_argument("tags", nargs="*")
    s.add_argument("--remove", nargs="*"); s.set_defaults(fn=cmd_tag)

    s = sub.add_parser("forget", help="permanently delete a session from memory")
    s.add_argument("id"); s.add_argument("--yes", action="store_true"); s.set_defaults(fn=cmd_forget)

    sub.add_parser("stats", help="storage statistics").set_defaults(fn=cmd_stats)
    sub.add_parser("sync", help="git sync the memory dir").set_defaults(fn=cmd_sync)
    sub.add_parser("whoami", help="current session id").set_defaults(fn=cmd_whoami)

    args = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    return args.fn(args) or 0


if __name__ == "__main__":
    sys.exit(main())
