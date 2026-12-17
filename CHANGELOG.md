# Changelog

All notable changes to `nostromo-hq` are documented in this file.

## [Unreleased]

## [v0.21.9] — 2026-12-17

### Fixed
- **Enforce Workspace Git Trust & Hardening in Quality Chain and Project Archive (`TKT-0382`):** Moved the shared hardened Git runner (`run_hardened_git`) into `src/nostromo_hq/collectors/_git_trust.py` (re-exported as `_run_git` in `workspaces.py`), and updated `read_git_head()` (`_quality_chain_state.py` / `quality_chain.py`) and `_read_git_meta()` (`project_archive.py`) to gate every Git call on `has_git_entry`, `is_trusted_git_workspace`, `validate_git_dir`, and `GIT_HARDENING_FLAGS`/`GIT_CEILING_DIRECTORIES`/`GIT_DIR`/`GIT_WORK_TREE` confinement, returning `None` / `(None, None, None)` without invoking `git` on untrusted, symlinked, or escaping repositories.

## [v0.21.8] — 2026-12-16

### Fixed
- **Harden Workspace Git Inventory and Diff Against Untrusted `.git` Config (`TKT-0371`):** Added `src/nostromo_hq/collectors/_git_trust.py` and `DashboardSettings.trusted_git_workspaces` (`NOSTROMO_HQ_TRUSTED_GIT_WORKSPACES`) to validate `.git` entries before every workspace Git invocation—rejecting symlinked `.git`, external/symlinked/whitespace-ambiguous `gitdir:` and `commondir` pointers, nested workspace symlink aliases, symlinked `.git/config`, and non-operator-owned or world-writable Git metadata—returning filesystem-only inventory for untrusted/unenrolled repos (`400`/`403` on `/git/*` endpoints), pinning `GIT_CEILING_DIRECTORIES`/`GIT_DIR`/`GIT_WORK_TREE`, and hardening `_run_git` (`-c core.fsmonitor=false -c core.hooksPath=/dev/null -c core.pager=cat -c diff.external=`) and `get_project_git_diff` (`--no-ext-diff --no-textconv`).

## [v0.21.7] — 2026-12-16

### Fixed
- **Prevent Pre-Auth Lockout DoS Against Valid Sessions (`TKT-0372`):** Fast-pathed valid `nostromo_hq_session` cookies (without an `Authorization` header) ahead of IP rate-limiting in `_no_stale_static_cache` (`src/nostromo_hq/app.py`), returned `401` without rate-limit counting on bare credential-less requests, isolated `POST /api/auth/session` (`src/nostromo_hq/auth_routes.py`) onto a dedicated `app.state.session_login_rate_limiter`, and documented `--proxy-headers --forwarded-allow-ips=127.0.0.1` (with the `X-Forwarded-For` overwrite warning) in `deploy/systemd/nostromo-hq.service` and `.env.example`.

## [v0.21.6] — 2026-12-16

### Fixed
- **Bound Request Body Sizes on Typed JSON Endpoints (`TKT-0374`):** Added `BoundedAPIRoute` (`src/nostromo_hq/routes/http_utils.py`) wired into `create_app()` (`src/nostromo_hq/app.py`) to enforce a `64 KiB` default `max_body_size` on all API routes, an explicit `1 MiB` ceiling (`MAX_LARGE_JSON_BODY_BYTES`) on chat/design/dialogue JSON routes, and preserved custom streaming body handlers on `POST /api/auth/session` (8 KiB + `Cache-Control: no-store`) and image upload routes (`/api/uber-agent/upload`, `/api/projects/{project_name}/design/refs`), preventing unbounded `Request.body()` buffering on oversized or chunked JSON requests.

## [v0.21.5] — 2026-12-16

### Fixed
- **Vendor Pinned Swagger UI Assets & Remove Mutable CDN Load (`TKT-0373`):** Vendored `swagger-ui-dist@5.36.0` (`swagger-ui-bundle.js` and `swagger-ui.css`) under `src/nostromo_hq/static/vendor/swagger-ui/` served via `/static/vendor/swagger-ui/...` and tightened `/api/docs` CSP in `src/nostromo_hq/app.py` to `script-src 'self' 'sha256-...'` and `style-src 'self'` with zero external CDN origins.

## [v0.21.4] — 2026-12-16

### Fixed
- **Harden Active Uber Agent Chat State & Upload File Permissions (`TKT-0375`):** Hardened `_atomic_write_bytes()` in `src/nostromo_hq/collectors/uber_agent_io.py` to reject symlinks on `path` and `path.parent`, enforce `0o700` parent directory permissions and `0o600` file permissions via `os.open(..., os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)` + `os.chmod()` regardless of process umask, and added `UMask=0077` under `[Service]` in `deploy/systemd/nostromo-hq.service`.

## [v0.21.3] — 2026-12-16

### Fixed
- **Confine Design Concept Brain Path Allowlist (`TKT-0369`):** Tightened `_read_validated_concept_bytes()` in `src/nostromo_hq/collectors/design_studio_concept.py` to default `allowed_roots` strictly to `(staging_dir,)`, confining any `image-generator` fallback under `_ALLOWED_BRAIN_ROOT` exclusively to a non-symlinked single-segment `conversation_id` / `session_id` extracted from the top-level `agy` JSON envelope with `st_mtime >= started_epoch`, blocking cross-conversation brain image disclosure and stale artifact reads.

## [v0.21.2] — 2026-12-16

