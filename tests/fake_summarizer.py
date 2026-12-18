#!/usr/bin/env python3
"""Stands in for `claude -p` in tests (PRESENT_SUMMARIZER=<this file>): reads the digest on stdin and prints
the JSON `claude -p --output-format json` would, with predictable content.

  FAKE_SUMMARIZER_FAIL=1      exit 1
  FAKE_SUMMARIZER_DROP=<id>   leave that session out of the answer
  FAKE_SUMMARIZER_EXTRA=<id>  add a session that was not asked about
  FAKE_SUMMARIZER_DELAY=<s>   sleep first
  FAKE_SUMMARIZER_ERROR_RESULT=<text> [FAKE_SUMMARIZER_EXIT=<code>]  print an is_error result
"""
import json
import os
import re
import sys
import time

time.sleep(float(os.environ.get("FAKE_SUMMARIZER_DELAY") or 0))
if os.environ.get("FAKE_SUMMARIZER_FAIL") == "1":
    print("fake failure", file=sys.stderr)
    sys.exit(1)
if os.environ.get("FAKE_SUMMARIZER_ERROR_RESULT"):  # what the real CLI prints when, say, not logged in
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": os.environ["FAKE_SUMMARIZER_ERROR_RESULT"]}))
    sys.exit(int(os.environ.get("FAKE_SUMMARIZER_EXIT") or 0))
stdin = sys.stdin.read()
ids = re.findall(r"(?m)^## \S+ (\S+):", stdin) or re.findall(r'"session": "([^"]+)"', stdin)
if "THREADS" in sys.argv[-1]:
    out = {"threads": [{"title": "Fake thread", "why": "w", "next": "n", "priority": "high", "effort": "quick",
                        "project": "p", "source": "claude", "session": ids[0] if ids else "", "at": 1}]}
else:
    drop, extra = os.environ.get("FAKE_SUMMARIZER_DROP"), os.environ.get("FAKE_SUMMARIZER_EXTRA")
    ids = [i for i in ids if i != drop] + ([extra] if extra else [])
    out = {"sessions": [{"session": i, "summary": f"Summary of {i}", "status": "done", "throwaway": False,
                         "topics": [{"topic": "Work", "outcome": "Done."}], "open_threads": []} for i in ids]}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.001,
                  "result": json.dumps(out), "structured_output": out}))
