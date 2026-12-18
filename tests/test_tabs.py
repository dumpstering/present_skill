"""Tab handling and recap boards in present.py: run with `python3 -m unittest tests/test_tabs.py`
from the repo root. The browser is never touched: find_tab and open_page are replaced."""
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
