"""Deterministic tests for telemetry-calibrated ticket effort & Nightly Advisor (TKT-0107)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.ticket_estimator import (
    collect_ticket_estimates,
    estimate_ticket,
    load_telemetry_baseline,
)
from nostromo_hq.collectors.tickets import TicketsServiceError
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketSummary


def _make_settings(tmp_path: Path) -> DashboardSettings:
    ws = tmp_path / "workspace"
    ws.mkdir(exist_ok=True)
    crew_state_dir = tmp_path / "crew-state"
    crew_state_dir.mkdir(exist_ok=True)
    return DashboardSettings(
        workspace_dir=ws,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=crew_state_dir,
        metrics_history_db=tmp_path / "metrics.db",
        metrics_sample_interval_sec=0.0,
    )


def _sample_ticket_dict(
    ticket_id: int = 1,
    *,
    project: str = "nostromo-hq",
    ticket_type: str = "task",
    title: str = "Sample ticket",
    description: str = "",
    status: str = "open",
    overnight: bool = False,
    branch: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": ticket_id,
        "ticket_key": f"TKT-{ticket_id:04d}",
        "project": project,
        "type": ticket_type,
        "title": title,
        "description": description,
        "status": status,
        "priority": 0,
        "overnight": overnight,
        "branch": branch,
        "commit_hash": None,
        "created_at": "2026-12-13T10:00:00Z",
        "updated_at": "2026-12-13T10:05:00Z",
    }
    if extra:
        data.update(extra)
    return data


def _sample_ticket(**kwargs: Any) -> TicketSummary:
    return TicketSummary.model_validate(_sample_ticket_dict(**kwargs))


def _find_node_binary() -> str:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    raise AssertionError("Node.js runtime not found for deterministic JS verification")


def test_telemetry_calibration_from_crew_state_and_runs_jsonl(tmp_path: Path) -> None:
    """Calibrates duration ranges from local crew-state JSON + runs.jsonl baselines."""
    settings = _make_settings(tmp_path)

    # 3 completed runs for nostromo-hq feature (~40 min each via total_duration_sec & timestamps)
    (settings.crew_state_dir / "TKT-0001.json").write_text(
        json.dumps(
            {
                "project": "nostromo-hq",
                "status": "succeeded",
                "branch": "feat/TKT-0001-dashboard-feature",
                "total_duration_sec": 2400,
            }
        ),
        encoding="utf-8",
    )
    (settings.crew_state_dir / "TKT-0002.json").write_text(
        json.dumps(
            {
                "project": "nostromo-hq",
                "status": "succeeded",
                "branch": "feat/TKT-0002-another-feature",
                "total_duration_sec": None,
                "started_at": "2026-12-12T10:00:00+00:00",
                "finished_at": "2026-12-12T10:42:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    (settings.crew_state_dir / "TKT-0003.json").write_text(
        json.dumps(
            {
                "project": "nostromo-hq",
                "status": "succeeded",
                "branch": "fix/TKT-0003-small-fix",
                "total_duration_sec": 720,
            }
        ),
        encoding="utf-8",
    )
    # Failed or running runs should not skew completed duration samples
    (settings.crew_state_dir / "TKT-0004.json").write_text(
        json.dumps(
            {
                "project": "nostromo-hq",
                "status": "running",
                "branch": "feat/TKT-0004-in-flight",
                "total_duration_sec": 9999,
            }
        ),
        encoding="utf-8",
    )

    # runs.jsonl adds project cycle/failure signals
    runs_lines = [
        json.dumps(
            {
                "ts": "2026-12-12T10:00:00Z",
                "project": "nostromo-hq",
                "role": "dev",
                "status": "ok",
                "notes": "TKT-0001 cycle 1",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-12T10:15:00Z",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "fail",
                "notes": "TKT-0001 failed",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-12T10:30:00Z",
                "project": "nostromo-hq",
                "role": "dev",
                "status": "ok",
                "notes": "TKT-0001 cycle 2",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-12T10:40:00Z",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "pass",
                "notes": "TKT-0001 passed",
            }
        ),
    ]
    settings.telemetry_file.write_text("\n".join(runs_lines) + "\n", encoding="utf-8")

    baseline = load_telemetry_baseline(settings)
    assert baseline.total_duration_samples == 3
    assert baseline.project_avg_cycles["nostromo-hq"] == 2.0
    assert baseline.project_fail_rate["nostromo-hq"] == pytest.approx(0.25)

    feat_ticket = _sample_ticket(
        ticket_id=10,
        project="nostromo-hq",
        ticket_type="feature",
        title="Add interactive filter panel",
        description="Build interactive filter controls with visual layout updates.",
    )
    est_feat = estimate_ticket(feat_ticket, baseline=baseline)
    assert est_feat.calibration_source == "telemetry"
    assert est_feat.sample_count == 2
    assert 1 <= est_feat.est_minutes_min <= est_feat.est_minutes_max
    # Observed ~41m feature baseline + friction bump -> clearly above 30m
    assert est_feat.est_minutes_min >= 30
    assert est_feat.est_label.startswith("~")

    bug_ticket = _sample_ticket(
        ticket_id=11,
        project="nostromo-hq",
        ticket_type="bug",
        title="Fix tooltip alignment",
        description="Minor CSS alignment fix for hover tooltip.",
    )
    est_bug = estimate_ticket(bug_ticket, baseline=baseline)
    assert est_bug.calibration_source == "telemetry"
    assert est_bug.sample_count >= 1
    assert est_bug.est_minutes_max < est_feat.est_minutes_max


def test_corrupt_missing_and_malformed_telemetry_fallback_cleanly(tmp_path: Path) -> None:
    """Missing, empty, corrupt, or truncated crew-state & runs.jsonl fall back cleanly."""
    # Case 1: completely missing directory and file
    missing_settings = DashboardSettings(
        workspace_dir=tmp_path,
        crew_state_dir=tmp_path / "does-not-exist",
        telemetry_file=tmp_path / "missing-runs.jsonl",
    )
    ticket = _sample_ticket(ticket_id=1, ticket_type="task", title="Add helper function")
    est_missing = estimate_ticket(ticket, settings=missing_settings)
    assert est_missing.calibration_source == "default"
    assert est_missing.sample_count == 0
    assert 1 <= est_missing.est_minutes_min <= est_missing.est_minutes_max

    # Case 2: corrupt / truncated / weird JSON files and malformed runs.jsonl
    settings = _make_settings(tmp_path)
    (settings.crew_state_dir / "truncated.json").write_text('{"status": "succeeded",', "utf-8")
    (settings.crew_state_dir / "list.json").write_text("[1, 2, 3]", encoding="utf-8")
    (settings.crew_state_dir / "bad_types.json").write_text(
        json.dumps(
            {
                "status": "succeeded",
                "total_duration_sec": True,
                "started_at": "not-a-date",
                "finished_at": "still-not-a-date",
            }
        ),
        encoding="utf-8",
    )
    (settings.crew_state_dir / "outlier.json").write_text(
        json.dumps({"status": "succeeded", "total_duration_sec": 9999999}),
        encoding="utf-8",
    )
    (settings.crew_state_dir / "binary.json").write_bytes(b"\xff\xfe\x00\x01corrupt")
    settings.telemetry_file.write_bytes(
        b'not json at all\n[]\n{"project": 123}\n\xff\xfe\n{"truncated":\n'
    )

    est_corrupt = estimate_ticket(ticket, settings=settings)
    assert est_corrupt.calibration_source == "default"
    assert est_corrupt.sample_count == 0
    assert 1 <= est_corrupt.est_minutes_min <= est_corrupt.est_minutes_max


def test_scoring_and_overnight_recommendation_logic() -> None:
    """High-effort internal refactors recommend Overnight; quick UI bugs recommend Daytime."""
    refactor_ticket = _sample_ticket(
        ticket_id=101,
        ticket_type="refactor",
        title="Refactor backend collectors and split monolith modules across repos",
        description=(
            "## Scope\n"
            "- Extract collector pipeline into focused internal modules\n"
            "- Clean up dead code and duplicate helpers\n"
            "- Migrate logging and telemetry schema\n"
            "- Add comprehensive unit test suite coverage\n"
            "- Run batch lint and formatting audit across all files\n"
        ),
    )
    est_refactor = estimate_ticket(refactor_ticket)
    assert est_refactor.complexity == "high"
    assert est_refactor.human_benefit == "low"
    assert est_refactor.recommend_overnight is True
    assert est_refactor.recommendation_label == "Overnight"
    assert est_refactor.recommendation_reason
    assert 1 <= est_refactor.est_minutes_min <= est_refactor.est_minutes_max

    batch_chore = _sample_ticket(
        ticket_id=102,
        ticket_type="chore",
        title="Batch dependency upgrade and security audit cleanup",
        description=(
            "- Upgrade Python dependencies and regenerate lockfile\n"
            "- Run batch security audit and clean up internal cron scripts\n"
            "- Update CI lint and ruff checks across internal tools\n"
            "- Verify unit tests pass with zero warnings\n"
        ),
    )
    est_chore = estimate_ticket(batch_chore)
    assert est_chore.human_benefit == "low"
    assert est_chore.recommend_overnight is True
    assert est_chore.recommendation_label == "Overnight"

    ui_bug = _sample_ticket(
        ticket_id=103,
        ticket_type="bug",
        title="Fix dark mode tooltip clipping on Boss card hover",
        description="Hovering a Boss ticket badge clips the tooltip text in light and dark mode.",
    )
    est_bug = estimate_ticket(ui_bug)
    assert est_bug.human_benefit == "high"
    assert est_bug.recommend_overnight is False
    assert est_bug.recommendation_label == "Daytime"
    assert 1 <= est_bug.est_minutes_min <= est_bug.est_minutes_max

    ui_feature = _sample_ticket(
        ticket_id=104,
        ticket_type="feature",
        title="Add interactive theme preview modal and contrast checker button",
        description="Users click the button to open a responsive modal and test dark/light UI.",
    )
    est_ui_feat = estimate_ticket(ui_feature)
    assert est_ui_feat.human_benefit == "high"
    assert est_ui_feat.recommend_overnight is False
    assert est_ui_feat.recommendation_label == "Daytime"


def test_api_contract_route_precedence_and_foreign_estimate_safety(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies /api/tickets/estimates precedence, ticket endpoints, and foreign estimate safety."""
    settings = _make_settings(tmp_path)
    (settings.crew_state_dir / "TKT-0050.json").write_text(
        json.dumps(
            {
                "project": "nostromo-hq",
                "status": "succeeded",
                "branch": "refactor/TKT-0050-cleanup",
                "total_duration_sec": 2100,
            }
        ),
        encoding="utf-8",
    )

    open_refactor = _sample_ticket_dict(
        1,
        ticket_type="refactor",
        title="Refactor internal pipeline and batch cleanup",
        description="- Split monolith\n- Clean up internal scripts\n- Add unit tests\n- Audit lint",
        status="open",
        # Upstream foreign schema (e.g., from sibling TKT-0106) must never crash validation
        extra={"estimate": {"foreign_effort": "XL", "bogus": 42}},
    )
    open_bug = _sample_ticket_dict(
        2,
        ticket_type="bug",
        title="Fix tooltip hover overlap in dark mode",
        description="Tooltip clips button label.",
        status="in_progress",
        # Upstream explicit null estimate must be replaced with local calibrated estimate
        extra={"estimate": None},
    )
    done_ticket = _sample_ticket_dict(
        3,
        ticket_type="task",
        title="Completed ticket",
        status="done",
        extra={"estimate": {"unexpected": True}},
    )

    def fake_request_json(
        url: str,
        *,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        timeout: float = 4.5,
    ) -> dict[str, Any]:
        if method == "GET" and url.endswith("/api/tickets"):
            return {
                "tickets": [open_refactor, open_bug, done_ticket],
                "total": 3,
                "projects": ["nostromo-hq"],
            }
        if method == "GET" and url.endswith("/api/tickets/TKT-0001"):
            return {**open_refactor, "context": []}
        if method == "GET" and url.endswith("/api/tickets/3"):
            return {**done_ticket, "context": []}
        if method == "POST" and url.endswith("/api/tickets/TKT-0001/overnight"):
            return {**open_refactor, "overnight": True, "context": []}
        if method == "POST" and url.endswith("/api/tickets/TKT-0001/overnight/remove"):
            return {**open_refactor, "overnight": False, "context": []}
        raise AssertionError(f"Unexpected upstream call: {method} {url}")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fake_request_json)

    app = create_app(settings=settings)
    with TestClient(app) as client:
        # 1. /api/tickets/estimates MUST NOT be shadowed by /api/tickets/{ticket_id}
        r_est = client.get("/api/tickets/estimates")
        assert r_est.status_code == 200
        est_body = r_est.json()
        assert est_body["status"] == "ok"
        assert est_body["calibration_source"] == "telemetry"
        assert est_body["sample_count"] == 1
        assert est_body["total"] == 2
        assert "TKT-0001" in est_body["estimates"]
        assert "TKT-0002" in est_body["estimates"]
        assert "TKT-0003" not in est_body["estimates"]
        assert est_body["estimates"]["TKT-0001"]["recommend_overnight"] is True
        assert est_body["estimates"]["TKT-0002"]["recommend_overnight"] is False

        # 2. /api/tickets returns calibrated estimates for non-done and null for done
        r_list = client.get("/api/tickets")
        assert r_list.status_code == 200
        tickets_by_key = {t["ticket_key"]: t for t in r_list.json()["tickets"]}
        assert tickets_by_key["TKT-0001"]["estimate"]["recommend_overnight"] is True
        assert tickets_by_key["TKT-0002"]["estimate"]["recommendation_label"] == "Daytime"
        assert tickets_by_key["TKT-0003"]["estimate"] is None

        # 3. /api/tickets/{ticket_id} lookup still works cleanly
        r_detail = client.get("/api/tickets/TKT-0001")
        assert r_detail.status_code == 200
        assert r_detail.json()["ticket_key"] == "TKT-0001"
        assert r_detail.json()["estimate"]["complexity"] in {"medium", "high"}

        r_done = client.get("/api/tickets/3")
        assert r_done.status_code == 200
        assert r_done.json()["estimate"] is None

        # 4. Overnight toggle responses retain fresh calibrated estimates
        r_on = client.post("/api/tickets/TKT-0001/overnight")
        assert r_on.status_code == 200
        assert r_on.json()["overnight"] is True
        assert r_on.json()["estimate"]["recommend_overnight"] is True

        r_off = client.post("/api/tickets/TKT-0001/overnight/remove")
        assert r_off.status_code == 200
        assert r_off.json()["overnight"] is False
        assert r_off.json()["estimate"]["recommend_overnight"] is True

        # 5. /api/dashboard embeds tickets with estimates
        r_dash = client.get("/api/dashboard")
        assert r_dash.status_code == 200
        dash_tickets = {t["ticket_key"]: t for t in r_dash.json()["tickets"]["tickets"]}
        assert dash_tickets["TKT-0001"]["estimate"] is not None
        assert dash_tickets["TKT-0003"]["estimate"] is None


