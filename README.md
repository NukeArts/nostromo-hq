# nostromo-hq

<!-- AUTO:VERSION --> **Current Version:** `v0.21.8` <!-- /AUTO:VERSION -->

Lightweight, read-only local operational dashboard for the `nostromo` host and agent ecosystem.

## Features

- **Active Crews & Activity Timeline** — live crew cards in Overview and Boss show the current stage, elapsed time, and full model and effort labels on desktop and mobile. The compact ManicTime-style zoomable/pannable horizontal Activity Timeline (`GET /api/timeline`) shows System busy/idle gaps, color-coded per-crew stage bars, Cloud AI vs. Local compute split (read-only cached `transcript.jsonl` parsing), non-loopback network RX/TX transfer (`/proc/net/dev`), micro-tooltips, and click-to-jump to tickets in the Boss tab. Selecting a range moves to the live edge immediately, and **Now** returns there after panning into history at any zoom level. Widening the viewport until the timeline fits also returns it to live.
- **Live Token Usage · Model × Effort & Usage & Quotas** — compact above-the-fold strip on Overview (`1h | 6h | 24h`) showing per-model and effort-level token burn, plus the full Usage & Quotas modal (from Quotas in the top bar, Active Crews, or clicking any model card) with provider headroom, per-crew consumption, and a filterable Per-Model × Effort breakdown.
- **Phone-Friendly Agent Specs (`/agent-specs`)** — standalone, read-only Markdown reader linked from the top-bar **Agent Specs** button (`GET /agent-specs`, `GET /api/info-guide/specs`, `GET /api/info-guide/specs/{spec_id}`) serving all 12 allowlisted live agent specifications (`~/.gemini/GEMINI.md` and `~/.gemini/workflows/*.md`) in factory order with 2-column mobile touch buttons, hash deep-linking (`#boss`, `#lab-test`, etc.), `A+`/`A−` reading size toggle, and Dark/Light theme sync.
- **Nostromo Guide & Live Info Sheets** — open from the top-bar **Guide** button (`GET /api/info-guide`, `GET /api/info-guide/sheets/{sheet_id}`) for six curated Quick TL;DR operational cards, printable A4 Architecture sheets (`nostromo-meta/.agent-board/screenshots/nostromo-sheet*`), and a searchable, category-filtered live Markdown reader covering the Playbook, Agent Role Workflows, and Workspace Project READMEs. On phones, scroll past the Architecture gallery to find the search controls and sheet list. Open any sheet and use **Back to sheets** or your browser’s Back action to return to the list.
- **Host & Cgroup Metrics** — live CPU, memory, root disk, and cgroup v2 limits via `host-pulse --format json`, plus a 7-day Health Metrics Historical Report modal (`GET /api/metrics/report`, `GET /api/metrics/history`, `GET /api/metrics/llm-correlation`, `GET /api/metrics/model-benchmark`). The **LLM Activity vs. Local Spikes** and **Active Models Timeline** charts use the same time buckets as the recorded host samples, followed by the **Model Performance Scorecard** comparing Gemini, OpenAI Codex, and Claude outcomes across `All`, `Dev`, `QA`, and `UI` roles. The LLM activity chart also shows recorded 5-hour and weekly remaining quota for Gemini, Codex, and Claude here and in **Usage & Quotas → Model Timeline & Benchmarks**. Quota readings are kept for 30 days, and gaps mark periods with no recorded readings. Codex points use the original observation time. On phones, the Health Report inspector prioritizes the timestamp, quota readings, and CPU, temperature, and RAM while a quota overlay is active. Switch to CPU or Temp to see the detailed host and model readings. The modal scrolls through both the charts and the period table.
- **Workspace Projects & External Libraries Inventory (SBOM)** — scans `~/workspace/*` for Git branch, clean/dirty state (with inline color-coded unified git diffs, Stash, and 2-step Discard), last commit, `.agent-board/` files, design mode badges (`Pragmatic · Dark`, `Pragmatic · Light`, or `Custom`), on-demand Security Audits (optional `cross_check` 3-model Gemini + Claude + Codex run with Adjudicator via the `3-Model` toggle) plus bounded autonomous **Security Harden Loops** (`/api/projects/{project}/security-audit/loop` and `/loop/stop`), on-demand **Refactor Audits** (`.agent-board/REFACTOR_AUDIT.md`) plus bounded autonomous **Refactor Until Clean** loops (`Audit → Fix → Re-Audit → Clean`) with a Dev ↔ QA style **WORKFLOW** node graph (`/api/projects/{project}/refactor-audit`, `/report`, `/fix`, `/loop`, `/loop/start`, `/loop/stop`), and a read-only polyglot **External Libraries & Supply-Chain Inventory** modal (`GET /api/dependencies`, `GET /api/dependencies/export?format=cyclonedx|csv`) covering PyPI, npm, Go, crates.io, Maven/Gradle, Containers, and HTML CDN references with cross-project version-drift detection and 1-click CycloneDX 1.5 JSON / RFC-4180 CSV SBOM downloads.
- **Project Design Studio Wizard & Fleet Re-Run UI/API** — viewport-bounded modal accessible from `#ui-designer`, every Workspace Project card, and the Project Overview modal to switch between Pragmatic Dark/Light defaults or author a custom `.design/BRAND.md` using 8 curated Anti-AI-Slop visual archetypes (with 4-swatch bars, typography pairing subtitles, and signature craft rules), tactile breakout knobs (`Boldness`, `Layout Rhythm`, `Surface Material`), a `Surprise Me` randomizer, an inline **Nano Banana Visual Concept** mockup generator with click-to-zoom lightbox and **Refine / Regenerate** loop (`POST /api/projects/{project}/design/generate-concept`), reference screenshots (`.design/refs/`), read-only Anti-AI-Slop Art Director chat consultation, live Brand Brief preview, optional restyle ticket creation (`/api/projects/{project}/design`, `/refs`, `/chat`, `/brand`), and a **Fleet Design Re-Run** modal (`Fleet Re-Run` in Design Studio footer and `Design Re-Run` in Workspace Projects header) backed by `GET /api/design/fleet-candidates` and `POST /api/design/fleet-rerun`.
- **Agent Telemetry & Run History** — parses `~/.agent-telemetry/runs.jsonl` with summary stats and interactive filtering.
- **Active Agent Workloads** — monitors live `pytest` and `chromium` processes plus rootless `podman ps` containers.
- **Concise Agent Reports & Boss Crew Logs** — inline excerpts avoid nested scroll traps; `Open Full Report` and `Full Log` open scroll-contained modals.
- **Per-Agent Progress Tabs (`Boss`, `UI-Designer`, `Dev`, `QA`, `UI-Grader`)** — top-level dashboard tabs showing each agent's status, telemetry run history, matching live workloads, `.agent-board/` document previews (`SPEC.md`, `DESIGN.md`, `DEV_HANDOFF.md`, `QA_REPORT.md`, `UI_GRADE.md`) with contextual `A+` / `A−` reading controls synced with `nostromo-tickets`, Pragmatic Dark/Light WCAG AA dual-theme parity, mobile-friendly (`>= 34px`) ergonomics, and the Boss ticket workspace with a compact bounded chat viewport, docked reply composer, history/jump-to-latest controls, expandable deep-reading modal, and a zero-network **Telemetry-Calibrated Effort & Scheduling Advisor** (`GET /api/tickets/estimates`, card effort pills with unclipped dark tooltips, and 1-click `Move to Overnight` Pool recommendations calibrated from local `crew-state` & `runs.jsonl`).

