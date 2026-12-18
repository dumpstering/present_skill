# Session Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/present:present dashboard [window]` opens one persistent dashboard tab with a 1h/4h/1d/1w/1m dropdown, served by a short-lived local helper that re-summarizes only changed sessions with headless Claude.

**Architecture:** `threads.py` stays the free fact collector (refactored to return session dicts). New `dashboard_data.py` owns the cache, staleness, minor filtering, batching, and the `claude -p` summarizer and threads calls. New `dashboard.py` is a stdlib HTTP helper on 127.0.0.1 that serves the page and runs one refresh job at a time. The front end reuses the board cards: they move out of `page.js` into `cards.js`, shared by `page.js` and the new `dashboard.js`.

**Tech Stack:** Python 3.10+ standard library only (`http.server`, `concurrent.futures`, `subprocess`, `secrets`, `hmac`), vanilla JS, Playwright for browser tests (already used).

**Spec:** `docs/superpowers/specs/2026-12-18-session-dashboard-design.md`

## Global Constraints

- Standard library only; Python 3.10+ (CI tests 3.10 and 3.14). No new npm or pip dependencies.
- Bind `127.0.0.1` only. Every request needs the token; the Host header must equal `127.0.0.1:<port>`. No CORS headers.
- Summarizer: `claude -p --model sonnet --no-session-persistence --tools "" --strict-mcp-config --output-format json --json-schema <schema> --max-budget-usd 2 <prompt>`, with the batch on stdin. Read `structured_output` from the JSON. `is_error: true` or a non-zero exit is a failure. Child env gets `CLAUDE_PRESENT=0`.
- At most 2 summarizer calls at once. One refresh job at a time. 5-minute timeout per call. No automatic retry.
- Batches of up to 60,000 characters of digest text.
- Auto-refresh cap: an automatic refresh (page load or dropdown change) runs only when 20 or fewer sessions are stale. Above that, it does nothing and reports `over_cap`. A manual Refresh is never capped. Stale threads with no stale sessions always auto-refresh.
- A running session (written to in the last 600 s) counts as stale only if its last summary is more than 1,800 s old.
- The helper exits after 3,600 s with no requests and no running job.
- Tests never call the real `claude`: they set `PRESENT_SUMMARIZER` to `tests/fake_summarizer.py`.
- No older/newer history UI on the dashboard.
- Runtime files live in `DATA/dashboard/` (`DATA` as in `present.py`): `helper.json` (mode 600), `sessions.json`, `threads-<window>.json`, `helper.log`.

## Review Focus

1. A stale `helper.json` (helper crashed, Mac rebooted, pid reused): `dashboard` must probe the helper over HTTP, start a fresh one when the probe fails, and never open a dead URL.
2. The summarizer returns ids it wasn't given, or leaves some out: unknown ids are ignored, and missing ones stay stale with their old record kept. Neither crashes the job.
3. `claude` missing from PATH, or not logged in: the job ends with an error line naming the cause, the header shows it, and nothing loops.
4. Refresh clicked twice, or two tabs open: exactly one job runs, and the second request gets that job's progress.
5. Requests with a wrong token, a missing token, or a foreign Host header get 403 and do nothing.

---

### Task 1: Split `threads.py` into a collector and per-session blocks

**Files:**
- Modify: `skills/present/threads.py`
- Test: `tests/test_threads.py`

**Interfaces:**
- Produces: `collect(since_seconds: int, exclude: str = "", now: float | None = None) -> list[dict]`. These are the session dicts `digest` already builds (`source, id, cwd, title, turns, final, interrupted, ends_with_question, started, ended, resume`), newest first, with Claude subagents, Codex workers and Pi children already skipped. It also skips any session whose first ask contains `SUMMARIZER_MARKER`.
- Produces: `session_block(s: dict, now: float) -> str`, the exact `## ...` block `digest` prints today for one session.
- Produces: `SUMMARIZER_MARKER = "[present-dashboard-summarizer]"`.
- `digest(...)` keeps its signature and output byte-for-byte, built from the two functions above.

