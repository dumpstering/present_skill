#!/usr/bin/env python3
"""Local helper behind the session dashboard (ADR-004).

  dashboard.py serve

Binds 127.0.0.1 on a free port, writes DATA/dashboard/helper.json (pid, port, token; mode 600), serves the
dashboard page and two JSON routes, and runs one incremental refresh at a time with headless claude.
Every request needs the token and a Host of 127.0.0.1:<port>. It exits after an hour with no requests
(PRESENT_DASHBOARD_IDLE seconds) while no refresh is running. Standard library only.
"""
import hashlib
import hmac
import html
import json
import os
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HOME = Path(__file__).resolve().parent
# `python3 -I` leaves the script's folder off sys.path; add this plugin folder (absolute) back, not the cwd.
sys.path.insert(0, str(HOME))
import dashboard_data as dd  # noqa: E402
import threads  # noqa: E402

PREFIX = "/present-dashboard"
IDLE_SECONDS = int(os.environ.get("PRESENT_DASHBOARD_IDLE") or 3600)
# Polls read plain git state (cached a minute); only a refresh asks gh for open PRs, which takes ~0.6 s a folder.
GIT_TTL = {False: 60, True: 300}
ASSETS = {"cards.js": HOME / "cards.js", "dashboard.js": HOME / "dashboard.js"}
CSP = ("default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; "
       "img-src data:; base-uri 'none'; form-action 'none'")


class Helper:
    def __init__(self, port, token):
        self.port, self.token = port, token
        self.lock = threading.Lock()
        self.last_request = time.time()
        self.job = {"running": False, "window": None, "done": 0, "total": 0, "error": None, "finished_at": None}
        self.git_cache = {}
        # When a session or a window's threads last failed to summarize: automatic refreshes leave them alone
        # for dd.AUTO_RETRY_SECONDS, so reloads and dropdown changes don't pay for the same failure again.
        self.failed = {}
        self.threads_failed = {}

    def git_for(self, cwds, use_gh=False):
        now, out = time.time(), {}
        for cwd in sorted(set(cwds)):
            hit = self.git_cache.get((cwd, use_gh))
            if not hit or now - hit[0] > GIT_TTL[use_gh]:
                hit = (now, threads.git_state(cwd, use_gh))
                self.git_cache[(cwd, use_gh)] = hit
            if hit[1]:
                out[cwd] = hit[1]
        return out

    def snapshot(self, window):
        """Everything the state route and a refresh need for one window, read fresh from disk."""
        now = time.time()
        sessions = dd.window_sessions(window, now)
        cache = dd.load_cache(dd.CACHE_FILE)
        board = dd.board_for(window, sessions, cache, now)
        shown = {c["session"] for c in board["sessions"]}
        records = [cache[sid] for sid in shown if sid in cache]
        cwds = [s["cwd"] for s in sessions if s["id"] in shown and s["cwd"]]
        git = self.git_for(cwds)
        built = dd.load_threads(window)
        threads_stale = bool(records) and (not built or built.get("fingerprint") != dd.threads_fingerprint(records, git))
        return {"now": now, "sessions": sessions, "board": board, "records": records, "git": git, "cwds": cwds,
                "threads": (built or {}).get("threads") or [], "threads_stale": threads_stale}

    def state(self, window):
        with self.lock:
            job = dict(self.job)  # read first: "not running" then guarantees the snapshot is post-job
        snap = self.snapshot(window)
        stamps = [r.get("summarized_at") for r in snap["records"] if r.get("summarized_at")]
        return {"window": window, "now": int(snap["now"]), "sessions": snap["board"]["sessions"],
                "threads": snap["threads"], "hidden_minor": snap["board"]["hidden_minor"],
                "stale_sessions": len(snap["board"]["stale"]), "threads_stale": snap["threads_stale"],
                "summarized_at": int(max(stamps)) if stamps else None, "job": job}

    def refresh(self, window, auto):
        with self.lock:
            if self.job["running"]:
                return {"started": False, "reason": "running", "job": dict(self.job)}
            snap = self.snapshot(window)
            stale = [s for s in snap["sessions"] if s["id"] in set(snap["board"]["stale"])]
            threads_due = snap["threads_stale"]
            if not stale and not threads_due:
                return {"started": False, "reason": "up_to_date", "job": dict(self.job)}
            if auto:
                now = time.time()
                stale = [s for s in stale if now - self.failed.get(s["id"], 0) > dd.AUTO_RETRY_SECONDS]
                threads_due = threads_due and now - self.threads_failed.get(window, 0) > dd.AUTO_RETRY_SECONDS
                if not stale and not threads_due:
                    return {"started": False, "reason": "recently_failed", "job": dict(self.job)}
                if len(stale) > dd.AUTO_CAP:
                    return {"started": False, "reason": "over_cap", "job": dict(self.job)}
            self.job = {"running": True, "window": window, "done": 0, "total": 0, "error": None, "finished_at": None}
            threading.Thread(target=self.run_job, args=(window, stale, threads_due), daemon=True).start()
            return {"started": True, "reason": None, "job": dict(self.job)}

    def run_job(self, window, stale, threads_due=True):
        errors = []
        try:
            if stale:
                cache = dd.load_cache(dd.CACHE_FILE)

                def on_batch(done, total):
                    dd.save_cache(dd.CACHE_FILE, cache)  # cards fill in batch by batch
                    with self.lock:
                        self.job.update(done=done, total=total)

                errors += dd.summarize(stale, cache, time.time(), on_batch)
                dd.save_cache(dd.CACHE_FILE, dd.prune(cache, time.time()))
                for s in stale:
                    if cache.get(s["id"], {}).get("summarized_through", 0) >= s["ended"]:
                        self.failed.pop(s["id"], None)
                    else:  # the batch failed, or the summarizer left this session out
                        self.failed[s["id"]] = time.time()
            snap = self.snapshot(window)
            # Sessions just summarized change the fingerprint, so threads follow them even if they weren't due.
            if snap["threads_stale"] and (threads_due or stale):
                try:
                    # Content gets open PRs too; the fingerprint stays on plain git so polls can match it.
                    dd.rebuild_threads(window, snap["records"], self.git_for(snap["cwds"], use_gh=True), snap["now"],
                                       fingerprint=dd.threads_fingerprint(snap["records"], snap["git"]))
                    self.threads_failed.pop(window, None)
                except dd.SummarizerError as exc:
                    self.threads_failed[window] = time.time()
                    errors.append(str(exc))
                    dd.log_line(kind="error", error=str(exc))
        except Exception as exc:  # a crash here must still end the job, or the page waits forever
            errors.append(f"refresh crashed: {exc!r}")
            dd.log_line(kind="error", error=repr(exc))
        with self.lock:
            unique = list(dict.fromkeys(errors))
            self.job.update(running=False, error="; ".join(unique)[:400] or None, finished_at=int(time.time()))


