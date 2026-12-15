"""Adversarial GÖDEL Check regression tests for TKT-0307 Model Performance Scorecard."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from nostromo_hq.collectors.metrics_history import MetricsHistoryStore
from nostromo_hq.collectors.metrics_model_benchmark import collect_metrics_model_benchmark
from nostromo_hq.collectors.usage_quotas_codex import clear_codex_usage_cache
from nostromo_hq.collectors.usage_quotas_transcripts import clear_transcript_usage_cache
from tests._test_helpers import find_node_binary, make_settings

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def _iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_timeline(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def _write_transcript(
    brain_root: Path,
    conv_id: str,
    ticket_key: str,
    events: list[tuple[float, str, int, int, int]],
    *,
    mtime: float,
) -> Path:
    logs_dir = brain_root / conv_id / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    path = logs_dir / "transcript.jsonl"
    lines = [
        json.dumps(
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": f"Tracked Ticket: {ticket_key} | Crew: Crew 4",
                "created_at": _iso_utc(events[0][0] - 1.0 if events else mtime),
            }
        )
    ]
    for ts, model, inp, cache, out in events:
        lines.append(
            json.dumps(
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": _iso_utc(ts),
                    "model": model,
                    "input_tokens": inp,
                    "cache_read_tokens": cache,
                    "output_tokens": out,
                }
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


@pytest.fixture(autouse=True)
def _reset_caches() -> None:
    clear_transcript_usage_cache()
    clear_codex_usage_cache()


def test_godel_role_filter_invariance_prevents_cross_role_token_theft(tmp_path: Path) -> None:
    """GÖDEL Probe 1: Filtering by role must NOT alter a span's attributed model or token count.

    On TKT-0901, historical DEV-C1 (missing `model`) overlaps explicit QA-C1 (`claude-sonnet-4-6`).
    Under `role='all'`, QA-C1 claims the overlapping Claude turn first so DEV-C1 attributes to
    Gemini (1,100 tokens). Switching the view filter to `role='dev'` MUST preserve DEV-C1's
    Gemini attribution instead of dropping QA-C1 before attribution and letting DEV-C1 steal
    QA-C1's larger Claude turn.
    """
    now_ts = 1_760_000_000.0
    t0 = now_ts - 1200.0
    timeline_path = tmp_path / "crew-timeline.jsonl"
    brain_dir = tmp_path / "brain"

    _write_timeline(
        timeline_path,
        [
            {
                "ticket_key": "TKT-0901",
                "stage": "DEV-C1",
                "roles": ["dev"],
                "started_at": _iso_utc(t0),
                "finished_at": _iso_utc(t0 + 120),
                "outcome": "ok",
            },
            {
                "ticket_key": "TKT-0901",
                "stage": "QA-C1",
                "roles": ["qa"],
                "started_at": _iso_utc(t0 + 100),
                "finished_at": _iso_utc(t0 + 220),
                "outcome": "ok",
                "model": "claude-sonnet-4-6",
            },
        ],
    )
    _write_transcript(
        brain_dir,
        "conv-godel-1",
        "TKT-0901",
        [
            (t0 + 30, "gemini-4-neon-medium", 500, 500, 100),  # 1,100 tokens (DEV-C1)
            (t0 + 110, "claude-sonnet-4-6", 4000, 4000, 1000),  # 9,000 tokens (QA-C1)
        ],
        mtime=now_ts,
    )

    settings = make_settings(
        tmp_path,
        crew_timeline_path=timeline_path,
        transcripts_dir=brain_dir,
        ide_brain_dir=tmp_path / "ide_brain",
        codex_sessions_dir=tmp_path / "codex",
    )
    store = MetricsHistoryStore(tmp_path / "metrics.db")

    all_payload = collect_metrics_model_benchmark(
        settings, store, window="24h", role="all", now_ts=now_ts, brain_dirs=[brain_dir]
    )
    dev_payload = collect_metrics_model_benchmark(
        settings, store, window="24h", role="dev", now_ts=now_ts, brain_dirs=[brain_dir]
    )

    all_by_model = {m.model: m for m in all_payload.models}
    assert set(all_by_model.keys()) == {"gemini-4-neon-medium", "claude-sonnet-4-6"}
    assert all_by_model["gemini-4-neon-medium"].total_tokens == 1100

    # Invariant: DEV-C1 must still be attributed to gemini-4-neon-medium with 1,100 tokens.
    assert [m.model for m in dev_payload.models] == ["gemini-4-neon-medium"]
    assert dev_payload.models[0].total_tokens == 1100
    assert dev_payload.models[0].turns == 1


def test_godel_case_variant_model_names_merge_into_single_normalized_entry(tmp_path: Path) -> None:
    """GÖDEL Probe 2: Case-variant model strings must group into one normalized row.

    4 runs split across 'Gemini-4-Neon-Medium' (2) and 'gemini-4-neon-medium' (2) represent
    a single model with n=4 (eligible for Top Performer), NOT two separate low_sample (n=2) rows.
    """
    now_ts = 1_760_000_000.0
    t0 = now_ts - 1800.0
    timeline_path = tmp_path / "crew-timeline.jsonl"

    _write_timeline(
        timeline_path,
        [
            {
                "ticket_key": f"TKT-90{i}",
                "stage": "DEV-C1",
                "roles": ["dev"],
                "started_at": _iso_utc(t0 + i * 100),
                "finished_at": _iso_utc(t0 + i * 100 + 60),
                "outcome": "ok",
                "model": "Gemini-4-Neon-Medium" if i < 2 else "gemini-4-neon-medium",
            }
            for i in range(4)
        ],
    )
    settings = make_settings(
        tmp_path,
        crew_timeline_path=timeline_path,
        transcripts_dir=tmp_path / "brain",
        ide_brain_dir=tmp_path / "ide_brain",
        codex_sessions_dir=tmp_path / "codex",
    )
    store = MetricsHistoryStore(tmp_path / "metrics.db")
    payload = collect_metrics_model_benchmark(
        settings, store, window="24h", role="all", now_ts=now_ts
    )

    assert len(payload.models) == 1
    entry = payload.models[0]
    assert entry.stage_runs == 4
    assert entry.low_sample is False
    assert entry.top_performer is True


def test_godel_frontend_window_switch_race_and_defensive_badge_guard() -> None:
    """GÖDEL Probe 3: Window switch during in-flight role fetch + defensive Top Performer guard."""
    node_bin = find_node_binary()
    if not node_bin:
        pytest.skip("Node.js runtime not available")

    harness = """
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');

