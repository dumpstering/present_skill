#!/usr/bin/env python3
"""Open a long Claude Code reply, question, or plan as a formatted local browser page.

Windows / macOS / Linux; Chrome, Edge, Firefox, Safari. Standard library only,
Python 3.8+. See README.md.

One page per session (out/<session>.html). The page polls a sibling feed file
(out/<session>.data.js) and re-renders in place, so there is no tab scripting:
the first call opens a tab, later calls only rewrite the feed.

CLI:
  present.py show <file.md | ->  [--kind reply|question|plan] [--session=ID] [--open] [--no-open]
  present.py show <board.json>   --kind threads [--session=ID]   (a loose-threads board; see threads.py)
  present.py show <board.json>   --kind recap [--session=ID]     (sessions only; threads.py --recap)
  present.py turn                [--back N] [--session=ID] [--open] [--no-open]
  present.py theme [id]
  present.py dashboard [1h|4h|1d|1w|1m]   (start the session dashboard helper and open its tab)
  present.py on | off | status | last | prune
  present.py                     (no arguments: hook mode, reads a hook payload on stdin)

  show   render a markdown file (or stdin) that Claude wrote
  turn   render a finished turn straight from the session transcript (no rewriting)
         --back 1 (default) is the turn before the one now running
  theme  list the page styles, or set the one open pages switch to
  on/off enable or disable HOOK mode only (hooks are optional; README.md)
  last   reopen the newest page

Env knobs:
  CLAUDE_PRESENT=0       disable hook mode for this shell
  PRESENT_MIN_WORDS=200  hook mode: word threshold for plain replies
  PRESENT_FOCUS=input    hook mode on macOS: a new tab comes forward only when Claude is
                         waiting on you (input, the default), always, or never
  PRESENT_DRY_RUN=1      decide and log, but write and open nothing
  PRESENT_OUT=<dir>      write pages somewhere other than ./out (used by the tests)
  CLAUDE_CONFIG_DIR      honored when looking for transcripts and settings
"""
import argparse
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

HOME = Path(__file__).resolve().parent
# Runtime files live apart from the code, because a plugin update replaces the code folder.
# Claude Code gives hooks CLAUDE_PLUGIN_DATA; commands the skill runs pass the same folder as
# PRESENT_DATA. Run by hand outside the plugin, the code folder is used.
DATA = Path(os.environ.get("PRESENT_DATA") or os.environ.get("CLAUDE_PLUGIN_DATA") or HOME)
OUT = Path(os.environ.get("PRESENT_OUT") or DATA / "out")
ASSETS = "_assets"  # copied next to the pages: browsers restrict file:// pages to their own folder
LOG = Path(os.environ.get("PRESENT_LOG") or DATA / "present.log")
OFF = DATA / "OFF"
SETTINGS = Path(os.environ.get("PRESENT_SETTINGS") or DATA / "settings.json")
PLUGIN_HOOKS = HOME.parent.parent / "hooks" / "hooks.json"
TEMPLATE = HOME / "template.html"
PAGE_JS = HOME / "page.js"
CARDS_JS = HOME / "cards.js"
VENDOR_MARKED = HOME / "vendor" / "marked.umd.js"
CONFIG_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
PROJECTS = CONFIG_DIR / "projects"

# No inline script and no network. Both 'self' and file: are listed because browsers differ on
# which of the two matches a page opened from disk.
CSP = ("default-src 'none'; script-src 'self' file:; style-src 'unsafe-inline'; "
       "font-src 'self' file:; img-src data:; base-uri 'none'; form-action 'none'")

MIN_WORDS = int(os.environ.get("PRESENT_MIN_WORDS", "200"))
TABLE_MIN_WORDS = 80
QUESTION_MIN_WORDS = 60
RETENTION_DAYS = 14
MAX_HISTORY = 500     # replies kept per session; older reply files are deleted
TITLE_CHARS = 90
SHOWN_MAX_AGE = 1800  # seconds; a marker older than this belongs to an earlier turn
TAIL_START = 256 * 1024  # hook mode reads the transcript from the end, growing x8 until a prompt shows up

