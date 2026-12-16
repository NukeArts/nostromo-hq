"""Deterministic unit & Node VM tests for Model × Effort attribution & live strip (TKT-0339)."""

from __future__ import annotations

import concurrent.futures
import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.model_effort_usage import (
    extract_codex_payload_effort,
    parse_model_and_effort,
)
from nostromo_hq.collectors.usage_quotas import (
    clear_usage_quotas_caches,
    collect_usage_quotas,
)
from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    JS_BUNDLE_ORDER,
    read_assembled_index_html,
)
from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import FAKE_DOM_JS_PATH, make_settings
from tests._test_helpers import find_node_binary as _find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"

_HEX_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_RGB_COLOR_RE = re.compile(r"\brgba?\s*\(", re.IGNORECASE)


def _write_transcript(root: Path, conv_id: str, steps: list[dict[str, object]]) -> Path:
    path = root / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
    return path


def test_parse_model_and_effort_suffixes_and_explicit() -> None:
    """Parse effort suffixes and explicit fallback into canonical (base_model, effort)."""
    assert parse_model_and_effort("gemini-3.1-pro-high") == ("gemini-3.1-pro", "high")
    assert parse_model_and_effort("gemini-3.1-pro-low") == ("gemini-3.1-pro", "low")
    assert parse_model_and_effort("gemini-3-flash-minimal") == ("gemini-3-flash", "minimal")
    assert parse_model_and_effort("claude-opus-4-6-thinking-medium") == (
        "claude-opus-4-6-thinking",
        "medium",
    )
    assert parse_model_and_effort("gpt-5.3-codex-xhigh") == ("gpt-5.3-codex", "xhigh")
    assert parse_model_and_effort("gpt-5.3-codex", "high") == ("gpt-5.3-codex", "high")
    assert parse_model_and_effort("gpt-5.3-codex", None) == ("gpt-5.3-codex", "default")
    assert parse_model_and_effort("  ", None) == ("unknown", "default")


def test_extract_codex_payload_effort_variants() -> None:
    """Extract effort from top-level, reasoning, and collaboration_mode Codex payloads."""
    assert extract_codex_payload_effort({"effort": "high"}) == "high"
    assert extract_codex_payload_effort({"reasoning_effort": "medium"}) == "medium"
    assert extract_codex_payload_effort({"reasoning": {"effort": "xhigh"}}) == "xhigh"
    assert (
        extract_codex_payload_effort(
            {"collaboration_mode": {"settings": {"reasoning_effort": "low"}}}
        )
        == "low"
    )
    assert extract_codex_payload_effort({"effort": "default"}) is None
    assert extract_codex_payload_effort({}) is None


