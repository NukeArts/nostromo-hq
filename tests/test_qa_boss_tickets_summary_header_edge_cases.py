"""QA GÖDEL Check adversarial regression tests for TKT-0033 (Boss Tickets Summary Header)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import tickets as tickets_collector
from nostromo_hq.config import DashboardSettings

_DEV_TEST_PATH = Path(__file__).resolve().with_name("test_boss_tickets_summary_header.py")
_DEV_SPEC = importlib.util.spec_from_file_location("_tkt0033_dev_tests", _DEV_TEST_PATH)
assert _DEV_SPEC is not None and _DEV_SPEC.loader is not None
_DEV_MOD = importlib.util.module_from_spec(_DEV_SPEC)
_DEV_SPEC.loader.exec_module(_DEV_MOD)

STYLES_CSS_PATH: Path = _DEV_MOD.STYLES_CSS_PATH
_assert_summary_invariants = _DEV_MOD._assert_summary_invariants
_run_node_harness = _DEV_MOD._run_node_harness


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            tickets_api_url="http://127.0.0.1:8081",
            allow_insecure_bind=True,
        )
    )
    return TestClient(app)


def test_qa_godel_async_race_stale_poll_and_failed_sync_resilience() -> None:
    """GÖDEL Probe 1: Out-of-order /api/dashboard & /api/tickets races and sync failures."""
    result = _run_node_harness(
        r"""
let pendingDashboardResolvers = [];
let pendingTicketsResolvers = [];
let ticketsMode = "hold";

const ticket1 = {
  id: 1,
  ticket_key: "TKT-0001",
  project: "nostromo-hq",
  type: "bug",
  title: "Sole blocked ticket",
  description: "Blocked",
  status: "blocked",
  branch: "fix/tkt-1",
  commit_hash: null,
  created_at: "2026-12-10T01:00:00Z",
  updated_at: "2026-12-10T02:00:00Z",
  context: [],
};
const ticket2 = {
  id: 2,
  ticket_key: "TKT-0002",
  project: "nostromo-hq",
  type: "feature",
  title: "In review ticket",
  description: "In review",
  status: "in_review",
  branch: "feat/tkt-2",
  commit_hash: null,
  created_at: "2026-12-10T01:05:00Z",
  updated_at: "2026-12-10T02:05:00Z",
  context: [],
};
const ticket3 = {
  id: 3,
  ticket_key: "TKT-0003",
  project: "nostromo-hq",
  type: "feature",
  title: "Done ticket",
  description: "Done",
  status: "done",
  branch: "feat/tkt-3",
  commit_hash: "abc1234",
  created_at: "2026-12-10T01:10:00Z",
  updated_at: "2026-12-10T02:10:00Z",
  context: [],
};

const initialTickets = {
  status: "ok",
  error: null,
  source: "test",
  total: 3,
  by_status: { open: 0, in_progress: 0, in_review: 1, blocked: 1, done: 1 },
  projects: ["nostromo-hq"],
  tickets: [{ ...ticket1 }, { ...ticket2 }, { ...ticket3 }],
};

// Build a custom runtime with controllable /api/dashboard and /api/tickets resolution order.
const rt = createRuntime({
  initialTicketsPayload: initialTickets,
  initialTicketDetails: { 1: { ...ticket1 }, 2: { ...ticket2 }, 3: { ...ticket3 } },
  ticketsFetchHandler() {
    if (ticketsMode === "http500") {
      return Promise.resolve({ ok: false, status: 500, async json() { return {}; } });
    }
    if (ticketsMode === "unavailable") {
      return Promise.resolve({
        ok: true,
        status: 200,
        async json() {
          return { status: "unavailable", error: "down", total: 0, by_status: {}, tickets: [] };
        },
      });
    }
    if (ticketsMode === "reject") {
      return Promise.reject(new Error("network down"));
    }
    return new Promise((resolve) => {
      pendingTicketsResolvers.push((payload) =>
        resolve({ ok: true, status: 200, async json() { return payload; } })
      );
    });
  },
});
await rt.flush();