### Fixed
- **Gate `--dangerously-skip-permissions` in Design Studio Concept Generator (`TKT-0367`):** Removed unconditional `--dangerously-skip-permissions` from `_AGY_CONCEPT_FLAGS` in `src/nostromo_hq/collectors/design_studio_concept.py` and gated the flag in `generate_design_concept()` on `settings.uber_agent_skip_permissions` (default `False`), with regression coverage across both collector and HTTP route invocations.

## [v0.21.1] — 2026-12-16

### Fixed
- **Close Authentication Rate-Limiter Bypass on Protected Endpoints (`TKT-0368`):** Moved `is_authorized_request()` inside `AuthRateLimiter.check_attempt()` in `_no_stale_static_cache` (`src/nostromo_hq/app.py`) so rate-limited client IPs receive `429 Too Many Requests` (with `Retry-After` and standard security/cache headers) without running credential verification, eliminating the brute-force token verification oracle while preserving normal authenticated traffic and per-IP isolation.

### Changed
- **Deduplicate Inline Backtick-Span Lexer (`TKT-0364`):** Extracted shared `forEachInlineBacktickSpan(text, { onPlain, onCode })` in `src/nostromo_hq/static/js/note-text-parsing.js` and `buildJumpOrFallbackNode(codeText, rawSpan, opts, fallbackFn)` in `src/nostromo_hq/static/js/verdict-format.js`, rewriting `buildInteractiveJumpFragment`, `renderRunNoteTokens`, `renderStructuredInlineTokens`, and `renderBossFrictionTokens` as flat compositions with zero behavior or DOM changes.

## [v0.21.0] — 2026-12-16

### Added
- **Design Studio Phase 3 — Fleet Design Re-Run UI (`TKT-0338`):** Added modular `design-fleet-rerun.js` / `design-fleet-rerun.css` assets and a scroll-locked **Fleet Design Re-Run** modal accessible from both the Design Studio footer (`Fleet Re-Run`, carrying active archetype, boldness, theme, breakout axes, and custom `BRAND.md`) and the Workspace Projects panel header (`Design Re-Run`), with smart UI-repo pre-selection, disabled CLI/backend & protected control-plane rows, `Run Now via Autopilot` / `Queue in Overnight Pool` dispatch switching, and inline per-project results with clickable `TKT-XXXX` links.

## [v0.20.0] — 2026-12-16

### Added
- **Design Studio Phase 4 — Nano Banana Visual Concept Mockup Generator (`TKT-0343`):** Added `POST /api/projects/{project}/design/generate-concept` (`src/nostromo_hq/collectors/design_studio_concept.py`) with `asyncio.Semaphore(1)` serialization, 180s timeout with process-group cleanup, symlink/traversal rejection, and PNG/JPEG/WebP magic-byte + size validation saving into `<project>/.design/refs/`. Added the progressive **Visual Concept** composer, non-blocking loading skeleton with live `tabular-nums` elapsed timer, click-to-zoom lightbox preview, synced `.design/refs/` strip with 1-click delete, and **Refine / Regenerate** loop (`design-studio-concept.js` / `design-studio-concept.css`), and fixed `clearNode` usage in `#board-screenshot-lightbox`.

## [v0.19.9] — 2026-12-16

### Fixed
- **Require Auth Token on Loopback & Reverse-Proxy Binds (`TKT-0359`):** Tightened `enforce_bind_security()` in `src/nostromo_hq/app.py` to require a non-placeholder `NOSTROMO_HQ_AUTH_TOKEN` (`>= 24` chars) on all binds by default—including loopback and `--proxy-headers` mode—restricting `NOSTROMO_HQ_ALLOW_INSECURE_BIND=1` strictly to loopback-only local development without proxy headers, and changed `deploy/systemd/nostromo-hq.service` to a mandatory `EnvironmentFile=%h/.config/nostromo/hq.env`.

## [v0.19.8] — 2026-12-16

### Fixed
- **Fail Closed on Non-Loopback Plaintext HTTP (`TKT-0360`):** Hardened `enforce_bind_security()` in `src/nostromo_hq/app.py` to log an `ERROR` and exit with code `2` when binding to a non-loopback host without native TLS (`--ssl-certfile` and `--ssl-keyfile`), while preserving loopback-only HTTP startup and the explicit `NOSTROMO_HQ_ALLOW_INSECURE_BIND=1` dev-only override (with a `SECURITY WARNING`).

## [v0.19.7] — 2026-12-16

### Fixed
- **Restore CVE Queries & SBOM PURLs for Tag-and-Digest Container Pins (`TKT-0362`):** Added strict `oci_tag_from_digest_pin()` validation scoped exclusively to `ecosystem == "containers"` in `dependencies_parsers.py`, normalized container tag-and-digest pins to their tag in `cve_osv.py` `clean_query_version()`, and threaded `ecosystem` into `is_concrete_version()` across `build_purl()`, `dependencies.py`, and `cve_watchdog.py` so `tag@sha256:...` pins restore OSV lookups, versioned `pkg:oci/...` SBOM PURLs, and drift tracking while keeping URL/credential rejection intact everywhere else.

## [v0.19.6] — 2026-12-16

### Fixed
- **Atomic Login Throttling & Authenticated Session Preservation (`TKT-0361`):** Switched `AuthRateLimiter` to `threading.RLock()` and added atomic `check_attempt()` so concurrent `POST /api/auth/session` requests cannot exceed `max_failures` before `429` throttling engages, and moved `is_authorized_request()` ahead of rate limiting on protected routes so valid session cookies and Bearer tokens are not locked out by unauthenticated failures from the same IP/proxy bucket.

