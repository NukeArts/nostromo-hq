"""Adversarial tests for Health History LLM correlation."""

from pathlib import Path

from nostromo_hq.collectors.metrics_history import MetricsHistoryStore
from nostromo_hq.collectors.metrics_llm_correlation import collect_metrics_llm_correlation
from tests._test_helpers import run_node_json
from tests.test_metrics_llm_correlation import (
    STATIC_DIR,
    _isolated_llm_settings,
    _sample,
    _write_transcript,
)


def test_llm_events_follow_sqlite_bucket_edges_when_sample_centroids_are_skewed(
    tmp_path: Path,
) -> None:
    settings = _isolated_llm_settings(tmp_path)
    store = MetricsHistoryStore(settings.metrics_history_db)
    bucket_start = 1_765_000_020
    store.record(_sample(1, 25), now_ts=bucket_start + 1, force=True)
    store.record(_sample(2, 50), now_ts=bucket_start + 31, force=True)
    _write_transcript(
        settings.transcripts_dir,
        "boundary",
        [(bucket_start + 20, "gemini-pro", 10, 0, 5)],
        mtime=bucket_start + 32,
    )

    now_ts = bucket_start + 45
    history = store.query("15m", now_ts=now_ts)
    result = collect_metrics_llm_correlation(settings, store, window="15m", now_ts=now_ts)

    assert history.resolution_sec == 30
    assert [bucket.ts for bucket in result.buckets] == [point.ts for point in history.points]
    assert [bucket.turns for bucket in result.buckets] == [1, 0]


def test_equal_length_snapshots_do_not_move_llm_activity_to_another_timestamp() -> None:
    aligned = run_node_json(
        """
        const fs = require("node:fs");
        const vm = require("node:vm");
        const source = fs.readFileSync(process.argv[1], "utf8");
        const result = vm.runInNewContext(source + `
          alignLlmBucketsToHistory(
            [{ts: 100}, {ts: 130}],
            {resolution_sec: 30, buckets: [{ts: 130, turns: 7}, {ts: 160, turns: 1}]}
          ).map(({ts, turns}) => [ts, turns]);
        `);
        console.log(JSON.stringify(result));
        """,
        args=[str(STATIC_DIR / "js" / "metrics-report-llm.js")],
        timeout=15,
    )

    assert aligned == [[100, 0], [130, 7]]


def test_bucket_keys_survive_rounded_centroids_and_gaps(tmp_path: Path) -> None:
    settings = _isolated_llm_settings(tmp_path)
    store = MetricsHistoryStore(settings.metrics_history_db)
    start = 1_765_000_020
    for offset in (29.99, 30, 90):
        store.record(_sample(1, 25), now_ts=start + offset, force=True)
    _write_transcript(
        settings.transcripts_dir,
        "sparse",
        [(start + offset, "gemini-pro", offset, 0, 0) for offset in (29, 30, 60, 90)],
        mtime=start + 95,
    )

    result = collect_metrics_llm_correlation(settings, store, window="15m", now_ts=start + 95)

    assert [bucket.ts for bucket in result.buckets] == [start + 30, start + 30, start + 90]
    assert [bucket.bucket_start_ts for bucket in result.buckets] == [start, start + 30, start + 90]
    assert [bucket.total_tokens for bucket in result.buckets] == [29, 30, 90]
    assert result.total_turns == 3


def test_browser_matches_bucket_keys_with_drifting_centroids_on_the_same_grid() -> None:
    aligned = run_node_json(
        """
        const fs = require("node:fs");
        const vm = require("node:vm");
        const source = fs.readFileSync(process.argv[1], "utf8");
        console.log(JSON.stringify(vm.runInNewContext(source + `
          const history = [{ts: 100, bucket_start_ts: 90}, {ts: 132, bucket_start_ts: 120}];
          const llm = {
            resolution_sec: 30,
            buckets: [{ts: 130, bucket_start_ts: 120, turns: 7}],
          };
          [30, 60].map(resolution => alignLlmBucketsToHistory(history, llm, resolution)
            .map(({ts, turns}) => [ts, turns]));
        `)));
        """,
        args=[str(STATIC_DIR / "js" / "metrics-report-llm.js")],
        timeout=15,
    )

    assert aligned == [[[100, 0], [132, 7]], [[100, 0], [132, 0]]]


def test_an_old_response_body_cannot_replace_the_newly_selected_window() -> None:
    observed = run_node_json(
        """
        const fs = require("node:fs");
        const vm = require("node:vm");
        const source = process.argv.slice(1).map(path => fs.readFileSync(path, "utf8")).join("\\n");
        vm.runInNewContext(source + `
          (async () => {
            const oldRequest = fetchMetricsReport("15m");
            await bodyStarted;
            await fetchMetricsReport("7d");
            finishOldBody({window: "15m"});
            await oldRequest;
            console.log(JSON.stringify({rendered, selected: state.metricsReportWindow}));
          })().catch((error) => { throw error; });
        `, (() => {
          let markBodyStarted;
          let finishOldBody;
          const bodyStarted = new Promise((resolve) => { markBodyStarted = resolve; });
          const oldBody = new Promise((resolve) => { finishOldBody = resolve; });
          const rendered = [];
          return {
            console, rendered, bodyStarted, finishOldBody, state: {},
            els: {metricsReportError: {}}, syncMetricsReportWindowButtons() {},
            setNotice(_target, error) { if (error) throw new Error(error); },
            renderMetricsReport(report) { rendered.push(report.window); },
            async fetch(path) {
              const {pathname, searchParams} = new URL(path, "http://localhost");
              const window = searchParams.get("window");
              return {
                ok: true,
                json() {
                  if (pathname === "/api/metrics/report" && window === "15m") {
                    markBodyStarted();
                    return oldBody;
                  }
                  return Promise.resolve({window});
                },
              };
            },
          };
        })());
        """,
        args=[
            str(STATIC_DIR / "js" / "metrics-report-llm.js"),
            str(STATIC_DIR / "js" / "metrics-report.js"),
        ],
        timeout=15,
    )

    assert observed == {"rendered": ["7d"], "selected": "7d"}
