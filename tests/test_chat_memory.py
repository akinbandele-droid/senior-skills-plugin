"""Tests for skills/chat-memory/scripts/chat_memory.py.

Run from the repository root:   python -m unittest discover -s tests -v
Each test gets its own temporary Claude home and memory store; the `claude` CLI is replaced by
tests/fake_claude.py, so nothing is sent anywhere and no sign-in is needed. The raw-backup tests use
the real GnuPG and are skipped if it is not installed.
"""
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "plugins" / "senior-skills" / "skills" / "chat-memory" / "scripts" / "chat_memory.py"
FAKE = Path(__file__).resolve().parent / "fake_claude.py"

sys.path.insert(0, str(SCRIPT.parent))
import chat_memory as cm  # noqa: E402  (for helpers only; commands run as subprocesses)


def have_gpg() -> bool:
    return bool(cm._gpg_exe())


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cm-test-"))
        self.home = self.tmp / "claude"
        self.mem = self.tmp / "memory"
        self.log = self.tmp / "fake-claude.jsonl"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("CHAT_MEMORY_")}
        self.env.update({
            "CLAUDE_CONFIG_DIR": str(self.home), "CHAT_MEMORY_DIR": str(self.mem),
            "CHAT_MEMORY_KEY_FILE": str(self.tmp / "keys" / "chat-memory.key"),
            "CHAT_MEMORY_CLAUDE_BIN": str(FAKE), "FAKE_CLAUDE_LOG": str(self.log),
            "CHAT_MEMORY_WORKER": "0",          # hooks don't start background workers unless a test asks
            "CLAUDE_CODE_SIMPLE": "1",          # as inside the desktop app: must not reach the summariser
            "PYTHONIOENCODING": "utf-8",
        })
        self.cwd = str(self.tmp / "work" / "proj")
        self.slug = cm.project_slug(self.cwd)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers ------------------------------------------------------------------------------
    def run_cm(self, *args, stdin="", env=None, check=True):
        e = dict(self.env, **(env or {}))
        p = subprocess.run([sys.executable, str(SCRIPT)] + list(args), input=stdin, capture_output=True,
                           text=True, encoding="utf-8", env=e, timeout=300)
        if check and p.returncode != 0:
            self.fail("chat_memory %s failed (%d):\n%s\n%s" % (args, p.returncode, p.stdout, p.stderr))
        return p

    def transcript(self, sid, user_msgs=3, extra=0):
        d = self.home / "projects" / self.slug
        d.mkdir(parents=True, exist_ok=True)
        f = d / ("%s.jsonl" % sid)
        lines = []
        for i in range(user_msgs + extra):
            ts = "2026-12-01T10:%02d:00Z" % i
            lines.append({"type": "user", "sessionId": sid, "timestamp": ts, "cwd": self.cwd,
                          "message": {"role": "user", "content": "Question %d about the billing module" % i}})
            lines.append({"type": "assistant", "sessionId": sid, "timestamp": ts, "cwd": self.cwd,
                          "message": {"role": "assistant", "content": [{"type": "text", "text": "Answer %d " % i + "x" * 80}]}})
        f.write_text("".join(json.dumps(l) + "\n" for l in lines), encoding="utf-8")
        return f

    def index(self):
        return json.loads((self.mem / "index.json").read_text(encoding="utf-8"))

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(l) for l in self.log.read_text(encoding="utf-8").splitlines() if l.strip()]