## [v0.19.5] — 2026-12-16

### Added
- **Auth Rate Limiting & Minimum Token Entropy (`TKT-0351`):** Enforced a 24-character minimum length for `NOSTROMO_HQ_AUTH_TOKEN` on non-loopback binds (unless `NOSTROMO_HQ_ALLOW_INSECURE_BIND=1` is set), added a bounded thread-safe per-IP sliding-window `AuthRateLimiter` (`10` failures / `60s` -> `429 Too Many Requests` with `Retry-After` and `Cache-Control: no-store`) shared across `POST /api/auth/session` and the Bearer/cookie auth middleware, and added secret-safe warning logs on failed auth attempts.

## [v0.19.4] — 2026-12-16

### Fixed
- **Plaintext HTTP Non-Loopback Warning, TLS/Proxy CLI Options & Untrusted `X-Forwarded-Proto` Removal (`TKT-0352`):** Stopped trusting raw client-supplied `X-Forwarded-Proto` headers in `is_https_request()` (relying strictly on ASGI `request.url.scheme`), added optional `--ssl-certfile`/`--ssl-keyfile` (paired validation) and `--proxy-headers`/`--forwarded-allow-ips` CLI/env options wired into Uvicorn (defaulting `proxy_headers=False`), and added a non-loopback plaintext HTTP startup warning in `enforce_bind_security()`.

## [v0.19.3] — 2026-12-16

### Fixed
- **Bounded Request Body Read on `POST /api/auth/session` (`TKT-0350`):** Enforced the 8 KiB (`_MAX_AUTH_BODY_BYTES`) limit before buffering via early `Content-Length` rejection and bounded `request.stream()` chunk accumulation in `src/nostromo_hq/auth_routes.py`, preventing unauthenticated memory exhaustion while preserving `413 Content Too Large` + `Cache-Control: no-store`, `400`, `401`, `204`, and `303` session behavior.

## [v0.19.2] — 2026-12-16

### Fixed
- **Per-Login Expiring, Revocable Session Cookies (`TKT-0349`):** Replaced static HMAC session cookies and the legacy raw-token cookie fallback with per-login CSPRNG session IDs stored as SHA-256 digests in a thread-safe, bounded (256-entry) server-side store with a 7-day monotonic TTL (`Max-Age=604800`), server-side revocation on `DELETE /api/auth/session`, and automatic invalidation on `NOSTROMO_HQ_AUTH_TOKEN` rotation.

## [v0.19.1] — 2026-12-16

### Fixed
- **Reject Placeholder Auth Tokens (`TKT-0353`):** Commented out `NOSTROMO_HQ_AUTH_TOKEN` in `.env.example`, added `is_placeholder_token()` in `src/nostromo_hq/security.py`, and rejected known sample/placeholder tokens (`__REPLACE_ME__`, `changeme`, `replace_me`, `your-token-here`) with `SystemExit(2)` in `enforce_bind_security()` and `create_app()` regardless of bind host or `NOSTROMO_HQ_ALLOW_INSECURE_BIND`.

## [v0.19.0] — 2026-12-16

### Added
- **Design Studio Phase 2 — 8 Curated Anti-AI-Slop Archetypes, Breakout Knobs & Surprise Me (`TKT-0337`):** Replaced the 6 generic Design Studio presets with 8 curated Anti-AI-Slop archetypes (4-swatch bars, typography pairing subtitles, signature craft rules, and custom hover tooltips) in a responsive 4×2 desktop / 2×4 mobile grid, added a `Surprise Me` randomizer and `Boldness`, `Layout Rhythm`, and `Surface Material` segmented breakout knobs in modular `design-studio-breakout.js` / `design-studio-breakout.css` assets, and wired all selections end-to-end into `POST /api/projects/{project}/design/chat`, Step 3/4 live `BRAND.md` previews, and `PUT /api/projects/{project}/design/brand`.

### Changed
- **LLM Chart Builder Decomposition (`TKT-0344`):** Extracted shared segmented-switch, plot geometry, stacked-bar SVG, right-axis/thermal-guard, crosshair, and model-chip helpers into `src/nostromo_hq/static/js/metrics-report-llm-helpers.js`, reducing `_buildLlmActivityChartCard` and `_buildLlmModelsTimelineCard` in `metrics-report-llm.js` (`773L -> 534L`) to concise composition functions with zero behavior or DOM changes.

## [v0.18.0] — 2026-12-16

### Added
- **Live Token Usage · Model × Effort Strip & Quotas Breakdown (`TKT-0339`):** Added `(base_model, effort)` attribution for Gemini, Claude, and OpenAI Codex (with `crew-timeline.jsonl` fallback and a 30s thread-safe TTL cache), `"1h"` window support on `GET /api/usage-quotas`, a compact above-the-fold **Live Token Usage · Model × Effort** strip on HQ Overview (`1h | 6h | 24h`, hover-intent tooltips, click-through to Usage & Quotas), and a full-width **Per-Model × Effort** table with `Effort` badges and `All | Low | Med | High` filtering inside Usage & Quotas.

## [v0.17.0] — 2026-12-16

