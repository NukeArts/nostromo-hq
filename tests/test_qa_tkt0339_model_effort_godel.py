"""GÖDEL adversarial regression tests for Model × Effort attribution & live strip (TKT-0339)."""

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
    load_timeline_effort_spans,
    resolve_timeline_fallback_effort,
)
from nostromo_hq.collectors.usage_quotas import (
    clear_usage_quotas_caches,
    collect_usage_quotas,
)
from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import FAKE_DOM_JS_PATH, make_settings
from tests._test_helpers import find_node_binary as _find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]


def _write_transcript(root: Path, conv_id: str, steps: list[dict[str, object]]) -> Path:
    path = root / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
    return path


def test_godel_codex_mid_session_effort_switch_and_timeline_isolation(tmp_path: Path) -> None:
    """Verify mid-session Codex effort transitions, inline override, and zero cross-leak."""
    clear_usage_quotas_caches()
    settings = make_settings(
        tmp_path,
        codex_sessions_dir=tmp_path / "codex-sessions",
        agy_bin="/nonexistent-agy-binary",
    )
    now = datetime.now(UTC)
    t1 = (now - timedelta(minutes=25)).isoformat()
    t2 = (now - timedelta(minutes=20)).isoformat()
    t3 = (now - timedelta(minutes=15)).isoformat()
    t4 = (now - timedelta(minutes=10)).isoformat()

    codex_dir = settings.codex_sessions_dir / "2026" / "12" / "16"
    codex_dir.mkdir(parents=True, exist_ok=True)

    # Session 1: session_meta=low -> Turn 1 (low) -> turn_context=xhigh -> Turn 2 (xhigh)
    # -> Turn 3 inline minimal (does not clobber active_effort) -> Turn 4 (xhigh)
    (codex_dir / "session-transitions.jsonl").write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {
                    "type": "session_meta",
                    "timestamp": t1,
                    "payload": {"model": "gpt-5.3-codex", "effort": "low"},
                },
                {
                    "type": "token_usage_record",
                    "timestamp": t1,
                    "payload": {
                        "usage": {
                            "input_tokens": 1000,
                            "cached_input_tokens": 200,
                            "output_tokens": 100,
                        }
                    },
                },
                {
                    "type": "turn_context",
                    "timestamp": t2,
                    "payload": {"reasoning_effort": "extra_high"},
                },
                {
                    "type": "token_usage_record",
                    "timestamp": t2,
                    "payload": {
                        "usage": {
                            "input_tokens": 2000,
                            "cached_input_tokens": 500,
                            "output_tokens": 200,
                        }
                    },
                },
                {
                    "type": "token_usage_record",
                    "timestamp": t3,
                    "payload": {
                        "effort": "minimal",
                        "usage": {
                            "input_tokens": 500,
                            "cached_input_tokens": 100,
                            "output_tokens": 50,
                        },
                    },
                },
                {
                    "type": "token_usage_record",
                    "timestamp": t4,
                    "payload": {
                        "usage": {
                            "input_tokens": 3000,
                            "cached_input_tokens": 1000,
                            "output_tokens": 300,
                        }
                    },
                },
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # Session 2: Unrelated model/crew/ticket overlapping timeline span -> stays default
    (codex_dir / "session-unrelated.jsonl").write_text(
        json.dumps(
            {
                "type": "token_usage_record",
                "timestamp": t2,
                "payload": {
                    "model": "gpt-4.1-mini",
                    "usage": {
                        "input_tokens": 400,
                        "cached_input_tokens": 0,
                        "output_tokens": 40,
                    },
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    # Timeline span for a completely different ticket, crew, and model at the same timestamp
    settings.crew_timeline_path.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-9999",
                "crew_id": "Crew 9",
                "started_at": (now - timedelta(minutes=30)).isoformat(),
                "finished_at": (now - timedelta(minutes=5)).isoformat(),
                "model": "claude-opus-4-6",
                "effort": "high",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    payload = collect_usage_quotas(settings, window="1h", now_dt=now, now_mono=2000.0)
    by_key = {(e.base_model, e.effort): e for e in payload.model_effort}

    assert by_key[("gpt-5.3-codex", "low")].turns == 1
    assert by_key[("gpt-5.3-codex", "minimal")].turns == 1
    assert by_key[("gpt-5.3-codex", "xhigh")].turns == 2
    assert by_key[("gpt-5.3-codex", "xhigh")].total_tokens == (2000 + 200) + (3000 + 300)
    # Unrelated session must NOT inherit "high" from the unrelated overlapping timeline span
    assert ("gpt-4.1-mini", "default") in by_key
    assert ("gpt-4.1-mini", "high") not in by_key


def test_godel_timeline_symlink_and_malformed_lines_rejected(tmp_path: Path) -> None:
    """Reject symlinked crew-timeline.jsonl and gracefully skip malformed/open JSONL lines."""
    now = datetime.now(UTC)
    start_ts = (now - timedelta(hours=1)).timestamp()
    end_ts = now.timestamp()

    real_file = tmp_path / "real-timeline.jsonl"
    real_file.write_text(
        "\n".join(
            [
                "{not-valid-json",
                "[]",
                '"just-a-string"',
                json.dumps(
                    {
                        "ticket_key": "TKT-0339",
                        "started_at": (now - timedelta(minutes=20)).isoformat(),
                        "model": "gpt-5.3-codex",
                        "effort": "high",
                        # missing finished_at -> open span, skipped safely
                    }
                ),
                json.dumps(
                    {
                        "ticket_key": "TKT-0339",
                        "crew_id": "Crew 2",
                        "started_at": (now - timedelta(minutes=20)).isoformat(),
                        "finished_at": (now - timedelta(minutes=5)).isoformat(),
                        "model": "gpt-5.3-codex-med",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # Symlink must be rejected (empty list)
    sym_file = tmp_path / "symlink-timeline.jsonl"
    sym_file.symlink_to(real_file)
    assert (
        load_timeline_effort_spans(sym_file, window_start_ts=start_ts, window_end_ts=end_ts) == []
    )

    # Direct file parses only the valid closed record (suffix -med -> medium)
    spans = load_timeline_effort_spans(real_file, window_start_ts=start_ts, window_end_ts=end_ts)
    assert len(spans) == 1
    assert spans[0].effort == "medium"
    assert spans[0].base_model == "gpt-5.3-codex"

    # Zero-score match (unrelated ticket, crew, model) returns None
    assert (
        resolve_timeline_fallback_effort(
            (now - timedelta(minutes=10)).timestamp(),
            ticket_key="TKT-0001",
            crew_id="Crew 5",
            base_model="other-model",
            spans=spans,
        )
        is None
    )


def test_godel_concurrent_cache_invalidation_refresh_bypass_and_422(tmp_path: Path) -> None:
    """Probe concurrent read+clear deadlock freedom, refresh_quota bypass, and invalid window."""
    clear_usage_quotas_caches()
    settings = make_settings(
        tmp_path,
        codex_sessions_dir=tmp_path / "codex-sessions",
        agy_bin="/nonexistent-agy-binary",
    )
    now = datetime.now(UTC)
    _write_transcript(
        settings.transcripts_dir,
        "conv-initial",
        [
            {
                "type": "PLANNER_RESPONSE",
                "model": "gemini-3.1-pro-high",
                "input_tokens": 1000,
                "cache_read_tokens": 2000,
                "output_tokens": 200,
                "created_at": (now - timedelta(minutes=5)).isoformat(),
            }
        ],
    )

    app = create_app(settings=settings)
    client = TestClient(app)
    mock_proc = MagicMock(returncode=0, stdout="", stderr="")

    with patch("nostromo_hq.collectors.usage_quotas.subprocess.run", return_value=mock_proc):
        # Invalid window must be rejected with 422
        bad = client.get("/api/usage-quotas?window=3h")
        assert bad.status_code == 422

        # Initial 1h fetch caches 1 turn
        r1 = client.get("/api/usage-quotas?window=1h")
        assert r1.status_code == 200
        assert len(r1.json()["model_effort"]) == 1

        # Add a second transcript while within 30s TTL
        _write_transcript(
            settings.transcripts_dir,
            "conv-added",
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "claude-opus-4-6-low",
                    "input_tokens": 500,
                    "cache_read_tokens": 500,
                    "output_tokens": 100,
                    "created_at": (now - timedelta(minutes=2)).isoformat(),
                }
            ],
        )

        # Normal request hits 30s cache (still 1 entry)
        r_cached = client.get("/api/usage-quotas?window=1h")
        assert r_cached.status_code == 200
        assert len(r_cached.json()["model_effort"]) == 1

        # refresh_quota=true bypasses both route and collector TTL caches -> sees both models
        r_fresh = client.get("/api/usage-quotas?window=1h&refresh_quota=true")
        assert r_fresh.status_code == 200
        models_seen = {(e["base_model"], e["effort"]) for e in r_fresh.json()["model_effort"]}
        assert ("gemini-3.1-pro", "high") in models_seen
        assert ("claude-opus-4-6", "low") in models_seen

    # Concurrent readers + concurrent cache clears must never deadlock or raise
    def _reader() -> int:
        res = collect_usage_quotas(settings, window="1h", now_dt=now)
        return len(res.model_effort)

    def _clearer() -> None:
        clear_usage_quotas_caches()

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_reader if i % 3 != 0 else _clearer) for i in range(18)]
        for fut in futs:
            fut.result(timeout=15)


def test_godel_css_no_scroll_trap_and_no_hover_layout_shift() -> None:
    """Verify overview-model-effort.css has no inner vertical scroll trap or hover CLS props."""
    css = (
        REPO_ROOT / "src" / "nostromo_hq" / "static" / "css" / "overview-model-effort.css"
    ).read_text(encoding="utf-8")
    assert "overflow-y: auto" not in css
    assert "overflow-y: scroll" not in css
    assert "overscroll-behavior: contain" not in css
    for match in re.finditer(r":hover\s*\{([^}]*)\}", css):
        block = match.group(1)
        for forbidden in ("border-width", "padding", "margin", "font-size", "display"):
            assert forbidden not in block, f"Hover CLS property {forbidden!r} in {block!r}"


def test_godel_node_vm_null_cold_start_race_fingerprint_and_filter_edges() -> None:
    """Adversarial JS probes: null cold-start, stale async race, 0px poll skip, filter edges."""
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
assert(uqStart !== -1 && uqEnd !== -1, "Missing JS module slice");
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

reg("section", "overview-model-effort");
const omeSummary = reg("span", "ome-summary");
const omeWinSwitch = reg("div", "ome-window-switch");
const omeBtn1h = makeNode("button"); omeBtn1h.setAttribute("data-ome-window", "1h");
const omeBtn6h = makeNode("button"); omeBtn6h.setAttribute("data-ome-window", "6h");
const omeBtn24h = makeNode("button"); omeBtn24h.setAttribute("data-ome-window", "24h");
omeWinSwitch.appendChild(omeBtn1h);
omeWinSwitch.appendChild(omeBtn6h);
omeWinSwitch.appendChild(omeBtn24h);
reg("button", "ome-open-quotas-btn");
reg("div", "ome-notice", ["hidden"]);
const omeCards = reg("div", "ome-cards");

reg("div", "usage-quotas-backdrop", ["hidden"]);
reg("div", "usage-quotas-modal");
reg("button", "uq-modal-close");
reg("span", "uq-modal-meta");
reg("div", "uq-window-switch");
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
const effMed = makeNode("button"); effMed.setAttribute("data-uq-effort", "medium");
const effHigh = makeNode("button"); effHigh.setAttribute("data-uq-effort", "high");
effortFilter.appendChild(effAll);
effortFilter.appendChild(effLow);
effortFilter.appendChild(effMed);
effortFilter.appendChild(effHigh);
const modelsMeta = reg("span", "uq-models-meta");
const modelsBody = reg("div", "uq-models-body");
reg("span", "uq-tickets-meta"); reg("div", "uq-tickets-body");

let clearCardsCalls = 0;
let pendingResolvers = [];

const ctx = {
  console, URLSearchParams, Date, Math, Number, String, Array, Object, Map, Set, Error, Promise,
  setTimeout: () => 0,
  clearTimeout: () => {},
  state: { usageQuotasModalOpen: false, usageQuotasHistoryPushed: false },
  document: {
    getElementById: (id) => byId[id] || null,
    createElement: (tag) => makeNode(tag),
    activeElement: null,
  },
  window: { location: { protocol: "file:" }, history: { state: {}, pushState() {}, back() {} } },
  el(tag, cls = "", text = "") {
    const n = makeNode(tag, "", cls);
    if (text) n.textContent = text;
    return n;
  },
  clearNode(n) {
    if (n === omeCards) clearCardsCalls += 1;
    n.children = [];
    n.textContent = "";
  },
  setCustomTooltip(n, tip) { if (tip) n.setAttribute("data-tooltip", tip); },
  hideDarkTooltip() {},
  syncModalBodyScrollLock() {},
  fetch: (url) => new Promise((resolve) => { pendingResolvers.push({ url, resolve }); }),
};

vm.createContext(ctx);
vm.runInContext(moduleSrc, ctx);

(async () => {
  ctx.bindUsageQuotasEvents();
  ctx.bindOverviewModelEffortEvents();

  // 1. Cold-start payload with explicit nulls must not throw
  const nullReq = ctx.fetchOverviewModelEffort({ windowName: "24h", silent: false });
  const r0 = pendingResolvers.shift();
  r0.resolve({
    ok: true,
    status: 200,
    json: async () => ({
      status: "ok", window: "24h", totals: null, model_effort: null, models: null,
    }),
  });
  await nullReq;
  assert.strictEqual(omeSummary.textContent, "0 tok · 24h");
  assert(collectText(omeCards).includes("No model turns in last 24h"));

  // 2. Out-of-order fetch race: 1h starts slow, 6h finishes fast, then slow 1h resolves late
  const req1h = ctx.fetchOverviewModelEffort({ windowName: "1h", silent: false });
  const req6h = ctx.fetchOverviewModelEffort({ windowName: "6h", silent: false });
  const r1h = pendingResolvers.shift();
  const r6h = pendingResolvers.shift();

  const payload6h = {
    status: "ok", window: "6h",
    totals: { total_tokens: 50000, cache_hit_pct: 80.0 },
    model_effort: [
      {
        base_model: "gemini-3-flash", pool: "gemini", effort: "minimal", turns: 3,
        input_tokens: 10000, cache_read_tokens: 40000, output_tokens: 0,
        total_tokens: 50000, cache_hit_pct: 80.0, share_pct: 100.0,
      },
    ],
  };
  r6h.resolve({ ok: true, status: 200, json: async () => payload6h });
  await req6h;
  assert.strictEqual(omeCards.children.length, 1);
  assert.strictEqual(omeCards.children[0].getAttribute("data-ome-model"), "gemini-3-flash");

  // Now stale 1h resolves with a different model -> MUST be ignored!
  r1h.resolve({
    ok: true, status: 200,
    json: async () => ({
      status: "ok", window: "1h",
      totals: { total_tokens: 999999, cache_hit_pct: 10.0 },
      model_effort: [
        {
          base_model: "stale-model", pool: "openai", effort: "high",
          total_tokens: 999999, turns: 1,
        },
      ],
    }),
  });
  await req1h;
  assert.strictEqual(omeCards.children[0].getAttribute("data-ome-model"), "gemini-3-flash");

  // 3. Silent poll with identical payload must NOT clear/rebuild omeCards (0px polling CLS)
  const clearsBeforePoll = clearCardsCalls;
  const pollReq = ctx.fetchOverviewModelEffort({ windowName: "6h", silent: true });
  pendingResolvers.shift().resolve({ ok: true, status: 200, json: async () => payload6h });
  await pollReq;
  assert.strictEqual(clearCardsCalls, clearsBeforePoll, "Identical silent poll rebuilt DOM!");

  // 4. Effort filter maps minimal->Low, xhigh->High, and shows clean empty state for Med
  const mixedData = {
    status: "ok", window: "6h",
    quota: { status: "ok", buckets: [] },
    totals: {
      sessions: 1, turns: 5, input_tokens: 600, cache_read_tokens: 300,
      output_tokens: 100, total_tokens: 1000, cache_hit_pct: 33.3,
    },
    pools: [], crews: [], models: [], top_tickets: [],
    model_effort: [
      {
        base_model: "gemini-3-flash", pool: "gemini", effort: "minimal", turns: 2,
        input_tokens: 100, cache_read_tokens: 100, output_tokens: 50,
        total_tokens: 250, cache_hit_pct: 50, share_pct: 25,
      },
      {
        base_model: "gpt-5.3-codex", pool: "openai", effort: "xhigh", turns: 3,
        input_tokens: 500, cache_read_tokens: 200, output_tokens: 50,
        total_tokens: 750, cache_hit_pct: 28.6, share_pct: 75,
      },
    ],
  };
  ctx.openUsageQuotasModal({ windowName: "6h" });
  pendingResolvers.shift().resolve({ ok: true, status: 200, json: async () => mixedData });
  await new Promise((r) => setImmediate(r));
  effLow.click();
  assert.strictEqual(modelsMeta.textContent, "1 row of 2");
  assert(collectText(modelsBody).includes("Min"));
  effHigh.click();
  assert.strictEqual(modelsMeta.textContent, "1 row of 2");
  assert(collectText(modelsBody).includes("XHigh"));
  effMed.click();
  assert.strictEqual(modelsMeta.textContent, "0 rows of 2");
  assert(collectText(modelsBody).includes("No Med effort model turns recorded in the last 6h."));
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
        f"GÖDEL Node VM test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
