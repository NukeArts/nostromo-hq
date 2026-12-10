"""Adversarial QA / GÖDEL Check regression tests for TKT-0030 Boss Telemetry KPIs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.telemetry import collect_telemetry
from nostromo_hq.config import DashboardSettings


def _make_settings(
    tmp_path: Path,
    records: list[dict[str, Any]] | None = None,
    raw_text: str | None = None,
) -> DashboardSettings:
    """Create isolated DashboardSettings backed by a temp runs.jsonl."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    telemetry_file = tmp_path / "runs.jsonl"
    if raw_text is not None:
        telemetry_file.write_text(raw_text, encoding="utf-8")
    elif records is None:
        telemetry_file.write_text("", encoding="utf-8")
    else:
        telemetry_file.write_text(
            "\n".join(json.dumps(r) for r in records) + "\n",
            encoding="utf-8",
        )
    workspace_dir = tmp_path / "workspace"
    workspace_dir.mkdir(exist_ok=True)
    return DashboardSettings(
        workspace_dir=workspace_dir,
        telemetry_file=telemetry_file,
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
    )


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime (PATH or Playwright bundled driver)."""
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        if root.exists():
            matches = sorted(root.rglob("playwright/driver/node"))
            for match in matches:
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    return None


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Exact Timestamp Boundaries, Tie-Breaking, Corrupt/Unreadable IO
# ---------------------------------------------------------------------------


def test_godel_exact_24h_boundaries_tie_breaking_and_corrupt_files(tmp_path: Path) -> None:
    """Verify inclusive [now-24h, now+5m] edges, tie-break append order, and IO failures."""
    now_utc = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    now_offset = now_utc.astimezone(timezone(timedelta(hours=2)))
    now_naive = datetime(2026, 12, 10, 12, 0, 0)

    records = [
        # Exactly now - 24h00m01s => EXCLUDED
        {
            "ts": "2026-12-09T11:59:59Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "fail",
            "notes": "1s too old",
        },
        # Exactly now - 24h00m00s => INCLUDED
        {
            "ts": "2026-12-09T12:00:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "fail",
            "notes": "exact 24h boundary",
        },
        # Exactly now + 5m00s => INCLUDED
        {
            "ts": "2026-12-10T12:05:00Z",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "exact +5m skew boundary",
        },
        # Exactly now + 5m01s => EXCLUDED
        {
            "ts": "2026-12-10T12:05:01Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "fail",
            "notes": "1s beyond +5m skew",
        },
    ]

    settings = _make_settings(tmp_path, records)
    res_utc = collect_telemetry(settings, now=now_utc)
    res_offset = collect_telemetry(settings, now=now_offset)
    res_naive = collect_telemetry(settings, now=now_naive)

    for res in (res_utc, res_offset, res_naive):
        assert res.runs_24h == 2
        assert res.fails_24h == 1

    # Same-timestamp tie-breaking: later file line wins as head run
    tie_records = [
        {
            "ts": "2026-12-10T11:00:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "fail",
            "notes": "earlier line fail",
        },
        {
            "ts": "2026-12-10T11:00:00Z",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "later line ok at identical ts",
        },
    ]
    tie_res = collect_telemetry(_make_settings(tmp_path / "tie", tie_records), now=now_utc)
    assert tie_res.clean_streak == 1
    assert tie_res.last_fail_ts == "2026-12-10T11:00:00Z"
    assert tie_res.last_fail_role == "qa"

    # Mixed malformed JSON + empty-ts failure preserves last_fail_ts="" and last_fail_role
    corrupt_dir = tmp_path / "corrupt"
    corrupt_dir.mkdir()
    raw_lines = "\n".join(
        [
            "{not valid json",
            '["json array not object"]',
            json.dumps(
                {
                    "ts": "",
                    "project": "nostromo-hq",
                    "role": "ui-grader",
                    "status": "fail",
                    "notes": "missing ts fail",
                }
            ),
            json.dumps(
                {
                    "ts": "2026-12-10T11:30:00Z",
                    "project": "nostromo-hq",
                    "role": "dev",
                    "status": "ok",
                    "notes": "TKT-0030 valid",
                }
            ),
        ]
    )
    corrupt_res = collect_telemetry(
        _make_settings(corrupt_dir, raw_text=raw_lines + "\n"), now=now_utc
    )
    assert corrupt_res.status == "degraded"
    assert corrupt_res.malformed_lines_count == 2
    assert corrupt_res.total_runs == 2
    assert corrupt_res.clean_streak == 1
    assert corrupt_res.fails_24h == 0
    assert corrupt_res.last_fail_ts == ""
    assert corrupt_res.last_fail_role == "ui-grader"

    # Unreadable UTF-8 file degrades safely with zeroed additive defaults
    bad_utf8 = tmp_path / "bad_utf8.jsonl"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x80")
    unreadable = collect_telemetry(DashboardSettings(telemetry_file=bad_utf8), now=now_utc)
    assert unreadable.status == "unavailable"
    assert unreadable.runs_24h == 0
    assert unreadable.avg_cycles is None
    assert unreadable.gate_pass_rate_percent is None
    assert unreadable.fails_24h == 0
    assert unreadable.clean_streak == 0
    assert unreadable.last_fail_ts is None
    assert unreadable.last_fail_role is None


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Asymmetric Gates, Non-Gate Isolation & Adversarial TKT Tokens
# ---------------------------------------------------------------------------


def test_godel_asymmetric_gates_non_gate_isolation_and_ticket_regex_boundaries(
    tmp_path: Path,
) -> None:
    """Verify single-gate activity, ui-designer/boss/dev isolation, and TKT regex edges."""
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)

    qa_only_dir = tmp_path / "qa_only"
    qa_only_dir.mkdir()
    qa_only_records = [
        # Dev notes with adversarial TKT boundaries
        {
            "ts": "2026-12-10T09:00:00Z",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "False positives ATKT-0099 and TKT-0099X must not match",
        },
        {
            "ts": "2026-12-10T09:10:00Z",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "🚀 feat/TKT-0030-branch unicode note (follows TKT-0029)",
        },
        {
            "ts": "2026-12-10T09:20:00Z",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "Fix `tkt-0030` cycle 2",
        },
        {
            "ts": "2026-12-10T09:30:00Z",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "TKT-0031: single cycle",
        },
        # Non-gate roles with pass/fail must NOT pollute QA/UI/Gate pass rates
        {
            "ts": "2026-12-10T09:40:00Z",
            "project": "nostromo-hq",
            "role": "ui-designer",
            "status": "fail",
            "notes": "Designer fail must not touch ui-grader gate",
        },
        {
            "ts": "2026-12-10T09:50:00Z",
            "project": "nostromo-hq",
            "role": "boss",
            "status": "pass",
            "notes": "Boss pass must not touch gates",
        },
        # Only QA has graded runs; UI Grader has 0 graded (only ok)
        {
            "ts": "2026-12-10T10:00:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "pass",
            "notes": "QA pass 1",
        },
        {
            "ts": "2026-12-10T10:10:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "pass",
            "notes": "QA pass 2",
        },
        {
            "ts": "2026-12-10T10:20:00Z",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "ok",
            "notes": "UI grader ok excluded from gate rate",
        },
    ]

    res = collect_telemetry(_make_settings(qa_only_dir, qa_only_records), now=now)
    # TKT-0030: 2 cycles, TKT-0031: 1 cycle => 1.5 (TKT-0029 secondary mention not double-counted;
    # ATKT-0099 and TKT-0099X ignored)
    assert res.avg_cycles == 1.5
    assert res.qa_pass_count == 2
    assert res.qa_fail_count == 0
    assert res.qa_pass_rate_percent == 100.0
    assert res.ui_pass_count == 0
    assert res.ui_fail_count == 0
    assert res.ui_pass_rate_percent is None
    assert res.gate_pass_count == 2
    assert res.gate_fail_count == 0
    assert res.gate_pass_rate_percent == 100.0
    # ui-designer fail still counts in pipeline friction
    assert res.fails_24h == 1
    assert res.last_fail_role == "ui-designer"
    assert res.clean_streak == 4


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: Multi-Filter + Limit=1 Invariance across /api/telemetry & /api/dashboard
# ---------------------------------------------------------------------------


def test_godel_multi_filter_and_dashboard_invariance(tmp_path: Path) -> None:
    """Verify all 15 additive KPI fields stay invariant under limit=1 + all 4 query filters."""
    now = datetime.now(UTC).replace(microsecond=0)
    records: list[dict[str, Any]] = []
    for i in range(70):
        ts = (
            (now - timedelta(hours=36) + timedelta(minutes=i * 30))
            .isoformat()
            .replace("+00:00", "Z")
        )
        project = "nostromo-hq" if i % 2 == 0 else "nostromo-tickets"
        crew = "Crew 1" if i % 3 == 0 else "Crew 2"
        role = ["dev", "qa", "ui-grader", "boss"][i % 4]
        status = "pass" if role in {"qa", "ui-grader"} else "ok"
        if i in {12, 58, 63}:
            status = "fail"
        records.append(
            {
                "ts": ts,
                "project": project,
                "role": role,
                "status": status,
                "crew": crew,
                "notes": f"TKT-{3000 + (i // 5)} step {i}",
            }
        )

    settings = _make_settings(tmp_path, records)
    app = create_app(settings)
    client = TestClient(app)

    baseline = client.get("/api/telemetry?limit=500").json()
    extreme_filter = client.get(
        "/api/telemetry?limit=1&project=nostromo-hq&role=dev&status=ok&crew=Crew%202"
    ).json()
    dashboard_filtered = client.get("/api/dashboard?limit=1&role=boss&status=fail").json()[
        "telemetry"
    ]

    assert baseline["total_runs"] == 70
    assert len(extreme_filter["runs"]) == 1
    assert extreme_filter["filtered_runs"] < baseline["total_runs"]

    additive_fields = (
        "runs_24h",
        "avg_cycles",
        "qa_pass_count",
        "qa_fail_count",
        "qa_pass_rate_percent",
        "ui_pass_count",
        "ui_fail_count",
        "ui_pass_rate_percent",
        "gate_pass_count",
        "gate_fail_count",
        "gate_pass_rate_percent",
        "fails_24h",
        "clean_streak",
        "last_fail_ts",
        "last_fail_role",
    )
    for field in additive_fields:
        assert extreme_filter[field] == baseline[field], f"telemetry filter drift on {field}"
        assert dashboard_filtered[field] == baseline[field], f"dashboard filter drift on {field}"


# ---------------------------------------------------------------------------
# GÖDEL Probes 4, 5 & 6: Partial DOM Null-Guards, Boss Reopen Sync & Race Safety,
# Asymmetric Gates, Empty-TS Fail, XSS Role Safety, Future Skew & Null Payload
# ---------------------------------------------------------------------------

_NODE_GODEL_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const appJsPath = process.argv[2];
const mode = process.argv[3];
const code = fs.readFileSync(appJsPath, "utf8");

function createClassList() {
  const set = new Set();
  return {
    add(...cls) { cls.forEach((c) => c && set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) { set.add(c); return true; }
      set.delete(c); return false;
    },
    contains(c) { return set.has(c); },
    toArray() { return Array.from(set); },
  };
}

function makeTextNode(text) {
  return { nodeType: 3, textContent: String(text ?? "") };
}

function makeNode(tag, id = "") {
  const attrs = Object.create(null);
  const listeners = Object.create(null);
  let ownText = "";
  const node = {
    nodeType: 1,
    tagName: String(tag || "div").toUpperCase(),
    id,
    className: "",
    classList: createClassList(),
    children: [],
    childNodes: [],
    value: "",
    disabled: false,
    hidden: false,
    checked: false,
    style: {},
    dataset: {},
    parentNode: null,
    get textContent() {
      if (this.childNodes.length === 0) return ownText;
      return this.childNodes.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      ownText = String(v ?? "");
      this.children = [];
      this.childNodes = [];
    },
    get firstChild() {
      return this.childNodes[0] || null;
    },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const moved = child.childNodes.slice();
        child.childNodes = [];
        child.children = [];
        for (const item of moved) this.appendChild(item);
        return child;
      }
      child.parentNode = this;
      this.childNodes.push(child);
      if (child.nodeType === 1) this.children.push(child);
      return child;
    },
    removeChild(child) {
      this.childNodes = this.childNodes.filter((c) => c !== child);
      this.children = this.children.filter((c) => c !== child);
      if (child) child.parentNode = null;
      return child;
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    removeAttribute(k) { delete attrs[k]; },
    addEventListener(type, fn) {
      if (!listeners[type]) listeners[type] = [];
      listeners[type].push(fn);
    },
    dispatchEvent(evt) {
      const list = listeners[evt.type] || [];
      for (const fn of list) fn(evt);
    },
    click() {
      this.dispatchEvent({ type: "click", preventDefault() {}, stopPropagation() {} });
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    getBoundingClientRect() {
      return { top: 0, left: 0, width: 100, height: 20, right: 100, bottom: 20 };
    },
  };
  return node;
}

const byId = Object.create(null);
function reg(id, tag = "div") {
  const n = makeNode(tag, id);
  byId[id] = n;
  return n;
}

const kpiIds = new Set([
  "kpi-card-shipped", "kpi-shipped-value", "kpi-shipped-sub",
  "kpi-card-velocity", "kpi-velocity-value", "kpi-velocity-sub",
  "kpi-card-gates", "kpi-gates-value", "kpi-gates-sub",
  "kpi-card-friction", "kpi-friction-value", "kpi-friction-sub",
]);

const allIds = [
  "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
  "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader", "boss-agent-core",
  "tab-status-overview", "tab-status-boss", "tab-status-ui-designer",
  "tab-status-dev", "tab-status-qa", "tab-status-ui-grader",
  "overview-active-crews", "overview-active-crews-badge", "overview-active-crews-notice",
  "overview-active-crews-grid",
  "boss-active-crews", "boss-tickets-panel", "boss-tickets-summary",
  "boss-tickets-status-badge", "boss-tickets-notice", "boss-tickets-status-bar",
  "boss-ticket-list", "boss-ticket-list-disclosure", "boss-mobile-detail-bar",
  "boss-mobile-back-btn", "boss-mobile-detail-ticket-key", "boss-dialogue-empty",
  "boss-dialogue-detail", "boss-ticket-key", "boss-ticket-project", "boss-ticket-type",
  "boss-ticket-status", "boss-ticket-title", "boss-ticket-branch-row",
  "boss-start-crew-btn", "boss-reopen-ticket-btn", "boss-crew-skip-ui",
  "boss-crew-meta", "boss-crew-status-badge", "boss-crew-stepper", "boss-crew-stepper-list",
  "boss-crew-friction", "boss-crew-friction-label", "boss-crew-friction-text",
  "boss-crew-friction-actions", "boss-crew-notice", "boss-crew-log-box",
  "boss-crew-log-details", "boss-crew-log-meta", "boss-crew-log-tail",
  "boss-ticket-description", "boss-ticket-description-actions",
  "boss-dialogue-mode-chat", "boss-dialogue-mode-all", "boss-dialogue-heading",
  "boss-dialogue-count", "boss-dialogue-disclosure-bar", "boss-dialogue-thread",
  "boss-dialogue-error", "boss-dialogue-form", "boss-dialogue-role",
  "boss-ask-reasoning-btn", "boss-dialogue-mode-write", "boss-dialogue-mode-preview",
  "boss-dialogue-input", "boss-dialogue-preview", "boss-dialogue-submit-btn",
  "boss-agent-details", "boss-agent-details-meta",
  "metrics-source", "metrics-status-badge", "metrics-notice", "metrics-body",
  "workspaces-summary", "workspaces-status-badge", "workspaces-notice", "workspaces-body",
  "telemetry-summary", "telemetry-status-badge", "telemetry-notice",
  ...Array.from(kpiIds),
  "filter-project", "filter-role", "filter-crew", "filter-status", "filter-reset-btn",
  "telemetry-table-body", "telemetry-disclosure-bar",
  "workloads-user", "workloads-status-badge", "workloads-notice",
  "count-pytest", "count-chromium", "count-podman", "workloads-list",
  "footer-git-commit", "footer-host-uptime", "nostromo-tooltip",
];

allIds.forEach((id) => {
  if (mode === "partial_dom" && kpiIds.has(id)) {
    return;
  }
  reg(id);
});
byId["refresh-interval"].value = "0";

const workloadsPanel = makeNode("section");
const documentStub = {
  body: makeNode("body"),
  getElementById(id) { return byId[id] || null; },
  createElement(tag) { return makeNode(tag); },
  createTextNode(t) { return makeTextNode(t); },
  createDocumentFragment() {
    const frag = makeNode("#fragment");
    frag.nodeType = 11;
    return frag;
  },
  querySelector(sel) {
    if (sel === ".panel-workloads") return workloadsPanel;
    return null;
  },
  querySelectorAll() { return []; },
  addEventListener() {},
};

let nextDashboardPayload = null;
let nextTelemetryPayload = null;
let nextTicketDetail = null;
let nextReopenResponse = null;
let nextTicketsOverviewResponse = null;
let pendingDashboardResolver = null;
let deferNextDashboard = false;

function baseDashboard(overrides = {}) {
  return {
    generated_at: "2026-12-10T12:00:00Z",
    git_commit: "4e929d1",
    metrics: {
      status: "ok", source: "host-pulse",
      cpu: null, memory: null, disk: null, cgroup: null, uptime_seconds: 120,
    },
    workspaces: {
      status: "ok", workspace_dir: "/tmp",
      total_projects: 0, dirty_projects: 0, projects: [],
    },
    workloads: {
      status: "ok", user: "agent",
      pytest_count: 0, chromium_count: 0, podman_count: 0,
      processes: [], containers: [],
    },
    agents: { status: "ok", agents: [] },
    crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: [] },
    tickets: {
      status: "ok",
      source: "http://127.0.0.1:8081",
      total: 4,
      by_status: { open: 1, in_progress: 1, in_review: 0, blocked: 0, done: 2 },
      projects: ["nostromo-hq"],
      tickets: [
        {
          id: 101, ticket_key: "TKT-0101", project: "nostromo-hq", type: "feature",
          title: "Recent Done Ticket", status: "done",
          created_at: "2026-12-10T08:00:00Z", updated_at: "2026-12-10T10:00:00Z",
        },
        {
          id: 102, ticket_key: "TKT-0102", project: "nostromo-hq", type: "feature",
          title: "SQLite Space TS Done", status: "done",
          created_at: "2026-12-10T08:00:00Z", updated_at: "2026-12-10 11:00:00",
        },
        {
          id: 103, ticket_key: "TKT-0103", project: "nostromo-hq", type: "feature",
          title: "In Progress", status: "in_progress",
          created_at: "2026-12-10T08:00:00Z", updated_at: "2026-12-10T11:00:00Z",
        },
        {
          id: 104, ticket_key: "TKT-0104", project: "nostromo-hq", type: "feature",
          title: "Open", status: "open",
          created_at: "2026-12-10T08:00:00Z", updated_at: "2026-12-10T11:00:00Z",
        },
      ],
    },
    telemetry: {
      status: "ok",
      telemetry_file: "/tmp/runs.jsonl",
      total_runs: 10,
      filtered_runs: 10,
      ok_count: 5,
      pass_count: 5,
      fail_count: 0,
      other_count: 0,
      pass_rate_percent: 100.0,
      success_rate_percent: 100.0,
      runs_24h: 10,
      avg_cycles: 2.0,
      qa_pass_count: 5,
      qa_fail_count: 0,
      qa_pass_rate_percent: 100.0,
      ui_pass_count: 0,
      ui_fail_count: 0,
      ui_pass_rate_percent: null,
      gate_pass_count: 5,
      gate_fail_count: 0,
      gate_pass_rate_percent: 100.0,
      fails_24h: 0,
      clean_streak: 10,
      last_fail_ts: null,
      last_fail_role: null,
      available_projects: ["nostromo-hq"],
      available_roles: ["dev", "qa"],
      available_crews: ["Crew 2"],
      available_statuses: ["ok", "pass"],
      runs: [],
    },
    ...overrides,
  };
}

function readKpis() {
  if (mode === "partial_dom") {
    return { summary: byId["telemetry-summary"].textContent };
  }
  return {
    shippedValue: byId["kpi-shipped-value"].textContent,
    shippedSub: byId["kpi-shipped-sub"].textContent,
    velocityValue: byId["kpi-velocity-value"].textContent,
    velocitySub: byId["kpi-velocity-sub"].textContent,
    gatesValue: byId["kpi-gates-value"].textContent,
    gatesSub: byId["kpi-gates-sub"].textContent,
    frictionValue: byId["kpi-friction-value"].textContent,
    frictionSub: byId["kpi-friction-sub"].textContent,
    frictionSubChildCount: byId["kpi-friction-sub"].children.length,
    frictionClasses: byId["kpi-card-friction"].classList.toArray().sort(),
  };
}

const sandbox = {
  console,
  document: documentStub,
  window: {
    location: { hash: "" },
    scrollY: 0,
    innerWidth: 1440,
    innerHeight: 900,
    setInterval() { return 1; },
    clearInterval() {},
    setTimeout() { return 1; },
    clearTimeout() {},
    addEventListener() {},
    scrollTo() {},
    matchMedia() { return { matches: false, addEventListener() {} }; },
    getSelection() { return null; },
  },
  URLSearchParams, Date, Math, Number, String, Array, Object,
  Set, Map, RegExp, Error, Promise, JSON,
  fetch: async (url, opts = {}) => {
    const method = opts.method || "GET";
    if (url.startsWith("/api/dashboard")) {
      if (deferNextDashboard) {
        deferNextDashboard = false;
        const payload = await new Promise((resolve) => { pendingDashboardResolver = resolve; });
        return { ok: true, status: 200, json: async () => payload };
      }
      return { ok: true, status: 200, json: async () => nextDashboardPayload };
    }
    if (url.startsWith("/api/telemetry")) {
      return { ok: true, status: 200, json: async () => nextTelemetryPayload };
    }
    if (url.startsWith("/api/tickets/") && method === "PATCH") {
      return { ok: true, status: 200, json: async () => nextReopenResponse };
    }
    if (url === "/api/tickets") {
      return { ok: true, status: 200, json: async () => nextTicketsOverviewResponse };
    }
    if (url.startsWith("/api/tickets/")) {
      return { ok: true, status: 200, json: async () => nextTicketDetail };
    }
    return { ok: false, status: 404, json: async () => ({ detail: "not found" }) };
  },
};
sandbox.globalThis = sandbox;
sandbox.self = sandbox;

async function flush() {
  for (let i = 0; i < 12; i += 1) {
    await Promise.resolve();
  }
}

(async () => {
  const out = {};

  if (mode === "partial_dom") {
    nextDashboardPayload = baseDashboard();
    vm.runInNewContext(code, sandbox);
    await flush();
    out.afterDashboardError = byId["global-error-banner"].textContent;
    out.summary = byId["telemetry-summary"].textContent;

    nextTelemetryPayload = { ...nextDashboardPayload.telemetry, filtered_runs: 0, runs: [] };
    byId["filter-role"].value = "qa";
    byId["filter-role"].dispatchEvent({ type: "change" });
    await flush();
    out.afterFilterError = byId["global-error-banner"].textContent;
    out.afterFilterSummary = byId["telemetry-summary"].textContent;
    console.log(JSON.stringify(out));
    return;
  }

  // Full adversarial edge-case suite
  nextDashboardPayload = baseDashboard();
  nextTicketDetail = {
    id: 101, ticket_key: "TKT-0101", project: "nostromo-hq", type: "feature",
    title: "Recent Done Ticket", description: "desc", status: "done",
    created_at: "2026-12-10T08:00:00Z", updated_at: "2026-12-10T10:00:00Z",
    context: [],
  };
  vm.runInNewContext(code, sandbox);
  await flush();
  out.asymmetricQaOnly = readKpis();
  out.initError = byId["global-error-banner"].textContent;

  // Select ticket 101 (first card in boss-ticket-list) so Reopen button binds to it
  const ticketCards = byId["boss-ticket-list"].children;
  ticketCards[0].click();
  await flush();

  // Start an in-flight stale dashboard poll BEFORE reopening ticket 101
  deferNextDashboard = true;
  byId["refresh-btn"].click();
  await flush();

  // Reopen TKT-0101 (done -> open) while dashboard poll is in flight
  nextReopenResponse = {
    ...nextTicketDetail,
    status: "open",
    updated_at: "2026-12-10T12:00:30Z",
  };
  nextTicketsOverviewResponse = {
    status: "ok",
    source: "http://127.0.0.1:8081",
    total: 4,
    by_status: { open: 2, in_progress: 1, in_review: 0, blocked: 0, done: 1 },
    projects: ["nostromo-hq"],
    tickets: baseDashboard().tickets.tickets.map((t) =>
      t.id === 101 ? { ...t, status: "open", updated_at: "2026-12-10T12:00:30Z" } : t
    ),
  };
  byId["boss-reopen-ticket-btn"].click();
  await flush();
  out.afterReopenImmediate = readKpis();

  // Now resolve the stale in-flight dashboard response (which still has done=2)
  // It MUST NOT overwrite the newer reopened state (done=1)!
  pendingDashboardResolver(baseDashboard());
  await flush();
  out.afterStalePollResolved = readKpis();

  // Reverse asymmetric gate (UI active 1/3, QA 0/0) + empty last_fail_ts + ui-designer role
  nextDashboardPayload = baseDashboard({
    telemetry: {
      ...baseDashboard().telemetry,
      qa_pass_count: 0,
      qa_fail_count: 0,
      qa_pass_rate_percent: null,
      ui_pass_count: 1,
      ui_fail_count: 2,
      ui_pass_rate_percent: 33.3,
      gate_pass_count: 1,
      gate_fail_count: 2,
      gate_pass_rate_percent: 33.3,
      fails_24h: 0,
      clean_streak: 4,
      last_fail_ts: "",
      last_fail_role: "ui-designer",
    },
  });
  byId["refresh-btn"].click();
  await flush();
  out.uiOnlyAndEmptyFailTs = readKpis();

  // XSS payload in last_fail_role + minor future skew (+2m => "just now")
  nextDashboardPayload = baseDashboard({
    telemetry: {
      ...baseDashboard().telemetry,
      fails_24h: 1,
      clean_streak: 0,
      last_fail_ts: "2026-12-10T12:02:00Z",
      last_fail_role: "<img src=x onerror=alert(1)>",
    },
  });
  byId["refresh-btn"].click();
  await flush();
  out.xssAndFutureSkew = readKpis();

  // Omitted / null tickets in dashboard response MUST clear stale counts (no stale retention)
  nextDashboardPayload = baseDashboard({ tickets: null });
  byId["refresh-btn"].click();
  await flush();
  out.nullTicketsCleared = readKpis();

  // Empty telemetry payload {} degrades without throw or NaN/undefined
  nextDashboardPayload = baseDashboard({ telemetry: {} });
  byId["refresh-btn"].click();
  await flush();
  out.emptyTelemetryObj = readKpis();
  out.finalError = byId["global-error-banner"].textContent;

  console.log(JSON.stringify(out));
})();
"""