### Added
- **Design Studio Phase 1 — Anti-AI-Slop Art Director, Breakout Axes & Fleet Re-Run API (`TKT-0336`):** Extended `.design/BRAND.md` frontmatter and Design Studio request/response models with structured breakout axes (`archetype`, `boldness`, `composition`, `shape_language`, `depth_and_shadow`, `surface_material`, `typography_voice`, plus backwards-compatible `layout_rhythm`), upgraded the Design Studio chat prompt with Anti-AI-Slop Art Director rules and self-hosted `.woff2` font guidance, and added `GET /api/design/fleet-candidates` and `POST /api/design/fleet-rerun` for workspace UI-eligibility scanning and deduplicated restyle ticket queueing.

## [v0.16.0] — 2026-12-16

### Added
- **Live LLM + Effort on Boss Workflow Nodes & Boss View Declutter (`TKT-0340`):** Passed through per-role `active_role_runtimes` and per-stage `engine`/`model`/`effort` metadata in `models/agents.py` and `collectors/crew.py`, surfaced compact provider-colored `model · effort` labels directly inside active and completed Boss Workflow SVG nodes (including parallel `QA` + `UI` nodes) with full `engine · model · effort` hover tooltips, collapsed running crew controls into a compact live header strip, hid `Effort & Scheduling Advisor` on `in_progress`/`in_review`/`done` tickets, suppressed the duplicate yellow `Fix Cycle N` banner when the Workflow graph is visible (`Cycle N/M` in header), and stripped raw git branch lines from left ticket list cards in favor of a compact live LLM chip (`<= 3` metadata badges per card).
- Added recorded 5-hour and weekly quota overlays with exact readings and visible gaps in both LLM activity reports (TKT-0326).

### Changed
- **Unified Modal Overlay Registry (`TKT-0333`):** Consolidated duplicated modal open-state, scroll-lock, `popstate`, `Escape`, and `r`-shortcut guards across `modal-scroll-lock.js`, `theme-and-lightbox.js`, and `navigation-and-refresh.js` into a single `getRegisteredModalOverlays()` registry, fixing live `r`-shortcut drift while Overview Inspect or Report modals are open.
- **Frontend Function Decomposition (`TKT-0334`):** Decomposed six oversized frontend orchestration/render functions (`buildWorkspaceDirtyPanel`, `setActiveTab`, `renderAuditLoopsMeta`, `renderCveStatusBar`, `selectBossTicket`, and `renderUberSessionsList`) into focused domain helpers and split `audit-loops-meta-render.js` for modularity headroom.

### Fixed
- Prevented duplicate Codex history points from refreshes, kept recorded quotas visible after host chart resampling, and fit quota readings in the phone Health Report inspector (TKT-0326).
- **Dirty Workspace Panel Collapse After Stash/Discard (`TKT-0334`):** Fixed `workspace-dirty-panel.js` to clear `state.workspaceDirtyExpanded[safeProject]` (instead of stale `state.expandedDirtyProjects`) after Stash or Discard succeeds.

## [v0.15.0] — 2026-12-15

### Added
- **Top-Bar Nostromo Guide & Live Info Sheets (`TKT-0321`):** Added a top-bar **Guide** button (`#header-info-guide-btn`) opening the **Nostromo Guide** modal with **Quick TL;DR** cards and a searchable **Info Sheets** viewer (printable A4 Architecture sheets + live allowlisted Playbook, Role Workflow, and Workspace README Markdown reader) backed by read-only `/api/info-guide` endpoints.

### Fixed
- Made every Info Sheet reachable on phones, preserved reader scroll when an older request finishes, hid empty Architecture galleries, and fixed browser history when closing from a mobile sheet (TKT-0321).

## [v0.14.0] — 2026-12-15

### Added
- **Dedicated Phone-Friendly Agent Specs Page (`TKT-0322`):** Added a standalone `/agent-specs` page, top-bar **Agent Specs** button, and read-only allowlisted `/api/info-guide/specs` API serving all 12 live agent specifications (`GEMINI.md` + 11 `workflows/*.md` files) in factory order with 2-column mobile touch buttons, hash deep-linking, DOM-only Markdown rendering, `A+`/`A−` reading size toggle, and Dark/Light theme sync.

## [v0.13.3] — 2026-12-15

### Added
- **Auto-Link Bare `http(s)` URLs in Uber Chat & Markdown Views (`TKT-0320`):** Added `consumeBareUrl()` and shared `buildExternalMarkdownAnchor()` in `markdown.js` to autolink bare `http://` and `https://` URLs as `<a class="md-link" target="_blank" rel="noopener noreferrer">` validated through `classifyMarkdownLinkUrl()`, preserving balanced parens/brackets, trimming trailing sentence punctuation, and skipping inline/fenced code, nested links, and unsafe schemes.

## [v0.13.2] — 2026-12-15

### Removed

- Removed the Capture Current Screen camera button from Uber Chat. Attach screenshots through the image picker, by pasting, or by dropping image files onto the composer (TKT-0319).

## [v0.13.1] — 2026-12-15

### Changed
- **Static Asset & Crew Parsing Cleanup (`TKT-0313`):** Removed dead legacy static asset hashing symbols from `app.py` and replaced fragile `sys.modules` back-references in `static_assets.py` and `crew_parsing.py` with direct hashing and explicit limit injection.
- **Collector Error Consolidation (`TKT-0314`):** Added shared `CollectorError` base class across collector domain exceptions, registered a unified FastAPI exception handler to remove repetitive route `HTTPException` translation boilerplate, and narrowed broad `except Exception` handlers in quality chain, audit routes, and Uber Agent stop cleanup.

