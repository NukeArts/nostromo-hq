# Changelog

All notable changes to `nostromo-hq` are documented in this file.

## [Unreleased]

### Added
- **Compact ManicTime-Style Overview Activity Timeline (`TKT-0072`)**: Added a compact zoomable/pannable horizontal **Activity Timeline** card directly below Active Crews on Overview (`GET /api/timeline`), merging `crew-timeline.jsonl`, live & historical `crew-state/*.json`, and `runs.jsonl` backfill into contiguous sweep-line System busy/idle spans and per-crew color-coded stage lanes, enriched with read-only `mtime_ns`-cached Cloud AI vs. Local compute splits (`transcript.jsonl`), reboot-safe `/proc/net/dev` RX/TX transfer deltas (`net-counters.jsonl`), scroll-preserving 15s polling, `<= 3`-line micro-tooltips, and click-to-jump to Boss tickets with clean desktop & mobile Back navigation.

### Changed
- **Boss Dialogue & Full Timeline Viewport (`TKT-0054`)**: Bounded Boss ticket dialogue and Full Timeline threads inside a compact scrollable viewport (`clamp(280px, 46vh, 460px)`) with the reply composer docked directly below, auto-anchor on open/mode-switch/reply, strict scroll-position preservation during 15s live polls, centered `Earlier messages (N)` / `Show latest 5` visual-anchor preservation, floating `↓ Jump to latest` pill, and an `Expand` deep-reading modal with `Esc` / backdrop / `popstate` dismissal.
