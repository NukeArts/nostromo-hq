"""Unit tests for Collector 3: Agent Telemetry (runs.jsonl)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from nostromo_hq.collectors.telemetry import collect_telemetry
from nostromo_hq.config import DashboardSettings


def test_collect_telemetry_missing_file(tmp_path: Path) -> None:
    settings = DashboardSettings(telemetry_file=tmp_path / "missing.jsonl")
    result = collect_telemetry(settings)

    assert result.status == "ok"
    assert result.error is None
    assert result.total_runs == 0
    assert result.filtered_runs == 0
    assert result.pass_rate_percent is None
    assert result.success_rate_percent is None
    assert result.runs == []


def test_collect_telemetry_empty_file(tmp_path: Path) -> None:
    telemetry_file = tmp_path / "runs.jsonl"
    telemetry_file.write_text("\n   \n", encoding="utf-8")

    result = collect_telemetry(DashboardSettings(telemetry_file=telemetry_file))
    assert result.status == "ok"
    assert result.total_runs == 0
    assert result.runs == []


def test_collect_telemetry_stats_sorting_and_filters(tmp_path: Path) -> None:
    telemetry_file = tmp_path / "runs.jsonl"
    records = [
        {
            "ts": "2026-12-08T18:00:00+01:00",
            "project": "host-pulse",
            "role": "dev",
            "status": "ok",
            "notes": "Initial CLI",
        },
        {
            "ts": "2026-12-08T20:00:00+01:00",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "PASS",
            "notes": "All checks passed",
        },
        {
            "ts": "2026-12-08T19:00:00+01:00",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "fail",
            "notes": "Mobile overflow found",
        },
        {
            "ts": "2026-12-08T20:30:00+01:00",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "pass",
            "notes": "Mobile overflow fixed",
        },
        {
            "ts": "2026-12-08T17:00:00+01:00",
            "project": "host-pulse",
            "role": "boss",
            "status": "skipped",
            "notes": "No action needed",
        },
    ]
    telemetry_file.write_text(
        "\n".join(json.dumps(r) for r in records) + "\n",
        encoding="utf-8",
    )

    settings = DashboardSettings(telemetry_file=telemetry_file)
    full = collect_telemetry(settings)

    assert full.status == "ok"
    assert full.total_runs == 5
    assert full.filtered_runs == 5
    assert full.ok_count == 1
    assert full.pass_count == 2
    assert full.fail_count == 1
    assert full.other_count == 1
    # 2 pass / (2 pass + 1 fail) = 66.7%
    assert full.pass_rate_percent == 66.7
    # (1 ok + 2 pass) / 5 = 60.0%
    assert full.success_rate_percent == 60.0
    assert full.by_project == {"host-pulse": 2, "nostromo-hq": 3}
    assert full.by_role == {"boss": 1, "dev": 1, "qa": 1, "ui-grader": 2}
    assert full.available_projects == ["host-pulse", "nostromo-hq"]
    assert full.available_roles == ["boss", "dev", "qa", "ui-grader"]

    # Newest-first ordering
    assert [r.ts for r in full.runs] == [
        "2026-12-08T20:30:00+01:00",
        "2026-12-08T20:00:00+01:00",
        "2026-12-08T19:00:00+01:00",
        "2026-12-08T18:00:00+01:00",
        "2026-12-08T17:00:00+01:00",
    ]

    # Filtering by project + role + status (case-insensitive)
    filtered = collect_telemetry(
        settings,
        project="nostromo-hq",
        role="ui-grader",
        status="PASS",
    )
    assert filtered.total_runs == 5
    assert filtered.filtered_runs == 1
    assert len(filtered.runs) == 1
    assert filtered.runs[0].notes == "Mobile overflow fixed"

    # Limit parameter
    limited = collect_telemetry(settings, limit=2)
    assert limited.total_runs == 5
    assert limited.filtered_runs == 5
    assert len(limited.runs) == 2


def test_collect_telemetry_malformed_lines(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    telemetry_file = tmp_path / "runs.jsonl"
    lines = [
        json.dumps(
            {
                "ts": "2026-12-08T20:00:00+01:00",
                "project": "nostromo-hq",
                "role": "dev",
                "status": "ok",
            }
        ),
        "{broken json line",
        "[1, 2, 3]",
        "",
        json.dumps(
            {
                "ts": "2026-12-08T21:00:00+01:00",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "pass",
                "notes": "Verified",
            }
        ),
    ]
    telemetry_file.write_text("\n".join(lines), encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        result = collect_telemetry(DashboardSettings(telemetry_file=telemetry_file))

    assert result.status == "degraded"
    assert result.malformed_lines_count == 2
    assert result.total_runs == 2
    assert result.error is not None
    assert "2 malformed" in result.error
    assert len(result.runs) == 2
    assert result.runs[0].role == "qa"
    assert any("Skipping malformed telemetry line" in rec.message for rec in caplog.records)


def test_collect_telemetry_error_status_and_timezone_fallback_order(tmp_path: Path) -> None:
    telemetry_file = tmp_path / "runs.jsonl"
    records = [
        {
            "ts": "",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "first-no-ts",
        },
        {
            "ts": "not-a-timestamp",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "ERROR",
            "notes": "second-bad-ts",
        },
        {
            "ts": "2026-12-08T20:30:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "19:30 UTC",
        },
        {
            "ts": "2026-12-08T20:00:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "pass",
            "notes": "20:00 UTC (newest)",
        },
    ]
    telemetry_file.write_text(
        "\n".join(json.dumps(r) for r in records) + "\n",
        encoding="utf-8",
    )

    result = collect_telemetry(DashboardSettings(telemetry_file=telemetry_file))
    assert result.status == "ok"
    assert result.total_runs == 4
    assert result.ok_count == 2
    assert result.pass_count == 1
    assert result.fail_count == 1
    assert result.pass_rate_percent == 50.0
    assert result.success_rate_percent == 75.0
    assert [r.notes for r in result.runs] == [
        "20:00 UTC (newest)",
        "19:30 UTC",
        "second-bad-ts",
        "first-no-ts",
    ]


def test_collect_telemetry_invalid_utf8_degrades_gracefully(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    telemetry_file = tmp_path / "runs.jsonl"
    telemetry_file.write_bytes(b"\xff\xfe\x00invalid-utf8\n")

    with caplog.at_level(logging.WARNING):
        result = collect_telemetry(DashboardSettings(telemetry_file=telemetry_file))

    assert result.status == "unavailable"
    assert result.error is not None
    assert "Failed to read telemetry file" in result.error
    assert result.total_runs == 0
    assert result.runs == []
    assert any("Failed to read telemetry file" in rec.message for rec in caplog.records)