### Fixed

- The mobile Activity Timeline opens each range at the live edge. Now returns to that edge at every zoom level and clears the history highlight (TKT-0315).
- The Activity Timeline returns to live when resizing removes horizontal overflow. Range selection moves to live immediately, including when the request fails (TKT-0315).

## [v0.13.0] — 2026-12-15

### Added
- **Uber Chat Session List & Switcher (`TKT-0304`):** Added persistent Uber Chat archives and a responsive in-drawer Chats sheet for browsing, switching, and deleting sessions, plus selecting or auto-following Antigravity IDE conversations.

### Fixed
- Hardened chat deletion and switching around storage failures and active turns; cleared stale IDE links and enabled Chats sheet Back dismissal (TKT-0304).


### Added
- **Uber Chat Session List & Switcher (`TKT-0304`):** Added multi-session persistence under `~/.local/share/nostromo-hq/uber-agent-sessions/` (`collectors/uber_sessions.py`, atomic `0600` JSON writes, strict ID validation, symlink/corrupt/oversized guards, and automatic archival on **New Chat**), REST endpoints (`GET /api/uber-agent/sessions`, `POST /api/uber-agent/sessions/{session_id}/switch`, `DELETE /api/uber-agent/sessions/{session_id}`, and `POST /api/uber-agent/ide-sync/select` with pin isolation against competing IDE notify hooks), and a responsive in-drawer **Chats** sheet (`uber-agent-sessions.js`, `uber-agent-sessions.css`) for browsing, switching, deleting Uber Chats, and pinning or auto-following Antigravity IDE conversations on mobile (`390px`) and desktop.

### Fixed
- Fixed Uber Chat deletion when storage writes fail, validated switch destinations before interrupting replies, cleared stale IDE links, and made Back and outside clicks dismiss the Chats sheet (TKT-0304).

## [v0.12.3] — 2026-12-15

### Fixed
- **Security Hardening Batch (`TKT-0291`):** Hardened `project_archive.py` against symlinked roots/entries and protected-project aliases (`L01-775e415c`), replaced whole-file reads before truncation with bounded prefix/EOF-tail reads via `_file_io.py` across audit, design studio, board artifact, and crew log collectors (`L02-4d3cefb6`), switched CVE/overnight persistence to unique temp files with atomic `os.replace`, guarded `overnight_pool._write_raw_config` with a reentrant lock, added `max_length` bounds on ticket dialogue and CVE list Pydantic request models (`L03-0dc7f049`), and added `SafeHttpsRedirectHandler` to reject unsafe/non-public 3xx redirects by default in `cve_http.py` and `cve_watch.py` (`L04-cd508a7b`).

## [v0.12.2] — 2026-12-15

### Fixed
- Active Crew Slot cards in Overview and Boss show complete model names and effort labels. Footers wrap when the card grid is narrow, keeping runtime, stage, and elapsed time visible on phones and tablets (TKT-0308).
- Crew Slot browser checks find user-installed fonts on minimal Linux runners and report missing glyphs as a test failure (TKT-0308).

## [v0.12.1] — 2026-12-15

### Fixed
- Fixed browser sign-in with Unicode access tokens, including Japanese text (TKT-0309).
- **Opt-In Control-Plane Auth, Non-Loopback Bind Guard & Gated `agy` Skip-Permissions (`TKT-0309`):** Added constant-time `Authorization: Bearer` / `nostromo_hq_session` `HttpOnly; SameSite=Strict` cookie authentication (`NOSTROMO_HQ_AUTH_TOKEN`) enforced in the HTTP middleware across all non-exempt HQ routes (with `POST`/`DELETE /api/auth/session` and minimal `GET /login` form in `auth_routes.py`), refused startup on non-loopback bind hosts without a token unless `NOSTROMO_HQ_ALLOW_INSECURE_BIND` is set, gated `--dangerously-skip-permissions` in `build_argv` behind `NOSTROMO_HQ_UBER_AGENT_SKIP_PERMISSIONS`, documented configuration in `README.md`, `.env.example`, and `deploy/systemd/nostromo-hq.service`, and added regression coverage in `tests/test_security_auth.py`.

## [v0.12.0] — 2026-12-15

### Added
- **Health History Report Per-Model Performance Scorecard (`TKT-0307`):** Added `GET /api/metrics/model-benchmark?window=<15m|1h|6h|24h|7d>&role=<all|dev|qa|ui>` (`collectors/metrics_model_benchmark.py`) comparing Gemini, OpenAI Codex, and Claude models on stage success %, first-pass % (excluding `DEV-C2`/`DEV-C3` bounces), median duration, token efficiency (with non-double-counted transcript/Codex fallback attribution), and host CPU/thermal footprint, plus a responsive desktop table / mobile card scorecard with `All | Dev | QA | UI` role filter and honest `Top Performer` (`n >= 3`) / `Low sample` (`n < 3`) badges inside the Health History Report modal (`metrics-report-benchmark.js`, `metrics-report-benchmark.css`).

## [v0.11.0] — 2026-12-15

### Added
- **1-Tap Capture Current Screen in Uber Chat Composer (`TKT-0305`):** Added a camera icon button (`#uber-agent-capture-btn`) beside Attach Screenshot in the Uber Chat composer backed by a self-hosted, CSP-safe SVG-`foreignObject` + `<canvas>` rasterizer (`uber-agent-screen-capture.js`) that captures the live visible viewport behind the drawer (preserving `<canvas>` charts, Dark/Light theme tokens, and scroll offset while excluding the drawer/tooltips and stripping XML-illegal control characters), uploads PNGs via `POST /api/uber-agent/upload`, and prevents double-taps with an in-place spinner and draft-preserving error banner.

