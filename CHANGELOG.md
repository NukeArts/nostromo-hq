# Changelog

All notable changes to `nostromo-hq` are documented in this file.

## [Unreleased]

### Changed
- **Boss Dialogue & Full Timeline Viewport (`TKT-0054`)**: Bounded Boss ticket dialogue and Full Timeline threads inside a compact scrollable viewport (`clamp(280px, 46vh, 460px)`) with the reply composer docked directly below, auto-anchor on open/mode-switch/reply, strict scroll-position preservation during 15s live polls, centered `Earlier messages (N)` / `Show latest 5` visual-anchor preservation, floating `↓ Jump to latest` pill, and an `Expand` deep-reading modal with `Esc` / backdrop / `popstate` dismissal.