// Scenario 1a: Reopen sole blocked ticket, leaving background /api/tickets pending.
rt.byId["boss-reopen-ticket-btn"].dispatch("click");
await rt.flush();
const afterOptimisticReopen = rt.byId["boss-tickets-summary"].textContent;

// Trigger a newer /api/dashboard refresh (which advances bossTicketsOverviewSeq).
rt.setTicketsPayload({
  status: "ok",
  error: null,
  source: "test",
  total: 5,
  by_status: { open: 2, in_progress: 1, in_review: 1, blocked: 0, done: 1 },
  projects: ["nostromo-hq"],
  tickets: [
    { ...ticket1, status: "open" },
    { ...ticket2 },
    { ...ticket3 },
    { ...ticket3, id: 4, ticket_key: "TKT-0004", status: "open" },
    { ...ticket3, id: 5, ticket_key: "TKT-0005", status: "in_progress" },
  ],
});
await rt.triggerRefresh();
const afterNewerDashboard = rt.byId["boss-tickets-summary"].textContent;

// Now resolve the STALE /api/tickets from before the dashboard refresh.
// Sequence guard MUST drop it so the summary stays at 5 tickets.
const staleResolver = pendingTicketsResolvers.shift();
staleResolver({
  status: "ok",
  error: null,
  source: "test",
  total: 3,
  by_status: { open: 0, in_progress: 0, in_review: 1, blocked: 1, done: 1 },
  projects: ["nostromo-hq"],
  tickets: [{ ...ticket1 }, { ...ticket2 }, { ...ticket3 }],
});
await rt.flush();
const afterStaleTicketsResolved = rt.byId["boss-tickets-summary"].textContent;

// Scenario 1b: Reopen when background /api/tickets returns HTTP 500, unavailable, or throws.
const failureResults = {};
for (const mode of ["http500", "unavailable", "reject"]) {
  ticketsMode = mode;
  const rtFail = createRuntime({
    initialTicketsPayload: {
      status: "ok",
      error: null,
      source: "test",
      total: 2,
      by_status: { open: 0, in_progress: 0, in_review: 0, blocked: 1, done: 1 },
      projects: ["nostromo-hq"],
      tickets: [{ ...ticket1 }, { ...ticket3 }],
    },
    initialTicketDetails: { 1: { ...ticket1 }, 3: { ...ticket3 } },
    ticketsFetchHandler() {
      if (mode === "http500") {
        return Promise.resolve({ ok: false, status: 500, async json() { return {}; } });
      }
      if (mode === "unavailable") {
        return Promise.resolve({
          ok: true,
          status: 200,
          async json() {
            return {
              status: "unavailable",
              error: "offline",
              total: 0,
              by_status: {},
              tickets: [],
            };
          },
        });
      }
      return Promise.reject(new Error("ECONNREFUSED"));
    },
  });
  await rtFail.flush();
  rtFail.byId["boss-reopen-ticket-btn"].dispatch("click");
  await rtFail.flush();
  failureResults[mode] = rtFail.byId["boss-tickets-summary"].textContent;
}

console.log(JSON.stringify({
  afterOptimisticReopen,
  afterNewerDashboard,
  afterStaleTicketsResolved,
  failureResults,
}));
"""
    )

    assert result["afterOptimisticReopen"] == "3 tickets · 1 open · 1 in review · 1 done"
    assert (
        result["afterNewerDashboard"] == "5 tickets · 2 open · 1 in progress · 1 in review · 1 done"
    )
    assert result["afterStaleTicketsResolved"] == result["afterNewerDashboard"]
    _assert_summary_invariants(result["afterStaleTicketsResolved"])

    for mode, text in result["failureResults"].items():
        assert text == "2 tickets · 1 open · 1 done", (
            f"Sync failure ({mode}) must preserve optimistic reopen summary, got: {text!r}"
        )
        _assert_summary_invariants(text)


def test_qa_godel_type_coercion_traps_array_by_status_and_other_merge() -> None:
    """GÖDEL Probe 2: Array/primitive by_status, valueOf/Symbol traps, punctuation keys, merge."""
    result = _run_node_harness(
        r"""
