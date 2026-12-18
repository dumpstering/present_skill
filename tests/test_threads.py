"""Unit tests for threads.py: run with `python3 -m unittest tests/test_threads.py` from the skill folder."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "present"))
import threads  # noqa: E402


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


class DigestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.env = {"CLAUDE_CONFIG_DIR": str(root / "claude"), "CODEX_HOME": str(root / "codex"),
                    "PI_SESSIONS": str(root / "pi")}
        self.saved = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        ts = "2026-11-26T20:00:00Z"
        proj = root / "claude" / "projects" / "-tmp-proj"
        write_jsonl(proj / "aaaa1111.jsonl", [
            {"type": "ai-title", "aiTitle": "Fix the slide splitter"},
            {"type": "user", "cwd": "/tmp/proj", "timestamp": ts, "message": {"content": "split tall slides"}},
            {"type": "user", "isMeta": True, "timestamp": ts, "message": {"content": "<command-name>x</command-name>"}},
            {"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "text", "text": "Split at list items."}]}},
            {"type": "user", "timestamp": ts, "message": {"content": "Another Claude session sent a message: <teammate-message>relayed</teammate-message>"}},
            {"type": "user", "timestamp": ts, "message": {"content": "This session is being continued from a previous conversation that ran out of context. summary"}},
            {"type": "user", "timestamp": ts, "message": {"content": "<pasted_content id=\"x1\">pasted handoff</pasted_content id=\"x1\">"}},
            {"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "text", "text": "Read the handoff."}]}},
            {"type": "user", "timestamp": ts, "message": {"content": "now open a PR"}},
            {"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "text", "text": "Done. Should I merge PR #3?"}]}},
        ])
        write_jsonl(proj / "bbbb2222.jsonl", [
            {"type": "user", "cwd": "/tmp/proj", "timestamp": ts, "message": {"content": "add live timestamps"}},
            {"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "text", "text": "Starting."}]}},
            {"type": "user", "timestamp": ts, "message": {"content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}]}},
        ])
        write_jsonl(proj / "subagents" / "cccc3333.jsonl", [
            {"type": "user", "cwd": "/tmp/proj", "timestamp": ts, "message": {"content": "subagent work"}},
        ])
        write_jsonl(root / "codex" / "sessions" / "2026" / "11" / "26" / "rollout-x.jsonl", [
            {"type": "session_meta", "timestamp": ts, "payload": {"id": "cdx-1", "cwd": "/tmp/other"}},
            {"type": "response_item", "timestamp": ts, "payload": {"type": "message", "role": "user",
             "content": [{"type": "input_text", "text": "<environment_context>ignored</environment_context>"}]}},
            {"type": "response_item", "timestamp": ts, "payload": {"type": "message", "role": "user",
             "content": [{"type": "input_text", "text": "audit the budget sheet"}]}},
            {"type": "event_msg", "timestamp": ts, "payload": {"type": "task_complete", "last_agent_message": "Found 3 gaps."}},
        ])
        write_jsonl(root / "pi" / "--tmp--" / "p1.jsonl", [
            {"type": "session", "id": "pi-main", "cwd": "/tmp/pi", "timestamp": ts},
            {"type": "message", "timestamp": ts, "message": {"role": "user", "content": [{"type": "text", "text": "tidy the notes"}]}},
            {"type": "message", "timestamp": ts, "message": {"role": "assistant", "content": [{"type": "text", "text": "Tidied."}]}},
        ])
        write_jsonl(root / "pi" / "--tmp--" / "p2.jsonl", [
            {"type": "session", "id": "pi-worker", "parentSession": "pi-main", "cwd": "/tmp/pi", "timestamp": ts},
            {"type": "message", "timestamp": ts, "message": {"role": "user", "content": [{"type": "text", "text": "worker task"}]}},
        ])
        self.text = threads.digest(threads.window_seconds("1d"), exclude="", use_gh=False, now=time.time())

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_reads_main_sessions_from_all_three_tools(self):
        self.assertIn("## claude aaaa1111: Fix the slide splitter", self.text)
        self.assertIn("## codex cdx-1: audit the budget sheet", self.text)
        self.assertIn("## pi pi-main: tidy the notes", self.text)
        self.assertEqual(self.text.count("\n## "), 4)

    def test_skips_subagents_child_sessions_and_injected_context(self):
        for hidden in ("subagent work", "worker task", "environment_context", "command-name"):
            self.assertNotIn(hidden, self.text)

    def test_flags_open_endings(self):
        claude_a = self.text.split("## claude aaaa1111")[1].split("\n## ")[0]
        claude_b = self.text.split("## claude bbbb2222")[1].split("\n## ")[0]
        self.assertIn("flags: ends with a question", claude_a)
        self.assertIn("flags: interrupted", claude_b)

    def test_resume_commands_per_tool(self):
        self.assertIn("`cd /tmp/proj && claude --resume aaaa1111`", self.text)
        self.assertIn("`cd /tmp/other && codex resume cdx-1`", self.text)
        self.assertIn("`cd /tmp/pi && pi --session pi-main`", self.text)

    def test_exclude_drops_the_running_session(self):
        text = threads.digest(threads.window_seconds("1d"), exclude="aaaa1111", use_gh=False)
        self.assertNotIn("aaaa1111", text)

    def test_turns_pair_each_ask_with_its_outcome(self):
        block = self.text.split("## claude aaaa1111")[1].split("\n## ")[0]
        self.assertIn("- turn 1 ask: split tall slides\n  outcome: Split at list items.", block)
        self.assertIn("- turn 3 ask: now open a PR\n  outcome: Done. Should I merge PR #3?", block)
        self.assertIn("- turns: 3", block)

    def test_skips_compaction_summaries_but_keeps_pasted_asks(self):
        self.assertNotIn("being continued", self.text)
        self.assertIn("pasted handoff", self.text)

    def test_skips_messages_relayed_from_other_sessions(self):
        self.assertNotIn("relayed", self.text)

    def test_status_running_only_when_recently_active(self):
        ended = threads.epoch("2026-11-26T20:00:00Z")
        soon = threads.digest(threads.window_seconds("1m"), use_gh=False, now=ended + 120)
        later = threads.digest(threads.window_seconds("1m"), use_gh=False, now=ended + 3600)
        self.assertIn("- status: running now", soon)
        self.assertNotIn("running now", later)
        self.assertIn("- status: ended", later)

    def test_collect_returns_session_dicts(self):
        sessions = threads.collect(threads.window_seconds("1d"))
        self.assertEqual({s["id"] for s in sessions}, {"aaaa1111", "bbbb2222", "cdx-1", "pi-main"})
        ends = [s["ended"] for s in sessions]
        self.assertEqual(ends, sorted(ends, reverse=True))

    def test_session_block_matches_digest(self):
        now = time.time()
        for s in threads.collect(threads.window_seconds("1d"), now=now):
            self.assertIn(threads.session_block(s, now), self.text)

    def test_collect_memo_rereads_only_changed_files(self):
        reads = []
        real = threads.read_claude
        threads.read_claude = lambda path: reads.append(path.stem) or real(path)
        try:
            threads._READ_CACHE.clear()
            threads.collect(threads.window_seconds("1d"), memo=True)
            first = len(reads)
            threads.collect(threads.window_seconds("1d"), memo=True)
            self.assertEqual(len(reads), first)
            path = next(Path(self.tmp.name).glob("claude/projects/*/aaaa1111.jsonl"))
            with open(path, "a", encoding="utf-8") as fh:
                fh.write("\n")
            threads.collect(threads.window_seconds("1d"), memo=True)
            self.assertEqual(reads[first:], ["aaaa1111"])
        finally:
            threads.read_claude = real

    def test_window_parsing(self):
        self.assertEqual(threads.window_seconds("4h"), 4 * 3600)
        self.assertEqual(threads.window_seconds("1m"), 30 * 86400)
        with self.assertRaises(ValueError):
            threads.window_seconds("soon")


class RecapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.env = {"CLAUDE_CONFIG_DIR": str(root / "claude"), "CODEX_HOME": str(root / "codex"),
                    "PI_SESSIONS": str(root / "pi")}
        self.saved = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        ts = "2026-11-26T20:00:00Z"
        proj = root / "claude" / "projects" / "-tmp-proj"
        write_jsonl(proj / "main0001.jsonl", [
            {"type": "user", "cwd": "/tmp/proj", "timestamp": ts, "message": {"content": "wire up paperclip"}},
            {"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "text", "text": "Proposal ready."}]}},
            {"type": "user", "timestamp": ts, "message": {"content": "do everything"}},
            {"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "text", "text": "Built the filter."}]}},
        ])
        write_jsonl(proj / "noreply1.jsonl", [
            {"type": "user", "cwd": "/tmp/proj", "timestamp": ts, "message": {"content": "hello?"}},
        ])
        codex = root / "codex" / "sessions" / "2026" / "11" / "26"
        write_jsonl(codex / "rollout-copy.jsonl", [
            {"type": "session_meta", "timestamp": ts, "payload": {"id": "cdx-copy", "cwd": "/tmp/proj"}},
            {"type": "response_item", "timestamp": ts, "payload": {"type": "message", "role": "user",
             "content": [{"type": "input_text", "text": "wire up  paperclip"}]}},
            {"type": "event_msg", "timestamp": ts, "payload": {"type": "task_complete", "last_agent_message": "Proposal ready."}},
        ])
        write_jsonl(codex / "rollout-worker.jsonl", [
            {"type": "session_meta", "timestamp": ts, "payload": {"id": "cdx-worker", "cwd": "/tmp/proj",
             "source": {"subagent": {"thread_spawn": {"parent_thread_id": "x"}}}}},
            {"type": "response_item", "timestamp": ts, "payload": {"type": "message", "role": "user",
             "content": [{"type": "input_text", "text": "spawned worker task"}]}},
            {"type": "event_msg", "timestamp": ts, "payload": {"type": "task_complete", "last_agent_message": "Done."}},
        ])
        write_jsonl(root / "pi" / "--tmp--" / "rev.jsonl", [
            {"type": "session", "id": "pi-review", "cwd": "/tmp/astra", "timestamp": ts},
            {"type": "message", "timestamp": ts, "message": {"role": "user", "content": [{"type": "text",
             "text": "You are an adversarial reviewer. Find what is wrong."}]}},
            {"type": "message", "timestamp": ts, "message": {"role": "assistant", "content": [{"type": "text", "text": "7 blockers."}]}},
        ])
        self.full = threads.digest(threads.window_seconds("1d"), use_gh=False)
        self.recap = threads.digest(threads.window_seconds("1d"), use_gh=False, recap=True)

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_collect_skips_summarizer_runs(self):
        ts = "2026-11-26T20:00:00Z"
        write_jsonl(Path(self.tmp.name) / "claude" / "projects" / "-tmp-proj" / "summ0001.jsonl", [
            {"type": "user", "cwd": "/tmp/proj", "timestamp": ts,
             "message": {"content": threads.SUMMARIZER_MARKER + "\nSummarize these sessions."}},
            {"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "text", "text": "{}"}]}},
        ])
        ids = {s["id"] for s in threads.collect(threads.window_seconds("1d"))}
        self.assertNotIn("summ0001", ids)
        self.assertIn("main0001", ids)

    def test_codex_worker_threads_are_never_listed(self):
        self.assertNotIn("spawned worker task", self.full)
        self.assertNotIn("cdx-worker", self.recap)

    def test_threads_digest_keeps_every_main_session(self):
        for sid in ("main0001", "noreply1", "cdx-copy", "pi-review"):
            self.assertIn(f" {sid}: ", self.full)
        self.assertNotIn("Left out as minor", self.full)

    def test_recap_keeps_real_work_and_names_what_it_left_out(self):
        self.assertIn("## claude main0001: wire up paperclip", self.recap)
        self.assertEqual(self.recap.count("\n## "), 1)
        self.assertIn("Left out as minor: 3 (", self.recap)
        self.assertIn("pi-review agent-launched", self.recap)
        self.assertIn("noreply1 no reply", self.recap)
        self.assertIn("cdx-copy copy of main0001", self.recap)


if __name__ == "__main__":
    unittest.main()
