# Changelog

All notable changes to `nostromo-hq` are documented in this file.

## [Unreleased]

### Changed
- **Deduplicated Boss Dialogue Builder & Unified Modal Scroll Lock (`TKT-0226`):** Replaced the duplicated inline message-node builder in `boss-ticket-detail.js` with a direct call to `buildBossDialogueEntryNode`, consolidated `syncModalBodyScrollLock`, `syncModalBodyLock`, and `initModalScrollLock` into `src/nostromo_hq/static/js/modal-scroll-lock.js` (registered directly before `project-modal.js` in `JS_BUNDLE_ORDER`, covering all 5 modal backdrop types and state flags so `.is-modal-open` and `.has-open-modal` stay synchronized from one source of truth), removed the `_syncAuditModalBodyLocks` wrapper from `audit-modal-shared.js`, and added regression tests in `tests/test_boss_dialogue_and_modal_scroll_lock_refactor.py`.
- **Test Suite Helper Deduplication & Monolith Splits (`TKT-0227`):** Migrated 213 duplicated local helper definitions (`_find_node_binary`, `_contrast_ratio`, `_hex_to_rgb`, `_relative_luminance`, `_luminance`) across 99 test files and 31 local `_make_settings` helpers to `tests._test_helpers`, extracted the shared Boss Node DOM harness into `tests/_boss_mock_dom.js`, split the five largest `> 1,500`-line test monoliths (`test_qa_autopilot_controls_edge_cases.py`, `test_qa_design_studio_edge_cases.py`, `test_workloads_fixed_viewport.py`, `test_boss_reopen_ticket.py`, `test_boss_rerun_crew.py`) into 12 focused backend/frontend modules (`<= 775` lines each), and added anti-regression guardrails in `tests/test_shared_test_helpers.py`.
- **Semantic HTML Partials & Multiline `index.html` Include Chain (`TKT-0207`):** Renamed all 10 numeric-prefixed HTML partials under `src/nostromo_hq/static/partials/` (`01-header.html`..`07-uber-agent-drawer.html`, including `05b-`/`05c-`/`05d-` suffixes) to pure semantic domain filenames via `git mv`, formatted `src/nostromo_hq/static/index.html` with one indented `<!-- @include partials/<name>.html -->` directive per line in exact DOM order plus `<script src="/static/app.js" defer></script>` on its own line, updated 8 test files referencing literal partial paths, and added guardrail regression tests in `tests/test_html_partials_naming_and_index.py`.
- **Feature-aligned JS & CSS modules (`TKT-0203`):** re-homed stranded feature slices into single-domain modules with zero behavior change — JS (`telemetry-kpis.js`, `autopilot-controls.js`, `boss-friction-helpers.js`, `design-studio-presets.js`, `tooltips.js` + `dom-utils.js`/`content-fingerprints.js`/`human-labels.js`/`note-text-parsing.js`, `theme-and-lightbox.js`, `project-docs.js`, `ticket-tracker-link.js`, `uber-agent-helpers.js`, `event-bindings.js`) and all 14 compound `*-and-*.css` grab-bags split into 36 domain stylesheets; the CSS bundle is byte-identical and JS bundle lines are unchanged (`JS_BUNDLE_ORDER` 72 entries, `CSS_BUNDLE_ORDER` 67 entries).
- **Split `config-state.js` (`TKT-0208`):** replaced the 786-line `config-state.js` with `constants.js`, `state.js`, `dom-refs.js` and `tooltips.js` (same bundle order, zero behavior change); regrouping of flat `state` fields into sub-objects deferred.
- **Modular FastAPI Route Registrars & Typed `RouteFacade` (`TKT-0206`):** Split the `routes/projects.py` and `routes/operations.py` closure monoliths into focused domain modules (`routes/workspaces.py`, `routes/design_studio.py`, `routes/project_git.py`, `routes/tickets.py`, `routes/crew_and_timeline.py`, `routes/autopilot.py`, `routes/uber_agent.py`), deduplicated bounded image upload streaming into `routes/http_utils.py` (`read_bounded_upload_bytes`), replaced untyped `facade: Any` / `sys.modules[__name__]` shims with an explicit typed `RouteFacade` protocol and `AppModuleFacade` adapter (`routes/facade.py`) while removing 29 unused `# noqa: F401` re-exports from `app.py`, and added `-> ModuleType` annotations to `_get_crew_os`, `_get_ws_mod`, and `_get_subprocess`.
- **Shared Test Helpers, Reusable Fake-DOM Harness & Modular Test Splits (`TKT-0209`):** Added `tests/_test_helpers.py` (`make_settings`, `find_node_binary`, `run_node_js`, `run_node_json`, `hex_to_rgb`, `relative_luminance`, `contrast_ratio`) and `tests/_fake_dom.js` (`createBrowserEnv`, `createSimpleNode`, `loadAppJs`, `flushMicrotasks`), expanded `tests/conftest.py` with shared isolation fixtures, split the 3,625-line `test_activity_timeline.py` and 2,200-line `test_scroll_preservation.py` monoliths into eight focused backend/frontend modules (`<= 700` lines each), and added unit coverage in `tests/test_shared_test_helpers.py`.