- [ ] **Step 1: Write failing tests.** In `DigestTest`, add `test_collect_returns_session_dicts`: `collect(window_seconds("1d"))` returns 4 dicts with ids `{"aaaa1111", "bbbb2222", "cdx-1", "pi-main"}`, sorted by `ended` descending. Add `test_session_block_matches_digest`: for each session from `collect`, `session_block(s, now)` is a substring of `self.text`. In `RecapTest`, add `test_collect_skips_summarizer_runs`: write a Claude transcript whose first ask starts with `SUMMARIZER_MARKER`, and assert that its id is not in `collect(...)`.
- [ ] **Step 2: Run** `python3 -m unittest tests/test_threads.py -v`. Expected: the 3 new tests fail with `AttributeError`.
- [ ] **Step 3: Implement** `collect`, `session_block` and `SUMMARIZER_MARKER` by moving code out of `digest`. Do not change `digest`'s output.
- [ ] **Step 4: Run** `python3 -m unittest discover tests -v`. Expected: all pass, the existing digest tests included.
- [ ] **Step 5: Commit** `refactor(threads): expose collect() and session_block() for the dashboard`.

### Task 2: Cache, staleness, minor filtering and batching (pure functions)

**Files:**
- Create: `skills/present/dashboard_data.py`
- Test: `tests/test_dashboard_data.py`

**Interfaces:**
- Consumes: `threads.collect`, `threads.session_block`, `threads.minor_reasons`, `threads.window_seconds`.
- Produces:
  - `WINDOWS = ("1h", "4h", "1d", "1w", "1m")`, `AUTO_CAP = 20`, `RUNNING_SECONDS = 600`, `RUNNING_RESUMMARY_SECONDS = 1800`, `BATCH_CHARS = 60_000`, `CACHE_DAYS = 31`.
  - `load_cache(path: Path) -> dict[str, dict]` and `save_cache(path: Path, cache: dict) -> None` (atomic write: temp file, then `os.replace`). A missing or corrupt file loads as `{}`.
  - A cache record: `{session, title, source, project, status, started, at, summary, topics, resume, summarized_through, summarized_at, throwaway, open_threads}`.
  - `is_stale(s: dict, record: dict | None, now: float) -> bool`.
  - `window_sessions(window: str, now: float, exclude: str = "") -> list[dict]`, which calls `threads.collect`.
  - `board_for(window: str, sessions: list[dict], cache: dict, now: float) -> dict`, which returns `{"sessions": [card], "hidden_minor": int, "stale": [session ids]}`. Rule-based minor reasons are recomputed over `sessions` on every call, and cached `throwaway: true` also hides a session. A stale or unsummarized session still gets a card: the cached fields if a record exists, otherwise `{session, title, source, project, status, at, started, resume, pending: true, latest_ask}`. `project` is the basename of `cwd`. `status` is `running` when written to in the last 600 s, otherwise the cached status or `done`.
  - `batches(blocks: list[tuple[str, str]], limit: int = BATCH_CHARS) -> list[list[tuple[str, str]]]`. Each `(session id, block text)` pair is added in order, and a new batch starts when the next block would pass `limit`. A single block over `limit` gets a batch of its own.
  - `prune(cache: dict, now: float) -> dict` drops records whose `at` is more than 31 days old.

- [ ] **Step 1: Write failing tests**, each with fixture session dicts and no transcripts:
  - `test_new_session_is_stale`: `is_stale(s, None, now)` is True.
  - `test_session_with_new_activity_is_stale`: `s["ended"] = 200`, `record["summarized_through"] = 100`, `now = 10_000`. True.
  - `test_running_session_waits_30_minutes`: `ended = now - 60`, `summarized_through = now - 120`, `summarized_at = now - 600`. False. With `summarized_at = now - 1900`: True.
  - `test_board_hides_minor_and_counts_them`: the sessions are a one-turn "You are an adversarial reviewer" run, a real session, and a cached record with `throwaway: True`. Expect `hidden_minor == 2` and one card.
  - `test_unsummarized_session_gets_pending_card`: the card has `pending: True`, and `latest_ask` is the last ask's text.
  - `test_batches_respect_limit`: blocks of sizes 30k, 30k, 10k and 70k with `limit = 60_000` give batches of sizes `[1, 2, 1]` in order.
  - `test_corrupt_cache_loads_empty`: a file containing `{` loads as `{}`.
  - `test_prune_drops_old_records`.
- [ ] **Step 2: Run** `python3 -m unittest tests/test_dashboard_data.py -v`. Expected: `ModuleNotFoundError`.
- [ ] **Step 3: Implement** the interfaces above in `skills/present/dashboard_data.py`. Import `threads` the way the tests do (same folder).
- [ ] **Step 4: Run** the tests. Expected: all pass.
- [ ] **Step 5: Commit** `feat(dashboard): session cache, staleness and batching`.

