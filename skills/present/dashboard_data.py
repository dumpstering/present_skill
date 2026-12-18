"""Data side of the session dashboard: the summary cache, staleness, minor filtering and batching.

Standard library only. `threads.py` collects sessions for free; this module decides which ones need a
(paid) summary and turns cache records into the cards the dashboard page draws.
"""
import json
import os
from pathlib import Path

import threads

HOME = Path(__file__).resolve().parent
DATA = Path(os.environ.get("PRESENT_DATA") or os.environ.get("CLAUDE_PLUGIN_DATA") or HOME)
DASH = DATA / "dashboard"
CACHE_FILE = DASH / "sessions.json"

WINDOWS = ("1h", "4h", "1d", "1w", "1m")
AUTO_CAP = 20                     # an automatic refresh runs only when this many sessions or fewer are stale
RUNNING_SECONDS = 600             # written to this recently: the session is still running
RUNNING_RESUMMARY_SECONDS = 1800  # a running session is re-summarized at most this often
BATCH_CHARS = 60_000              # digest text per summarizer call
CACHE_DAYS = 31                   # the widest window is 30 days


def load_cache(path=CACHE_FILE):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_cache(path, cache):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cache, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def is_stale(s, record, now):
    if not record:
        return True
    if s["ended"] <= record.get("summarized_through", 0):
        return False
    if now - s["ended"] < RUNNING_SECONDS:
        return now - record.get("summarized_at", 0) > RUNNING_RESUMMARY_SECONDS
    return True


def window_sessions(window, now, exclude=""):
    return threads.collect(threads.window_seconds(window), exclude, now)


def board_for(window, sessions, cache, now):
    """Cards for the window's sessions -> {"sessions": [card], "hidden_minor": n, "stale": [ids]}."""
    minor = threads.minor_reasons(sessions)
    cards, hidden, stale = [], 0, []
    for s in sessions:
        record = cache.get(s["id"])
        if s["id"] in minor or (record and record.get("throwaway")):
            hidden += 1
            continue
        if is_stale(s, record, now):
            stale.append(s["id"])
        running = now - s["ended"] < RUNNING_SECONDS
        if record:
            card = {k: v for k, v in record.items() if k not in ("summarized_through", "summarized_at", "throwaway", "open_threads")}
            card["at"], card["started"] = s["ended"], s["started"]
            if running:
                card["status"] = "running"
        else:
            card = {"session": s["id"], "title": threads.clip(s["title"], 90), "source": s["source"],
                    "project": Path(s["cwd"]).name if s["cwd"] else "", "status": "running" if running else "done",
                    "at": s["ended"], "started": s["started"], "resume": s["resume"], "pending": True,
                    "latest_ask": threads.clip(s["turns"][-1][0], threads.ASK_TEXT_CHARS)}
        cards.append(card)
    return {"sessions": cards, "hidden_minor": hidden, "stale": stale}


def batches(blocks, limit=BATCH_CHARS):
    """[(session id, block text)] -> batches of at most `limit` characters; an oversized block goes alone."""
    out, size = [], 0
    for sid, text in blocks:
        if not out or size + len(text) > limit:
            out.append([])
            size = 0
        out[-1].append((sid, text))
        size += len(text)
    return out


def prune(cache, now):
    cutoff = now - CACHE_DAYS * 86400
    return {sid: r for sid, r in cache.items() if r.get("at", 0) >= cutoff}
