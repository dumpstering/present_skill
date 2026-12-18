# Session dashboard: design

**Recorded:** 2026-12-18T04:26:28Z
**Status:** reviewed, awaiting owner approval

## Intent

The owner runs many Claude Code, Codex and Pi sessions at once across several projects. They want one page they can keep open that answers "what have my sessions been doing, and what did they leave open" for a timeframe they pick from a dropdown (last hour, 4 hours, day, week, month), without rebuilding a board inside whatever chat they happen to be in.

Owner's words on freshness: "refresh the dashboard when you load this given time frame, or say that it's stale and give a refresh button." They picked approach 2 below.

## Goals

- `/present:present dashboard [window]` opens (or brings forward) one dashboard tab, not tied to any chat.
- A dropdown with 1h, 4h, 1d, 1w, 1m. Switching is instant for data already summarized.
- Picking a timeframe whose summaries are out of date starts a refresh on its own. A Refresh button does the same on demand. While a refresh runs, the page says so and shows progress ("summarizing 4 of 11"), and cards fill in as results land.
- Two tabs: **Sessions** (the recap cards from 1.2.0: summary, topics with outcomes, status, resume command) and **Loose threads** (the ranked cards from the threads board), both filtered by the selected window.
- Minor sessions are hidden, using the same rules as `recap` (agent-launched one-turn runs, no reply, copies) plus Claude's judgment of plain throwaways. The header says how many were hidden.
- Refreshes are incremental: a session is re-summarized only when it has new activity since its last summary.

## Non-goals

- No reply-history navigation (no older/newer arrows, no History drawer). The owner noted that UI does not fit here. The dashboard is one live view.
- No change to how chat replies are mirrored by the hooks.
- No scheduled or background refresh when the page isn't open. Nothing runs unless the owner opens or uses the dashboard.
- Windows/Linux parity is not required for the first version, though nothing should be gratuitously macOS-only (the helper is plain Python).

## Anti-goals

- A dashboard that spends tokens without the owner doing anything: no refresh loops, no re-summarizing unchanged sessions, no refresh while one is already running.
- Anything reachable from outside the owner's own browser on this Mac.
- The summarizer's own headless runs showing up as sessions on the dashboard.

## Constraints

- Today the plugin is "local files only, nothing listening" (ADR-003 rejected a server for tab tracking). This design adds a listening helper for the dashboard only. Record that in ADR-004.
- Standard library only, Python 3.10+, like `present.py` and `threads.py`. No npm/pip dependencies.
- Summaries come from `claude -p` (Claude Code 2.1.332 installed). Relevant flags exist: `--model`, `--no-session-persistence`, `--tools ""`, `--json-schema`, `--output-format json`, `--strict-mcp-config`, `--max-budget-usd`.
- The owner's machine crashed under heavy parallel load before: run at most 2 summarizer calls at a time.
- Model routing: Sonnet for summaries and thread judgment.
- Transcripts hold private data. They already go to Claude when the owner runs `threads`/`recap`; the dashboard sends the same digests to the same place and nowhere else.

## Approaches considered

1. **Copy-to-refresh, no server.** Static page, the dropdown filters cached data, and Refresh copies a slash command to paste into a chat. Keeps "nothing listening", but a refresh takes two steps and never happens on its own. Doesn't meet "refresh when I load a timeframe".
2. **Small local helper (chosen by the owner).** A short-lived HTTP server on 127.0.0.1 serves the page and runs incremental headless summaries on request. The only option that refreshes on timeframe change. Costs: a listening process, tokens spent from a button press, the most code.
3. **`present://` link handler.** A registered macOS app runs the refresh from a link. One click with no port, but macOS-only, needs an app bundle and Launch Services registration, and failures are hard to see.

## Design

### What the owner sees

```
Sessions                         [ Last day v ]  [Refresh]   summaries 4 min old
7 sessions · 5 projects · 4 running · 11 minor hidden
[ Sessions 7 ]  [ Loose threads 5 ]
+ Quesarito staging handover        running · quesarito · 3 min ago
| Release E staging push: rotations, e2e sweep, reverts.
| - Reverts: room browser, emoji and Support Us restored
+ ...
```

- Header states: `summaries 4 min old` / `3 sessions changed, refreshing… 2 of 3` / `up to date` / `helper stopped: run /present:present dashboard` (with a copy button for that command).
- Sessions not yet summarized show as plain cards with their latest ask and the last reply's first line, marked "not summarized yet". They are replaced in place when their summary lands.
- The selected window is remembered in browser storage.

### Pieces

- **`dashboard.py`** (new, in `skills/present/`): the helper.
  - Binds `127.0.0.1` on a free port. Writes `DATA/dashboard/helper.json` (pid, port, token, started) with mode 600.
  - Every request needs the token (a 32-byte URL-safe random value in the page URL, sent back by the page in a header). The Host header must be `127.0.0.1:<port>`, which blocks DNS rebinding. No CORS headers. Fixed routes only.
  - Routes: `GET /` (the page), `GET /assets/...` (page.js, marked, the dashboard script), `GET /state?window=1d` (cached board for the window plus staleness counts and job progress), `POST /refresh?window=1d` (start an incremental refresh; a no-op if one is running, and it reports the running one).
  - Exits after 60 minutes with no requests. An open page polls `/state` every 5 seconds while a job runs and every 60 seconds otherwise, so an open tab keeps it alive.