def test_model_effort_codex_timeline_fallback_and_1h_window(tmp_path: Path) -> None:
    """Verify Gemini/Claude suffix parsing, Codex turn_context, timeline fallback, and 1h window."""
    clear_usage_quotas_caches()
    settings = make_settings(
        tmp_path,
        codex_sessions_dir=tmp_path / "codex-sessions",
        agy_bin="/nonexistent-agy-binary",
    )
    now = datetime.now(UTC)
    t_recent = (now - timedelta(minutes=20)).isoformat()
    t_old = (now - timedelta(hours=3)).isoformat()

    # 1. Gemini & Claude transcript with suffixed models (one inside 1h, one older than 1h)
    _write_transcript(
        settings.transcripts_dir,
        "conv-gem-claude",
        [
            {
                "type": "USER_INPUT",
                "step_index": 0,
                "content": "Tracked Ticket: TKT-0339 | Crew: Crew 1 | Project: nostromo-hq",
            },
            {
                "type": "PLANNER_RESPONSE",
                "model": "gemini-3.1-pro-high",
                "input_tokens": 1000,
                "cache_read_tokens": 9000,
                "output_tokens": 500,
                "created_at": t_recent,
            },
            {
                "type": "PLANNER_RESPONSE",
                "model": "claude-opus-4-6-medium",
                "input_tokens": 500,
                "cache_read_tokens": 1500,
                "output_tokens": 200,
                "created_at": t_old,
            },
        ],
    )

    # 2. Codex session with explicit turn_context effort
    codex_dir = settings.codex_sessions_dir / "2026" / "12" / "16"
    codex_dir.mkdir(parents=True, exist_ok=True)
    (codex_dir / "session-explicit.jsonl").write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {
                    "type": "turn_context",
                    "timestamp": t_recent,
                    "payload": {
                        "model": "gpt-5.3-codex",
                        "effort": "high",
                        "cwd": "/workspace/nostromo-hq",
                    },
                },
                {
                    "type": "token_usage_record",
                    "timestamp": t_recent,
                    "payload": {
                        "model": "gpt-5.3-codex",
                        "usage": {
                            "input_tokens": 5000,
                            "cached_input_tokens": 4000,
                            "output_tokens": 600,
                        },
                    },
                },
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # 3. Codex session missing turn_context effort -> falls back to crew-timeline.jsonl
    (codex_dir / "session-fallback.jsonl").write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {
                    "type": "event_msg",
                    "timestamp": t_recent,
                    "payload": {"type": "user_message", "message": "Ticket: TKT-0339 | Crew 2"},
                },
                {
                    "type": "token_usage_record",
                    "timestamp": t_recent,
                    "payload": {
                        "model": "gpt-5.3-codex",
                        "usage": {
                            "input_tokens": 2000,
                            "cached_input_tokens": 1000,
                            "output_tokens": 300,
                        },
                    },
                },
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # 4. Codex session with no effort anywhere -> falls back to "default"
    (codex_dir / "session-default.jsonl").write_text(
        json.dumps(
            {
                "type": "token_usage_record",
                "timestamp": t_recent,
                "payload": {
                    "model": "gpt-5.1-codex",
                    "usage": {"input_tokens": 1000, "cached_input_tokens": 0, "output_tokens": 100},
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    # crew-timeline.jsonl provides fallback effort "low" for TKT-0339 / Crew 2
    settings.crew_timeline_path.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0339",
                "crew_id": "Crew 2",
                "started_at": (now - timedelta(minutes=30)).isoformat(),
                "finished_at": (now - timedelta(minutes=10)).isoformat(),
                "model": "gpt-5.3-codex",
                "effort": "low",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    p1h = collect_usage_quotas(settings, window="1h", now_dt=now, now_mono=1000.0)
    assert p1h.window == "1h"
    by_key = {(e.base_model, e.effort): e for e in p1h.model_effort}
    assert ("gemini-3.1-pro", "high") in by_key
    assert ("gpt-5.3-codex", "high") in by_key
    assert ("gpt-5.3-codex", "low") in by_key
    assert ("gpt-5.1-codex", "default") in by_key
    # Older Claude turn excluded from 1h window
    assert ("claude-opus-4-6", "medium") not in by_key

    # Verify sorting by total_tokens descending and cache_hit_pct accuracy
    totals_order = [e.total_tokens for e in p1h.model_effort]
    assert totals_order == sorted(totals_order, reverse=True)
    assert by_key[("gemini-3.1-pro", "high")].cache_hit_pct == 90.0

    # 6h window includes the older Claude turn
    p6h = collect_usage_quotas(settings, window="6h", now_dt=now, now_mono=1005.0)
    assert any(e.base_model == "claude-opus-4-6" and e.effort == "medium" for e in p6h.model_effort)


def test_usage_quotas_30s_ttl_cache_concurrency_and_api_1h(tmp_path: Path) -> None:
    """Verify 30s thread-safe TTL cache, cache invalidation, and /api/usage-quotas?window=1h."""
    clear_usage_quotas_caches()
    settings = make_settings(
        tmp_path,
        codex_sessions_dir=tmp_path / "codex-sessions",
        agy_bin="/nonexistent-agy-binary",
    )
    now = datetime.now(UTC)
    _write_transcript(
        settings.transcripts_dir,
        "conv-cache",
        [
            {
                "type": "PLANNER_RESPONSE",
                "model": "gemini-3.1-pro-low",
                "input_tokens": 500,
                "cache_read_tokens": 500,
                "output_tokens": 100,
                "created_at": (now - timedelta(minutes=5)).isoformat(),
            }
        ],
    )

    with patch(
        "nostromo_hq.collectors.usage_quotas.build_model_effort_entries",
        wraps=__import__(
            "nostromo_hq.collectors.model_effort_usage", fromlist=["build_model_effort_entries"]
        ).build_model_effort_entries,
    ) as spy_build:
        p1 = collect_usage_quotas(settings, window="1h", now_dt=now, now_mono=5000.0)
        # Concurrent calls within 30s TTL hit cache
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futs = [
                pool.submit(
                    collect_usage_quotas, settings, window="1h", now_dt=now, now_mono=5010.0
                )
                for _ in range(4)
            ]
            results = [f.result(timeout=10) for f in futs]
        assert all(r.model_effort == p1.model_effort for r in results)
        assert spy_build.call_count == 1

        # Clearing caches invalidates TTL cache
        clear_usage_quotas_caches()
        collect_usage_quotas(settings, window="1h", now_dt=now, now_mono=5015.0)
        assert spy_build.call_count == 2

        # Advancing past 30s TTL recomputes
        collect_usage_quotas(settings, window="1h", now_dt=now, now_mono=5050.0)
        assert spy_build.call_count == 3

    # Verify FastAPI route accepts window=1h and returns model_effort
    clear_usage_quotas_caches()
    app = create_app(settings=settings)
    client = TestClient(app)
    mock_proc = MagicMock(returncode=0, stdout="", stderr="")
    with patch("nostromo_hq.collectors.usage_quotas.subprocess.run", return_value=mock_proc):
        resp = client.get("/api/usage-quotas?window=1h")
        assert resp.status_code == 200
        body = resp.json()
        assert body["window"] == "1h"
        assert isinstance(body["model_effort"], list)


def test_tkt0339_file_budgets_hygiene_and_bundle_order() -> None:
    """Verify file line budgets, zero innerHTML, zero hardcoded colors, and manifest order."""
    budgets = {
        Path("src/nostromo_hq/collectors/model_effort_usage.py"): 280,
        Path("src/nostromo_hq/static/js/overview-model-effort.js"): 320,
        Path("src/nostromo_hq/static/css/overview-model-effort.css"): 200,
        Path("src/nostromo_hq/collectors/usage_quotas.py"): 800,
        Path("src/nostromo_hq/static/js/usage-quotas-modal.js"): 800,
    }
    for rel, max_lines in budgets.items():
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert len(text.splitlines()) <= max_lines, f"{rel} exceeded {max_lines} lines"
        if rel.suffix == ".js":
            assert "innerHTML" not in text
            assert "insertAdjacentHTML" not in text
        if rel.suffix == ".css":
            assert _HEX_COLOR_RE.search(text) is None
            assert _RGB_COLOR_RE.search(text) is None

    assert "overview-model-effort.css" in CSS_BUNDLE_ORDER
    assert "overview-model-effort.js" in JS_BUNDLE_ORDER
    assert JS_BUNDLE_ORDER.index("usage-quotas-modal.js") < JS_BUNDLE_ORDER.index(
        "overview-model-effort.js"
    )
    ome_css = (REPO_ROOT / "src/nostromo_hq/static/css/overview-model-effort.css").read_text(
        encoding="utf-8"
    )
    assert re.search(
        r"\.overview-model-effort\s*\{[^}]*grid-column:\s*(?:1\s*/\s*-1|span\s+12)\s*;",
        ome_css,
    ), ".overview-model-effort must span the full Overview dashboard grid"
    assert JS_BUNDLE_ORDER.index("overview-model-effort.js") < JS_BUNDLE_ORDER.index(
        "design-studio-events.js"
    )

    html = read_assembled_index_html(STATIC_DIR)
    assert 'id="overview-model-effort"' in html
    assert html.index('id="overview-active-crews"') < html.index('id="overview-model-effort"')
    assert html.index('id="overview-model-effort"') < html.index('id="overview-activity-timeline"')
    assert 'data-uq-window="1h"' in html
    assert 'id="uq-effort-filter"' in html


def test_overview_model_effort_and_quotas_effort_filter_in_node_vm() -> None:
    """Exercise Overview strip grouping, 1h/6h/24h switch, drill-down, and modal effort filter."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    app_js_path = materialized_app_js_path()
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const fullJs = fs.readFileSync(process.argv[1], "utf8");
const uqStart = fullJs.indexOf("  const usageQuotasUi = {");
const uqEnd = fullJs.indexOf("  function bindDesignStudioEvents()", uqStart);
assert(uqStart !== -1 && uqEnd !== -1, "Missing usageQuotasUi / bindDesignStudioEvents slice");
const moduleSrc = fullJs.slice(uqStart, uqEnd);

const { createEl } = require(process.argv[2]);
const makeNode = (tag, id = "", classes = []) =>
  createEl(tag, id, { className: Array.isArray(classes) ? classes.join(" ") : classes });

const byId = Object.create(null);
const reg = (tag, id, classes = []) => (byId[id] = makeNode(tag, id, classes));

function collectText(node) {
  let out = node.textContent || "";
  for (const ch of node.children || []) out += " " + collectText(ch);
  return out;
}

// Overview strip DOM
reg("section", "overview-model-effort");
const omeSummary = reg("span", "ome-summary");
const omeWinSwitch = reg("div", "ome-window-switch");
const omeBtn1h = makeNode("button"); omeBtn1h.setAttribute("data-ome-window", "1h");
const omeBtn6h = makeNode("button"); omeBtn6h.setAttribute("data-ome-window", "6h");
const omeBtn24h = makeNode("button"); omeBtn24h.setAttribute("data-ome-window", "24h");
omeWinSwitch.appendChild(omeBtn1h);
omeWinSwitch.appendChild(omeBtn6h);
omeWinSwitch.appendChild(omeBtn24h);
const omeQuotasBtn = reg("button", "ome-open-quotas-btn");
reg("div", "ome-notice", ["hidden"]);
const omeCards = reg("div", "ome-cards");

// Usage & Quotas modal DOM
const backdrop = reg("div", "usage-quotas-backdrop", ["hidden"]);
reg("div", "usage-quotas-modal");
reg("button", "uq-modal-close");
reg("span", "uq-modal-meta");
const uqWinSwitch = reg("div", "uq-window-switch");
const uqBtn1h = makeNode("button"); uqBtn1h.setAttribute("data-uq-window", "1h");
const uqBtn24h = makeNode("button"); uqBtn24h.setAttribute("data-uq-window", "24h");
uqWinSwitch.appendChild(uqBtn1h); uqWinSwitch.appendChild(uqBtn24h);
reg("button", "uq-refresh-quota-btn");
reg("div", "uq-modal-error", ["hidden"]);
reg("span", "uq-quota-status-meta");
reg("div", "uq-quota-grid");
reg("span", "uq-kpi-tokens-val"); reg("span", "uq-kpi-tokens-sub");
reg("span", "uq-kpi-cache-val"); reg("span", "uq-kpi-cache-sub");
reg("span", "uq-kpi-pool-val"); reg("span", "uq-kpi-pool-sub");
reg("span", "uq-kpi-turns-val"); reg("span", "uq-kpi-turns-sub");
reg("span", "uq-crews-meta"); reg("div", "uq-crews-body");
const effortFilter = reg("div", "uq-effort-filter");
const effAll = makeNode("button"); effAll.setAttribute("data-uq-effort", "all");
const effLow = makeNode("button"); effLow.setAttribute("data-uq-effort", "low");
const effHigh = makeNode("button"); effHigh.setAttribute("data-uq-effort", "high");
effortFilter.appendChild(effAll);
effortFilter.appendChild(effLow);
effortFilter.appendChild(effHigh);
const modelsMeta = reg("span", "uq-models-meta");
const modelsBody = reg("div", "uq-models-body");
reg("span", "uq-tickets-meta"); reg("div", "uq-tickets-body");

const fetchedUrls = [];
const samplePayload = (win) => ({
  status: "ok",
  window: win,
  generated_at: "2026-12-16T12:00:00Z",
  quota: { status: "ok", fetched_at: "2026-12-16T12:00:00Z", cached: false, buckets: [] },
  totals: {
    sessions: 3, turns: 15, input_tokens: 10000, cache_read_tokens: 90000,
    output_tokens: 5000, total_tokens: 105000, cache_hit_pct: 90.0,
  },
  pools: [{ pool: "gemini", label: "Gemini", turns: 10, total_tokens: 75000, share_pct: 71.4 }],
  crews: [],
  models: [],
  model_effort: [
    {
      base_model: "gemini-3.1-pro", pool: "gemini", effort: "high", turns: 6,
      input_tokens: 5000, cache_read_tokens: 50000, output_tokens: 3000,
      total_tokens: 58000, cache_hit_pct: 90.9, share_pct: 55.2,
    },
    {
      base_model: "gemini-3.1-pro", pool: "gemini", effort: "low", turns: 4,
      input_tokens: 2000, cache_read_tokens: 14000, output_tokens: 1000,
      total_tokens: 17000, cache_hit_pct: 87.5, share_pct: 16.2,
    },
    {
      base_model: "gpt-5.3-codex", pool: "openai", effort: "medium", turns: 5,
      input_tokens: 3000, cache_read_tokens: 26000, output_tokens: 1000,
      total_tokens: 30000, cache_hit_pct: 89.7, share_pct: 28.6,
    },
  ],
  top_tickets: [],
});

const ctx = {
  console,
  URLSearchParams,
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  Map,
  Set,
  Error,
  Promise,
  setTimeout: () => 0,
  clearTimeout: () => {},
  state: { usageQuotasModalOpen: false, usageQuotasHistoryPushed: false },
  document: {
    getElementById: (id) => byId[id] || null,
    createElement: (tag) => makeNode(tag),
    activeElement: null,
  },
  window: { location: { protocol: "http:" }, history: { state: {}, pushState() {}, back() {} } },
  el(tag, cls = "", text = "") {
    const n = makeNode(tag, "", cls);
    if (text) n.textContent = text;
    return n;
  },
  clearNode(n) { n.children = []; n.textContent = ""; },
  setCustomTooltip(n, tip) { if (tip) n.setAttribute("data-tooltip", tip); },
  hideDarkTooltip() {},
  syncModalBodyScrollLock() {},
  fetch: async (url) => {
    fetchedUrls.push(url);
    const win = url.includes("window=1h") ? "1h" : url.includes("window=6h") ? "6h" : "24h";
    return { ok: true, status: 200, json: async () => samplePayload(win) };
  },
};

vm.createContext(ctx);
vm.runInContext(moduleSrc, ctx);

(async () => {
  ctx.bindUsageQuotasEvents();
  ctx.bindOverviewModelEffortEvents();
  await new Promise((r) => setImmediate(r));

  // Overview strip grouped 3 model_effort rows into 2 base_model cards
  assert.strictEqual(omeCards.children.length, 2);
  assert(omeSummary.textContent.includes("90% cache"));
  const firstCard = omeCards.children[0];
  assert.strictEqual(firstCard.getAttribute("data-ome-model"), "gemini-3.1-pro");
  assert(firstCard.getAttribute("data-tooltip").includes("Effort: High"));
  assert.strictEqual(firstCard.getAttribute("title"), null);

  // Switch Overview strip to 1h window
  omeBtn1h.click();
  await new Promise((r) => setImmediate(r));
  assert(fetchedUrls.includes("/api/usage-quotas?window=1h"));
  assert.strictEqual(omeBtn1h.classList.contains("is-active"), true);

  // Click card -> opens Usage & Quotas synced to 1h
  firstCard.click();
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(ctx.state.usageQuotasModalOpen, true);
  assert.strictEqual(backdrop.classList.contains("hidden"), false);
  assert.strictEqual(uqBtn1h.classList.contains("is-active"), true);
  assert.strictEqual(modelsMeta.textContent, "3 rows");

  // Filter modal Per-Model × Effort table by High
  effHigh.click();
  assert.strictEqual(effHigh.classList.contains("is-active"), true);
  assert.strictEqual(modelsMeta.textContent, "1 row of 3");
  assert(collectText(modelsBody).includes("gemini-3.1-pro"));
  assert(!collectText(modelsBody).includes("gpt-5.3-codex"));

  // Filter by Low -> only gemini low row
  effLow.click();
  assert.strictEqual(modelsMeta.textContent, "1 row of 3");
  assert(collectText(modelsBody).includes("Low"));

  // Back to All -> all 3 rows
  effAll.click();
  assert.strictEqual(modelsMeta.textContent, "3 rows");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node, "-e", script, str(app_js_path), str(FAKE_DOM_JS_PATH)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