- **Uber Agent Drawer & Antigravity IDE Live Mirror** — collapsible right-hand chat drawer (with symmetrical mobile/touch **swipe-left** open with live drag-in preview and **swipe-right** / Android Back dismiss) and a segmented **`Uber Chat` | `IDE Live`** mode switcher (`GET /api/uber-agent/ide-live`, `POST /api/uber-agent/handoff-from-ide`) that tails the active Antigravity IDE `transcript.jsonl` (`<= 512 KiB` seek), shows live running status/tool traces every 3s while open, and provides a 1-click **`Continue in Uber Chat →`** handoff that snapshots recent visible IDE turns (`<= 12 KiB` UTF-8) into Uber Agent history and auto-prepends them once to the next `agy` turn. **New Chat** asks for confirmation even in an empty thread. **Attach Screenshot** opens the image picker. You can also paste images into the message field or drop image files onto the composer. Starting fresh keeps IDE Auto enabled for new turns and keeps previously synced messages cleared during a brief transcript outage.
- **Uber Agent Drawer & Chats Switcher** — collapsible right-hand chat drawer (with symmetrical mobile/touch **swipe-left** open with live drag-in preview and **swipe-right** / Android Back dismiss), multi-session persistence under `~/.local/share/nostromo-hq/uber-agent-sessions/` (`GET /api/uber-agent/sessions`, `POST /api/uber-agent/sessions/{session_id}/switch`, `DELETE /api/uber-agent/sessions/{session_id}`, `POST /api/uber-agent/ide-sync/select`), and an in-drawer **Chats** sheet for browsing, switching, and deleting saved Uber Chat threads or pinning/auto-following recent Antigravity IDE conversations. Press Back or Escape, or click outside the drawer, to dismiss the **Chats** sheet and return to the drawer. **New Chat** archives the current non-empty thread before starting fresh. **Attach Screenshot** opens the image picker. You can also paste images into the message field or drop image files onto the composer. Starting fresh keeps IDE Auto enabled for new turns and keeps previously synced messages cleared during a brief transcript outage.