const rt = createRuntime({
  initialTicketsPayload: { status: "ok", total: 0, by_status: {}, tickets: [] },
});
await rt.flush();

async function evalPayload(p) {
  rt.setTicketsPayload(p);
  await rt.triggerRefresh();
  return {
    text: rt.byId["boss-tickets-summary"].textContent,
    innerHTMLSetCount: rt.byId["boss-tickets-summary"].innerHTMLSetCount,
  };
}

// 1. by_status is an Array (typeof === "object") -> falls back to recomputeTicketsByStatus()
const arrayByStatus = await evalPayload({
  status: "ok",
  by_status: ["open", "done", "blocked"],
  tickets: [{ id: 1, ticket_key: "TKT-1", project: "p", title: "x", status: "in_review" }],
});

// 2. by_status is a string primitive -> falls back to tickets
const primitiveByStatus = await evalPayload({
  status: "ok",
  by_status: "corrupted",
  tickets: [
    { id: 1, ticket_key: "TKT-1", project: "p", title: "x", status: "blocked" },
    { id: 2, ticket_key: "TKT-2", project: "p", title: "y", status: "blocked" },
  ],
});

// 3. Hostile value types: throwing valueOf, nested array [9], Symbol, -0, "", bool
const hostileValues = await evalPayload({
  status: "ok",
  total: { valueOf() { throw new Error("total valueOf must never be called"); } },
  by_status: {
    open: " 2.9 ",
    in_progress: -0,
    in_review: [9],
    blocked: { nested: 1 },
    done: "1",
    hostile_obj: { valueOf() { throw new Error("bucket valueOf must never be called"); } },
    sym_bucket: Symbol("evil"),
    empty_str: "",
    spaces_str: "   ",
    bool_true: true,
    bool_false: false,
    neg_str: "-3",
  },
  tickets: [],
});

// 4. Total type traps: boolean true, empty string, negative total, [99]
const totalBoolTrue = await evalPayload({
  status: "ok",
  total: true,
  by_status: { open: 0, done: 0 },
  tickets: [],
});
const totalEmptyStr = await evalPayload({
  status: "ok",
  total: "   ",
  by_status: { open: 2, done: 1 },
  tickets: [],
});
const totalNegative = await evalPayload({
  status: "ok",
  total: -10,
  by_status: { open: 1, blocked: 2, done: 0 },
  tickets: [],
});
const totalArray = await evalPayload({
  status: "ok",
  total: [99],
  by_status: { open: 1, done: 0 },
  tickets: [],
});

// 5. Underscore/hyphen-only keys -> folded into unnamedCount ("other"), zero underscores
const punctuationOnlyKeys = await evalPayload({
  status: "ok",
  total: 4,
  by_status: { open: 1, "___": 2, "---": 1, done: 0 },
  tickets: [],
});

// 6. Existing "other" bucket + upstream total > sum(buckets) -> merged into single "other" segment
const mergeExistingOther = await evalPayload({
  status: "ok",
  total: 6,
  by_status: { open: 1, other: 2, done: 1 },
  tickets: [],
});

console.log(JSON.stringify({
  arrayByStatus,
  primitiveByStatus,
  hostileValues,
  totalBoolTrue,
  totalEmptyStr,
  totalNegative,
  totalArray,
  punctuationOnlyKeys,
  mergeExistingOther,
}));
"""
    )

    assert result["arrayByStatus"]["text"] == "1 ticket · 0 open · 1 in review · 0 done"
    assert result["primitiveByStatus"]["text"] == "2 tickets · 0 open · 2 blocked · 0 done"
    assert result["hostileValues"]["text"] == "3 tickets · 2 open · 1 done"
    assert result["totalBoolTrue"]["text"] == "0 tickets · 0 open · 0 done"
    assert result["totalEmptyStr"]["text"] == "3 tickets · 2 open · 1 done"
    assert result["totalNegative"]["text"] == "3 tickets · 1 open · 2 blocked · 0 done"
    assert result["totalArray"]["text"] == "1 ticket · 1 open · 0 done"
    assert result["punctuationOnlyKeys"]["text"] == "4 tickets · 1 open · 3 other · 0 done"
    assert result["mergeExistingOther"]["text"] == "6 tickets · 1 open · 4 other · 1 done"

    for key, entry in result.items():
        assert entry["innerHTMLSetCount"] == 0, f"innerHTML mutated in {key}"
        _assert_summary_invariants(entry["text"])


def test_qa_godel_case_aliases_unicode_multiline_and_ticket_array_proto_poisoning() -> None:
    """GÖDEL Probe 3: Canonical aliases, unicode/multiline keys, and poisoned tickets[] fallback."""
    result = _run_node_harness(
        r"""
