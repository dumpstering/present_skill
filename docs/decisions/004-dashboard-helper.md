# ADR-004: A local helper for the session dashboard

**Date:** 2026-12-18T19:44:32Z
**Status:** accepted

## Context

The owner wants one persistent page of session recaps and loose threads with a timeframe dropdown (1h, 4h, 1d, 1w, 1m) that refreshes when a timeframe is picked, or shows that it is stale and offers a Refresh button. The summaries are written by Claude. A page opened from disk cannot start a program, so a button on it cannot ask Claude for anything. ADR-003 kept the plugin "local files only, nothing listening" and turned down a server for tab tracking. Design: `docs/superpowers/specs/2026-12-18-session-dashboard-design.md`.

## Decision

- `dashboard.py serve` is a standard-library HTTP helper. Only the dashboard uses it; reply pages stay local files.
- It binds `127.0.0.1` on a free port and writes `helper.json` (pid, port, a 32-byte random token) with mode 600. Every request needs the token and `Host: 127.0.0.1:<port>`; anything else gets 403. It sends no CORS headers and serves fixed routes only.
- It exits after 3,600 s with no requests while no refresh runs. An open dashboard tab polls, which keeps it alive.
- Refreshes run headless `claude -p --model sonnet --no-session-persistence --tools "" --strict-mcp-config --json-schema ...`, at most 2 calls at a time, one refresh at a time. Only sessions with activity newer than their cached summary are sent.
- Cost cap (owner's choice): an automatic refresh, on page load or a dropdown change, runs only when 20 or fewer sessions are stale. A manual Refresh is never capped.
- `/present:present dashboard` reuses a live helper, starts one when `helper.json` is stale, and reuses the dashboard tab through the ADR-003 tab lookup.

## Consequences

- One click, or a timeframe change, gets fresh summaries without a chat.
- A process listens on loopback while the dashboard is in use. Other users on the same Mac can reach the port but not the token, which only the owner's account can read.
- Refreshes spend the owner's Claude usage without a chat turn. The cap and incremental summaries bound that cost, and `helper.log` records the cost of each call.
- After a reboot, or an idle hour, the tab shows "Helper stopped" until the command is run again.

## Alternatives Considered

- Copy-to-refresh with no server: keeps "nothing listening", but a refresh takes two steps and never happens on its own. Rejected by the owner.
- A `present://` link handler app: no port, but macOS-only, needs a registered app bundle, and its failures are hard to see. Rejected.

Sources: `claude --help` (Claude Code 2.1.332) for the headless flags, https://docs.python.org/3/library/http.server.html