## [v0.10.1] — 2026-12-15

### Fixed
- **Bounded Concurrent `agy` Subprocess Spawning in Design Studio Chat (`TKT-0312`):** Enforced a global concurrency limit (`MAX_CONCURRENT_DESIGN_CHATS = 2`) via `_DESIGN_CHAT_SEMAPHORE` in `src/nostromo_hq/collectors/design_studio_chat.py` (`run_design_chat`), failing fast with HTTP `429 Too Many Requests` when saturated while guaranteeing slot release on completion, timeout, error, or cancellation; added deterministic regression tests in `tests/test_design_studio_chat_concurrency.py`.

## [v0.10.0] — 2026-12-15

### Added
- **Health History Report Correlated LLM Usage & Active Models Graphs (`TKT-0306`):** Added `GET /api/metrics/llm-correlation?window=<15m|1h|6h|24h|7d>` (`collectors/metrics_llm_correlation.py`) aligning stat-cached Gemini, OpenAI Codex, and Claude token/turn events onto the exact bucket grid of `MetricsHistoryStore.query(window)`, plus two synchronized SVG graphs (**LLM Activity vs. Local Spikes** with `Tokens / Turns` and `CPU % / Temp °C` toggles, and **Active Models Timeline** with top-5 + `Other` rollup and summary chips) inside the Health History Report modal with a shared fixed-height `0px`-CLS hover inspector (`metrics-report-llm.js`, `metrics-report-llm.css`).

### Fixed
- Correlated LLM activity now follows the host sample bucket boundaries, rapid window changes keep the latest selection visible, and the Health History Report table scrolls with the modal (`TKT-0306`).

## [v0.9.2] — 2026-12-15

### Fixed

- Bound Uber Agent image storage to 200 files and 100 MiB, evicting the oldest uploads as needed (`TKT-0310`).

## [v0.9.1] — 2026-12-15

### Fixed
- **Bounded Gzip Decompression in Tickets Proxy (`TKT-0311`):** Replaced unbounded `gzip.decompress(raw)` in `src/nostromo_hq/collectors/tickets.py` (`_request_json`) with streaming `gzip.GzipFile(fileobj=io.BytesIO(raw)).read(MAX_TICKETS_RESPONSE_BYTES + 1)` and `(OSError, EOFError, zlib.error)` handling so compressed payloads expanding past the 10 MiB cap are rejected without materializing full decompression bombs; added deterministic regression tests in `tests/test_tickets_gzip_limit.py`.

## [v0.9.0] — 2026-12-15

### Added

- Added an Overnight Pool setting to batch LOW Refactor and Security findings after higher-priority checks pass (TKT-0298).

## [v0.8.7] — 2026-12-15

### Fixed
- Always confirm New Chat, discard delayed state updates after reset, and retain the IDE chat history boundary during brief transcript outages. The mobile IDE toggle is at least 36 px wide (TKT-0303).
- **Mobile Uber Chat New Chat (`+`) & Attach Screenshot Controls (`TKT-0303`):** Kept header `+` tappable during active turns with a context-aware inline confirmation (`"Start fresh chat?"` / `"Stop active turn & start fresh chat?"`) backed by `POST /api/uber-agent/reset?force=true`, preserved the active IDE transcript watermark on `UberAgentManager.reset()` so `IDE · Auto` stops backfilling cleared history while still syncing future IDE turns, replaced the duplicate `+` attach icon with a distinct image-frame SVG inside a native `<label for="uber-agent-file-input">` (`accept="image/*,.png,.jpg,.jpeg,.webp"`) that stays enabled while drafting, and added mobile safe-area header spacing with `>= 36px` tap targets.

### Changed
- **Unified Modal Overlay Lifecycle, Scroll-Lock Selector & Focus-Trap Helpers (`TKT-0299`):** Consolidated `MODAL_BACKDROP_SELECTOR` (including `.report-modal-backdrop`), fallback lock checks (`state.overviewInspectModalOpen`, `reportModalUi.open`), `trapModalTabFocus`, `pushModalHistoryEntry`, and `popModalHistoryEntry` in `modal-scroll-lock.js`, routing Report, Overview Inspect, and Boss Dialogue modals through `handleSpaPopstate` so global `popstate` listeners drop from 5 to 2 with consistent Tab-focus trapping and coordinated `ignoringOverlayPopstate` handling.
- Deduplicated 11 inline `swapChildren` fallback closures across 10 frontend modules to call the shared `replaceNodeChildren` helper in `dom-utils.js` directly (`TKT-0300`).
- **Decomposed Five High-Complexity Frontend Functions (`TKT-0301`):** Split `bindUberAgentSwipeOpenGesture` (`uber-agent-swipe-open.js`), `resolveOverviewTelemetryMetrics` (`telemetry-kpis.js`), `renderInlineMarkdown` (`markdown.js`), `renderBossEffortAdvisor` (`ticket-estimator.js`), and `renderArchivedProjectsList` (`project-modal.js`) into focused top-level helpers without changing UI or API behavior.

## [v0.8.6] — 2026-12-14

### Fixed