const rt = createRuntime({
  initialTicketsPayload: { status: "ok", total: 0, by_status: {}, tickets: [] },
});
await rt.flush();

async function evalPayload(p) {
  rt.setTicketsPayload(p);
  await rt.triggerRefresh();
  return rt.byId["boss-tickets-summary"].textContent;
}

// 1. Canonical status case/hyphen/whitespace/underscore aliases coalesce into canonical slots
const canonicalAliases = await evalPayload({
  status: "ok",
  total: 10,
  by_status: {
    open: 2,
    OPEN: 1,
    "In-Progress": 1,
    "in progress": 1,
    IN_REVIEW: 1,
    "__in__review__": 1,
    "Blocked ": 1,
    " done ": 2,
  },
  tickets: [],
});

// 2. Unicode + newline/tab control whitespace in unknown keys -> single-line, zero underscores
const unicodeMultiline = await evalPayload({
  status: "ok",
  total: 5,
  by_status: {
    open: 1,
    "en_attente_é": 1,
    "wait\r\n\tnow": 2,
    "高優先_queue": 1,
    done: 0,
  },
  tickets: [],
});

// 3. Poisoned tickets[] items in fallback (missing, blank, __proto__, constructor)
const poisonedTicketsFallback = await evalPayload({
  status: "ok",
  total: 5,
  by_status: null,
  tickets: [
    { id: 10, ticket_key: "TKT-10", project: "p", title: "missing status" },
    { id: 1, ticket_key: "TKT-1", project: "p", title: "blank status", status: "" },
    { id: 2, ticket_key: "TKT-2", project: "p", title: "proto status", status: "__proto__" },
    { id: 3, ticket_key: "TKT-3", project: "p", title: "ctor status", status: "constructor" },
    { id: 4, ticket_key: "TKT-4", project: "p", title: "ok", status: "blocked" },
  ],
});

// Verify Object.prototype was not polluted by any of the above
const protoPolluted = Object.prototype.hasOwnProperty.call(Object.prototype, "blocked")
  || ({}).__proto__ !== Object.prototype;

// 4. Unknown alias pair ("needs_triage" + "needs-triage") preserves 100% accounting
const unknownAliasPair = await evalPayload({
  status: "ok",
  total: 3,
  by_status: {
    open: 0,
    needs_triage: 1,
    "needs-triage": 2,
    done: 0,
  },
  tickets: [],
});

console.log(JSON.stringify({
  canonicalAliases,
  unicodeMultiline,
  poisonedTicketsFallback,
  protoPolluted,
  unknownAliasPair,
}));
"""
    )

    assert (
        result["canonicalAliases"]
        == "10 tickets · 3 open · 2 in progress · 2 in review · 1 blocked · 2 done"
    )
    _assert_summary_invariants(result["canonicalAliases"])

    assert "\n" not in result["unicodeMultiline"]
    assert "\r" not in result["unicodeMultiline"]
    assert "\t" not in result["unicodeMultiline"]
    assert (
        result["unicodeMultiline"]
        == "5 tickets · 1 open · 1 en attente é · 2 wait now · 1 高優先 queue · 0 done"
    )
    _assert_summary_invariants(result["unicodeMultiline"])

    assert result["poisonedTicketsFallback"] == "5 tickets · 0 open · 1 blocked · 4 other · 0 done"
    _assert_summary_invariants(result["poisonedTicketsFallback"])
    assert result["protoPolluted"] is False

    # Accounting holds 100% even if differently punctuated unknown keys share a humanized label.
    total, buckets = _assert_summary_invariants(result["unknownAliasPair"])
    assert total == 3
    assert sum(c for c, _ in buckets) == 3


def test_qa_godel_cross_region_parity_and_css_mutual_exclusion() -> None:
    """GÖDEL Probe 4: Header matches status filter pills & Overview KPI card; CSS isolation."""
    result = _run_node_harness(
        r"""