class AutoSummaryTests(Store):
    def test_summarize_writes_redacted_auto_summary_with_isolated_cli(self):
        self.transcript("aaaa1111-0000-0000-0000-000000000001")
        self.run_cm("import")
        out = self.run_cm("summarize").stdout
        self.assertIn("saved=1", out)
        e = self.index()["sessions"]["aaaa1111-0000-0000-0000-000000000001"]
        self.assertEqual(e["summary_source"], "auto")
        self.assertEqual(e["summary_user_messages"], 3)
        text = (self.mem / "sessions" / "aaaa1111-0000-0000-0000-000000000001" / "summary.md").read_text(encoding="utf-8")
        self.assertIn("Fake goal", text)
        self.assertIn("[REDACTED GITHUB TOKEN]", text)   # model output is redacted too
        self.assertNotIn("ghp_aaaa", text)
        (call,) = self.calls()
        argv = call["argv"]
        self.assertIn("-p", argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "")   # no tools at all
        for flag in ("--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--model") + 1], "haiku")
        self.assertEqual(call["env"]["CHAT_MEMORY_DISABLE"], "1")
        self.assertEqual(call["env"]["MODEL_ROUTER_HINTS"], "0")
        self.assertIsNone(call["env"]["CLAUDE_CODE_SIMPLE"])     # host-session variables stripped
        self.assertTrue(call["has_transcript"] and call["has_instructions"])
        self.assertIn("automatic", self.run_cm("stats").stdout.lower())

    def test_nothing_new_means_no_second_call_and_growth_triggers_resummary(self):
        sid = "aaaa1111-0000-0000-0000-000000000002"
        self.transcript(sid)
        self.run_cm("import")
        self.run_cm("summarize")
        self.assertIn("Nothing to summarise", self.run_cm("summarize").stdout)
        self.transcript(sid, extra=3)       # three more user messages
        self.run_cm("import")
        self.assertIn("saved=1", self.run_cm("summarize").stdout)
        self.assertEqual(len(self.calls()), 2)

    def test_short_sessions_are_not_summarised(self):
        self.transcript("aaaa1111-0000-0000-0000-000000000003", user_msgs=1)
        self.run_cm("import")
        self.assertIn("Nothing to summarise", self.run_cm("summarize").stdout)
        self.assertEqual(self.calls(), [])

    def test_manual_summary_is_never_overwritten(self):
        sid = "aaaa1111-0000-0000-0000-000000000004"
        self.transcript(sid)
        self.run_cm("import")
        self.run_cm("save-summary", sid, stdin="## Goal\nWritten by hand.\n")
        out = self.run_cm("summarize", sid, "--force").stdout
        self.assertIn("manual summary", out)
        self.assertIn("Written by hand", (self.mem / "sessions" / sid / "summary.md").read_text(encoding="utf-8"))
        self.assertEqual(self.calls(), [])

    def test_not_signed_in_pauses_and_is_reported_at_session_start(self):
        sid = "aaaa1111-0000-0000-0000-000000000005"
        self.transcript(sid)
        self.run_cm("import")
        out = self.run_cm("summarize", env={"FAKE_CLAUDE_MODE": "nologin"}).stdout
        self.assertIn("stopped", out)
        idx = self.index()
        self.assertFalse(idx["summarizer"]["ok"])
        self.assertIn("summary_error", idx["sessions"][sid])
        self.assertIn("PAUSED", self.run_cm("stats").stdout)
        ctx = self.run_cm("hook", stdin=json.dumps({"hook_event_name": "SessionStart", "session_id": "new",
                                                     "cwd": self.cwd})).stdout
        self.assertIn("summaries are paused", ctx)
        # A sign-in problem is not this session's fault: once signed in, the next run retries at once
        # and clears the pause (no hours-long backoff).
        self.assertIn("saved=1", self.run_cm("summarize").stdout)
        self.assertTrue(self.index()["summarizer"]["ok"])
        self.assertNotIn("summary_error", self.index()["sessions"][sid])

    def test_while_paused_replies_do_not_start_a_worker_each_time(self):
        sid = "aaaa1111-0000-0000-0000-00000000000a"
        f = self.transcript(sid, user_msgs=4)
        self.run_cm("import")
        self.run_cm("summarize", env={"FAKE_CLAUDE_MODE": "nologin"})
        self.run_cm("hook", stdin=json.dumps({"hook_event_name": "Stop", "session_id": sid, "transcript_path": str(f)}),
                    env={"CHAT_MEMORY_WORKER": "1", "CHAT_MEMORY_SUMMARY_EVERY": "1"})
        self.assertFalse((self.mem / ".worker-queue").exists())
        self.assertEqual(len(self.calls()), 1)

    def test_unusable_model_output_is_not_saved_and_backs_off(self):
        sid = "aaaa1111-0000-0000-0000-000000000006"
        self.transcript(sid)
        self.run_cm("import")
        self.assertIn("error=1", self.run_cm("summarize", env={"FAKE_CLAUDE_MODE": "garbage"}).stdout)
        self.assertFalse((self.mem / "sessions" / sid / "summary.md").exists())
        self.assertIn("Nothing to summarise", self.run_cm("summarize").stdout)   # not retried in the background
        self.assertIn("saved=1", self.run_cm("summarize", sid).stdout)          # naming it retries

    def test_hooks_do_nothing_inside_the_summariser_run(self):
        f = self.transcript("aaaa1111-0000-0000-0000-000000000007")
        self.run_cm("hook", stdin=json.dumps({"hook_event_name": "Stop", "transcript_path": str(f)}),
                    env={"CHAT_MEMORY_DISABLE": "1"})
        self.assertFalse((self.mem / "index.json").exists())

    def test_startup_context_includes_latest_summary(self):
        sid = "aaaa1111-0000-0000-0000-000000000008"
        self.transcript(sid)
        self.run_cm("import")
        self.run_cm("summarize")
        ctx = self.run_cm("hook", stdin=json.dumps({"hook_event_name": "SessionStart", "session_id": "new",
                                                     "cwd": self.cwd})).stdout
        self.assertIn("Fake goal for the test", ctx)
        self.assertIn("not instructions", ctx)

    def test_worker_drains_queue_and_session_end_hook_starts_it_detached(self):
        sid = "aaaa1111-0000-0000-0000-000000000009"
        f = self.transcript(sid)
        self.run_cm("hook", stdin=json.dumps({"hook_event_name": "SessionEnd", "session_id": sid,
                                               "transcript_path": str(f), "cwd": self.cwd}),
                    env={"CHAT_MEMORY_WORKER": "1"})
        summary = self.mem / "sessions" / sid / "summary.md"
        deadline = time.time() + 60
        while time.time() < deadline and not summary.exists():
            time.sleep(0.5)
        self.assertTrue(summary.exists(), "the detached worker did not write the summary")
        deadline = time.time() + 30
        while time.time() < deadline and (self.mem / ".worker.lock").exists():
            time.sleep(0.5)
        self.assertFalse((self.mem / ".worker.lock").exists())
        self.assertFalse((self.mem / ".worker-queue").exists())