- Aligned mobile Overview controls and Standalone cards, added top-bar access to Quotas, and kept timeline labels and process counts readable (TKT-0276).

## [v0.8.5] — 2026-12-14

### Changed
- **Overview Active Work First (`TKT-0271`):** Running crews and standalone quality chains now render above collapsed idle slots (one compact muted summary line instead of tall dashed idle cards), Standalone badge and Overview tab counts deduplicate quality chains and their inner audit loops, and running-crew card bottom rows stay on one line on mobile.

## [v0.8.4] — 2026-12-14

### Fixed
- `ide_live_status` no longer drops to idle between a completed tool step and the next reply (`TKT-0274`).

### Changed
- **Removed inner vertical scroll traps on Agent artifact previews and the Boss crew log (`TKT-0266`):** previews now show a ~18-line / 1,600-character excerpt with a fade over the last lines and a "Showing N of M lines" note and an `Open Full Report` button; the crew log shows the latest 12 lines with a `Full Log` button (now in the log body, not the disclosure header); both open a scroll-contained modal (Esc/backdrop/Close, focus trap, Back-button aware). New `report-modal.js` / `report-modal.css`.

### Added
- **3-Model Security Cross-Check (`TKT-0270`):** optional `cross_check` boolean on Security Audit, Security Harden Loop and Quality Chain start requests forwards `--cross-check` to `nostromo-security-audit` (Round 1 only for loops/chains); persisted in status payloads (legacy state loads as `false`); new `3-Model` toggle beside `Report only` in the Project Overview security row. Moved audit report parsing into `collectors/_audit_parse.py`.

## [v0.8.3] — 2026-12-14

### Fixed
- **Pinned Host Allowlist to Local mDNS & Gated `testserver` to Pytest (`TKT-0268`):** Removed wildcard `*.local` and `*.ts.net` suffix matching from `src/nostromo_hq/security.py`, pinning default mDNS acceptance strictly to `<_LOCAL_HOSTNAME>.local` (without empty-hostname or `.local.local` edge cases), requiring explicit `NOSTROMO_HQ_ALLOWED_HOSTS` entries for `.ts.net` MagicDNS hostnames, and gating `"testserver"` dynamically at call time on `PYTEST_CURRENT_TEST` so production rejects `Host: testserver` with `421` while preserving `TestClient` tests; updated existing security/Tailscale tests and added regression coverage in `tests/test_security_host_allowlist_tkt0268.py`.

## [v0.8.2] — 2026-12-14

### Fixed
- Disabled Swagger UI and OpenAPI by default and restricted Swagger asset permissions to the opt-in documentation page (`TKT-0269`).

### Changed
- **Deduplicated Uber Chat Transcript Sync & UTF-8 Packing Logic (`TKT-0262`):** Extracted `merge_transcript_turns_into_state`, `pack_turn_blocks_utf8`, and `_normalize_for_dedupe` into `src/nostromo_hq/collectors/uber_sync_common.py`; refactored `sync_ide_transcript_into_state` (133L -> 73L with `_mark_ide_unavailable` and `_reconcile_ide_session_metadata`), `sync_cli_transcript_into_state` (87L -> 55L), `_format_ide_delta_context`, and `_pack_handoff_turns` to share a single source of truth; added deterministic unit tests in `tests/test_uber_sync_common.py`.
- Refactored crew stages, active crew and telemetry rendering, Libraries controls, mobile back navigation, and ticket reopening into focused frontend helpers (TKT-0263).
- Moved Uber Agent prompt and stream handling into a focused module and consolidated composer styles in one stylesheet (`TKT-0261`).

## [v0.8.1] — 2026-12-14

### Fixed
- **Project & Ticket Click Navigation Inside Libraries / Dependencies Modal (`TKT-0250`):** Turned project references (By Project headers, expanded package detail table, and CVE advisory cards) and created drift/CVE ticket badges (`TKT-xxxx ↗`, including multi-ticket drift results) into semantic, keyboard-focusable navigation buttons; split By Project group headers into sibling accordion-toggle and `Open Project ↗` buttons with zero nested click-bubbling; added `skipHistoryBack` + `replaceState` cleanup to `closeDependenciesModal` and `closeProjectOverviewModal` so modal-to-modal and modal-to-ticket jumps never fire stray `window.history.back()` / `popstate` snap-backs and keep scroll-lock accurate; added regression tests in `tests/test_dependencies_navigation_tkt0250.py`.

## [v0.8.0] — 2026-12-14

### Added
- **Safe Start / Stop / Restart controls for Local Services (`TKT-0251`):** New `POST /api/services/{service_name}/{action}` (allowlisted to discovered `systemd --user` units; `nostromo-hq` cannot be stopped and restarts with `--no-block`; `nostromo-tickets` Stop needs inline confirmation) plus per-row Start/Run/Restart/Stop buttons, busy states, and an inline error banner in the panel.

## [v0.7.6] — 2026-12-14

### Changed
- **Eliminated Remaining `_make_settings` Wrappers, Extended Shared Fake-DOM Harness & Split All `>= 1,400`-Line Test Monoliths (`TKT-0249`):** Extended `tests._test_helpers.make_settings(...)` with opt-in workspace/project/crew-state/telemetry/crew-bin setup and migrated all 32 remaining local `_make_settings` / `_make_settings_from_lines` helpers across `tests/` (32 -> 0); extracted lightweight `createEl`, `createClassList`, and `createSimpleDoc` stubs into `tests/_fake_dom_elements.js` (re-exported by `tests/_fake_dom.js`) and migrated 11 inline fake-DOM VM test suites plus `tests/_research_dispatch_vm_harness.js` (`_boss_mock_dom.js`); split all 12 `>= 1,400`-line test monoliths cleanly along backend vs frontend/VM/Playwright boundaries (12 -> 0 files `>= 1,400` lines; `>= 1,000`-line files 50 -> 36; every new module `<= 800` lines), and added anti-regression guardrails in `tests/test_shared_test_helpers.py`.