### Task 3: Summarizer and threads calls

**Files:**
- Modify: `skills/present/dashboard_data.py`
- Create: `tests/fake_summarizer.py` (executable, `#!/usr/bin/env python3`)
- Test: `tests/test_dashboard_data.py`

**Interfaces:**
- Consumes: Task 2's interfaces and `threads.git_state`.
- Produces:
  - `SESSION_SCHEMA` (JSON Schema string). Top level `{"sessions": [{"session": str, "summary": str, "status": enum running|waiting|stopped|done, "throwaway": bool, "topics": [{"topic": str, "outcome": str}], "open_threads": [{"title", "why", "next", "priority": enum high|medium|low, "effort": enum quick|medium|long}]}]}`, all required, `additionalProperties: false`.
  - `THREADS_SCHEMA`: `{"threads": [{"title", "why", "next", "priority", "effort", "project", "source", "session", "at": integer}]}`.
  - `SESSION_PROMPT` and `THREADS_PROMPT`. Both start with `threads.SUMMARIZER_MARKER` on the first line. The session prompt carries the SKILL.md rules for summaries, topics, status and throwaway. The threads prompt carries the SKILL.md rules for open threads: check across sessions, close what a later session finished, set priority and effort.
  - `summarizer_cmd(schema: str, prompt: str) -> list[str]`, with argv as in Global Constraints. `argv[0]` is `os.environ.get("PRESENT_SUMMARIZER") or "claude"`.
  - `run_summarizer(schema: str, prompt: str, stdin_text: str, timeout: int = 300) -> dict`. It returns `structured_output` and raises `SummarizerError(str)` on a non-zero exit, a timeout, `is_error`, missing `structured_output`, or `FileNotFoundError`. The message names the cause, for example `"claude not found on PATH"`. On success it appends one JSON line, `{"ts", "kind": "summarizer", "cost_usd": total_cost_usd, "seconds"}`, to `helper.log`.
  - `summarize(stale: list[dict], cache: dict, now: float, on_batch: Callable[[int, int], None]) -> list[str]` runs batches through a `ThreadPoolExecutor(max_workers=2)`, merges each result into `cache` as it lands, and calls `on_batch(done, total)`. It returns error strings for failed batches. Unknown ids are ignored, and ids it was given but got nothing back for are left untouched. A merged record sets `summarized_through = s["ended"]` and `summarized_at = now`.
  - `threads_fingerprint(records: list[dict], git: dict) -> str`: the sha1 of sorted `(session, summarized_through)` pairs plus `json.dumps(git, sort_keys=True)`.
  - `load_threads(window) -> dict | None`, and `rebuild_threads(window: str, records: list[dict], git: dict, now: float) -> dict`, which calls the summarizer with `THREADS_SCHEMA` and writes `{"fingerprint", "built_at", "threads"}` to `threads-<window>.json`.

- [ ] **Step 1: Write `tests/fake_summarizer.py`.** It reads stdin and argv. If the prompt (the last argv item) contains `THREADS`, it prints `{"type": "result", "is_error": false, "structured_output": {"threads": [{"title": "Fake thread", "why": "w", "next": "n", "priority": "high", "effort": "quick", "project": "p", "source": "claude", "session": "<first id seen>", "at": 1}]}}`. Otherwise it prints `structured_output.sessions` with one entry per `## <source> <id>:` heading on stdin: `summary: "Summary of <id>"`, `status: "done"`, `throwaway: false`, one topic, no open threads. With `FAKE_SUMMARIZER_FAIL=1` it exits 1, and `FAKE_SUMMARIZER_DROP=<id>` leaves that id out. `FAKE_SUMMARIZER_EXTRA=<id>` adds an unknown id, and `FAKE_SUMMARIZER_DELAY=<seconds>` sleeps before printing.
- [ ] **Step 2: Write failing tests**, all with `PRESENT_SUMMARIZER` set to the fake:
  - `test_summarize_fills_cache_and_reports_progress`: two stale sessions. Afterwards both records have `summary == "Summary of <id>"` and `summarized_through == s["ended"]`, and `on_batch` was last called with `(1, 1)`.
  - `test_unknown_and_missing_ids_are_safe`: with `FAKE_SUMMARIZER_EXTRA=zzz` and `FAKE_SUMMARIZER_DROP=<id2>`, `zzz` is not in the cache and id2's old record is unchanged.
  - `test_failed_batch_keeps_old_records_and_reports`: with `FAKE_SUMMARIZER_FAIL=1`, the returned errors list has one item and the cache is unchanged.
  - `test_missing_claude_reports_cause`: `PRESENT_SUMMARIZER=/nonexistent/claude` raises `SummarizerError` with `"not found"` in the message.
  - `test_cmd_has_required_flags`: `summarizer_cmd` contains `--no-session-persistence`, `--tools`, `""`, `--model`, `sonnet`, `--json-schema`, and the first line of the prompt is `SUMMARIZER_MARKER`.
  - `test_threads_fingerprint_changes_with_git`: the same records with different `git` dicts give different fingerprints.
  - `test_rebuild_threads_writes_file`.
