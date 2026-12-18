"""Tab handling and recap boards in present.py: run with `python3 -m unittest tests/test_tabs.py`
from the repo root. The browser is never touched: find_tab and open_page are replaced."""
import importlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "present"))


class TabTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["PRESENT_DATA"] = self.tmp.name
        import present
        self.present = importlib.reload(present)
        self.opened = []
        self.tab = None
        self.present.find_tab = lambda path, focus: self.tab
        self.present.open_page = lambda path, focus=True: self.opened.append(path) or "opened"

    def tearDown(self):
        os.environ.pop("PRESENT_DATA", None)
        self.tmp.cleanup()

    def show(self, event="Stop"):
        return self.present.present("tabtest1", "/tmp", "reply", "A reply.", event=event)[1]

    def test_first_reply_opens_a_tab(self):
        self.assertEqual(self.show(), "opened")
        self.assertEqual(len(self.opened), 1)

    def test_a_closed_tab_is_reopened_on_the_next_reply(self):
        self.show()
        self.tab = "none"
        self.assertEqual(self.show(), "reopened")
        self.assertEqual(len(self.opened), 2)

    def test_an_open_tab_is_updated_not_duplicated(self):
        self.show()
        self.tab = "found"
        self.assertEqual(self.show(), "updated in place")
        self.assertEqual(self.show(event="cli"), "updated in place, brought forward")
        self.assertEqual(len(self.opened), 1)

    def test_without_tab_lookup_it_opens_once_per_session(self):
        self.show()
        self.tab = None
        self.assertEqual(self.show(), "updated in place")
        self.assertEqual(len(self.opened), 1)


class RecapBoardTest(unittest.TestCase):
    def setUp(self):
        import present
        self.present = present

    def test_recap_needs_no_threads_and_opens_on_sessions(self):
        _, board = self.present.threads_board({"sessions": [{"title": "Paperclip"}]}, recap=True)
        self.assertEqual(board["mode"], "recap")
        self.assertEqual(board["title"], "Session recap")
        self.assertEqual(board["threads"], [])

    def test_recap_still_needs_sessions(self):
        with self.assertRaises(ValueError):
            self.present.threads_board({"title": "x"}, recap=True)

    def test_loose_threads_board_still_needs_threads(self):
        with self.assertRaises(ValueError):
            self.present.threads_board({"sessions": []})


class DashboardCommandTest(unittest.TestCase):
    """`present.py dashboard` starts or reuses the helper; no browser is touched (PRESENT_DRY_OPEN=1)."""
    SCRIPT = Path(__file__).resolve().parent.parent / "skills" / "present" / "present.py"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data = root / "data"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("PRESENT_", "CLAUDE_PLUGIN", "FAKE_"))}
        self.env.update({"PRESENT_DATA": str(self.data), "CLAUDE_CONFIG_DIR": str(root / "claude"),
                         "CODEX_HOME": str(root / "codex"), "PI_SESSIONS": str(root / "pi"), "PRESENT_DRY_OPEN": "1",
                         "PRESENT_SUMMARIZER": str(Path(__file__).resolve().parent / "fake_summarizer.py")})

    def tearDown(self):
        try:
            os.kill(self.info()["pid"], 15)
        except (OSError, ValueError, KeyError):
            pass
        self.tmp.cleanup()

    def info(self):
        return json.loads((self.data / "dashboard" / "helper.json").read_text(encoding="utf-8"))

    def run_dashboard(self):
        return subprocess.run([sys.executable, "-I", str(self.SCRIPT), "dashboard", "1d"], env=self.env,
                              capture_output=True, text=True, timeout=30)

    def state_ok(self):
        info = self.info()
        url = f"http://127.0.0.1:{info['port']}/present-dashboard/state?w=1d&t={info['token']}"
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status == 200

    def test_dashboard_starts_helper_when_probe_fails(self):
        (self.data / "dashboard").mkdir(parents=True)
        (self.data / "dashboard" / "helper.json").write_text(json.dumps({"pid": 1, "port": 9, "token": "x"}))
        r = self.run_dashboard()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Dashboard: http://127.0.0.1:", r.stdout)
        self.assertNotEqual(self.info()["port"], 9)
        self.assertTrue(self.state_ok())

    def test_dashboard_ignores_an_impostor_on_the_port(self):
        import http.server
        import threading

        class Yes(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = b'{"proof": "nope", "ok": true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        impostor = http.server.HTTPServer(("127.0.0.1", 0), Yes)
        threading.Thread(target=impostor.serve_forever, daemon=True).start()
        try:
            port = impostor.server_address[1]
            (self.data / "dashboard").mkdir(parents=True)
            (self.data / "dashboard" / "helper.json").write_text(json.dumps({"pid": 1, "port": port, "token": "x"}))
            r = self.run_dashboard()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotEqual(self.info()["port"], port)
        finally:
            impostor.shutdown()

    def test_dashboard_never_prints_the_token(self):
        r = self.run_dashboard()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn(self.info()["token"], r.stdout + r.stderr)

    def test_dashboard_reuses_live_helper(self):
        self.assertEqual(self.run_dashboard().returncode, 0)
        first = self.info()["pid"]
        self.assertEqual(self.run_dashboard().returncode, 0)
        self.assertEqual(self.info()["pid"], first)


class DashboardTabModeTest(unittest.TestCase):
    def test_dashboard_tab_mode_arg(self):
        import present
        seen = []

        class Done:
            stdout = "found"

        with mock.patch.object(present.sys, "platform", "darwin"), \
                mock.patch.object(present.subprocess, "run", lambda argv, **kw: seen.append((argv, kw)) or Done()):
            self.assertEqual(present.find_tab("http://127.0.0.1:5/present-dashboard?t=secret", True, dashboard=True), "found")
        argv, kw = seen[0]
        self.assertEqual(argv[-2:], ["1", "dashboard"])
        self.assertFalse(any("secret" in a for a in argv))  # other accounts can read argv with ps
        self.assertIn("secret", kw["env"]["PRESENT_URL"])


if __name__ == "__main__":
    unittest.main()