## [v0.7.4] — 2026-12-14

### Changed
- **Unified Security Audit & Refactor Audit Full-Stack Pipelines (`TKT-0202`):** Consolidated the duplicated Security Audit and Refactor Audit stacks into parameterized shared bases across backend managers (`collectors/_audit_base.py`), autonomous loop state machines (`collectors/_audit_loop_base.py`, decomposing `_run_loop_worker` into `_resume_previous_round()`, `_run_audit_round()`, and `_dispatch_and_wait_round()`), HTTP routes (`routes/_audit_routes.py`, moving the 7 Security Audit endpoints into `routes/security_audit.py`), frontend JS controllers (`audit-loop-shared.js`, `audit-modal-shared.js`, removing duplicate helpers from `design-studio-modal.js`), and shared loop/modal CSS (`audit-loop-shared.css`), closing copy-paste drifts on `.agent-board` symlink rejection, strict HTTP `400` payload validation, Security modal scroll containment/body lock, `A+` prose scaling, and Title Case ticket status labels while preserving all public APIs, URLs, DOM IDs, and Security (`--info-*`) vs Refactor (`--meta-*`) themes.

## [v0.7.3] — 2026-12-14

### Changed
- **Modular Agent View Renderer & Nested JS Manifest (`TKT-0201`):** Replaced the 1,577-line mid-function `// @include` splicing across `agent-view.js` and `agent-view/*.js` with four standalone, syntactically valid JS modules (`ensureAgentViewScaffold`, `renderAgentArtifactsPanel`, `renderAgentActivityAndHistory`, and a concise `renderAgentView` coordinator with `renderAgentSummaryPanel` / `captureAgentViewScrollState`), registered all three nested `agent-view/` helpers directly in `JS_BUNDLE_ORDER` (56 entries) with symlink/traversal-safe nested path discovery in `src/nostromo_hq/static_assets.py`, removed `_JS_INCLUDE_RE` / `_collect_js_include_files` / `_expand_js_includes`, and expanded standalone `node --check` + nested-manifest test guardrails.

## [v0.7.2] — 2026-12-14

### Changed
- **Semantic Domain JS Modules & Explicit Bundle Manifest (`TKT-0176`):** Renamed all 53 numbered top-level JS modules under `src/nostromo_hq/static/js/` and 3 nested `agent-view/` includes to human-readable semantic domain filenames via `git mv`, added an explicit `JS_BUNDLE_ORDER` manifest in `src/nostromo_hq/static_assets.py` preserving exact pre-refactor load order and byte-for-byte bundle parity (`1229284` bytes, `sha256[:8] == 114b079b`), updated all 14 affected tests, and added `tests/test_js_manifest_and_naming.py` guardrails.

## [v0.7.1] — 2026-12-14

### Changed
- **Semantic Domain CSS Modules & Explicit Bundle Manifest (`TKT-0175`):** Renamed all 29 numbered/generic CSS modules under `src/nostromo_hq/static/css/` to human-readable domain filenames via pure `git mv` and introduced an explicit `CSS_BUNDLE_ORDER` manifest in `src/nostromo_hq/static_assets.py` preserving exact pre-refactor cascade order and byte-for-byte bundle parity (`346023` bytes, `sha256[:8] == f99c9a0c`), backed by bidirectional manifest/naming/line-budget guardrail tests.