- [ ] **Step 3: Run** `python3 -m unittest tests/test_dashboard_data.py -v`. Expected: the new tests fail.
- [ ] **Step 4: Implement** the interfaces above. `subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, timeout=timeout, env={**os.environ, "CLAUDE_PRESENT": "0"})`.
- [ ] **Step 5: Run** all tests. Expected: pass.
- [ ] **Step 6: Commit** `feat(dashboard): incremental summaries and threads via headless claude`.

### Task 4: The local helper

**Files:**
- Create: `skills/present/dashboard.py`
- Test: `tests/test_dashboard_helper.py`

**Interfaces:**
- Consumes: everything in `dashboard_data`.
- Produces:
  - CLI `python3 -I dashboard.py serve`. It binds `127.0.0.1:0`, writes `DATA/dashboard/helper.json` = `{"pid", "port", "token", "started"}` with mode 600, logs to `helper.log`, and removes `helper.json` on exit.
  - Routes. All require the `t=<token>` query parameter, compared with `hmac.compare_digest`, and `Host == 127.0.0.1:<port>`; anything else gets 403 with an empty body.
    - `GET /present-dashboard`: the page (Task 5).
    - `GET /present-dashboard/assets/<name>` for `cards.js`, `dashboard.js` and `marked.umd.js` only; any other name gets 404.
    - `GET /present-dashboard/state?w=<window>` returns JSON: `{"window", "now", "sessions", "threads", "hidden_minor", "stale_sessions": int, "threads_stale": bool, "summarized_at": int|null, "job": {"running", "window", "done", "total", "error", "finished_at"}}`.
    - `POST /present-dashboard/refresh?w=<window>&auto=0|1` returns `{"started": bool, "reason": "running"|"over_cap"|"up_to_date"|null, "job": {...}}`.
  - An invalid `w` gets 400.
  - Job rules: one job at a time, guarded by a lock. With `auto=1` and more than 20 stale sessions, the response is `over_cap` and nothing starts. When there are no stale sessions and threads are fresh, the response is `up_to_date`. A job summarizes the stale sessions, then rebuilds that window's threads if their fingerprint changed, then saves. Errors go into `job.error` and `helper.log`.
  - Idle watchdog: it checks every 30 s and calls `server.shutdown()` after 3,600 s with no requests while no job runs.
  - CSP header on the page: `default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'`.

