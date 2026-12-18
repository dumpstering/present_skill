# Changelog

All notable changes to this plugin are listed here. Releases follow
[Semantic Versioning](https://semver.org), and entries after 1.0.0 are written
by [release-please](https://github.com/googleapis/release-please) from
[Conventional Commits](https://www.conventionalcommits.org).

## [1.3.0](https://github.com/dumpstering/present_skill/compare/v1.2.0...v1.3.0) (2026-12-18)


### Features

* session dashboard with a timeframe dropdown ([#17](https://github.com/dumpstering/present_skill/issues/17)) ([d5a240d](https://github.com/dumpstering/present_skill/commit/d5a240dffd3815da72c654876f3f9b7b7800ef88))

## [1.2.0](https://github.com/dumpstering/present_skill/compare/v1.1.0...v1.2.0) (2026-12-18)


### Features

* session recap mode, and reopen a closed tab on the next reply ([#15](https://github.com/dumpstering/present_skill/issues/15)) ([56cbade](https://github.com/dumpstering/present_skill/commit/56cbade80f9bbdd25669b885b9cd1875821dc3aa))


### Fixes

* wrap long lines in code blocks instead of scrolling sideways ([#14](https://github.com/dumpstering/present_skill/issues/14)) ([230ff7c](https://github.com/dumpstering/present_skill/commit/230ff7c2d36cca72c9713aabf25be1d72694297f))

## [1.1.0](https://github.com/dumpstering/present_skill/compare/v1.0.0...v1.1.0) (2026-11-27)

### Features

* Session recap tab and thread ages on the loose threads board ([#11](https://github.com/dumpstering/present_skill/pull/11))

## 1.0.0 (2026-11-27)

First versioned release, as a Claude Code plugin.

### Features

* Long replies, plans and questions open as a local browser page that updates in place, one tab per chat
* Designed slides: bold-led bullets become cards, bold numbers stat tiles, numbered lists step bubbles, an opening paragraph a cover ([#1](https://github.com/dumpstering/present_skill/pull/1))
* Tall sections continue onto extra slides instead of shrinking or scrolling ([#3](https://github.com/dumpstering/present_skill/pull/3))
* Plain prose and unbolded items get headline and card titles ([#4](https://github.com/dumpstering/present_skill/pull/4))
* Live, color-coded reply age in the header and history ([#5](https://github.com/dumpstering/present_skill/pull/5))
* `/present:present threads`: a ranked board of loose threads across Claude Code, Codex and Pi sessions ([#6](https://github.com/dumpstering/present_skill/pull/6))
* Slide navigation by scroll wheel, click, mouse side buttons and swipe ([#7](https://github.com/dumpstering/present_skill/pull/7))
* Packaged as a self-hosted plugin with hooks included and state kept in the plugin data folder ([#8](https://github.com/dumpstering/present_skill/pull/8))

### Fixes

* Thread effort reads as quick, one session or multi-session, so a card never shows "medium" twice