# Three kinds of script file per session, each calling one page function:
#   <key>.data.js         small pointer the page polls (newest reply number, theme, build)
#   <key>.r000042.js      one reply, written once and never changed
#   <key>.index.js        titles of every stored reply, loaded only when the history list opens
FEED_PREFIX = "window.__present && window.__present("
ENTRY_PREFIX = "window.__presentEntry && window.__presentEntry("
INDEX_PREFIX = "window.__presentIndex && window.__presentIndex("
FEED_SUFFIX = ");\n"

TABLE_RE = re.compile(r"(?m)^\s*\|.*\|\s*$\n^\s*\|?\s*:?-{3,}")
ENDS_WITH_QUESTION_RE = re.compile(r"\?[\s*_`)\]]*$")
OPEN_HTML_RE = re.compile(
    r"(^|[;&|]\s*|\s)(open|xdg-open|start|Start-Process|Invoke-Item|ii)\s+[^;&|]*\.html?\b", re.I)

LABELS = {"reply": "Reply", "question": "Waiting on you", "ask": "Waiting on you",
          "plan": "Plan for approval", "threads": "Loose threads", "recap": "Session recap"}
THREAD_PRIORITIES = ("high", "medium", "low")
THREAD_EFFORTS = ("quick", "medium", "long")
THREAD_FIELDS = ("title", "why", "next", "project", "source", "session")
SESSION_STATUSES = ("running", "waiting", "stopped", "done")
SESSION_FIELDS = ("session", "title", "source", "project", "summary", "resume")


def log(**fields):
    fields["ts"] = datetime.now().isoformat(timespec="seconds")
    try:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(fields) + "\n")
    except OSError:
        pass


def session_key(session_id):
    key = re.sub(r"[^A-Za-z0-9]", "", session_id or "")[:8]
    return key or "nosession"


# ---------------------------------------------------------------- transcript

def find_transcript(session_id):
    """The session's transcript, or the most recently written one when no id is known."""
    if session_id:
        hits = list(PROJECTS.glob(f"*/{session_id}.jsonl"))
        return hits[0] if hits else None
    hits = sorted(PROJECTS.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime)
    return hits[-1] if hits else None


def _is_prompt(entry, content):
    if entry.get("isMeta"):
        return False
    if "origin" in entry:
        return (entry.get("origin") or {}).get("kind") == "human"
    if isinstance(content, str):
        return True
    types = {b.get("type") for b in content or [] if isinstance(b, dict)}
    return "text" in types and "tool_result" not in types


def parse_turns(lines):
    """Every turn's assistant text, oldest first: [[text, text, ...], ...]."""
    turns = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("isSidechain"):
            continue
        content = (entry.get("message") or {}).get("content")
        if entry.get("type") == "user" and _is_prompt(entry, content):
            turns.append([])
        elif entry.get("type") == "assistant" and turns and isinstance(content, list):
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "text":
                    continue
                text = (block.get("text") or "").strip()
                if text and (not turns[-1] or turns[-1][-1] != text):
                    turns[-1].append(text)
    return turns


