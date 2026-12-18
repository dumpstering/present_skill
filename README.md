# present

[![CI](https://github.com/dumpstering/present_skill/actions/workflows/ci.yml/badge.svg)](https://github.com/dumpstering/present_skill/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/dumpstering/present_skill?sort=semver)](https://github.com/dumpstering/present_skill/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A Claude Code plugin that turns long replies, plans and questions into a page
in your browser: a readable document, or slides when the reply has sections.
One tab per chat, updated in place. Local files only. Nothing is sent
anywhere, and the page's security policy blocks all network access.

![A reply as designed slides: the cover](assets/slides-cover.png)

- **Slides from plain markdown.** Three or more `##` sections open as
  slides. Bold-led bullets become cards, bold numbers stat tiles, numbered
  lists step bubbles. Tall sections continue on the next slide instead of
  shrinking or scrolling.
- **No extra tokens.** `/present:present` copies the previous reply from the
  session transcript. With the bundled hooks, long replies open on their own.
- **Loose threads and session recap.** `/present:present threads` reads your
  recent Claude Code, Codex and Pi sessions. One tab ranks what was left open,
  with its age and the command to pick it back up. The other summarizes every
  session by topic and outcome, and shows which are still running.
  `/present:present recap` shows only the session summaries and leaves out
  one-turn runs launched by other agents, sessions with no reply, and copies.
- **Thirteen page styles**, keyboard, mouse and touch navigation, history of
  every reply in the chat, and a live "12 min ago" on each one.

![Numbered steps as a designed slide](assets/slides-steps.png)

![The loose threads board](assets/threads-board.png)

Runs on Windows, macOS and Linux, and works in Chrome, Edge, Firefox and
Safari. Based on "browser presentations" by Cody
([pyserf](https://github.com/pyserf)).

## Requirements

- Claude Code with skills (CLI, VS Code extension, or the desktop app), in a
  session that runs on your own computer.
- Python 3.8 or later. Standard library only.
- Any current browser.

## Install

This repo is a Claude Code plugin and its own marketplace:

```
/plugin install present --marketplace dumpstering/present_skill
```

Or in two steps: `/plugin marketplace add dumpstering/present_skill`, then
`/plugin install present@present-marketplace`. The skill is then
`/present:present` (for example `/present:present status`).

To update on its own, turn on auto-update for the marketplace in `/plugin` >
Marketplaces, or in `~/.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "present-marketplace": {
      "source": {"source": "github", "repo": "dumpstering/present_skill"},
      "autoUpdate": true
    }
  }
}
```

The plugin has no `version`, so every commit to `main` is an update. Claude
Code checks in the background and the new version loads on the next start or
`/reload-plugins`.

Pages, the chosen style, the log and the hook-mode switch live in the plugin's
data folder (`~/.claude/plugins/data/present-present-marketplace/`), which
survives updates and is removed when the plugin is uninstalled.

## Releases and updates

Versions follow [Semantic Versioning](https://semver.org) and every release is
listed in [CHANGELOG.md](CHANGELOG.md) and on the
[releases page](https://github.com/dumpstering/present_skill/releases).

Releases are automated with
[release-please](https://github.com/googleapis/release-please). Commits use
[Conventional Commits](https://www.conventionalcommits.org) (`feat:`, `fix:`,
`feat!:` for breaking changes). PRs are squash-merged, so each one becomes a
single commit and a single changelog entry. After each merge to `main`, a release PR
collects the changes, picks the next version and drafts the changelog.
Merging that PR tags the release, publishes it on GitHub and bumps the
`version` in `.claude-plugin/plugin.json`. Installs with auto-update on pick
the new version up on their next background check.

## Use

In a chat:

| You type | What happens |
|---|---|
| `/present:present` | Opens the previous reply as a page |
| `/present:present back 2` | The reply before that |
| `/present:present open` | Reopens the newest page, or brings its tab forward |
| `/present:present theme` | Lists the styles |
| `/present:present theme brutalist-raw` | Switches every open page to that style |
| `/present:present status` | Shows the current state |
| `/present:present threads` | Loose threads from the last day (`4h`, `1w`, `1m` and so on for other windows) |
| `/present:present recap 1w` | What every real session did, skipping agent-launched runs, empty sessions and copies |
| `/present:present dashboard` | A persistent dashboard of sessions and loose threads with a timeframe dropdown |

From a shell (`python` on Windows, `python3` elsewhere):

```
python3 present.py show <file.md> [--kind reply|question|plan|threads|recap] [--session=ID] [--open] [--no-open]
python3 present.py turn [--back N] [--session=ID] [--open] [--no-open]
python3 present.py theme [id]
python3 present.py on | off | status | last | prune
```

`show` renders a markdown file (`-` for stdin). `turn` renders a finished
reply from the transcript, including text written before tool calls, not only
the last message. Without `--session`, `turn` uses the most recently written
transcript, which can be another chat when several are open.

### Session dashboard

`/present:present dashboard [1h|4h|1d|1w|1m]` opens one page you can keep
open: session recaps and loose threads, with a dropdown for the last hour,
4 hours, day, week or month. A small helper serves it from `127.0.0.1` with a
random token in the URL, and stops after an hour with no requests. Summaries
come from headless `claude -p` (Sonnet) and count against your own Claude
usage. Only sessions with new activity are summarized again, and the page
refreshes on its own only when 20 or fewer sessions are stale; above that it
waits for you to press Refresh. Cached summaries live in `dashboard/` in the
plugin's data folder. See ADR-004.

## Styles

`classic` is the default: a quiet neutral page with a blue accent. `parks` is
a 1970s NASA graphics manual and park service look. Both follow your system
light or dark setting. The others are fixed schemes:
`cyberpunk-crypto`, `editorial-magazine`, `luxury-premium`, `dark-tech`,
`enterprise-saas`, `landing-conversion`, `playful-creative`, `brutalist-raw`,
`retro-synthwave`, `organic-wellness`, `portfolio-showcase`.

The newest choice wins, whether you made it in the dropdown or with
`present.py theme`. The dropdown choice is kept in the browser's storage; the
`theme` command is kept in `settings.json` in the plugin's data folder.

Fonts are whatever is installed: the page loads nothing from the network, so
each style names its ideal font first and falls back to a system one.

To add a style, add a `:root[data-theme="<id>"]` token block in
`template.html` and a row to `THEMES` in `page.js`.

## How it works

- `out/<session>.html` is a static shell built from `template.html`.
- Each reply is stored once, in its own file (`out/<session>.r000042.js`),
  and never rewritten. `out/<session>.data.js` is a small pointer (newest
  reply number, style, build) that the page reloads every 1.5 seconds and
  whenever its tab is shown or focused. `out/<session>.index.js` lists every
  reply's title and is fetched only when the history list opens. A chat keeps
  its last 500 replies.
- In hook mode every reply is stored and shown, short ones too, so the history
  covers the whole chat. The hook reads the transcript from the end, so a long
  chat costs no more per turn than a short one.
- `out/_assets/` holds copies of `page.js` and `marked.umd.js`, because
  browsers restrict a page opened from disk to files in its own folder.
- The first presented reply in a chat opens a tab in the default browser.
  Later ones rewrite the feed. On macOS with Chrome, Safari, Arc, Brave, Edge,
  Chromium or Vivaldi as the default browser, each reply also checks over Apple
  Events that the chat's tab is still there and reopens it if you closed it
  (macOS asks once for Automation permission). With Firefox, on other systems
  or without that permission, a closed tab stays closed until
  `/present:present open`.
- When `template.html` or `page.js` changes, an open page reloads itself once.
- On macOS a question or plan brings the chat's tab to the front (see
  `PRESENT_FOCUS`); other replies stay in the background. A page that arrives
  while its tab is hidden puts `(new)` in the tab title. The tab icon is a dot in the
  style's accent color that changes color when Claude is waiting on you, and
  question and plan pages show a banner saying so, with a "Jump to the
  question" button on long ones.
- AskUserQuestion pages (hook mode) show each question's options as cards
  under that question, with a copy button per option.
- The page always shows the newest reply, and a new reply takes over the
  view even while you are reading an older one. `[` and `]` (or Older /
  Newer) step through earlier replies, `H` (History) opens a list of every
  reply in the chat, and `Esc` closes the list or returns to the newest.
- Page controls: style dropdown, Older / Newer, Latest, History,
  Document / Text slides / Designed slides, Fit to screen, Full screen, Copy
  markdown, and a copy button on each code block.
- The header and History show each reply's age ("12 min ago"), updated every
  30 seconds: green while fresh, amber after 15 minutes, red after 2 hours.
- A page with three or more `##` sections opens as slides; anything else
  opens as a document. Sections split on `#` when there is no `##`. Any page
  with two or more sections can be switched by hand.
- A section taller than the screen continues on extra slides, labeled `1 / 2`
  and so on. It splits between blocks, then between list items, cards or table
  rows (the table header repeats); a subheading never ends a slide. Slides are
  re-split when the window resizes or enters full screen.
- Designed slides (the default slide view) map markdown structure onto
  layouts: an opening paragraph becomes a cover with the headings as agenda
  bubbles, bullets that open with a bold phrase become cards, a bold number
  (`**12** open issues`) becomes a stat tile, numbered lists become step
  bubbles, a blockquote becomes a callout and tables get a styled frame.
  Items without a bold lead still get a title from a short `Label:` prefix,
  a short first sentence, or the clause before a colon. A section of only
  paragraphs opens on its first sentence as a headline. Colors come from the
  active style. Text slides keep the plain layout with a
  lead slide and agenda. The last slide view you pick and Fit to screen are
  remembered in browser storage.
- Keys: `V` designed slides, `S` text slides, `D` document, `F` fit to screen,
  `P` full screen, arrows / space / `J` / `K` to move, Home and End.
- Mouse and touch in slides: one slide per scroll-wheel or trackpad gesture,
  click to go forward (left 30% of the slide goes back), mouse back/forward
  buttons, and left/right swipes. Clicks on links, buttons and code keep their
  own meaning, and selecting text doesn't change slides.
- If the markdown library fails to load, the reply is shown as plain text.

## Safety

- Content-Security-Policy: `default-src 'none'`, scripts and fonts only from
  local files, no inline script, images only from `data:`.
- Raw HTML in the markdown is escaped and shown as text. A second pass strips
  event-handler attributes, script-like tags and any link that is not
  `http(s)`, `mailto` or an in-page anchor. Images are replaced by a text
  reference. Replies often quote web pages, mail or tickets, so the page
  treats its own content as untrusted.
- The session dashboard's helper listens on `127.0.0.1` only. Every request
  must carry the random token from `helper.json` (mode 600) and a matching
  `Host` header, which blocks other sites and DNS rebinding. It sends no CORS
  headers and exits after an idle hour.
- Pages hold the text of your replies. They live in `out/` in the plugin's data folder and
  are deleted after 14 days by `present.py prune` (hook mode prunes on its
  own). Run outside the plugin, `present.py` keeps them next to itself;
  `out/`, `present.log`, `settings.json` and `OFF` are gitignored.

## What was tested

| Area | Result |
|---|---|
| Linux (GitHub Actions, every PR and push to `main`) | Python tests on 3.10 and 3.14; browser checks on Chromium, Firefox and WebKit; `claude plugin validate` |
| macOS, Claude Code CLI 2.1.326 | Browser checks pass on Chromium 153 and WebKit 26.6; used day to day as a plugin |
| Windows 11, Python 3.14, VS Code extension | Browser checks pass on Chromium 159, Firefox 159 and WebKit 27.2; used day to day |
| Safari itself, desktop app | Not yet run. The plugin uses nothing specific to one surface |
| Python 3.8 and 3.9 | Not run in CI (no current runner image); written to 3.8 syntax and library |

Run the checks from the repo root:

```
python3 -m unittest discover tests
npm i playwright
npx playwright install chromium firefox webkit
node tests/browser_test.mjs
```

On macOS or Linux set `PYTHON=python3` if `python3` is not the default.

## Hook mode

With hooks, pages appear without anyone asking: on a reply past 200 words, one
with a table (80+ words), or one ending in a question (60+ words), and on
AskUserQuestion and ExitPlanMode. Subagents and unattended sessions are
skipped, and a turn that already called `show` or `turn` is not presented
twice.

The plugin wires these hooks itself (`hooks/hooks.json`); they run while the
plugin is enabled. On Windows, where the command is `python`, or to use the
skill without the plugin, add them to `~/.claude/settings.json` instead (append
to arrays you already have), with the full path to `present.py`:

```json
{
  "hooks": {
    "Stop": [
      {"hooks": [{"type": "command", "command": "python3 -I \"/full/path/to/present.py\"", "async": true, "timeout": 20}]}
    ],
    "PreToolUse": [
      {"matcher": "AskUserQuestion|ExitPlanMode",
       "hooks": [{"type": "command", "command": "python3 -I \"/full/path/to/present.py\"", "async": true, "timeout": 20}]}
    ],
    "PostToolUse": [
      {"matcher": "Bash|PowerShell",
       "hooks": [{"type": "command", "command": "python3 -I \"/full/path/to/present.py\"", "async": true, "timeout": 20}]}
    ]
  }
}
```

The PostToolUse hook is optional. It notices when Claude opens an HTML page of
its own during a turn, so the Stop hook does not open a second one.

`present.py off` and `present.py on` pause and resume hook mode. Env knobs:
`CLAUDE_PRESENT=0` (off for one shell), `PRESENT_MIN_WORDS`,
`PRESENT_FOCUS=input|always|never` (macOS only: whether a newly opened tab
brings the browser forward; `input`, the default, does so only when Claude is
waiting on you), `PRESENT_DRY_RUN=1` (log the decision, write nothing).
Decisions are logged to `present.log`.

With hook mode on, these habits in your `CLAUDE.md` make the pages read well.
They help in the chat too:

```
## Browser presentations
- Lead with the bottom line in the first sentence or two.
- Use ## headings only when there are three or more distinct sections. Three or
  more sections render as slides (long ones continue onto extra slides);
  everything else as a scrolling document.
- When you need something from me, put it last: one explicit question, or
  numbered options.
- Don't hand-write HTML for ordinary replies; the hook already renders them.
- If something needs charts, diagrams or custom layout, write a self-contained
  HTML file and open it. The hook sees that and skips its own page for the turn.
```

## Credits and license

- Cody ([pyserf](https://github.com/pyserf)): the idea, the page design
  (the `classic` style, slides, option cards) and the original macOS + Chrome
  version this is built from. Eleven of the other styles are adapted from the
  aesthetics in his design-craft skills.
- Markdown rendering: [marked](https://github.com/markedjs/marked) 18.1.1,
  vendored at `vendor/marked.umd.js` from the npm tarball (sha512
  `zEGgrtUG8crk+TrMacJSVABU4DYDDkS8uqgU3ohrn/2fW9C2AEfUrO3m6IhpIpQpl7YcVpiXXC9cSMWDANT3dg==`),
  MIT, license in `vendor/LICENSE.marked.txt`.
- This skill: MIT, see [LICENSE](LICENSE).