def test_estimates_endpoint_degrades_cleanly_when_tickets_offline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/tickets/estimates degrades to unavailable instead of 500 when offline."""
    settings = _make_settings(tmp_path)

    def fail_request_json(_url: str, **_: Any) -> Any:
        raise TicketsServiceError(503, "Tickets service unreachable")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fail_request_json)
    payload = collect_ticket_estimates(settings)
    assert payload.status == "unavailable"
    assert payload.total == 0
    assert payload.estimates == {}


def test_frontend_static_guardrails_css_tokens_and_file_sizes(tmp_path: Path) -> None:
    """Verifies CSS token discipline, zero hardcoded hex, zero bad DOM patterns, and file sizes."""
    repo_root = Path(__file__).resolve().parents[1]
    css_path = repo_root / "src" / "nostromo_hq" / "static" / "css" / "22-ticket-estimator.css"
    js_path = repo_root / "src" / "nostromo_hq" / "static" / "js" / "38c-ticket-estimator.js"
    estimator_py = repo_root / "src" / "nostromo_hq" / "collectors" / "ticket_estimator.py"

    # Line count budget (<= 800 lines on all new & touched source files)
    for src_file in (
        estimator_py,
        css_path,
        js_path,
        repo_root / "src" / "nostromo_hq" / "models" / "agents.py",
        repo_root / "src" / "nostromo_hq" / "collectors" / "tickets.py",
        repo_root / "src" / "nostromo_hq" / "routes" / "operations.py",
        repo_root / "src" / "nostromo_hq" / "static" / "js" / "27-render-boss-ticket-detail.js",
        repo_root / "src" / "nostromo_hq" / "static" / "js" / "28-navigate-to-board-artifact.js",
    ):
        line_count = len(src_file.read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{src_file.name} exceeds 800 lines ({line_count})"

    css_text = css_path.read_text(encoding="utf-8")
    # Zero hardcoded hex or rgb/rgba colors in 22-ticket-estimator.css
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", css_text) is None
    assert re.search(r"\brgba?\s*\(", css_text) is None
    assert "font-variant-numeric: tabular-nums;" in css_text
    assert "999px" not in css_text
    assert "border-radius: 4px;" in css_text
    assert "@media (max-width: 720px)" in css_text
    assert "min-height: 36px;" in css_text
    assert ":hover" not in css_text  # Zero hover layout/geometry mutations

    js_text = js_path.read_text(encoding="utf-8")
    assert "innerHTML" not in js_text
    assert "btn-primary" not in js_text
    assert re.search(r'(?:createElement|el)\s*\(\s*["\'](?:input|a)["\']', js_text) is None
    assert re.search(r'\.setAttribute\s*\(\s*["\']title["\']', js_text) is None

    app = create_app(settings=_make_settings(tmp_path))
    with TestClient(app) as client:
        html = client.get("/").text
        bundled_js = client.get("/static/app.js").text
        bundled_css = client.get("/static/styles.css").text

        assert 'id="boss-effort-advisor"' in html
        assert ".boss-ticket-estimate-pill" in bundled_css
        assert ".boss-effort-advisor.is-nightly-rec" in bundled_css
        assert "buildBossTicketEstimatePill" in bundled_js
        assert "renderBossEffortAdvisor" in bundled_js

    node_bin = _find_node_binary()
    out_js = tmp_path / "bundled.js"
    out_js.write_text(bundled_js, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, "--check", str(out_js)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