def make_handler(helper):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, body=b"", ctype="application/json", headers=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            """(path, query) when the token and Host check out, else None after sending 403."""
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            token = (query.get("t") or [""])[0]
            # Bytes, not str: compare_digest raises on non-ASCII str, which would drop the connection, not 403.
            if (self.headers.get("Host") != f"127.0.0.1:{helper.port}"
                    or not hmac.compare_digest(token.encode(), helper.token.encode())):
                self.send(403)
                return None
            helper.last_request = time.time()
            return url.path, query

        def window(self, query):
            w = (query.get("w") or [""])[0]
            if w not in dd.WINDOWS:
                self.send(400)
                return None
            return w

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == PREFIX + "/ping":
                self.ping(parse_qs(url.query))
                return
            ok = self.allowed()
            if not ok:
                return
            path, query = ok
            if path == PREFIX:
                self.send_page(query)
            elif path.startswith(PREFIX + "/assets/") and path.rsplit("/", 1)[1] in ASSETS:
                body = ASSETS[path.rsplit("/", 1)[1]].read_bytes()
                self.send(200, body, "text/javascript; charset=utf-8")
            elif path == PREFIX + "/state":
                w = self.window(query)
                if w:
                    self.send(200, json.dumps(helper.state(w)).encode())
            else:
                self.send(404)

        def do_POST(self):
            ok = self.allowed()
            if not ok:
                return
            path, query = ok
            if path != PREFIX + "/refresh":
                self.send(404)
                return
            w = self.window(query)
            if w:
                auto = (query.get("auto") or ["0"])[0] == "1"
                self.send(200, json.dumps(helper.refresh(w, auto)).encode())

        def ping(self, query):
            """Proves this is the helper named in helper.json without anyone sending the token: the caller
            sends a nonce and checks the HMAC."""
            nonce = (query.get("n") or [""])[0]
            if self.headers.get("Host") != f"127.0.0.1:{helper.port}":
                self.send(403)
            elif not nonce or len(nonce) > 128:
                self.send(400)
            else:
                helper.last_request = time.time()
                proof = hmac.new(helper.token.encode(), nonce.encode(), hashlib.sha256).hexdigest()
                self.send(200, json.dumps({"proof": proof}).encode())

        def send_page(self, query):
            self.send(200, render_page(helper.token).encode(), "text/html; charset=utf-8", {"Content-Security-Policy": CSP})

    return Handler


def render_page(token):
    """dashboard.html with the reply pages' stylesheet (themes, board cards), the chosen style and the token."""
    template = (HOME / "template.html").read_text(encoding="utf-8")
    style = template[template.index("<style>"):template.index("</style>") + len("</style>")]
    try:
        theme = json.loads((dd.DATA / "settings.json").read_text(encoding="utf-8")).get("theme") or "classic"
    except (OSError, ValueError):
        theme = "classic"
    page = (HOME / "dashboard.html").read_text(encoding="utf-8")
    return (page.replace("{{STYLE}}", style)
                .replace("{{THEME}}", html.escape(theme, quote=True))
                .replace("{{TOKEN}}", token))


def write_info(path, info):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(info, fh)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def watch_idle(server, helper):
    while True:
        time.sleep(min(30, max(IDLE_SECONDS / 2, 0.5)))
        with helper.lock:
            busy = helper.job["running"]
        if not busy and time.time() - helper.last_request > IDLE_SECONDS:
            server.shutdown()
            return


def serve():
    token = secrets.token_urlsafe(32)
    helper = Helper(0, token)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(helper))
    helper.port = server.server_address[1]
    info_path = dd.DASH / "helper.json"
    write_info(info_path, {"pid": os.getpid(), "port": helper.port, "token": token, "started": int(time.time())})
    dd.log_line(kind="start", port=helper.port)
    threading.Thread(target=watch_idle, args=(server, helper), daemon=True).start()
    try:
        server.serve_forever()
    finally:
        try:
            if json.loads(info_path.read_text(encoding="utf-8")).get("pid") == os.getpid():
                info_path.unlink()
        except (OSError, ValueError):
            pass
        dd.log_line(kind="stop", port=helper.port)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv != ["serve"]:
        print(__doc__.strip())
        return 2
    serve()
    return 0


if __name__ == "__main__":
    sys.exit(main())