- [ ] **Step 1: Write failing tests.** Each test starts the helper as a subprocess against a temp `PRESENT_DATA`, with `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `PI_SESSIONS` pointing at fixture transcripts (two real Claude sessions and one agent-launched Pi run) and `PRESENT_SUMMARIZER` set to the fake. It reads `helper.json` and makes requests with `urllib`.
  - `test_rejects_bad_token_and_host`: no `t`, a wrong `t`, and `Host: evil.example` each get 403.
  - `test_state_lists_sessions_and_hides_minor`: the `1d` state has 2 sessions, both `pending: True`, and `hidden_minor == 1`.
  - `test_refresh_summarizes_then_state_is_fresh`: `POST refresh?w=1d&auto=0` gives `started: True`. Polling `state` until `job.running` is False (10 s cap) leaves both sessions with `summary` starting `"Summary of"`, `stale_sessions == 0`, and 1 thread.
  - `test_second_refresh_while_running_reports_job`: with `FAKE_SUMMARIZER_DELAY=2`, a second `POST` gives `started: False, reason: "running"`.
  - `test_auto_refresh_over_cap_does_nothing`: 21 fixture sessions with `auto=1` give `over_cap`, and `job.running` stays False. The same request with `auto=0` starts.
  - `test_failure_shows_in_job_error`: with `FAKE_SUMMARIZER_FAIL=1`, after the job, `job.error` is non-empty and the sessions are still `pending`.
  - `test_idle_exit_removes_helper_json`: run the helper with `PRESENT_DASHBOARD_IDLE=2` (an env override of the idle limit, for tests only). Within 40 s the process has exited and `helper.json` is gone.
- [ ] **Step 2: Run** `python3 -m unittest tests/test_dashboard_helper.py -v`. Expected: the tests fail (no `dashboard.py`).
- [ ] **Step 3: Implement** `dashboard.py` with `ThreadingHTTPServer` and the interfaces above. The idle limit comes from `PRESENT_DASHBOARD_IDLE`, default 3600, and the watchdog interval is `min(30, idle/2)`.
- [ ] **Step 4: Run** all Python tests. Expected: pass.
- [ ] **Step 5: Commit** `feat(dashboard): local helper with token-guarded state and refresh`.

### Task 5: The dashboard page (shared cards, dropdown, live fill-in)

**Files:**
- Create: `skills/present/cards.js`, `skills/present/dashboard.js`, `skills/present/dashboard.html`
- Modify: `skills/present/page.js`, `skills/present/template.html` (load `cards.js` before `page.js`), `skills/present/present.py` (`sync_assets` copies `cards.js`), `skills/present/dashboard.py` (serve the page)
- Test: `tests/browser_test.mjs`

**Interfaces:**
- Produces: `cards.js` defines `window.PresentCards = {el, copyButton, ageChip, setAge, sortThreads, threadCard, sessionCard, SORTS}`, moved out of `page.js` unchanged. `page.js` reads them from `window.PresentCards`. `sessionCard` gains one behavior: when `s.pending`, it shows a `not summarized yet` tag and `s.latest_ask` as its body.
- `dashboard.html` is served by the helper with `{{STYLE}}` replaced by the `<style>…</style>` block from `template.html`, so themes and board styles are shared without duplication. `{{THEME}}` is set from `present.py`'s `read_settings()` theme, and `{{TOKEN}}` and `{{WINDOW}}` come from the request. Script tags: `marked.umd.js`, `cards.js`, `dashboard.js`, each with `?t=<token>`.
- `dashboard.js` behavior:
  - The header has a `<select id="window">` with the five windows, labelled `Last hour`, `Last 4 hours`, `Last day`, `Last week`, `Last month`; a `Refresh` button; and a `#status` line. The board shows Sessions and Loose threads tabs as in `buildBoard`, with no history controls.
  - The initial window is the URL's `w`, then `localStorage["present.dashWindow"]`, then `1d`.
  - On load and on every dropdown change, it fetches `state`, renders, and POSTs `refresh?auto=1` if `stale_sessions > 0 || threads_stale`. Refresh POSTs `auto=0`.
  - It polls `state` every 5 s while `job.running` and every 60 s otherwise.
  - `#status` copy: `up to date` · `summaries N min old` · `N sessions changed, refreshing… D of T` · `N sessions stale - Refresh` (over cap) · `Refresh failed: <job.error>` · `Helper stopped: run /present:present dashboard` with a copy button for that command, shown when a fetch fails.

- [ ] **Step 1: Write failing browser checks** in `tests/browser_test.mjs`. Start `dashboard.py serve` with `spawn`, against fixtures and the fake summarizer with `FAKE_SUMMARIZER_DELAY=1`, and read `helper.json`.
  - `dashboard: pending cards fill in after refresh`: the page loads with 2 `.session` cards carrying the `not summarized yet` tag. Within 15 s both show `Summary of`, and `#status` reads `up to date`.
  - `dashboard: dropdown filters by window`: one fixture session is 2 days old. `1d` shows 2 cards; choosing `Last week` shows 3. After a reload, the select still shows `Last week`.
  - `dashboard: helper stopped message`: kill the helper, wait past one poll, and `#status` contains `Helper stopped`.
  - The existing reply-page checks still pass, which confirms the `cards.js` move broke nothing.
