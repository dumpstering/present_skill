# Changelog — present_skill

Auto-maintained by the doc-guard hook. Each commit appends an entry.

---
- `31aa53b` feat: session recap tab and thread ages on the loose threads board (README.md,skills/present/SKILL.md,skills/present/page.js,skills/present/present.py,skills/present/template.html) — 2026-11-26
- `a5ffc2c` chore: one changelog entry for #11 (CHANGELOG.md) — 2026-11-26
- `61ae1df` feat: session recap mode, and reopen a closed tab on the next reply (README.md,skills/present/SKILL.md,skills/present/page.js,skills/present/present.py,skills/present/threads.py) — 2026-12-17
- `52a872f` docs: session dashboard design () — 2026-12-18
- `598fe7d` docs: session dashboard implementation plan () — 2026-12-18
- `00d06ce` docs: log summarizer cost in the dashboard plan () — 2026-12-18
- `8b39b50` refactor(threads): expose collect() and session_block() for the dashboard (skills/present/threads.py,tests/test_threads.py) — 2026-12-18
- `3f78dd3` feat(dashboard): session cache, staleness and batching (skills/present/dashboard_data.py,tests/test_dashboard_data.py) — 2026-12-18
- `c45c3e0` feat(dashboard): incremental summaries and threads via headless claude (skills/present/dashboard_data.py,tests/fake_summarizer.py,tests/test_dashboard_data.py) — 2026-12-18
- `6a27989` feat(dashboard): local helper with token-guarded state and refresh (skills/present/dashboard.py,tests/test_dashboard_helper.py) — 2026-12-18
- `1031784` feat(dashboard): dashboard page with timeframe dropdown and live fill-in (skills/present/cards.js,skills/present/dashboard.html,skills/present/dashboard.js,skills/present/dashboard.py,skills/present/page.js) — 2026-12-18
- `5775948` feat(dashboard): /present:present dashboard command, tab reuse, ADR-004 (README.md,skills/present/SKILL.md,skills/present/dashboard.py,skills/present/dashboard_data.py,skills/present/present.py) — 2026-12-18
- `73334e2` fix(dashboard): stable threads fingerprint, nonce-proof ping, keep the token out of argv and chat (skills/present/dashboard.py,skills/present/dashboard_data.py,skills/present/present.py,tests/test_dashboard_data.py,tests/test_dashboard_helper.py) — 2026-12-18
- `2738b07` fix(dashboard): read the job state before the snapshot (skills/present/dashboard.py,tests/test_dashboard_helper.py) — 2026-12-18
- `241b4d3` fix(dashboard): 403 on any bad token, no auto re-billing of failures, name failure causes (skills/present/dashboard.py,skills/present/dashboard_data.py,tests/fake_summarizer.py,tests/test_dashboard_data.py,tests/test_dashboard_helper.py) — 2026-12-18
