# nostromo-hq

Lightweight, read-only local operational dashboard for the `nostromo` host and agent ecosystem.

## Features

- **Host & Cgroup Metrics** — live CPU, memory, root disk, and cgroup v2 limits via `host-pulse --format json`.
- **Workspace Projects** — scans `~/workspace/*` for Git branch, clean/dirty state, last commit, `.agent-board/` files, and design mode badges (`Pragmatic · Dark`, `Pragmatic · Light`, or `Custom`).
- **Project Design Studio Wizard** — viewport-bounded modal accessible from `#ui-designer`, every Workspace Project card, and the Project Overview modal to switch between Pragmatic Dark/Light defaults or author a custom `.design/BRAND.md` with reference screenshots (`.design/refs/`), read-only UI Designer chat consultation, live Brand Brief preview, and optional restyle ticket creation (`/api/projects/{project}/design`, `/refs`, `/chat`, `/brand`).
- **Agent Telemetry & Run History** — parses `~/.agent-telemetry/runs.jsonl` with summary stats and interactive filtering.
- **Active Agent Workloads** — monitors live `pytest` and `chromium` processes plus rootless `podman ps` containers.
- **Per-Agent Progress Tabs (`Boss`, `UI-Designer`, `Dev`, `QA`, `UI-Grader`)** — top-level dashboard tabs showing each agent's status, telemetry run history, matching live workloads, and read-only `.agent-board/` document previews (`SPEC.md`, `DESIGN.md`, `DEV_HANDOFF.md`, `QA_REPORT.md`, `UI_GRADE.md`).

## Running Locally

```bash
uv run nostromo-hq
```

By default, the server binds to `http://127.0.0.1:8080`.

### Configuration Options

| CLI Flag | Environment Variable | Default |
| --- | --- | --- |
| `--host` | `NOSTROMO_HQ_HOST` | `127.0.0.1` |
| `--port` | `NOSTROMO_HQ_PORT` | `8080` |
| — | `NOSTROMO_HQ_HOST_PULSE_BIN` | auto (`PATH`, then `<workspace>/host-pulse/.venv/bin/host-pulse`) |
| — | `NOSTROMO_HQ_WORKSPACE_DIR` | `~/workspace` |
| — | `NOSTROMO_HQ_TELEMETRY_FILE` | `~/.agent-telemetry/runs.jsonl` |
| — | `NOSTROMO_HQ_WORKLOAD_USER` | current OS user |

## Development

```bash
uv run ruff check
uv run ruff format --check
uv run pytest
```