- [ ] **Step 2: Run** `node tests/browser_test.mjs chromium`. Expected: the 3 new checks fail.
- [ ] **Step 3: Implement** `cards.js` (a pure move), the `page.js` changes, `dashboard.html`, `dashboard.js` and the page route in `dashboard.py`.
- [ ] **Step 4: Run** `node tests/browser_test.mjs` (all three engines) and `python3 -m unittest discover tests -v`. Expected: all hard checks pass.
- [ ] **Step 5: Commit** `feat(dashboard): dashboard page with timeframe dropdown and live fill-in`.

### Task 6: `/present:present dashboard`, tab reuse, docs, ADR-004

**Files:**
- Modify: `skills/present/present.py`, `skills/present/SKILL.md`, `README.md`, `docs/decisions/README.md`
- Create: `docs/decisions/004-dashboard-helper.md`
- Test: `tests/test_tabs.py`

**Interfaces:**
- Consumes: `helper.json` (Task 4) and the routes.
- Produces:
  - `present.py dashboard [window]` (default `1d`). It reads `helper.json` and probes `GET /present-dashboard/state?w=<window>&t=<token>` with a 2 s timeout. If the probe fails, it starts `python3 -I dashboard.py serve` detached (`start_new_session=True`, output to `helper.log`), then waits up to 5 s for a new `helper.json` that answers the probe. It opens or reuses the tab and prints `Dashboard: <url>`. If the helper never answers, it exits 1 and says to read `helper.log`.
  - URL: `http://127.0.0.1:<port>/present-dashboard?t=<token>&w=<window>`.
  - `find_tab(target: Path | str, focus: bool, dashboard: bool = False) -> str | None`. `TAB_SCRIPT` takes a third argv, `mode`. In `dashboard` mode it matches any tab whose URL starts with `http://127.0.0.1:` and contains `/present-dashboard`, sets that tab's URL to the target when it differs, and returns `found`.
  - `open_url(url: str, focus: bool) -> str` sits beside `open_page`: `open [-g] <url>` on macOS, `webbrowser.open` elsewhere.
  - SKILL.md adds an argument-table row (`dashboard [window]` runs `present.py dashboard <window>`) and a "Session dashboard" section saying the command only opens the page and the page does the summarizing, so no summarizing happens in the chat. The `argument-hint` and description gain `dashboard`.
  - The README gets a command-table row and a short "Session dashboard" paragraph covering the helper, the cost cap, the idle exit, and that it runs on the owner's Claude usage.
  - ADR-004 records the exception to "local files only, nothing listening" (ADR-003): what listens, the token and Host checks, the idle exit, the cost cap, and the alternatives from the spec.

- [ ] **Step 1: Write failing tests** in `tests/test_tabs.py`:
  - `test_dashboard_starts_helper_when_probe_fails`: write a `helper.json` naming a closed port. Run `present.py dashboard 1d` with the fake summarizer and fixture env. Expected: exit 0, stdout has `Dashboard: http://127.0.0.1:`, and the new `helper.json` port answers `state` with 200. Kill the helper in `tearDown`.
  - `test_dashboard_reuses_live_helper`: run it twice. `helper.json`'s pid is the same both times.
  - `test_dashboard_tab_mode_arg`: monkeypatch `subprocess.run` and call `find_tab("http://127.0.0.1:5/present-dashboard?t=x", True, dashboard=True)`. The argv ends with `["1", "dashboard"]`.
  - For all three, `find_tab` and `open_url` are stubbed so no browser opens (set `PRESENT_DRY_OPEN=1`, which makes `open_url` and `find_tab` return without acting, for tests only).
- [ ] **Step 2: Run** `python3 -m unittest tests/test_tabs.py -v`. Expected: the new tests fail.
- [ ] **Step 3: Implement** `cmd_dashboard`, the `find_tab` mode, `open_url`, the CLI subcommand, SKILL.md, README, ADR-004 and the decisions index row.
- [ ] **Step 4: Run** `python3 -m unittest discover tests -v`, `node tests/browser_test.mjs`, and `npx -y @anthropic-ai/claude-code@2.1.332 plugin validate .`. Expected: all pass.
- [ ] **Step 5: Live check on macOS.** Run `present.py dashboard 1d` for real. The tab opens with pending cards, fills in within a few minutes, and the dropdown switches instantly. Running the command again reuses the tab. Record the `total_cost_usd` sum from `helper.log` in the PR description.
- [ ] **Step 6: Commit** `feat(dashboard): /present:present dashboard command, tab reuse, ADR-004`.