def read_turns(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return parse_turns(fh)


def read_last_turn(path):
    """The newest turn's text without parsing a long transcript from the top."""
    size = os.path.getsize(path)
    window = TAIL_START
    while True:
        start = max(0, size - window)
        with open(path, "rb") as fh:
            fh.seek(start)
            lines = fh.read().decode("utf-8", errors="replace").split("\n")
        if start:
            lines = lines[1:]  # the first line was cut in half by the seek
        turns = parse_turns(lines)
        if turns or not start:
            return turns[-1] if turns else []
        window *= 8


# ---------------------------------------------------------------- triggers

def stop_decision(text):
    """Return (kind, reason) if the reply should be presented, else (None, reason)."""
    words = len(text.split())
    asks = bool(ENDS_WITH_QUESTION_RE.search(text.strip()))
    if asks and words >= QUESTION_MIN_WORDS:
        return "question", f"question, {words} words"
    if words >= MIN_WORDS:
        return "reply", f"{words} words"
    if words >= TABLE_MIN_WORDS and TABLE_RE.search(text):
        return "reply", f"table, {words} words"
    return None, f"short ({words} words, question={asks})"


def ask_markdown(tool_input):
    parts, options = [], []
    for qi, q in enumerate(tool_input.get("questions") or [], 1):
        header = q.get("header") or f"Question {qi}"
        parts.append(f"## {header}\n\n**{q.get('question', '')}**")
        if q.get("multiSelect"):
            parts.append("*Pick one or more.*")
        opts = []
        for oi, opt in enumerate(q.get("options") or [], 1):
            opts.append({"n": oi, "label": opt.get("label", ""),
                         "description": opt.get("description", ""),
                         "preview": opt.get("preview", "")})
        options.append({"question": qi, "header": header, "options": opts})
    return "\n\n".join(parts), options


# ---------------------------------------------------------------- render + open

def safe_json(obj):
    # Loaded as a script: keep it ASCII and neutralise </script>, <!-- and JS line separators.
    s = json.dumps(obj, ensure_ascii=True)
    return s.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def git_branch(cwd):
    try:
        r = subprocess.run(["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"],
                           capture_output=True, text=True, timeout=2)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def feed_path(key):
    return OUT / f"{key}.data.js"


def page_path(key):
    return OUT / f"{key}.html"


def entry_path(key, n):
    return OUT / f"{key}.r{n:06d}.js"


def index_path(key):
    return OUT / f"{key}.index.js"


def opened_marker(key):
    return OUT / f"{key}.opened"


def read_script(path, prefix):
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    if not (raw.startswith(prefix) and raw.endswith(FEED_SUFFIX)):
        return None
    try:
        return json.loads(raw[len(prefix):-len(FEED_SUFFIX)])
    except ValueError:
        return None


def write_script(path, prefix, obj):
    write_atomic(path, prefix + safe_json(obj) + FEED_SUFFIX)


def read_feed(key):
    return read_script(feed_path(key), FEED_PREFIX)


def reply_title(markdown):
    for line in markdown.splitlines():
        line = re.sub(r"^[\s#>*_`|-]+|[*_`]+", "", line).strip()
        if line:
            return line if len(line) <= TITLE_CHARS else line[:TITLE_CHARS - 1].rstrip() + "…"
    return ""


def write_atomic(path, text):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def read_settings():
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def theme_ids():
    """Styles the template defines; the first is the default."""
    found = re.findall(r':root\[data-theme="([a-z0-9-]+)"\]\s*\{', TEMPLATE.read_text(encoding="utf-8"))
    return ["classic"] + [t for t in dict.fromkeys(found) if t != "classic"]


def sync_assets():
    """Keep a copy of the renderer and marked beside the pages."""
    folder = OUT / ASSETS
    folder.mkdir(parents=True, exist_ok=True)
    for src in (PAGE_JS, CARDS_JS, VENDOR_MARKED):
        dst = folder / src.name
        if not dst.exists() or dst.read_bytes() != src.read_bytes():
            shutil.copyfile(src, dst)


def build_id():
    """Changes whenever the template or renderer does; an open page reloads itself on a new one."""
    digest = hashlib.sha1()
    for part in (TEMPLATE, PAGE_JS, CARDS_JS):
        digest.update(part.read_bytes())
    return digest.hexdigest()[:10]


def threads_board(board, recap=False):
    """A loose-threads board, or with recap a sessions-only one, from Claude's JSON ->
    (markdown for the document view, cleaned board).
    Raises ValueError naming what is wrong, so Claude can fix the file and retry."""
    if not isinstance(board, dict):
        raise ValueError("the board must be a JSON object")
    threads = board.get("threads", []) if recap else board.get("threads")
    if not isinstance(threads, list):
        raise ValueError('the board needs a "threads" list')
    if recap and not isinstance(board.get("sessions"), list):
        raise ValueError('a recap needs a "sessions" list')
    clean = []
    for i, t in enumerate(threads, 1):
        if not isinstance(t, dict) or not str(t.get("title") or "").strip():
            raise ValueError(f"thread {i} needs a title")
        c = {k: str(t.get(k) or "").strip() for k in THREAD_FIELDS}
        c["priority"] = t.get("priority") if t.get("priority") in THREAD_PRIORITIES else "medium"
        c["effort"] = t.get("effort") if t.get("effort") in THREAD_EFFORTS else "medium"
        c["at"] = t.get("at") if isinstance(t.get("at"), int) else 0
        clean.append(c)
    sessions = []
    for i, x in enumerate(board.get("sessions") or [], 1):
        if not isinstance(x, dict) or not str(x.get("title") or "").strip():
            raise ValueError(f"session {i} needs a title")
        c = {k: str(x.get(k) or "").strip() for k in SESSION_FIELDS}
        c["status"] = x.get("status") if x.get("status") in SESSION_STATUSES else "done"
        for k in ("started", "at"):
            c[k] = x.get(k) if isinstance(x.get(k), int) else 0
        c["topics"] = [{"topic": str(tp.get("topic") or "").strip(), "outcome": str(tp.get("outcome") or "").strip()}
                       for tp in (x.get("topics") or []) if isinstance(tp, dict) and tp.get("topic")]
        sessions.append(c)
    title = str(board.get("title") or ("Session recap" if recap else "Loose threads")).strip()
    summary = str(board.get("summary") or "").strip()
    lines = [f"# {title}", ""] + ([summary, ""] if summary else [])
    for c in sorted(clean, key=lambda c: THREAD_PRIORITIES.index(c["priority"])):
        tags = " · ".join(x for x in (c["priority"], c["effort"], c["project"], c["source"]) if x)
        lines += [f"## {c['title']}", "", f"*{tags}*", ""]
        if c["why"]:
            lines += [c["why"], ""]
        if c["next"]:
            lines += ["```", c["next"], "```", ""]
    if sessions:
        lines += ["# Sessions", ""]
    for c in sorted(sessions, key=lambda c: c["at"], reverse=True):
        tags = " · ".join(x for x in (c["status"], c["project"], c["source"]) if x)
        lines += [f"## {c['title']}", "", f"*{tags}*", ""] + ([c["summary"], ""] if c["summary"] else [])
        lines += [f"- **{tp['topic']}**: {tp['outcome']}" for tp in c["topics"]] + ([""] if c["topics"] else [])
        if c["resume"]:
            lines += ["```", c["resume"], "```", ""]
    cleaned = {"title": title, "summary": summary, "threads": clean, "sessions": sessions}
    if recap:
        cleaned["mode"] = "recap"
    return "\n".join(lines), cleaned


def render(session_id, cwd, kind, markdown, options=None, board=None):
    """Store the reply in its own file and point the session feed at it. Returns (page path, key)."""
    OUT.mkdir(parents=True, exist_ok=True)
    key = session_key(session_id)
    project = os.path.basename(os.path.normpath(cwd)) if cwd else "claude"
    now = datetime.now()
    old = read_feed(key) or {}
    if "entries" in old:
        opened_marker(key).touch()  # a page from before reply files: its tab was already opened
    n = int(old.get("latest") or 0) + 1
    item = {"n": n, "kind": kind, "label": LABELS.get(kind, kind),
            "time": f"{now:%a %b} {now.day}, {now:%H:%M}", "at": int(now.timestamp()),
            "title": reply_title(markdown), "words": len(markdown.split())}
    entry = dict(item, markdown=markdown, options=options or [])
    if board:
        entry["board"] = board
    write_script(entry_path(key, n), ENTRY_PREFIX, entry)

    index = read_script(index_path(key), INDEX_PREFIX) or {}
    items = (index.get("items") or []) + [item]
    for dropped in items[:-MAX_HISTORY]:
        entry_path(key, dropped["n"]).unlink(missing_ok=True)
    items = items[-MAX_HISTORY:]
    write_script(index_path(key), INDEX_PREFIX, {"items": items})

    build = build_id()
    settings = read_settings()
    feed = {"rev": str(time.time_ns()), "build": build, "session": key, "project": project,
            "branch": git_branch(cwd) if cwd else "", "latest": n, "first": items[0]["n"],
            "theme": settings.get("theme", ""), "themeRev": settings.get("themeRev", "")}
    sync_assets()

    # Page before feed: an open tab that sees the new build in the feed reloads into the new page.
    page = page_path(key)
    write_atomic(page, TEMPLATE.read_text(encoding="utf-8")
                 .replace("{{TITLE}}", html.escape(f"{LABELS.get(kind, kind)} - {project}"))
                 .replace("{{CSP}}", html.escape(CSP))
                 .replace("{{MARKED_SRC}}", f"{ASSETS}/{VENDOR_MARKED.name}?v={build}")
                 .replace("{{CARDS_SRC}}", f"{ASSETS}/{CARDS_JS.name}?v={build}")
                 .replace("{{PAGE_SRC}}", f"{ASSETS}/{PAGE_JS.name}?v={build}")
                 .replace("{{BUILD}}", build)
                 .replace("{{FEED}}", feed_path(key).name))
    write_script(feed_path(key), FEED_PREFIX, feed)
    return page, key


def want_focus(kind):
    """Whether a newly opened tab may take the foreground (macOS only; elsewhere the OS decides)."""
    mode = os.environ.get("PRESENT_FOCUS", "input")
    if mode == "always":
        return True
    if mode == "never":
        return False
    return kind in ("question", "ask", "plan")


# macOS: find the page's tab in the browser `open` would use, so a closed tab comes back on the next
# reply and an open one is never duplicated. Firefox can't list its tabs over Apple Events, so with
# it (or without Automation permission) the caller falls back to opening once per session.
TAB_SCRIPT = r'''
ObjC.import("AppKit");
var SCRIPTABLE = ["Google Chrome", "Arc", "Brave Browser", "Microsoft Edge", "Chromium", "Vivaldi", "Safari"];
function run(argv) {
  // The URL comes in the environment, not argv: other accounts can read argv with ps, and the
  // dashboard URL carries its token.
  var url = ObjC.unwrap($.NSProcessInfo.processInfo.environment.objectForKey("PRESENT_URL"));
  var focus = argv[0] === "1", dashboard = argv[1] === "dashboard";
  function openIt() {
    $.NSWorkspace.sharedWorkspace.openURL($.NSURL.URLWithString(url));
    return "opened";
  }
  // A dashboard tab is any 127.0.0.1 dashboard page: its port and token change each time the helper starts.
  function matches(u) {
    return dashboard ? u.indexOf("http://127.0.0.1:") === 0 && u.indexOf("/present-dashboard") > 0 : u.indexOf(url) === 0;
  }
  var handler = $.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL($.NSURL.URLWithString(url));
  var name = handler.isNil() ? "" : ObjC.unwrap(handler.lastPathComponent).replace(/\.app$/, "");
  if (SCRIPTABLE.indexOf(name) < 0) return "unsupported: " + name;
  var app = Application(name);
  if (!app.running()) return dashboard ? openIt() : "none";
  var urls = app.windows.tabs.url();  // one Apple Event for every tab: [[window 1 urls], ...]
  for (var w = 0; w < urls.length; w++) {
    for (var t = 0; t < urls[w].length; t++) {
      var u = urls[w][t] || "";
      if (!matches(u)) continue;
      if (dashboard && u !== url) {
        try { app.windows[w].tabs[t].url = url; } catch (e) {}
      }
      if (focus) {
        try {
          var win = app.windows[w];
          if (name === "Safari") win.currentTab = win.tabs[t]; else win.activeTabIndex = t + 1;
          win.index = 1;
          app.activate();
        } catch (e) {}
      }
      return "found";
    }
  }
  return dashboard ? openIt() : "none";
}
'''


def find_tab(target, focus, dashboard=False):
    """'found' (brought forward when focus), 'none', or None when the browser can't be asked.
    target is a page Path or a URL. dashboard=True matches any dashboard tab and points it at target,
    and opens target itself when there is none ('opened'), so the token never reaches argv."""
    if sys.platform != "darwin" or os.environ.get("PRESENT_DRY_OPEN") == "1":
        return None
    url = target if isinstance(target, str) else target.as_uri()
    try:
        r = subprocess.run(["osascript", "-l", "JavaScript", "-e", TAB_SCRIPT, "1" if focus else "0",
                            "dashboard" if dashboard else "exact"],
                           capture_output=True, text=True, timeout=8, env={**os.environ, "PRESENT_URL": url})
    except (OSError, subprocess.SubprocessError):
        return None
    answer = r.stdout.strip()
    return answer if answer in ("found", "none", "opened") else None


def open_url(url, focus=True):
    """Open an http URL (the dashboard) in the default browser."""
    if os.environ.get("PRESENT_DRY_OPEN") == "1":
        return "not opened (PRESENT_DRY_OPEN)"
    try:
        if sys.platform == "darwin":
            subprocess.run(["open"] + ([] if focus else ["-g"]) + [url], check=True, timeout=8)
        else:
            webbrowser.open(url)
        return "opened"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"open failed: {exc}"


def open_page(path, focus=True):
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # default browser; no console window
        elif sys.platform == "darwin":
            # -g opens the tab without bringing the browser forward.
            subprocess.run(["open"] + ([] if focus else ["-g"]) + [str(path)], check=True, timeout=8)
        else:
            webbrowser.open(path.as_uri())
        return "opened"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"open failed: {exc}"


def present(session_id, cwd, kind, markdown, options=None, reason="", event="cli", open_mode="auto", board=None):
    """open_mode: auto (open a tab once per session), always, never (store the reply only)."""
    if os.environ.get("PRESENT_DRY_RUN") == "1":
        log(event=event, decision="dry-run", kind=kind, reason=reason)
        return None, "dry-run"
    path, key = render(session_id, cwd, kind, markdown, options, board)
    opened = opened_marker(key)
    # A page someone asked for comes forward; a hook's mirror only does when Claude is waiting.
    focus = event == "cli" or want_focus(kind)
    tab = find_tab(path, focus) if open_mode != "never" else None
    if tab == "found":
        how = "updated in place" + (", brought forward" if focus else "")
    elif open_mode == "always" or (open_mode == "auto" and (tab == "none" or not opened.exists())):
        how = open_page(path, focus)
        if how == "opened" and tab == "none" and opened.exists():
            how = "reopened"
        opened.touch()
    else:
        how = "updated in place" if opened.exists() else "stored, no tab yet"
    log(event=event, decision="presented", kind=kind, reason=reason, how=how,
        file=path.name, session=session_key(session_id))
    return path, how


# ---------------------------------------------------------------- housekeeping

def shown_marker(session_id):
    return OUT / f"{session_key(session_id)}.shown"


def prune():
    if not OUT.exists():
        return 0
    cutoff = time.time() - RETENTION_DAYS * 86400
    n = 0
    for p in OUT.iterdir():
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink()
                n += 1
        except OSError:
            pass
    return n


def latest_page():
    pages = sorted(OUT.glob("*.html"), key=lambda p: p.stat().st_mtime) if OUT.exists() else []
    return pages[-1] if pages else None


def hooks_wired():
    if PLUGIN_HOOKS.exists():
        return f"the plugin ({PLUGIN_HOOKS})"
    for settings in (Path.cwd() / ".claude" / "settings.json", CONFIG_DIR / "settings.json"):
        try:
            if "present.py" in settings.read_text(encoding="utf-8"):
                return str(settings)
        except OSError:
            pass
    return None


# ---------------------------------------------------------------- hook mode

def skip_reason(payload):
    if os.environ.get("CLAUDE_PRESENT") == "0":
        return "env CLAUDE_PRESENT=0"
    if OFF.exists():
        return "OFF file"
    if os.environ.get("CLAUDE_CODE_SESSION_ATTENDED") == "0":
        return "unattended session"
    if payload.get("agent_id") or payload.get("agent_type"):
        return "subagent or teammate"
    return None


def turn_text(payload):
    """The whole turn from the transcript; the hook's last message covers a late flush."""
    last = (payload.get("last_assistant_message") or "").strip()
    texts = []
    try:
        texts = read_last_turn(payload["transcript_path"])
    except (KeyError, OSError):
        pass
    if last and last not in texts:
        texts = texts + [last]
    return "\n\n".join(texts)


def handle_hook(payload):
    event = payload.get("hook_event_name")
    tool = payload.get("tool_name")
    session_id = payload.get("session_id")
    cwd = payload.get("cwd") or ""
    ctx = {"event": event, "tool": tool, "session": session_key(session_id)}

    reason = skip_reason(payload)
    if reason:
        log(decision="skip", reason=reason, **ctx)
        return

    tool_input = payload.get("tool_input") or {}

    if event == "PostToolUse":
        # Claude opened an HTML page of its own this turn: the Stop hook steps aside.
        if OPEN_HTML_RE.search(str(tool_input.get("command") or "")):
            OUT.mkdir(parents=True, exist_ok=True)
            shown_marker(session_id).touch()
            log(decision="optout-marked", **ctx)
        return

    if event == "PreToolUse" and tool == "AskUserQuestion":
        md, options = ask_markdown(tool_input)
        present(session_id, cwd, "ask", md, options, "AskUserQuestion", event)
        return

    if event == "PreToolUse" and tool == "ExitPlanMode":
        plan = tool_input.get("plan") or ""
        if plan.strip():
            present(session_id, cwd, "plan", plan, None, "ExitPlanMode", event)
        return

    if event == "Stop":
        if payload.get("stop_hook_active"):
            return
        marker = shown_marker(session_id)
        if marker.exists():
            fresh = time.time() - marker.stat().st_mtime < SHOWN_MAX_AGE
            marker.unlink(missing_ok=True)
            if fresh:
                log(decision="skip", reason="already presented this turn", **ctx)
                return
        text = turn_text(payload)
        if not text.strip():
            log(decision="skip", reason="no reply text", **ctx)
            return
        kind, why = stop_decision(text)
        if kind:
            present(session_id, cwd, kind, text, None, why, event)
        else:
            # Short replies are presented too; like any reply, they open the session's tab only if none is open yet.
            asks = bool(ENDS_WITH_QUESTION_RE.search(text.strip()))
            present(session_id, cwd, "question" if asks else "reply", text, None, why, event)
        if datetime.now().minute % 10 == 0:
            prune()


# ---------------------------------------------------------------- CLI

def clean_session(value):
    # An unexpanded ${CLAUDE_SESSION_ID} placeholder arrives as "" or a literal "$..." string.
    value = (value or "").strip()
    return None if not value or value.startswith("$") else value


def cmd_show(args):
    session_id = clean_session(args.session)
    try:
        markdown = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig")
    except OSError as exc:
        print(f"Cannot read {args.file}: {exc}")
        return 1
    if not markdown.strip():
        print("Nothing to present: the file is empty.")
        return 1
    board = None
    if args.kind in ("threads", "recap"):
        try:
            markdown, board = threads_board(json.loads(markdown), recap=args.kind == "recap")
        except ValueError as exc:
            print(f"Not a {LABELS[args.kind].lower()} board ({args.file}): {exc}")
            return 1
    path, how = present(session_id, os.getcwd(), args.kind, markdown, None, "show", "cli", args.open_mode, board)
    if path:
        shown_marker(session_id).touch()
    print(f"Presented ({how}): {path}")
    return 0


def cmd_turn(args):
    session_id = clean_session(args.session)
    transcript = find_transcript(session_id)
    if not transcript:
        print("No transcript found" + (f" for session {session_id}." if session_id else "."))
        return 1
    # The last turn is the one running this command, so it is never a candidate.
    finished = [t for t in read_turns(transcript)[:-1] if t]
    if len(finished) < args.back:
        print(f"Only {len(finished)} finished turn(s) with text in {transcript.name}.")
        return 1
    text = "\n\n".join(finished[-args.back])
    kind = "question" if ENDS_WITH_QUESTION_RE.search(text) else "reply"
    session_id = session_id or transcript.stem
    path, how = present(session_id, os.getcwd(), kind, text, None, f"turn back={args.back}", "cli",
                        args.open_mode)
    if path:
        shown_marker(session_id).touch()
    print(f"Presented ({how}, {len(text.split())} words): {path}")
    return 0


def cmd_theme(theme):
    known = theme_ids()
    current = read_settings().get("theme") or known[0]
    if not theme:
        for t in known:
            print(("* " if t == current else "  ") + t)
        return 0
    if theme not in known:
        print(f"Unknown style '{theme}'. Choose one of: " + ", ".join(known))
        return 1
    settings = read_settings()
    settings.update(theme=theme, themeRev=str(time.time_ns()))
    write_atomic(SETTINGS, json.dumps(settings, indent=2) + "\n")
    # Open pages switch as soon as their feed carries the new choice.
    touched = 0
    for feed_file in (OUT.glob("*.data.js") if OUT.exists() else []):
        feed = read_feed(feed_file.name[:-len(".data.js")])
        if feed:
            feed.update(rev=str(time.time_ns()), theme=theme, themeRev=settings["themeRev"])
            write_atomic(feed_file, FEED_PREFIX + safe_json(feed) + FEED_SUFFIX)
            touched += 1
    print(f"Style set to {theme}; {touched} existing page(s) updated.")
    return 0


def cmd_simple(cmd):
    if cmd == "off":
        OFF.touch()
        print("Hook mode OFF. /present still works by hand.")
    elif cmd == "on":
        OFF.unlink(missing_ok=True)
        print("Hook mode ON" + ("." if hooks_wired() else " (but no hooks are wired; see README.md)."))
    elif cmd == "status":
        print("hook mode:", "OFF" if OFF.exists() else "ON")
        print("hooks wired in:", hooks_wired() or "nowhere (skill-invoked only)")
        print("min words (hooks):", MIN_WORDS)
        print("style:", read_settings().get("theme") or theme_ids()[0])
        print("last page:", latest_page() or "none")
    elif cmd == "last":
        last = latest_page()
        if not last:
            print("No pages yet.")
            return 1
        print(f"{'brought forward' if find_tab(last, True) == 'found' else open_page(last)}: {last}")
    elif cmd == "prune":
        print("Removed", prune(), "old files.")
    return 0


# ---------------------------------------------------------------- session dashboard

DASH_DIR = DATA / "dashboard"
DASH_WINDOWS = ("1h", "4h", "1d", "1w", "1m")
HELPER_START_SECONDS = 5


def read_helper():
    try:
        info = json.loads((DASH_DIR / "helper.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) else None


def helper_answers(info):
    """True when whatever listens on helper.json's port proves it holds the token, by signing a fresh
    nonce. The token itself is never sent, so a process squatting on a dead helper's port learns nothing."""
    nonce = secrets.token_hex(16)
    try:
        url = f"http://127.0.0.1:{int(info['port'])}/present-dashboard/ping?n={nonce}"
        with urllib.request.urlopen(url, timeout=2) as r:
            proof = str(json.loads(r.read()).get("proof") or "")
        expected = hmac.new(str(info["token"]).encode(), nonce.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(proof, expected)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def cmd_dashboard(window):
    info = read_helper()
    if not (info and helper_answers(info)):
        stale = info
        DASH_DIR.mkdir(parents=True, exist_ok=True)
        with open(DASH_DIR / "helper.log", "ab") as log:
            subprocess.Popen([sys.executable, "-I", str(HOME / "dashboard.py"), "serve"], stdin=subprocess.DEVNULL,
                             stdout=log, stderr=log, start_new_session=True)
        info, deadline = None, time.time() + HELPER_START_SECONDS
        while time.time() < deadline:
            candidate = read_helper()
            if candidate and candidate != stale and helper_answers(candidate):
                info = candidate
                break
            time.sleep(0.1)
        if not info:
            print(f"The dashboard helper did not start. See {DASH_DIR / 'helper.log'}.")
            return 1
    url = f"http://127.0.0.1:{info['port']}/present-dashboard?t={info['token']}&w={window}"
    tab = find_tab(url, True, dashboard=True)
    how = {"found": "brought forward", "opened": "opened"}.get(tab) or open_url(url, True)
    print(f"Dashboard: http://127.0.0.1:{info['port']}/present-dashboard ({how})")  # no token in the chat
    return 0


def cli(argv):
    parser = argparse.ArgumentParser(prog="present.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    def page_args(p):
        p.add_argument("--session", default="")
        p.add_argument("--open", dest="open_mode", action="store_const", const="always", default="auto",
                       help="open a tab even when this session already has a page")
        p.add_argument("--no-open", dest="open_mode", action="store_const", const="never")

    show = sub.add_parser("show")
    show.add_argument("file")
    show.add_argument("--kind", choices=["reply", "question", "plan", "threads", "recap"], default="reply")
    page_args(show)
    turn = sub.add_parser("turn")
    turn.add_argument("--back", type=int, default=1)
    page_args(turn)
    theme = sub.add_parser("theme")
    theme.add_argument("id", nargs="?", default="")
    dash = sub.add_parser("dashboard")
    dash.add_argument("window", nargs="?", default="1d", choices=DASH_WINDOWS)
    for name in ("on", "off", "status", "last", "prune"):
        sub.add_parser(name)

    args = parser.parse_args(argv)
    if args.cmd == "show":
        return cmd_show(args)
    if args.cmd == "theme":
        return cmd_theme(args.id)
    if args.cmd == "dashboard":
        return cmd_dashboard(args.window)
    if args.cmd == "turn":
        if args.back < 1:
            parser.error("--back must be 1 or more")
        return cmd_turn(args)
    return cmd_simple(args.cmd)


def main():
    try:
        DATA.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # reported by whatever write fails first
    if len(sys.argv) > 1:
        return cli(sys.argv[1:])
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    try:
        handle_hook(payload)
    except Exception as exc:  # never break a Claude turn over a presentation
        log(decision="error", error=repr(exc), event=payload.get("hook_event_name"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