- **`/present:present dashboard [window]`** (SKILL.md + `present.py dashboard`): if `helper.json` points to a live helper that answers, open or bring forward its URL (reusing `find_tab` from ADR-003). Otherwise start the helper detached, then open the page. Prints the URL. No summarizing happens in the chat that ran the command; the page triggers it.
- **Cache** `DATA/dashboard/sessions.json`: one record per session id with the fields the session cards already use (title, source, project, status, started, at, summary, topics, resume), plus `summarized_through` (the session's last-activity epoch when it was summarized), `minor` (bool and reason), and `open_threads` (that session's candidate loose threads).
- **Threads**: a separate cached list per window, `DATA/dashboard/threads-<window>.json`, rebuilt by one Sonnet call after any session summaries change, using the window's cached session records plus `threads.py` git state as input (not raw transcripts). It closes threads a later session finished, as the SKILL.md threads rules say.

### Refresh, step by step

1. `threads.py` (reused as a module) lists sessions active in the window and their last-activity epochs. This is free.
2. Stale = no cache record, or the session's last activity is after `summarized_through`. Sessions running now (written to in the last 10 minutes) count as stale only when they last summarized more than 30 minutes ago, so an active session isn't re-summarized every minute.
3. Stale sessions are cut into batches of up to ~60 KB of digest text and summarized with
   `claude -p --model sonnet --no-session-persistence --tools "" --strict-mcp-config --output-format json --json-schema <session-summary schema>`, with the batch on stdin. At most 2 calls at once. Each finished batch is written to the cache right away so the page fills in.
4. If any session changed, rebuild that window's threads list with one more call.
5. Failures (non-zero exit, schema mismatch, timeout of 5 minutes per call) leave the old records in place, show an error line in the header with the reason, and are logged to `DATA/dashboard/helper.log`. No automatic retry.

### Guardrails

- One refresh at a time. A second request reports the running job.
- `--max-budget-usd` per call (builder to pick a sensible cap; it only bites on API-key auth).
- The summarizer's runs use `--no-session-persistence`, so they never appear in transcripts. As a backstop, the digest skips any session whose first ask carries the summarizer prompt's marker line.
- The existing hooks must skip the headless runs (they already skip unattended sessions; verify this holds for `claude -p` and add `CLAUDE_PRESENT=0` to the child environment regardless).

### Calls made after review (designer's calls, not the owner's)

- **Re-summarizing a changed session** resends its full digest (first turn plus the most recent ones, as `threads.py` builds it), not the old summary plus new turns. One prompt, one schema, and "changed" just means newer activity than `summarized_through`.
- **Minor sessions:** the rule-based reasons (agent-launched, no reply, copy of another) are recomputed over each window's sessions on every `/state` call, because "copy of" depends on what else is in the set. Only Claude's throwaway judgment is cached per session.
- **Threads freshness:** each `threads-<window>.json` stores a fingerprint of its inputs: the window's session ids with their `summarized_through`, plus a hash of the `threads.py` git state for their folders. A different fingerprint means that window's threads are stale, so a merged PR alone marks threads stale even with no new session activity. Switching to a window whose threads are stale counts as stale data for the refresh rules below.
- **Tab reuse:** the page lives at `http://127.0.0.1:<port>/present-dashboard?t=<token>`. `find_tab` gets a dashboard mode that matches any tab whose URL starts with `http://127.0.0.1:` and contains `/present-dashboard`, then points that tab at the current URL. So a tab left over from a stopped helper is reused, not duplicated. A dead tab can't restart the helper itself, so it keeps showing the "run /present:present dashboard" line.
- **Scope:** the dashboard sits beside `threads` and `recap`; it doesn't replace them. The owner asked for "an option", and the in-chat flows stay as they are.

## Decided by the owner

- Approach 2, the local helper.
- Refresh on picking a timeframe, plus a visible stale state and a Refresh button.
- **Cost cap (2026-12-18):** picking a timeframe or opening the page auto-refreshes only when 20 or fewer sessions are stale. Above that, the header shows "N sessions stale - Refresh" and nothing runs until the owner clicks. Refresh is never capped. Stale threads alone (with no stale sessions) count as one call and always auto-refresh.
- No older/newer history UI on the dashboard.

## Left to the builder

- Page layout and styling details, reusing the board styles and `sessionCard`/`threadCard` from `page.js`. Factor them out only as far as needed to share them.
- The summary JSON schema and prompt wording, matching the board fields above.
- Batch size, poll intervals and the budget cap within the stated limits.
- Whether `present.py` and `dashboard.py` share code by import or by small duplication.
- Test layout: unit tests for staleness, batching, the token/Host checks, and cache merge; a browser test for the dropdown and the not-yet-summarized to summarized transition, with a fake summarizer command injected through an env var.