### Overnight Quality Chains

Open the Overnight Pool hours control and turn on **Include Low Refactor & Security** to queue remaining LOW findings after Refactor, Security, and CVE checks pass. The setting is off by default and saves immediately. Each project can have one open LOW batch per audit type, and findings already tracked by open tickets are skipped. The existing Overnight Pool schedule controls when those tickets run.

`POST /api/autopilot/overnight` saves `queue_low_to_overnight_pool`. `POST /api/quality-chains/run-overnight` defaults to `target_severity: "medium"` and follows the saved setting. Send `target_severity: "low"` to opt in for a single overnight run.

## Running Locally

```bash
NOSTROMO_HQ_AUTH_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" uv run nostromo-hq
```

By default, the server binds to `http://127.0.0.1:8080` and requires `NOSTROMO_HQ_AUTH_TOKEN` (`>= 24` characters). For isolated loopback-only local development without proxy headers, you can explicitly opt into `NOSTROMO_HQ_ALLOW_INSECURE_BIND=1`.

### Configuration Options

| CLI Flag | Environment Variable | Default |
| --- | --- | --- |
| `--host` | `NOSTROMO_HQ_HOST` | `127.0.0.1` |
| `--port` | `NOSTROMO_HQ_PORT` | `8080` |
| `--ssl-certfile` | `NOSTROMO_HQ_SSL_CERTFILE` | unset (PEM TLS certificate file; must be paired with `--ssl-keyfile`) |
| `--ssl-keyfile` | `NOSTROMO_HQ_SSL_KEYFILE` | unset (PEM TLS private key file; must be paired with `--ssl-certfile`) |
| `--proxy-headers` | `NOSTROMO_HQ_PROXY_HEADERS` | `False` (opt-in Uvicorn `X-Forwarded-*` processing behind a trusted reverse proxy; disables `NOSTROMO_HQ_ALLOW_INSECURE_BIND`) |
| `--forwarded-allow-ips` | `NOSTROMO_HQ_FORWARDED_ALLOW_IPS` | unset (comma-separated trusted proxy IPs passed to Uvicorn) |
| — | `NOSTROMO_HQ_ENABLE_DOCS` | disabled |
| — | `NOSTROMO_HQ_HOST_PULSE_BIN` | auto (`PATH`, then `<workspace>/host-pulse/.venv/bin/host-pulse`) |
| — | `NOSTROMO_HQ_WORKSPACE_DIR` | `~/workspace` |
| — | `NOSTROMO_HQ_TRUSTED_GIT_WORKSPACES` | empty (optional comma-separated exact project directory names allowed to invoke `git`; when set, unenrolled workspaces return filesystem-only inventory and reject `/git/*` endpoints with `403`) |
| — | `NOSTROMO_HQ_TELEMETRY_FILE` | `~/.agent-telemetry/runs.jsonl` |
| — | `NOSTROMO_HQ_CREW_TIMELINE_FILE` | `~/.local/share/nostromo-hq/crew-timeline.jsonl` |
| — | `NOSTROMO_HQ_TRANSCRIPTS_DIR` | `~/.gemini/antigravity-cli/brain` |
| — | `NOSTROMO_HQ_IDE_BRAIN_DIR` | `~/.gemini/antigravity/brain` |
| — | `NOSTROMO_HQ_GEMINI_DIR` | `~/.gemini` |
| — | `NOSTROMO_HQ_PROC_NET_DEV_FILE` | `/proc/net/dev` |
| — | `NOSTROMO_HQ_NET_COUNTERS_FILE` | `~/.local/share/nostromo-hq/net-counters.jsonl` |
| — | `NOSTROMO_HQ_SECURITY_LOOPS_DIR` | `~/.local/share/nostromo-hq/security-loops` |
| — | `NOSTROMO_HQ_REFACTOR_LOOPS_DIR` | `~/.local/share/nostromo-hq/refactor-loops` |
| — | `NOSTROMO_HQ_WORKLOAD_USER` | current OS user |
| — | `NOSTROMO_HQ_ALLOWED_HOSTS` | empty (comma-separated extra allowed `Host` names, e.g. Tailscale `*.ts.net` MagicDNS; default mDNS is pinned to `<hostname>.local`) |
| — | `NOSTROMO_HQ_AUTH_TOKEN` | unset (required by default on all binds, including loopback and `--proxy-headers`, minimum `24` chars; empty/whitespace treated as unset) |
| — | `NOSTROMO_HQ_ALLOW_INSECURE_BIND` | `0` (dev-only override allowing tokenless loopback startup when `--proxy-headers` / `NOSTROMO_HQ_PROXY_HEADERS=1` is off, or plaintext HTTP on non-loopback binds with a strong token; logs a loud warning) |
| — | `NOSTROMO_HQ_UBER_AGENT_SESSIONS_DIR` | `~/.local/share/nostromo-hq/uber-agent-sessions` (override saved Uber Chat sessions directory) |
| — | `NOSTROMO_HQ_UBER_AGENT_SKIP_PERMISSIONS` | `0` (opt-in to pass `--dangerously-skip-permissions` to Uber Agent and Design Studio concept `agy` runs) |

