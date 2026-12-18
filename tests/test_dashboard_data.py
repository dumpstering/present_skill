"""Unit tests for dashboard_data.py: run with `python3 -m unittest tests/test_dashboard_data.py` from the repo root."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "skills" / "present"))
import dashboard_data as dd  # noqa: E402

NOW = 1_800_000_000


def sess(sid, ended, turns=None, cwd="/tmp/proj", started=None):
    turns = turns or [["build the export", "Built it."], ["now push", "Pushed."]]
    return {"source": "claude", "id": sid, "cwd": cwd, "title": turns[0][0], "turns": turns, "final": turns[-1][1],
            "interrupted": False, "ends_with_question": False, "started": started or ended - 600, "ended": ended,
            "resume": f"cd {cwd} && claude --resume {sid}"}


def record(sid, summarized_through, summarized_at, **extra):
    r = {"session": sid, "title": "Export", "source": "claude", "project": "proj", "status": "done",
         "started": 0, "at": summarized_through, "summary": "Built the export.", "topics": [], "resume": "",
         "summarized_through": summarized_through, "summarized_at": summarized_at, "throwaway": False,
         "open_threads": []}
    r.update(extra)
    return r


class StalenessTest(unittest.TestCase):
    def test_new_session_is_stale(self):
        self.assertTrue(dd.is_stale(sess("a", 200), None, NOW))

    def test_session_with_new_activity_is_stale(self):
        self.assertTrue(dd.is_stale(sess("a", 200), record("a", 100, 150), 10_000))

    def test_unchanged_session_is_fresh(self):
        self.assertFalse(dd.is_stale(sess("a", 200), record("a", 200, 250), 10_000))

    def test_running_session_waits_30_minutes(self):
        s = sess("a", NOW - 60)
        self.assertFalse(dd.is_stale(s, record("a", NOW - 120, NOW - 600), NOW))
        self.assertTrue(dd.is_stale(s, record("a", NOW - 120, NOW - 1900), NOW))


class BoardTest(unittest.TestCase):
    def test_board_hides_minor_and_counts_them(self):
        reviewer = sess("rev", NOW - 5000, [["You are an adversarial reviewer. Find what is wrong.", "7 blockers."]])
        real = sess("real", NOW - 4000)
        junk = sess("junk", NOW - 3000, [["quick question", "Yes."], ["thanks", "Sure."]])
        cache = {"junk": record("junk", NOW - 3000, NOW - 2000, throwaway=True)}
        board = dd.board_for("1d", [real, junk, reviewer], cache, NOW)
        self.assertEqual(board["hidden_minor"], 2)
        self.assertEqual([c["session"] for c in board["sessions"]], ["real"])

    def test_unsummarized_session_gets_pending_card(self):
        board = dd.board_for("1d", [sess("new1", NOW - 4000)], {}, NOW)
        card = board["sessions"][0]
        self.assertTrue(card["pending"])
        self.assertEqual(card["latest_ask"], "now push")
        self.assertEqual(card["project"], "proj")
        self.assertEqual(board["stale"], ["new1"])

    def test_summarized_card_uses_cache_and_live_status(self):
        s = sess("a", NOW - 60)
        board = dd.board_for("1d", [s], {"a": record("a", NOW - 60, NOW - 30, summary="Did it.")}, NOW)
        card = board["sessions"][0]
        self.assertEqual(card["summary"], "Did it.")
        self.assertEqual(card["status"], "running")
        self.assertFalse(card.get("pending"))
        self.assertEqual(board["stale"], [])


class BatchTest(unittest.TestCase):
    def test_batches_respect_limit(self):
        blocks = [("a", "x" * 40_000), ("b", "x" * 30_000), ("c", "x" * 10_000), ("d", "x" * 70_000)]
        out = dd.batches(blocks, limit=60_000)
        self.assertEqual([len(b) for b in out], [1, 2, 1])
        self.assertEqual([sid for b in out for sid, _ in b], ["a", "b", "c", "d"])


class CacheFileTest(unittest.TestCase):
    def test_corrupt_cache_loads_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sessions.json"
            p.write_text("{", encoding="utf-8")
            self.assertEqual(dd.load_cache(p), {})

    def test_save_then_load_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sub" / "sessions.json"
            dd.save_cache(p, {"a": record("a", 1, 2)})
            self.assertEqual(dd.load_cache(p)["a"]["summary"], "Built the export.")

    def test_prune_drops_old_records(self):
        cache = {"old": record("old", NOW - 40 * 86400, NOW), "new": record("new", NOW - 86400, NOW)}
        self.assertEqual(set(dd.prune(cache, NOW)), {"new"})


class SummarizerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {"PRESENT_SUMMARIZER": str(HERE / "fake_summarizer.py")}
        self.saved = {k: os.environ.get(k) for k in ("PRESENT_SUMMARIZER", "FAKE_SUMMARIZER_FAIL",
                                                      "FAKE_SUMMARIZER_DROP", "FAKE_SUMMARIZER_EXTRA",
                                                      "FAKE_SUMMARIZER_ERROR_RESULT", "FAKE_SUMMARIZER_EXIT")}
        os.environ.update(self.env)
        dd.DASH = Path(self.tmp.name)

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_summarize_fills_cache_and_reports_progress(self):
        stale, cache, calls = [sess("s1", NOW - 900), sess("s2", NOW - 800)], {}, []
        errors = dd.summarize(stale, cache, NOW, lambda done, total: calls.append((done, total)))
        self.assertEqual(errors, [])
        for s in stale:
            self.assertEqual(cache[s["id"]]["summary"], f"Summary of {s['id']}")
            self.assertEqual(cache[s["id"]]["summarized_through"], s["ended"])
            self.assertEqual(cache[s["id"]]["summarized_at"], NOW)
        self.assertEqual(calls[-1], (1, 1))

    def test_unknown_and_missing_ids_are_safe(self):
        os.environ["FAKE_SUMMARIZER_EXTRA"] = "zzz"
        os.environ["FAKE_SUMMARIZER_DROP"] = "s2"
        old = record("s2", NOW - 5000, NOW - 4000)
        cache = {"s2": dict(old)}
        dd.summarize([sess("s1", NOW - 900), sess("s2", NOW - 800)], cache, NOW, lambda d, t: None)
        self.assertNotIn("zzz", cache)
        self.assertEqual(cache["s2"], old)
        self.assertIn("s1", cache)

    def test_failed_batch_keeps_old_records_and_reports(self):
        os.environ["FAKE_SUMMARIZER_FAIL"] = "1"
        cache = {"s1": record("s1", NOW - 5000, NOW - 4000)}
        before = json.dumps(cache, sort_keys=True)
        errors = dd.summarize([sess("s1", NOW - 900)], cache, NOW, lambda d, t: None)
        self.assertEqual(len(errors), 1)
        self.assertEqual(json.dumps(cache, sort_keys=True), before)

    def test_missing_claude_reports_cause(self):
        os.environ["PRESENT_SUMMARIZER"] = "/nonexistent/claude"
        with self.assertRaises(dd.SummarizerError) as ctx:
            dd.run_summarizer(dd.SESSION_SCHEMA, dd.SESSION_PROMPT, "x")
        self.assertIn("not found", str(ctx.exception))

    def test_error_result_is_named_on_nonzero_exit(self):
        os.environ["FAKE_SUMMARIZER_ERROR_RESULT"] = "Not logged in · Please run /login"
        os.environ["FAKE_SUMMARIZER_EXIT"] = "1"
        with self.assertRaises(dd.SummarizerError) as ctx:
            dd.run_summarizer(dd.SESSION_SCHEMA, dd.SESSION_PROMPT, "x")
        self.assertIn("Not logged in", str(ctx.exception))

    def test_error_result_is_named_on_zero_exit(self):
        os.environ["FAKE_SUMMARIZER_ERROR_RESULT"] = "Credit balance is too low"
        with self.assertRaises(dd.SummarizerError) as ctx:
            dd.run_summarizer(dd.SESSION_SCHEMA, dd.SESSION_PROMPT, "x")
        self.assertIn("Credit balance is too low", str(ctx.exception))

    def test_repeated_batch_failures_are_reported_once(self):
        os.environ["FAKE_SUMMARIZER_FAIL"] = "1"
        saved, dd.BATCH_CHARS = dd.BATCH_CHARS, 10
        try:
            errors = dd.summarize([sess("s1", NOW - 900), sess("s2", NOW - 800)], {}, NOW, lambda d, t: None)
        finally:
            dd.BATCH_CHARS = saved
        self.assertEqual(len(errors), 1)

    def test_cmd_has_required_flags(self):
        os.environ.pop("PRESENT_SUMMARIZER")
        cmd = dd.summarizer_cmd(dd.SESSION_SCHEMA, dd.SESSION_PROMPT)
        self.assertEqual(cmd[0], "claude")
        for flag in ("-p", "--no-session-persistence", "--strict-mcp-config", "--json-schema"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(cmd[cmd.index("--model") + 1], "sonnet")
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "json")
        self.assertEqual(cmd[-1].splitlines()[0], dd.threads.SUMMARIZER_MARKER)

    def test_success_logs_cost(self):
        dd.run_summarizer(dd.SESSION_SCHEMA, dd.SESSION_PROMPT, "## claude s1: x")
        line = json.loads((dd.DASH / "helper.log").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(line["kind"], "summarizer")
        self.assertEqual(line["cost_usd"], 0.001)

    def test_threads_fingerprint_changes_with_git(self):
        records = [record("s1", 100, 200)]
        self.assertNotEqual(dd.threads_fingerprint(records, {"/a": {"branch": "main", "unpushed": 0}}),
                            dd.threads_fingerprint(records, {"/a": {"branch": "main", "unpushed": 2}}))

    def test_threads_fingerprint_ignores_uncommitted_churn(self):
        records = [record("s1", 100, 200)]
        fp = lambda n: dd.threads_fingerprint(records, {"/a": {"branch": "main", "uncommitted": n, "unpushed": 0}})
        self.assertEqual(fp(3), fp(5))
        self.assertNotEqual(fp(3), fp(0))

    def test_rebuild_threads_keeps_the_given_fingerprint(self):
        dd.rebuild_threads("1d", [record("s1", 100, 200)], {"/a": {"open_prs": []}}, NOW, fingerprint="abc")
        self.assertEqual(dd.load_threads("1d")["fingerprint"], "abc")

    def test_rebuild_threads_writes_file(self):
        out = dd.rebuild_threads("1d", [record("s1", 100, 200)], {}, NOW)
        self.assertEqual(out["threads"][0]["title"], "Fake thread")
        self.assertEqual(dd.load_threads("1d")["fingerprint"], dd.threads_fingerprint([record("s1", 100, 200)], {}))


if __name__ == "__main__":
    unittest.main()