def test_godel_partial_dom_null_guards(tmp_path: Path) -> None:
    """AC-5: Omitting all #kpi-* DOM elements must not throw TypeError on load or filter."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")

    app_js = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static" / "app.js"
    harness = tmp_path / "godel_partial.js"
    harness.write_text(_NODE_GODEL_HARNESS, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(harness), str(app_js), "partial_dom"],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    res = json.loads(proc.stdout.strip())
    assert res["afterDashboardError"] == ""
    assert res["afterFilterError"] == ""
    assert res["summary"] == "0 of 10 matching (10 total)"
    assert res["afterFilterSummary"] == "0 of 0 matching (10 total)"


def test_godel_reopen_sync_race_safety_asymmetric_gates_and_xss_safety(tmp_path: Path) -> None:
    """Verify Boss reopen KPI sync, stale poll race guard, asymmetric gates, XSS & null tickets."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")

    app_js = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static" / "app.js"
    harness = tmp_path / "godel_full.js"
    harness.write_text(_NODE_GODEL_HARNESS, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(harness), str(app_js), "full"],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    res = json.loads(proc.stdout.strip())
    assert res["initError"] == ""
    assert res["finalError"] == ""

    # 1. Cold load with QA-only active gate + SQLite space-separated UTC done timestamp
    qa_only = res["asymmetricQaOnly"]
    assert qa_only["shippedValue"] == "2 Done"
    assert qa_only["shippedSub"] == "1 open · 1 active · 0 blocked"
    assert qa_only["velocityValue"] == "2 shipped"
    assert qa_only["gatesValue"] == "100.0%"
    assert qa_only["gatesSub"] == "QA 100% (5/5) · UI — (0/0)"

    # 2. Boss Reopen Ticket immediately updates Card 1 (2->1 Done) & Card 2 (2->1 shipped)
    reopened = res["afterReopenImmediate"]
    assert reopened["shippedValue"] == "1 Done"
    assert reopened["shippedSub"] == "2 open · 1 active · 0 blocked"
    assert reopened["velocityValue"] == "1 shipped"

    # 3. Stale in-flight /api/dashboard response MUST NOT clobber newer reopened state
    after_stale = res["afterStalePollResolved"]
    assert after_stale["shippedValue"] == "1 Done"
    assert after_stale["velocityValue"] == "1 shipped"

    # 4. Reverse asymmetric gate (UI-only 1/3) + empty last_fail_ts + human UI Designer label
    ui_only = res["uiOnlyAndEmptyFailTs"]
    assert ui_only["gatesValue"] == "33.3%"
    assert ui_only["gatesSub"] == "QA — (0/0) · UI 33% (1/3)"
    assert ui_only["frictionValue"] == "Clean · 4 streak"
    assert ui_only["frictionSub"] == "Last fail: — (UI Designer)"
    assert "ui-designer" not in ui_only["frictionSub"]

    # 5. XSS payload in last_fail_role renders as plain text (0 child elements) + +2m skew
    xss = res["xssAndFutureSkew"]
    assert xss["frictionValue"] == "1 fail (24h)"
    assert xss["frictionClasses"] == ["is-friction-danger"]
    assert xss["frictionSub"].startswith("Last fail: just now (")
    assert xss["frictionSubChildCount"] == 0

    # 6. Null/omitted tickets clears stale counts cleanly
    null_tk = res["nullTicketsCleared"]
    assert null_tk["shippedValue"] == "—"
    assert null_tk["shippedSub"] == "Tickets unavailable"
    assert null_tk["velocityValue"] == "—"

    # 7. Empty telemetry {} degrades cleanly without NaN or undefined
    empty_t = res["emptyTelemetryObj"]
    assert empty_t["velocitySub"] == "0 agent steps · — avg cycles"
    assert empty_t["gatesValue"] == "—"
    assert empty_t["gatesSub"] == "QA — (0/0) · UI — (0/0)"
    assert empty_t["frictionValue"] == "Clean · 0 streak"
    assert empty_t["frictionSub"] == "No failures recorded"
    for val in empty_t.values():
        if isinstance(val, str):
            assert "NaN" not in val
            assert "undefined" not in val
