"""Data side of the session dashboard: the summary cache, staleness, minor filtering and batching.

Standard library only. `threads.py` collects sessions for free; this module decides which ones need a
(paid) summary and turns cache records into the cards the dashboard page draws.
"""
import hashlib
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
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
AUTO_RETRY_SECONDS = 1800         # an automatic refresh skips what failed in the last 30 minutes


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
    return threads.collect(threads.window_seconds(window), exclude, now, memo=True)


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


# ---------------------------------------------------------------- summarizer (headless claude)

CALL_TIMEOUT = 300
MAX_PARALLEL = 2       # the owner's Mac has crashed under heavier parallel load
BUDGET_USD = "2"       # per call; only bites on API-key auth

_THREAD_ITEM = {"type": "object", "additionalProperties": False,
                "required": ["title", "why", "next", "priority", "effort"],
                "properties": {"title": {"type": "string"}, "why": {"type": "string"}, "next": {"type": "string"},
                               "priority": {"enum": ["high", "medium", "low"]},
                               "effort": {"enum": ["quick", "medium", "long"]}}}
SESSION_SCHEMA = json.dumps({
    "type": "object", "additionalProperties": False, "required": ["sessions"],
    "properties": {"sessions": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["session", "summary", "status", "throwaway", "topics", "open_threads"],
        "properties": {
            "session": {"type": "string"}, "summary": {"type": "string"},
            "status": {"enum": ["running", "waiting", "stopped", "done"]}, "throwaway": {"type": "boolean"},
            "topics": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                   "required": ["topic", "outcome"],
                                                   "properties": {"topic": {"type": "string"},
                                                                  "outcome": {"type": "string"}}}},
            "open_threads": {"type": "array", "items": _THREAD_ITEM}}}}}})
THREADS_SCHEMA = json.dumps({
    "type": "object", "additionalProperties": False, "required": ["threads"],
    "properties": {"threads": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["title", "why", "next", "priority", "effort", "project", "source", "session", "at"],
        "properties": dict(_THREAD_ITEM["properties"], project={"type": "string"}, source={"type": "string"},
                           session={"type": "string"}, at={"type": "integer"})}}}})

SESSION_PROMPT = threads.SUMMARIZER_MARKER + """
Stdin holds a digest of coding-agent sessions (Claude Code, Codex, Pi). Each `## <source> <id>: <title>`
block lists the session's folder, status, times, resume command, and each turn as the user's ask and the
reply that ended it. Return one entry per session id in the digest, and no others:
- summary: one plain sentence on what the session did.
- topics: group turns about the same thing; name each topic in a few words and give its outcome in one
  sentence (what was produced, decided or left).
- status: running if the digest says running now; waiting if it ended on a question or an approval for
  the user; stopped if interrupted or ended mid-task; else done.
- throwaway: true only for a plainly throwaway session: a one-off quick question, a test ping, a task
  abandoned after one exchange. Anything that produced, decided or changed something is not. When
  unsure, false.
- open_threads: work this session left open: a question or approval left waiting, an interrupted step,
  a "next step" or handoff not taken up, a failure left unresolved. `next` is the exact command or prompt
  that closes it, usually the resume command plus what to ask for. priority high blocks other work or
  risks losing work; medium is real but can wait; low is nice to have. effort quick is minutes, medium
  one session, long more. Work still running is in progress, not open.
Write plainly, no em-dashes."""

THREADS_PROMPT = threads.SUMMARIZER_MARKER + """
THREADS. Stdin is JSON: "sessions" (each with id, title, project, source, at, summary and its candidate
open_threads) and "git" (uncommitted files, unpushed commits and open PRs per folder). Return the loose
threads that are still open across all of them, ranked:
- A later session that finished the work closes a thread; drop it. Merge duplicates.
- Add threads for unpushed commits, uncommitted work and open PRs in "git" when no session covers them.
- Keep each thread's session id, project, source and at (the session's at) from the session it came from.
- priority high blocks other work or risks losing work; medium can wait; low is nice to have.
- effort quick is minutes, medium one session, long more.
- next is the exact command or prompt that closes it.
Write plainly, no em-dashes."""


class SummarizerError(Exception):
    pass


def log_line(**fields):
    fields["ts"] = int(time.time())
    try:
        DASH.mkdir(parents=True, exist_ok=True)
        with open(DASH / "helper.log", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(fields) + "\n")
    except OSError:
        pass