Set `NOSTROMO_HQ_ENABLE_DOCS` to `1`, `true`, or `yes` before starting the server to
enable Swagger UI at `/api/docs` and the OpenAPI schema at `/openapi.json`. The setting
ignores case and surrounding whitespace. All other values leave both routes disabled.
Swagger UI loads its JavaScript and stylesheet from local vendored assets under `/static/vendor/swagger-ui/` (`swagger-ui-dist@5.36.0`) with zero external CDN origins.

Uber Agent keeps up to 200 image uploads and 100 MiB of upload data. When a new image
needs space, the server removes the oldest uploads first. Images removed this way are
no longer available from chat history.

### Authentication & Security

- Browser sign-in accepts Unicode access tokens through both the login form and JSON. Each login issues a fresh CSPRNG session cookie (`Max-Age=604800`, 7 days) stored server-side as a SHA-256 digest bound to the active auth token (bounded to 256 concurrent sessions). Signing out via `DELETE /api/auth/session` revokes the session server-side, rotating `NOSTROMO_HQ_AUTH_TOKEN` invalidates prior sessions, and raw-token cookies are rejected.
- **Bearer & Session Cookie Auth:** Set `NOSTROMO_HQ_AUTH_TOKEN` (see `.env.example` and `deploy/systemd/nostromo-hq.service` using `NOSTROMO_HQ_AUTH_TOKEN=__REPLACE_ME__`) to protect all HQ routes in the HTTP middleware. Requests authenticate with either `Authorization: Bearer <token>` (case-insensitive scheme) or the `nostromo_hq_session` `HttpOnly; SameSite=Strict` cookie (also `Secure` over HTTPS). Token comparison uses constant-time `hmac.compare_digest` over UTF-8 bytes, and tokens are never logged or echoed.
- **Session Endpoints & Public Routes:** `POST /api/auth/session` (JSON `{"token": "..."}` returning `204`/`401`, or form submission from the minimal `GET /login` page) sets the session cookie; `DELETE /api/auth/session` clears it. `/api/health`, `/favicon.ico`, `/static/*`, `GET /login`, and `POST`/`DELETE /api/auth/session` remain reachable without credentials; invalid `Host` headers (`421`) and cross-origin mutations (`403`) are still rejected first.
- **Mandatory Auth Token Guard, Loopback Local-Dev Override, Placeholder Rejection & TLS Enforcement:** Starting `nostromo-hq` on **any** bind address (including loopback `127.0.0.1`, `::1`, `localhost`, and `--proxy-headers` reverse-proxy mode) requires a non-placeholder `NOSTROMO_HQ_AUTH_TOKEN` of at least `24` characters; otherwise startup fails closed (`SystemExit(2)`). Tokenless startup is permitted only with `NOSTROMO_HQ_ALLOW_INSECURE_BIND=1` on a loopback host **without** `--proxy-headers` / `NOSTROMO_HQ_PROXY_HEADERS=1` (which logs a `SECURITY WARNING`); non-loopback binds and reverse-proxy mode always require a valid `>= 24`-character token even if `NOSTROMO_HQ_ALLOW_INSECURE_BIND=1` is set. Known placeholder tokens (`__REPLACE_ME__`, `changeme`, `replace_me`, `your-token-here`) are always rejected at startup (`SystemExit(2)`) regardless of bind host, TLS, or `NOSTROMO_HQ_ALLOW_INSECURE_BIND`. The shipped `deploy/systemd/nostromo-hq.service` uses a mandatory `EnvironmentFile=%h/.config/nostromo/hq.env` so the service fails closed if the secrets file is missing. Non-loopback binds over plaintext HTTP without TLS (`--ssl-certfile`/`--ssl-keyfile`) also exit non-zero (`SystemExit(2)`) unless `NOSTROMO_HQ_ALLOW_INSECURE_BIND=1` is explicitly set (which logs a `SECURITY WARNING`); bind to loopback behind an HTTPS reverse proxy (e.g. `tailscale serve`, Caddy, or Nginx) or pass native TLS flags for non-loopback listeners. HTTPS detection for `Secure` session cookies relies strictly on ASGI `request.url.scheme` (ignoring raw client-supplied `X-Forwarded-Proto` headers unless Uvicorn's `--proxy-headers` and `--forwarded-allow-ips` are explicitly enabled).
- **Auth Failure Rate Limiting:** Failed authentication attempts are tracked in bounded per-client-IP sliding windows (`10` failures per `60s`, capped at `1024` tracked IPs, ignoring spoofable `X-Forwarded-For` headers unless `--proxy-headers --forwarded-allow-ips=127.0.0.1` is enabled behind a proxy that overwrites client-supplied `X-Forwarded-For`). `POST /api/auth/session` uses its own dedicated rate-limiter bucket isolated from protected-route Bearer/stale-cookie failures, valid `nostromo_hq_session` cookies (without an `Authorization` header) bypass IP rate-limit lockouts, and bare credential-less requests return `401` without incrementing the failure counter. Exceeding the limit returns `429 Too Many Requests` with `Retry-After` and `Cache-Control: no-store`, and failed attempts are logged with client IP, path, and status without ever logging tokens.
- **Workspace Git Trust Boundary & Hardened Execution:** Before executing `git` in any workspace (`collect_workspaces`, `collect_project_overview`, `get_project_git_diff`, `run_project_git_action`, and `_run_git`), HQ validates `.git` metadata to reject symlinked `.git` entries, `.git` pointer files (`gitdir: ...`) or `.git/commondir` entries resolving outside the project root or via symlinks, symlinked `.git/config` / `config.worktree`, and non-operator-owned or world-writable Git metadata. Every workspace `git` invocation prepends `-c core.fsmonitor=false -c core.hooksPath=/dev/null -c core.pager=cat -c diff.external=`, and `git diff` adds `--no-ext-diff --no-textconv`. Operators can additionally set `NOSTROMO_HQ_TRUSTED_GIT_WORKSPACES` (comma-separated exact directory names) to restrict Git execution to explicitly enrolled projects while keeping unenrolled workspaces on filesystem-only inventory.
- **Uber Agent & Design Concept Permissions Opt-In:** `agy` is invoked without `--dangerously-skip-permissions` by default (including Uber Agent and Design Studio visual concept generation). Set `NOSTROMO_HQ_UBER_AGENT_SKIP_PERMISSIONS=1` only in trusted environments where unattended tool execution is desired.
- **Local Companion Workflows:** Outbound HQ collectors (`host-pulse`, `nostromo-tickets`, crew runner subprocesses) are unaffected when `NOSTROMO_HQ_AUTH_TOKEN` is enabled. Any local script or skill calling HQ endpoints over loopback (for example `/sync-uber` hitting `/api/uber-agent/handoff-to-ide`) must send `Authorization: Bearer $NOSTROMO_HQ_AUTH_TOKEN` once a token is configured.

## Development

Uber Agent prompt and CLI argument assembly and streamed event handling live in
`collectors/uber_agent_stream.py`. The chat manager owns session state and the subprocess
lifecycle. The frontend CSS bundle loads the Uber Agent drawer styles immediately before
the composer and attachment styles.

```bash
uv run ruff check
uv run ruff format --check
uv run pytest
```

For browser acceptance testing, install Playwright's Chromium and make sure Chromium
can measure real text. On Debian, the `fonts-dejavu-core` and `fonts-dejavu-mono`
packages provide suitable fonts. On a minimal Linux runner without system Fontconfig
configuration, place the DejaVu Sans and DejaVu Sans Mono fonts in
`${XDG_DATA_HOME:-$HOME/.local/share}/fonts` to use the test launcher's fallback.

```bash
uv run --with playwright playwright install chromium
uv run --with playwright pytest -rs tests/test_qa_mobile_crew_slot_tkt0308.py
```