## [v0.7.0] — 2026-12-14

### Added
- **External Libraries & Supply-Chain Inventory (SBOM) Modal (`TKT-0142`):** Added a symlink-safe, bounded read-only polyglot dependency collector (`GET /api/dependencies`, `GET /api/dependencies/export?format=cyclonedx|csv`) scanning PyPI, npm, Go, crates.io, Maven/Gradle, Containers, and external HTML CDN references across active workspace projects with PEP-503/case-normalized version-drift detection, CycloneDX 1.5 JSON and formula-safe RFC-4180 CSV SBOM exports, quiet `Libraries` triggers in Overview Workspace Projects and Project Overview modal headers, and a viewport-bounded Dual-Theme WCAG AA modal with clickable KPIs, All Libraries / By Project views, instant search, ecosystem/direct/drift filters, and click-to-expand per-project version details.

## [v0.6.1] — 2026-12-14

### Fixed
- **Block `.agent-board` & Workspace Symlink Escapes (`TKT-0131`)**: Hardened `collectors/workspaces.py` (`_list_agent_board_files`, `collect_workspaces`) and `collectors/agents.py` (`_read_board_artifact`) against CWE-59 symlink traversal by rejecting symlinked top-level workspace directories, symlinked `.agent-board` directories, symlinked subdirectories/cycles, and external, internal, or dangling symlinked artifact files across `/api/workspaces`, `/api/agents`, and `/api/dashboard`.

## [v0.6.0] — 2026-12-14

### Added
- **Mobile Swipe-Left Gesture to Open Uber Agent Drawer (`TKT-0141`):** Added a modular document-level mobile/touch swipe-left open gesture (`34b-uber-agent-swipe-open.js`, wired from `bindUberAgentEvents()`) with live drag-in preview, Android right-edge safe initiation without input auto-focus, strict suppression on horizontal scrollers, Activity Timeline, interactive chart SVGs, form controls, multi-touch, and modals/lightboxes, and clean history/`transform` hygiene across repeated open/close cycles.

## [v0.5.0] — 2026-12-13

### Added
- **Standalone Readability & Refactoring Auditor UI, Report Modal & Refactor Until Clean Loop (`TKT-0114`):** Added modular `RefactorAuditManager` and bounded `RefactorAuditLoopManager` (`Audit → Fix → Re-Audit → Clean`) with atomic per-project persistence (`NOSTROMO_HQ_REFACTOR_LOOPS_DIR`), restart recovery, stall detection, `409 Conflict` mutual exclusion, 7 dedicated REST endpoints (`/api/projects/{project}/refactor-audit`, `/report`, `/fix`, `/loop`, `/loop/start`, `/loop/stop`), concurrent standalone visibility (`Refactor Auditor` / `Refactor Loop`) in Overview Standalone Agents, Active Workloads, and the Activity Timeline `Standalone` lane (`REFACTOR-AUDIT`), plus the Project Overview **Refactor Audit** strip, draggable/resizable/maximizable **Refactor Audit Report** modal, and synchronized Dev ↔ QA style **WORKFLOW** node graph.

## [v0.4.0] — 2026-12-13

### Added
- **IDE Live Mirror & 1-Click Continue in Uber Chat (`TKT-0113`)**: Added a fast tail-seeking (`<= 512 KiB`) Antigravity IDE transcript collector (`ide_mirror.py`, `NOSTROMO_HQ_IDE_BRAIN_DIR`), `GET /api/uber-agent/ide-live` and `POST /api/uber-agent/handoff-from-ide` endpoints with strict path-traversal/symlink guards, one-shot `<= 12 KiB` UTF-8 `handoff_context` injection in `UberAgentManager`, and a segmented **`Uber Chat` | `IDE Live`** drawer mode switcher with 3s open-only polling, scroll preservation, collapsed tool traces, and a 1-click **`Continue in Uber Chat →`** action bar.

## [v0.3.0] — 2026-12-13

