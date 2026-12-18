# ADR-003: Reopen a closed tab on the next reply (macOS)

**Date:** 2026-12-18T03:52:11Z
**Status:** accepted

## Context

The owner wants present to show every reply automatically, and said it worked better in the original version. That original (Cody's macOS + Chrome script) asked Chrome over AppleScript on each reply whether the session's tab was open, and reopened it if not. The rewrite opened a tab only on the first reply of a session and then wrote only the feed. In the hook log, 1,052 of 1,076 presentations were "updated in place": after the owner closed a tab, replies kept going to a page that was no longer open, and nothing appeared.

## Decision

- On macOS, each presentation runs one JXA script (`osascript -l JavaScript`). It asks Launch Services which app opens the page URL, and if that app is Chrome, Arc, Brave, Edge, Chromium, Vivaldi or Safari, it fetches every tab URL in one Apple Event.
- Tab found: leave it, since the page polls its feed. For a question, plan or a page the user asked for, bring that tab forward.
- No tab: open the page again (`open -g` unless it should take focus). The log says `reopened`.
- The browser can't be asked (Firefox, no Automation permission, other systems): keep the old rule of opening once per session.
- `present.py last` brings an existing tab forward instead of opening a duplicate.

## Consequences

- A closed tab comes back on the next reply, and an open one is never duplicated.
- macOS asks once for Automation permission for the terminal app. If the user denies it, the fallback rule applies.
- Each presentation costs about 0.9 s of `osascript` time, inside the async hook, so turns are not slowed.
- The browser is chosen the same way `open` chooses it, so a tab in a non-default browser is not looked for.

## Alternatives Considered

- Local HTTP server with a heartbeat from the page: it would detect closed tabs in any browser, but adds a long-running process and a listening port to a tool whose design is "local files only, nothing listening". Rejected.
- Open a tab on every reply: tab spam when the tab is already open. Rejected.
- Checking only Chrome, as the original did: the default browser can be Safari or another Chromium browser. Rejected in favor of asking Launch Services.

Sources: original script in `claude-personal-setup.tgz` (`present/present.py`, `open_page`), https://developer.apple.com/library/archive/releasenotes/InterapplicationCommunication/RN-JavaScriptForAutomation/