// Enable real DOM clearNode() behavior (firstChild + removeChild) on MockElement.
Object.defineProperty(MockElement.prototype, "firstChild", {
  get() { return this.children.length > 0 ? this.children[0] : null; },
  configurable: true,
});
MockElement.prototype.removeChild = function removeChild(child) {
  const idx = this.children.indexOf(child);
  if (idx >= 0) this.children.splice(idx, 1);
  return child;
};

const ticket1 = {
  id: 1,
  ticket_key: "TKT-0001",
  project: "nostromo-hq",
  type: "bug",
  title: "Blocked ticket",
  description: "Blocked",
  status: "blocked",
  branch: "fix/tkt-1",
  commit_hash: null,
  created_at: "2026-12-10T01:00:00Z",
  updated_at: "2026-12-10T02:00:00Z",
  context: [],
};
const ticket2 = {
  id: 2,
  ticket_key: "TKT-0002",
  project: "nostromo-hq",
  type: "feature",
  title: "Review ticket",
  description: "Review",
  status: "in_review",
  branch: "feat/tkt-2",
  commit_hash: null,
  created_at: "2026-12-10T01:05:00Z",
  updated_at: "2026-12-10T02:05:00Z",
  context: [],
};
const ticket3 = {
  id: 3,
  ticket_key: "TKT-0003",
  project: "nostromo-hq",
  type: "feature",
  title: "Done ticket",
  description: "Done",
  status: "done",
  branch: "feat/tkt-3",
  commit_hash: "abc1234",
  created_at: "2026-12-10T01:10:00Z",
  updated_at: "2026-12-10T02:10:00Z",
  context: [],
};

const rt = createRuntime({
  initialTicketsPayload: {
    status: "ok",
    error: null,
    source: "test",
    total: 3,
    by_status: { open: 0, in_progress: 0, in_review: 1, blocked: 1, done: 1 },
    projects: ["nostromo-hq"],
    tickets: [{ ...ticket1 }, { ...ticket2 }, { ...ticket3 }],
  },
  initialTicketDetails: { 1: { ...ticket1 }, 2: { ...ticket2 }, 3: { ...ticket3 } },
  ticketsFetchHandler() {
    return new Promise(() => {}); // isolate optimistic update
  },
});
await rt.flush();

function snapshot() {
  const pills = rt.byId["boss-tickets-status-bar"].children.map((btn) => btn.textContent);
  const kpiSub = rt.byId["kpi-shipped-sub"].children.length
    ? rt.byId["kpi-shipped-sub"].children.map((c) => c.textContent).join(" · ")
    : rt.byId["kpi-shipped-sub"].textContent;
  return {
    summary: rt.byId["boss-tickets-summary"].textContent,
    pills,
    kpiValue: rt.byId["kpi-shipped-value"].textContent,
    kpiSub,
  };
}

const beforeReopen = snapshot();
rt.byId["boss-reopen-ticket-btn"].dispatch("click");
await rt.flush();
const afterReopen = snapshot();