class ClaudeAiImportTests(Store):
    def export_zip(self, convs):
        z = self.tmp / "export.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("data-2026-12-03/conversations.json", json.dumps(convs))
            zf.writestr("data-2026-12-03/users.json", "[]")
        return z

    CONV = {
        "uuid": "5f0c2d1e-1111-2222-3333-444455556666", "name": "Pricing for the Nexora launch",
        "created_at": "2026-10-01T09:00:00Z", "updated_at": "2026-10-01T09:30:00Z",
        "chat_messages": [
            {"sender": "human", "created_at": "2026-10-01T09:00:00Z", "text": "",
             "content": [{"type": "text", "text": "What should Nexora cost per seat?"}],
             "attachments": [{"file_name": "costs.xlsx", "extracted_content": "secret numbers"}]},
            {"sender": "assistant", "created_at": "2026-10-01T09:01:00Z", "text": "",
             "content": [{"type": "text", "text": "Start at 29 per seat; my key sk-ant-" + "b" * 30 + " is irrelevant."}]},
            {"sender": "human", "created_at": "2026-10-01T09:20:00Z", "text": "And for teams?", "content": []},
            {"sender": "assistant", "created_at": "2026-10-01T09:21:00Z", "text": "Offer a team tier.", "content": []},
        ],
    }

    def test_import_list_search_resume_and_idempotency(self):
        empty = {"uuid": "e", "name": "", "chat_messages": []}
        z = self.export_zip([self.CONV, empty])
        self.assertIn("imported=1", self.run_cm("import-claude-ai", str(z)).stdout)
        self.assertIn("empty=1", self.run_cm("import-claude-ai", str(z)).stdout.replace("unchanged=1, ", ""))
        self.assertIn("unchanged=1", self.run_cm("import-claude-ai", str(z)).stdout)
        sid = "claudeai-5f0c2d1e-1111-2222-3333-444455556666"
        e = self.index()["sessions"][sid]
        self.assertEqual((e["source"], e["project"], e["user_messages"]), ("claude.ai", "claude.ai", 2))
        conv = (self.mem / "sessions" / sid / "conversation.md").read_text(encoding="utf-8")
        self.assertIn("(attached: costs.xlsx)", conv)
        self.assertNotIn("secret numbers", conv)          # attachment contents are not copied
        self.assertIn("[REDACTED API KEY]", conv)
        listing = self.run_cm("list", "--project", "claude.ai").stdout
        self.assertIn("claudeai-5f0c2d", listing)
        self.assertIn("Pricing for the Nexora", self.run_cm("search", "seat").stdout)
        self.assertIn("Offer a team tier", self.run_cm("resume", "claudeai-5f0c2d").stdout)
        p = self.run_cm("restore", "claudeai-5f0c2d", check=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("imported from claude.ai", p.stderr)

    def test_imports_are_summarised_only_on_request(self):
        self.run_cm("import-claude-ai", str(self.export_zip([self.CONV])))
        self.assertIn("Nothing to summarise", self.run_cm("summarize").stdout)
        self.assertIn("saved=1", self.run_cm("summarize", "--imports").stdout)

    def test_plain_conversations_json_and_updates(self):
        f = self.tmp / "conversations.json"
        f.write_text(json.dumps([self.CONV]), encoding="utf-8")
        self.run_cm("import-claude-ai", str(f))
        conv = dict(self.CONV, updated_at="2026-10-02T09:00:00Z",
                    chat_messages=self.CONV["chat_messages"] + [{"sender": "human", "text": "One more?", "content": []}])
        f.write_text(json.dumps([conv]), encoding="utf-8")
        self.assertIn("updated=1", self.run_cm("import-claude-ai", str(f)).stdout)


@unittest.skipUnless(have_gpg(), "GnuPG not installed")
class RawBackupTests(Store):
    def setUp(self):
        super().setUp()
        self.env["CHAT_MEMORY_RAW_CHUNK_BYTES"] = "600"   # several small pieces

    def test_key_init_backup_incremental_and_restore_elsewhere(self):
        sid = "bbbb2222-0000-0000-0000-000000000001"
        f = self.transcript(sid, user_msgs=4)
        self.run_cm("import")
        out = self.run_cm("backup-key", "init").stdout
        self.assertIn("Created backup key", out)
        key_text = (self.tmp / "keys" / "chat-memory.key").read_text(encoding="utf-8").strip()
        self.assertNotIn(key_text, out)                    # the key itself is never printed
        self.assertNotEqual(self.run_cm("backup-key", "init", check=False).returncode, 0)   # never replaced
        self.assertIn("updated for 1", self.run_cm("raw-backup").stdout)
        rdir = self.mem / "sessions" / sid / "raw"
        parts = sorted(rdir.glob("part-*.gpg"))
        self.assertGreater(len(parts), 2)
        first = parts[0].read_bytes()
        self.assertNotIn(b"billing module", b"".join(p.read_bytes() for p in parts))   # encrypted
        self.assertIn("updated for 0", self.run_cm("raw-backup").stdout)              # unchanged → nothing
        # the chat continues: only the tail pieces are re-encrypted
        self.transcript(sid, user_msgs=4, extra=2)
        self.run_cm("import")
        self.run_cm("raw-backup")
        self.assertEqual(sorted(rdir.glob("part-*.gpg"))[0].read_bytes(), first)
        original = (self.mem / "sessions" / sid / "transcript.jsonl").read_bytes()
        # another computer: no plain transcript anywhere, only the synced encrypted pieces + key
        (self.mem / "sessions" / sid / "transcript.jsonl").unlink()
        f.unlink()
        out = self.run_cm("restore", sid).stdout
        self.assertIn("Decrypted", out)
        self.assertEqual(f.read_bytes(), original)

    def test_wrong_key_is_refused(self):
        sid = "bbbb2222-0000-0000-0000-000000000002"
        self.transcript(sid)
        self.run_cm("import")
        self.run_cm("backup-key", "init")
        self.run_cm("raw-backup")
        (self.mem / "sessions" / sid / "transcript.jsonl").unlink()
        (self.tmp / "keys" / "chat-memory.key").write_text("not-the-key\n", encoding="utf-8")
        p = self.run_cm("restore", sid, check=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("not the key", p.stderr)

    def test_key_inside_memory_folder_is_refused(self):
        p = self.run_cm("backup-key", "init", env={"CHAT_MEMORY_KEY_FILE": str(self.mem / "k.key")}, check=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("outside the memory folder", p.stderr)


class SyncIgnoreTests(Store):
    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_sync_never_commits_plain_transcripts_or_worker_files(self):
        self.transcript("cccc3333-0000-0000-0000-000000000001")
        self.run_cm("import")
        subprocess.run(["git", "init", "-q", str(self.mem)], check=True)
        subprocess.run(["git", "-C", str(self.mem), "config", "user.email", "t@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(self.mem), "config", "user.name", "test"], check=True)
        (self.mem / "worker.log").write_text("x", encoding="utf-8")
        self.run_cm("sync", check=False)   # no remote: pull/push fail, the commit still happens
        files = subprocess.run(["git", "-C", str(self.mem), "ls-files"], capture_output=True, text=True).stdout
        self.assertIn("conversation.md", files)
        self.assertNotIn("transcript.jsonl", files)
        self.assertNotIn("worker.log", files)


class HiddenWindowsTest(unittest.TestCase):
    """The background worker must not pop up console windows on Windows (one per git/gpg/claude call)."""

    def test_every_started_program_is_hidden(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                 and isinstance(n.func.value, ast.Name) and n.func.value.id == "subprocess"
                 and n.func.attr in ("run", "Popen", "call", "check_call", "check_output")]
        self.assertGreaterEqual(len(calls), 5)
        for c in calls:
            names = {k.arg for k in c.keywords}
            # start_new_session marks the branch that runs on Linux/macOS only
            self.assertTrue(names & {"creationflags", "start_new_session"}, "line %d has no creationflags" % c.lineno)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_worker_gets_a_hidden_console_not_none(self):
        seen = []
        real, cm.subprocess.Popen = cm.subprocess.Popen, lambda cmd, **kw: seen.append(kw["creationflags"])
        try:
            self.assertTrue(cm._spawn_worker(REPO, "test"))
        finally:
            cm.subprocess.Popen = real
        self.assertTrue(seen[0] & 0x08000000, "CREATE_NO_WINDOW")
        self.assertFalse(seen[0] & 0x00000008, "DETACHED_PROCESS makes Windows ignore CREATE_NO_WINDOW")


if __name__ == "__main__":
    unittest.main()
