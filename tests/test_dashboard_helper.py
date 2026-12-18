"""The dashboard helper over real HTTP: run with `python3 -m unittest tests/test_dashboard_helper.py` from the
repo root. Every test starts `dashboard.py serve` against fixture transcripts and the fake summarizer."""
import hashlib
import hmac
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "skills" / "present" / "dashboard.py"


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def iso(seconds_ago):
    return datetime.fromtimestamp(time.time() - seconds_ago, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def claude_session(root, sid, ask, seconds_ago, cwd="/tmp/proj"):
    ts = iso(seconds_ago)
    write_jsonl(root / "claude" / "projects" / "-tmp-proj" / f"{sid}.jsonl", [
        {"type": "user", "cwd": cwd, "timestamp": ts, "message": {"content": ask}},
        {"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "text", "text": "Done that."}]}},
        {"type": "user", "timestamp": ts, "message": {"content": "and the next part"}},
        {"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "text", "text": "Done too."}]}},
    ])
    path = root / "claude" / "projects" / "-tmp-proj" / f"{sid}.jsonl"
    os.utime(path, (time.time() - seconds_ago, time.time() - seconds_ago))


class HelperCase(unittest.TestCase):
    sessions = 2
    extra_env = {}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        for i in range(self.sessions):
            claude_session(root, f"real{i:04d}", f"build feature {i}", 3600 + i * 60)
        ts = iso(3000)
        write_jsonl(root / "pi" / "--tmp--" / "rev.jsonl", [
            {"type": "session", "id": "pi-review", "cwd": "/tmp/astra", "timestamp": ts},
            {"type": "message", "timestamp": ts, "message": {"role": "user", "content": [
                {"type": "text", "text": "You are an adversarial reviewer. Find what is wrong."}]}},
            {"type": "message", "timestamp": ts, "message": {"role": "assistant", "content": [
                {"type": "text", "text": "7 blockers."}]}},
        ])
        self.data = root / "data"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PRESENT_", "FAKE_SUMMARIZER", "CLAUDE_PLUGIN"))}
        env.update({"PRESENT_DATA": str(self.data), "CLAUDE_CONFIG_DIR": str(root / "claude"),
                    "CODEX_HOME": str(root / "codex"), "PI_SESSIONS": str(root / "pi"),
                    "PRESENT_SUMMARIZER": str(HERE / "fake_summarizer.py")}, **self.extra_env)
        self.proc = subprocess.Popen([sys.executable, "-I", str(SCRIPT), "serve"], env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.info = self.wait_for_helper()

    def tearDown(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)
        self.tmp.cleanup()

    def wait_for_helper(self):
        path = self.data / "dashboard" / "helper.json"
        for _ in range(100):
            if path.exists():
                try:
                    return json.loads(path.read_text(encoding="utf-8"))
                except ValueError:
                    pass
            time.sleep(0.05)
        self.fail("helper.json never appeared")

    def call(self, route, method="GET", token=None, host=None):
        url = f"http://127.0.0.1:{self.info['port']}/present-dashboard{route}"
        sep = "&" if "?" in url else "?"
        if token is not False:
            url += f"{sep}t={token or self.info['token']}"
        req = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            e.close()
            return e.code, None

    def wait_job(self, window="1d"):
        for _ in range(200):
            status, state = self.call(f"/state?w={window}")
            if not state["job"]["running"]:
                return state
            time.sleep(0.05)
        self.fail("job never finished")


class HelperTest(HelperCase):
    def test_rejects_bad_token_and_host(self):
        self.assertEqual(self.call("/state?w=1d", token=False)[0], 403)
        self.assertEqual(self.call("/state?w=1d", token="wrong")[0], 403)
        self.assertEqual(self.call("/state?w=1d", host="evil.example")[0], 403)

    def test_ping_proves_it_knows_the_token(self):
        status, body = self.call("/ping?n=abc123", token=False)
        self.assertEqual(status, 200)
        expected = hmac.new(self.info["token"].encode(), b"abc123", hashlib.sha256).hexdigest()
        self.assertEqual(body, {"proof": expected})
        self.assertEqual(self.call("/ping", token=False)[0], 400)
        self.assertEqual(self.call("/ping?n=abc123", token=False, host="evil.example")[0], 403)

    def test_rejects_non_ascii_token_and_bad_post(self):
        self.assertEqual(self.call("/state?w=1d", token="%C3%A9")[0], 403)
        self.assertEqual(self.call("/refresh?w=1d&auto=0", method="POST", token="wrong")[0], 403)
        self.assertFalse(self.call("/state?w=1d")[1]["job"]["running"])

    def test_rejects_unknown_window(self):
        self.assertEqual(self.call("/state?w=5y")[0], 400)

    def test_helper_json_is_private(self):
        mode = (self.data / "dashboard" / "helper.json").stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_state_lists_sessions_and_hides_minor(self):
        status, state = self.call("/state?w=1d")
        self.assertEqual(status, 200)
        self.assertEqual(len(state["sessions"]), 2)
        self.assertTrue(all(c["pending"] for c in state["sessions"]))
        self.assertEqual(state["hidden_minor"], 1)
        self.assertEqual(state["stale_sessions"], 2)

    def test_refresh_summarizes_then_state_is_fresh(self):
        status, body = self.call("/refresh?w=1d&auto=0", method="POST")
        self.assertTrue(body["started"])
        state = self.wait_job()
        self.assertTrue(all(c["summary"].startswith("Summary of") for c in state["sessions"]))
        self.assertEqual(state["stale_sessions"], 0)
        self.assertFalse(state["threads_stale"])
        self.assertEqual(len(state["threads"]), 1)
        self.assertEqual(self.call("/refresh?w=1d&auto=1", method="POST")[1]["reason"], "up_to_date")


class StateOrderTest(unittest.TestCase):
    def test_state_reads_the_job_before_the_snapshot(self):
        """A job that ends while state is reading must not be reported as ended with pre-job data."""
        sys.path.insert(0, str(SCRIPT.parent))
        import dashboard
        helper = dashboard.Helper(0, "t")
        helper.job["running"] = True

        def snapshot(window):
            helper.job["running"] = False  # the job finishes mid-read
            return {"now": 0, "sessions": [], "board": {"sessions": [], "hidden_minor": 0, "stale": []},
                    "records": [], "git": {}, "cwds": [], "threads": [], "threads_stale": True}

        helper.snapshot = snapshot
        self.assertTrue(helper.state("1d")["job"]["running"])


class GitRepoHelperTest(HelperCase):
    """Sessions in a real git repo: the threads fingerprint must match between state and refresh."""
    def setUp(self):
        self.repo = tempfile.TemporaryDirectory()
        subprocess.run(["git", "init", "-q", self.repo.name], check=True)
        super().setUp()
        claude_session(Path(self.tmp.name), "repo0001", "work in the repo", 600, cwd=self.repo.name)

    def tearDown(self):
        super().tearDown()
        self.repo.cleanup()

    def test_threads_fresh_after_refresh_in_a_git_repo(self):
        self.call("/refresh?w=1d&auto=0", method="POST")
        state = self.wait_job()
        self.assertFalse(state["threads_stale"])
        self.assertEqual(self.call("/refresh?w=1d&auto=1", method="POST")[1]["reason"], "up_to_date")


class DroppedSessionHelperTest(HelperCase):
    extra_env = {"FAKE_SUMMARIZER_DROP": "real0000"}

    def test_auto_refresh_does_not_repay_a_session_that_just_failed(self):
        self.call("/refresh?w=1d&auto=0", method="POST")
        state = self.wait_job()
        self.assertEqual(state["stale_sessions"], 1)  # the dropped one stays stale, as the spec says
        status, body = self.call("/refresh?w=1d&auto=1", method="POST")
        self.assertFalse(body["started"])
        self.assertEqual(body["reason"], "recently_failed")
        self.assertTrue(self.call("/refresh?w=1d&auto=0", method="POST")[1]["started"])  # manual still works


class BusyHelperTest(HelperCase):
    extra_env = {"FAKE_SUMMARIZER_DELAY": "2"}

    def test_second_refresh_while_running_reports_job(self):
        self.assertTrue(self.call("/refresh?w=1d&auto=0", method="POST")[1]["started"])
        status, body = self.call("/refresh?w=1d&auto=0", method="POST")
        self.assertFalse(body["started"])
        self.assertEqual(body["reason"], "running")
        self.assertTrue(body["job"]["running"])


class OverCapHelperTest(HelperCase):
    sessions = 21

    def test_auto_refresh_over_cap_does_nothing(self):
        status, body = self.call("/refresh?w=1d&auto=1", method="POST")
        self.assertEqual(body["reason"], "over_cap")
        self.assertFalse(self.call("/state?w=1d")[1]["job"]["running"])
        self.assertTrue(self.call("/refresh?w=1d&auto=0", method="POST")[1]["started"])


class FailingHelperTest(HelperCase):
    extra_env = {"FAKE_SUMMARIZER_FAIL": "1"}

    def test_failure_shows_in_job_error(self):
        self.call("/refresh?w=1d&auto=0", method="POST")
        state = self.wait_job()
        self.assertTrue(state["job"]["error"])
        self.assertTrue(all(c.get("pending") for c in state["sessions"]))


class IdleHelperTest(HelperCase):
    extra_env = {"PRESENT_DASHBOARD_IDLE": "2"}

    def test_idle_exit_removes_helper_json(self):
        self.proc.wait(timeout=40)
        self.assertFalse((self.data / "dashboard" / "helper.json").exists())


if __name__ == "__main__":
    unittest.main()