class FakeEl {
  constructor(tag, cls = '', text = '') {
    this.tagName = tag.toUpperCase();
    this.className = cls || '';
    this.textContent = text === undefined || text === null ? '' : String(text);
    this.children = [];
    this.attrs = {};
    this.listeners = {};
    this.style = {};
    this.offsetHeight = 140;
    this.classList = {
      add: (c) => {
        if (!this.className.split(/\\s+/).includes(c)) {
          this.className = (this.className + ' ' + c).trim();
        }
      },
      remove: (c) => {
        this.className = this.className.split(/\\s+/).filter((x) => x && x !== c).join(' ');
      },
      toggle: (c, on) => { on ? this.classList.add(c) : this.classList.remove(c); },
      contains: (c) => this.className.split(/\\s+/).includes(c),
    };
  }
  appendChild(c) { this.children.push(c); return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); }
  click() { for (const fn of (this.listeners.click || [])) fn(); }
}

const state = {
  metricsReportWindow: '24h',
  metricsBenchmarkRole: 'all',
  metricsBenchmarkRequestSeq: 0,
};
function el(tag, cls, text) { return new FakeEl(tag, cls, text); }
function clearNode(node) { node.children = []; }
function setCustomTooltip() {}

const resolvers = [];
global.fetch = (url) =>
  new Promise((resolve, reject) => { resolvers.push({ url, resolve, reject }); });

const fn = new Function(
  'state', 'el', 'clearNode', 'setCustomTooltip', 'fetch',
  src + '\\nreturn { buildMetricsModelBenchmarkSection };'
);
const { buildMetricsModelBenchmarkSection } = fn(
  state, el, clearNode, setCustomTooltip, global.fetch
);

function findAll(root, pred, out = []) {
  if (pred(root)) out.push(root);
  for (const ch of (root.children || [])) findAll(ch, pred, out);
  return out;
}

// 1) Defensive guard: even if server returns top_performer=true with stage_runs=2,
// UI must NOT display Top Performer and must display Low sample instead.
const inconsistentPayload = {
  window: '24h', role: 'all', attributed_stage_runs: 2,
  models: [{
    model: 'paradox-model', provider: 'gemini', stage_runs: 2,
    stage_success_pct: 100, first_pass_pct: 100, median_duration_sec: 50,
    turns: 1, total_tokens: 100, cache_hit_pct: 0, avg_tokens_per_turn: 100,
    avg_cpu_pct: null, peak_temp_c: null, low_sample: false, top_performer: true,
  }],
};
const sec = buildMetricsModelBenchmarkSection({
  windowKey: '24h', benchmarkPayload: inconsistentPayload, benchmarkError: false,
});
const topBadges = findAll(
  sec, (n) => n.className.includes('metrics-bench-badge') && n.textContent === 'Top Performer'
);
const lowBadges = findAll(
  sec, (n) => n.className.includes('metrics-bench-badge') && n.textContent === 'Low sample'
);
if (topBadges.length !== 0 || lowBadges.length !== 2) {
  throw new Error(`Defensive guard failed: top=${topBadges.length}, low=${lowBadges.length}`);
}

// 2) Window-switch race: click Dev under 24h, then simulate switching report window to 7d.
// When stale 24h Dev response resolves later (or rejects), it must NOT mutate DOM.
const devBtn = findAll(sec, (n) => n.getAttribute('data-benchmark-role') === 'dev')[0];
devBtn.click();
state.metricsReportWindow = '7d';
state.metricsBenchmarkRequestSeq += 1;

(async () => {
  resolvers[0].resolve({
    ok: true,
    json: async () => ({
      window: '24h', role: 'dev', attributed_stage_runs: 3,
      models: [{
        model: 'stale-24h-model', provider: 'openai', stage_runs: 3,
        stage_success_pct: 100, first_pass_pct: 100, median_duration_sec: 40,
        turns: 2, total_tokens: 200, cache_hit_pct: 50, avg_tokens_per_turn: 100,
        avg_cpu_pct: null, peak_temp_c: null, low_sample: false, top_performer: true,
      }],
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  const leaked = findAll(sec, (n) => n.textContent.includes('stale-24h-model'));
  if (leaked.length !== 0) {
    throw new Error('Stale 24h response mutated DOM after window switch to 7d');
  }
  console.log('OK');
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = subprocess.run(
        [str(node_bin), "-e", harness, str(STATIC_DIR / "js" / "metrics-report-benchmark.js")],
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert res.returncode == 0, f"Frontend GÖDEL probe failed: {res.stderr}\n{res.stdout}"
    assert "OK" in res.stdout