console.log(JSON.stringify({ beforeReopen, afterReopen }));
"""
    )

    assert (
        result["beforeReopen"]["summary"] == "3 tickets · 0 open · 1 in review · 1 blocked · 1 done"
    )
    assert result["beforeReopen"]["pills"] == [
        "All (3)",
        "Open (0)",
        "In Progress (0)",
        "In Review (1)",
        "Blocked (1)",
        "Done (1)",
    ]
    assert result["beforeReopen"]["kpiValue"] == "1 Done"
    assert "0 open" in result["beforeReopen"]["kpiSub"]
    assert "1 active" in result["beforeReopen"]["kpiSub"]
    assert "1 blocked" in result["beforeReopen"]["kpiSub"]

    assert result["afterReopen"]["summary"] == "3 tickets · 1 open · 1 in review · 1 done"
    assert result["afterReopen"]["pills"] == [
        "All (3)",
        "Open (1)",
        "In Progress (0)",
        "In Review (1)",
        "Blocked (0)",
        "Done (1)",
    ]
    assert result["afterReopen"]["kpiValue"] == "1 Done"
    assert "1 open" in result["afterReopen"]["kpiSub"]
    assert "1 active" in result["afterReopen"]["kpiSub"]
    assert "0 blocked" in result["afterReopen"]["kpiSub"]

    # CSS mutual exclusion: mobile grid rule must never override detail-mode header display: none
    css = STYLES_CSS_PATH.read_text(encoding="utf-8")
    grid_idx = css.index('#boss-tickets-panel:not([data-mobile-view="detail"]) > .panel-header')
    detail_hide_idx = css.index('#boss-tickets-panel[data-mobile-view="detail"] > .panel-header')
    assert grid_idx < detail_hide_idx, (
        "Detail header suppression must remain after mobile grid rule"
    )


def test_qa_godel_real_fastapi_tickets_payload_to_app_js_integration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GÖDEL Probe 5: Real FastAPI /api/tickets serialization fed directly into app.js."""
    mock_upstream = {
        "projects": ["nostromo-hq"],
        "tickets": [
            {
                "id": i,
                "ticket_key": f"TKT-{i:04d}",
                "project": "nostromo-hq",
                "type": "bug" if status == "blocked" else "feature",
                "title": f"Ticket {i}",
                "description": "desc",
                "status": status,
                "branch": None,
                "commit_hash": None,
                "created_at": "2026-12-10T01:00:00Z",
                "updated_at": "2026-12-10T02:00:00Z",
            }
            for i, status in enumerate(
                ["open"] * 4
                + ["in_progress"] * 1
                + ["in_review"] * 2
                + ["blocked"] * 3
                + ["done"] * 26
                + ["needs_triage"] * 1,
                start=1,
            )
        ],
    }

    monkeypatch.setattr(tickets_collector, "_request_json", lambda *args, **kwargs: mock_upstream)
    client = _make_client(tmp_path)
    ok_resp = client.get("/api/tickets")
    assert ok_resp.status_code == 200
    real_ok_payload: dict[str, Any] = ok_resp.json()

    def _raise_down(*args: Any, **kwargs: Any) -> Any:
        raise tickets_collector.TicketsServiceError(503, "tickets service offline")

    monkeypatch.setattr(tickets_collector, "_request_json", _raise_down)
    unavail_resp = client.get("/api/tickets")
    assert unavail_resp.status_code == 200
    real_unavail_payload: dict[str, Any] = unavail_resp.json()

    result = _run_node_harness(
        f"""
const okPayload = {json.dumps(real_ok_payload)};
const unavailPayload = {json.dumps(real_unavail_payload)};

const rt = createRuntime({{ initialTicketsPayload: okPayload }});
await rt.flush();
const okSummary = rt.byId["boss-tickets-summary"].textContent;
const okBadge = rt.byId["boss-tickets-status-badge"].textContent;

rt.setTicketsPayload(unavailPayload);
await rt.triggerRefresh();
const unavailSummary = rt.byId["boss-tickets-summary"].textContent;
const unavailBadge = rt.byId["boss-tickets-status-badge"].textContent;

console.log(JSON.stringify({{ okSummary, okBadge, unavailSummary, unavailBadge }}));
"""
    )

    expected_ok = (
        "37 tickets · 4 open · 1 in progress · 2 in review · 3 blocked · 1 needs triage · 26 done"
    )
    assert result["okSummary"] == expected_ok
    assert result["okBadge"] == "OK"
    _assert_summary_invariants(result["okSummary"])

    assert result["unavailSummary"] == "0 tickets · 0 open · 0 done"
    assert result["unavailBadge"] == "Unavailable"
    _assert_summary_invariants(result["unavailSummary"])