## [v0.7.5] — 2026-12-14

### Changed
- **Decomposed Remaining Frontend God Functions & Flattened Nesting (`TKT-0247`):** Split the 16 remaining multi-hundred-line frontend builders, renderers, and factory closures into cohesive module-level helpers without changing runtime behavior or DOM contracts — `audit-modal-shared.js` (`_renderFindingCard`, `_buildFindingCardActions`, `_buildFindingCardMeta`, `_renderAuditModalBody`, `_dispatchAuditFix`, `_bindAuditModalEvents`), `audit-loop-shared.js` (`formatPhaseBadge`, `formatTrend`, `_renderAuditLoopContainer`, `_toggleAuditLoop`, `_bindAuditLoopEvents`), `agent-view/{artifacts,history,scaffold}.js` & `agent-view.js` (`buildArtifactSelectorBar`, `buildArtifactPreviewBody`, `buildArtifactScreenshotsDisclosure`, `buildAgentHistoryTable`, `buildAgentWorkloadScaffold`, `buildAgentSummaryMetrics`), `audit-loops-meta-svg.js` (`indexRoundHistory`, `buildConvergenceRoundCard`, `buildActiveLoopFooter`), `draggable-modals.js` (`attachModalDragBehavior`, `attachModalResizeBehavior`), `cpu-sparkline.js` (`buildMetricsReportChartCard`), `activity-timeline.js` (`renderTimelineAxisTicks`, `renderTimelineLaneRow`), `boss-tickets.js` (`buildBossTicketCard`), `workspaces.js` (`buildWorkspaceCard`), plus `design-studio-events.js`, `boss-crew-friction.js`, `boss-workflow-svg.js`, and `boss-crew-controls.js`, backed by structural and syntax regression tests in `tests/test_frontend_god_functions_tkt0247.py`.
- **Decomposed Remaining Backend Pipeline Functions & Flattened Deep Nesting (`TKT-0248`):** Extracted private phase helpers and frozen context dataclasses across dependency/lockfile parsers (`dependencies_parsers.py`, `dependencies.py`), timeline & transcript readers (`timeline_sources.py`, `usage_quotas_transcripts.py`, `design_studio_chat.py`), telemetry/resource collectors (`workloads.py`, `metrics_history.py`, `uber_handoff.py`, `agents.py`), ticket/loop pipelines (`DriftTicketContext` in `cve_watchdog.py`, `StageSynthesisContext` in `crew_history.py`, `FixTicketBatchSpec` in `_audit_base.py`, `_LoopStageRunSpec` in `quality_chain.py`), and FastAPI route registrars (`routes/dependencies.py`, `routes/workspaces.py`, `routes/tickets.py`), keeping all modified modules `<= 800` lines and preserving every public signature, backed by `tests/test_tkt0248_backend_refactor.py`.
- **Re-homed Residual Misaligned JS Domain Boundaries (`TKT-0246`):** Moved 2,889+ lines of stranded frontend logic out of 8 mismatched JS modules into focused domain files with zero runtime behavior change — `boss-crew-helpers.js` (from `agents.js`), `workloads-buffer.js` (from `telemetry.js`), `containers.js` + `local-services.js` (from `workloads.js`), `markdown-parser.js` + `agent-elapsed.js` (from `containers.js` and `markdown.js`), `activity-timeline-helpers.js` (from `uber-agent-drawer.js`), `formatters-and-footer.js` (from `dialogue-parser.js`), and `project-modal-states.js` (from `workspace-dirty-panel.js`) — updated `JS_BUNDLE_ORDER` (81 entries), and added regression guardrails in `tests/test_tkt0246_js_domain_boundaries.py`.
- **Decomposed Frontend God Functions & Flattened Nesting (`TKT-0204`):** Split the six largest frontend UI coordinators into focused domain helpers without changing runtime behavior or DOM contracts — `project-modal.js` (`renderProjectModalData` <= 80 lines, brace depth <= 3 via service/Git/tickets/crew/downloads/archive helpers), `boss-workflow-graph.js` (`bucketWorkflowContextEntries`, `mergeLiveRunStageHistory`, `computeWorkflowNodeStatuses`, `computeWorkflowBounceEdges`), `metrics-report.js` (`buildCpuMetricCard`, `buildMemoryMetricCard`, `buildDiskMetricCard`, `buildAgentBudgetCard`, `buildThermalMetricCard`, `buildHostMetaStrip`), `boss-ticket-detail.js` (`renderBossTicketHeaderActions`, `renderBossTicketDescription`, `renderBossTicketDialogueSection`), `event-bindings.js` (`bindTabAndHeaderEvents`, `bindBossDialogueEvents`, `bindBossFilterEvents`, `bindMetricsWindowEvents`, `bindModalCloseEvents`), and `uber-agent-drawer.js` (`handleUberAgentPopstate`, `bindUberComposerEvents`, `bindUberPopstateAndSwipeEvents`), backed by structural and Node runtime regression tests.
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