def summarizer_cmd(schema, prompt):
    return [os.environ.get("PRESENT_SUMMARIZER") or "claude", "-p", "--model", "sonnet",
            "--no-session-persistence", "--tools", "", "--strict-mcp-config", "--output-format", "json",
            "--json-schema", schema, "--max-budget-usd", BUDGET_USD, prompt]


def run_summarizer(schema, prompt, stdin_text, timeout=CALL_TIMEOUT):
    """The structured output of one headless claude call; SummarizerError names what went wrong."""
    cmd, started = summarizer_cmd(schema, prompt), time.time()
    try:
        r = subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "CLAUDE_PRESENT": "0"})
    except FileNotFoundError:
        raise SummarizerError(f"{cmd[0]} not found on PATH") from None
    except subprocess.TimeoutExpired:
        raise SummarizerError(f"summarizer timed out after {timeout} s") from None
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = None
    if isinstance(out, dict) and out.get("is_error"):  # the CLI's own words, e.g. "Not logged in"
        raise SummarizerError(f"claude: {str(out.get('result') or out.get('subtype') or 'error')[:200]}")
    if r.returncode != 0:
        detail = (r.stderr or r.stdout).strip().splitlines()
        raise SummarizerError(f"summarizer exited {r.returncode}: {detail[-1][:200] if detail else 'no output'}")
    if not isinstance(out, dict):
        raise SummarizerError("summarizer printed something other than JSON")
    if not isinstance(out.get("structured_output"), dict):
        raise SummarizerError(f"summarizer returned no usable result ({out.get('subtype') or 'unknown'})")
    log_line(kind="summarizer", cost_usd=out.get("total_cost_usd"), seconds=round(time.time() - started, 1))
    return out["structured_output"]


def _record(s, item, now):
    project = Path(s["cwd"]).name if s["cwd"] else ""
    open_threads = [dict(t, project=project, source=s["source"], session=s["id"], at=s["ended"])
                    for t in item.get("open_threads") or []]
    return {"session": s["id"], "title": threads.clip(s["title"], 90), "source": s["source"], "project": project,
            "status": item.get("status") or "done", "started": s["started"], "at": s["ended"],
            "summary": item.get("summary") or "", "topics": item.get("topics") or [], "resume": s["resume"],
            "summarized_through": s["ended"], "summarized_at": now, "throwaway": bool(item.get("throwaway")),
            "open_threads": open_threads}


def summarize(stale, cache, now, on_batch):
    """Summarize `stale` sessions into `cache` batch by batch; returns an error string per failed batch."""
    by_id = {s["id"]: s for s in stale}
    work = batches([(s["id"], threads.session_block(s, now)) for s in stale], BATCH_CHARS)
    errors, done = [], 0
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as pool:
        futures = [pool.submit(run_summarizer, SESSION_SCHEMA, SESSION_PROMPT, "\n".join(t for _, t in batch))
                   for batch in work]
        for future in as_completed(futures):
            try:
                for item in future.result().get("sessions") or []:
                    s = by_id.get(item.get("session"))
                    if s:  # ids it was not asked about are ignored
                        cache[s["id"]] = _record(s, item, now)
            except SummarizerError as exc:
                errors.append(str(exc))
                log_line(kind="error", error=str(exc))
            done += 1
            on_batch(done, len(work))
    return list(dict.fromkeys(errors))  # N failing batches usually fail for one reason


def threads_fingerprint(records, git):
    """Changes when a session's summary or a folder's branch, unpushed count or clean/dirty state changes.
    Exact uncommitted counts are left out: agents editing a repo would make the threads stale every minute."""
    pairs = sorted((r["session"], r.get("summarized_through", 0)) for r in records)
    folders = {cwd: [g.get("branch"), bool(g.get("uncommitted")), g.get("unpushed")] for cwd, g in git.items()}
    return hashlib.sha1((json.dumps(pairs) + json.dumps(folders, sort_keys=True)).encode()).hexdigest()


def threads_file(window):
    return DASH / f"threads-{window}.json"


def load_threads(window):
    try:
        data = json.loads(threads_file(window).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def rebuild_threads(window, records, git, now, fingerprint=None):
    payload = {"sessions": [{k: r.get(k) for k in ("session", "title", "project", "source", "at", "summary",
                                                   "open_threads")} for r in records],
               "git": git}
    out = run_summarizer(THREADS_SCHEMA, THREADS_PROMPT, json.dumps(payload, indent=1))
    result = {"fingerprint": fingerprint or threads_fingerprint(records, git), "built_at": int(now),
              "threads": out.get("threads") or []}
    save_cache(threads_file(window), result)
    return result
