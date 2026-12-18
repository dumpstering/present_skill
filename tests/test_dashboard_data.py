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


if __name__ == "__main__":
    unittest.main()