### Added
- **Telemetry-Calibrated Effort, Human Benefit & Nightly Advisor (`TKT-0107`)**: Added zero-network `ticket_estimator.py` calibrating complexity, duration ranges, immediate human-testing benefit, and Overnight Pool recommendations from local `crew-state/*.json` and `runs.jsonl` (with deterministic defaults when sparse/corrupt), exposed `TicketEstimate` on ticket overview/detail/overnight responses plus `GET /api/tickets/estimates`, and surfaced compact Boss open-ticket effort pills (with unclipped dark tooltips) and a detail **Effort & Scheduling Advisor** bar with a 1-click idempotent `Move to Overnight` action.
- **Autonomous Security Audit ↔ Fix Feedback Loop (`TKT-0112`):** Added a bounded `SecurityAuditLoopManager` (`Audit → Fix → Re-Audit → Clean`) with atomic per-project persistence (`~/.local/share/nostromo-hq/security-loops/<project>.json`), restart recovery, stall detection (`stop_on_no_progress`), max-round caps (`1..5`), prompt Stop cancellation, deduplicated `standalone_runs` visibility in Overview Active Crews and Activity Timeline, API routes (`GET`/`POST /api/projects/{project}/security-audit/loop` and `POST .../loop/stop`), and a compact dual-surface **Security Harden Loop** control strip in both the Security Audit Report modal and Project Detail modal.

## [v0.2.0] — 2026-12-13

### Added
- **Project Design Studio Wizard (`TKT-0055`):** Added `/api/projects/{project}/design`, safe `.design/refs/` image upload/serve/delete, read-only `agy` UI Designer consultation (`/design/chat`), atomic `.design/BRAND.md` save/reset with optional `nostromo-tickets` restyle ticket creation (`/design/brand`), compact `design_mode`/`design_default_theme` summaries on workspace projects & project overviews, and a viewport-bounded 4-step Design Studio wizard accessible from `#ui-designer`, workspace cards, and the Project Overview modal.
- **Compact ManicTime-Style Overview Activity Timeline (`TKT-0072`)**: Added a compact zoomable/pannable horizontal **Activity Timeline** card directly below Active Crews on Overview (`GET /api/timeline`), merging `crew-timeline.jsonl`, live & historical `crew-state/*.json`, and `runs.jsonl` backfill into contiguous sweep-line System busy/idle spans and per-crew color-coded stage lanes, enriched with read-only `mtime_ns`-cached Cloud AI vs. Local compute splits (`transcript.jsonl`), reboot-safe `/proc/net/dev` RX/TX transfer deltas (`net-counters.jsonl`), scroll-preserving 15s polling, `<= 3`-line micro-tooltips, and click-to-jump to Boss tickets with clean desktop & mobile Back navigation.

### Changed
- **Holistic UI Visual Polish, Dual-Theme Contrast & Mobile Ergonomics (`TKT-0082`)**: Fixed Light-theme toggle switch visibility, expanded Dirty Files pill contrast, hover/chevron/spotlight dark-hex overrides, and semantic unified git diff coloring (`+`/`-`/`@@`); upgraded Markdown reading typography (`15px` body / `17.5px` large, `14px` tables, borderless calm inline code) with `30px`-aligned contextual `A+` controls; compacted Workspace Project cards, Design Studio Pragmatic previews, and Agent Report toolbars; normalized concentric radii (`12px` -> `8px` -> `6px` -> `4–5px`) and Active Crews sweeping labels; and enforced single-row mobile top controls, 1-column mobile Boss crews, `>= 34px` mobile touch targets, and Escape/Android Back handling across all modals.
- **Boss Dialogue & Full Timeline Viewport (`TKT-0054`)**: Bounded Boss ticket dialogue and Full Timeline threads inside a compact scrollable viewport (`clamp(280px, 46vh, 460px)`) with the reply composer docked directly below, auto-anchor on open/mode-switch/reply, strict scroll-position preservation during 15s live polls, centered `Earlier messages (N)` / `Show latest 5` visual-anchor preservation, floating `↓ Jump to latest` pill, and an `Expand` deep-reading modal with `Esc` / backdrop / `popstate` dismissal.
