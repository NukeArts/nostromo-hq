"""Tests for TKT-0140: Autonomous Audit Loops Meta-View (API, collector, GÖDEL, DES-1..DES-8)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.audit_loops import (
    MAX_LOOP_FILE_BYTES,
    _derive_bounce_count,
    collect_audit_loops,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.agents import CrewRunInfo, CrewRunsPayload
from nostromo_hq.models.audit_loops import AuditLoopHistoryEntry
from tests._static_bundle import materialized_app_js_path

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
HARNESS_PATH = Path(__file__).resolve().parent / "_audit_loops_meta_harness.js"


def _find_node_binary() -> str | None:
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


def _make_settings(tmp_path: Path) -> DashboardSettings:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    return DashboardSettings(
        workspace_dir=ws,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_log_dir=tmp_path / "crew-logs",
        crew_state_dir=tmp_path / "crew-state",
        crew_timeline_path=tmp_path / "crew-timeline.jsonl",
        autopilot_state_dir=tmp_path / "autopilot",
        uber_agent_chat_file=tmp_path / "uber-chat.json",
        uber_agent_uploads_dir=tmp_path / "uber-uploads",
        metrics_history_db=tmp_path / "metrics.db",
        metrics_sample_interval_sec=0.0,
        power_profile_file=tmp_path / "power-profile.json",
        security_loops_dir=tmp_path / "security-loops",
        refactor_loops_dir=tmp_path / "refactor-loops",
    )


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _hex_to_luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1, l2 = _hex_to_luminance(fg), _hex_to_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


# ---------------------------------------------------------------------------
# 1. Collector & API unit tests
# ---------------------------------------------------------------------------


def test_collect_audit_loops_empty_and_excludes_untouched_idle(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    _write_json(
        settings.security_loops_dir / "idle-app.json",
        {
            "project": "idle-app",
            "running": False,
            "round": 0,
            "phase": "idle",
            "history": [],
            "active_ticket_keys": [],
        },
    )
    payload = collect_audit_loops(settings)
    assert payload.total_count == 0
    assert payload.active_count == 0
    assert payload.loops == []
    assert payload.generated_at


def test_collect_audit_loops_aggregates_sorts_bounces_and_crew_slots(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    _write_json(
        settings.refactor_loops_dir / "alpha-web.json",
        {
            "project": "alpha-web",
            "running": False,
            "round": 3,
            "max_rounds": 3,
            "phase": "clean",
            "target_severity": "medium",
            "history": [
                {
                    "round": 1,
                    "counts": {"high": 3, "medium": 6, "total": 9},
                    "matching_count": 9,
                    "ticket_keys": ["TKT-0101"],
                },
                {
                    "round": 2,
                    "counts": {"high": 0, "medium": 2, "total": 2},
                    "matching_count": 2,
                    "ticket_keys": ["TKT-0102"],
                },
                {
                    "round": 3,
                    "counts": {"high": 0, "medium": 0, "total": 0},
                    "matching_count": 0,
                    "ticket_keys": [],
                },
            ],
            "active_ticket_keys": [],
            "started_at": "2026-12-13T10:00:00Z",
            "updated_at": "2026-12-13T10:30:00Z",
            "finished_at": "2026-12-13T10:30:00Z",
        },
    )

    _write_json(
        settings.security_loops_dir / "beta-api.json",
        {
            "project": "beta-api",
            "running": False,
            "round": 2,
            "max_rounds": 3,
            "phase": "stalled",
            "target_severity": "high",
            "history": [
                {
                    "round": 1,
                    "counts": {"critical": 1, "high": 2, "total": 3},
                    "matching_count": 3,
                    "ticket_keys": ["TKT-0201"],
                },
                {
                    "round": 2,
                    "counts": {"critical": 1, "high": 2, "total": 3},
                    "matching_count": 3,
                    "ticket_keys": [],
                },
            ],
            "active_ticket_keys": [],
            "friction_summary": "Stalled on Round 2: 3 matching findings unchanged.",
            "started_at": "2026-12-13T08:00:00Z",
            "updated_at": "2026-12-13T08:20:00Z",
            "finished_at": "2026-12-13T08:20:00Z",
        },
    )

    sec_mgr = app.state.security_audit_loop_manager
    with sec_mgr._lock:
        sec_mgr._states["gamma-svc"] = {
            "project": "gamma-svc",
            "running": True,
            "round": 2,
            "max_rounds": 5,
            "phase": "waiting_crews",
            "target_severity": "medium",
            "history": [
                {
                    "round": 1,
                    "counts": {"high": 4, "medium": 1, "total": 5},
                    "matching_count": 5,
                    "ticket_keys": ["TKT-0301"],
                },
                {
                    "round": 2,
                    "counts": {"high": 1, "medium": 0, "total": 1},
                    "matching_count": 1,
                    "ticket_keys": ["TKT-0302"],
                },
            ],
            "active_ticket_keys": ["TKT-0302"],
            "started_at": "2026-12-13T11:00:00Z",
            "updated_at": "2026-12-13T11:05:00Z",
            "finished_at": None,
            "friction_summary": None,
            "last_error": None,
        }
        sec_mgr._active_tokens["gamma-svc"] = "live-token-123"

    live_crews = CrewRunsPayload(
        status="ok",
        runs=[
            CrewRunInfo(
                ticket_id=302,
                ticket_key="TKT-0302",
                project="gamma-svc",
                status="running",
                started_at="2026-12-13T11:04:00Z",
                crew_id="Crew 1",
                current_stage="DEV",
            ),
            CrewRunInfo(
                ticket_id=999,
                ticket_key="TKT-0999",
                project="other-proj",
                status="running",
                started_at="2026-12-13T11:00:00Z",
                crew_id="Crew 2",
                current_stage="QA",
            ),
            CrewRunInfo(
                ticket_id=301,
                ticket_key="TKT-0301",
                project="gamma-svc",
                status="succeeded",
                started_at="2026-12-13T11:01:00Z",
                crew_id="Crew 1",
                current_stage="DONE",
            ),
        ],
    )
    app.state.crew_manager.list_runs = lambda: live_crews  # type: ignore[method-assign]

    client = TestClient(app)
    resp = client.get("/api/audit-loops")
    assert resp.status_code == 200
    body = resp.json()
    assert body["active_count"] == 1
    assert body["total_count"] == 3
    assert [item["project"] for item in body["loops"]] == ["gamma-svc", "alpha-web", "beta-api"]

    active_loop = body["loops"][0]
    assert active_loop["loop_type"] == "security"
    assert active_loop["running"] is True
    assert active_loop["phase"] == "waiting_crews"
    assert active_loop["bounce_count"] == 2
    assert active_loop["active_crew_slots"] == [
        {
            "crew_id": "Crew 1",
            "ticket_key": "TKT-0302",
            "stage": "DEV",
            "started_at": "2026-12-13T11:04:00Z",
        }
    ]

    assert body["loops"][1]["loop_type"] == "refactor"
    assert body["loops"][1]["bounce_count"] == 2
    assert body["loops"][2]["phase"] == "stalled"
    assert body["loops"][2]["bounce_count"] == 1

    dash_resp = client.get("/api/dashboard")
    assert dash_resp.status_code == 200
    dash_loops = dash_resp.json()["audit_loops"]
    assert dash_loops["active_count"] == 1
    assert dash_loops["total_count"] == 3
    assert [i["project"] for i in dash_loops["loops"]] == ["gamma-svc", "alpha-web", "beta-api"]


# ---------------------------------------------------------------------------
# 2. GÖDEL Probe: Symlinks, oversized JSON, corrupt JSON, stale running recovery
# ---------------------------------------------------------------------------


def test_godel_symlink_oversized_corrupt_and_stale_disk_loops_safe(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    sec_dir = settings.security_loops_dir
    sec_dir.mkdir(parents=True, exist_ok=True)

    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"project": "leak", "phase": "clean", "round": 1}), "utf-8")
    (sec_dir / "sym-proj.json").symlink_to(outside)
    (sec_dir / "dangling.json").symlink_to(tmp_path / "does-not-exist.json")

    big_pad = "x" * (MAX_LOOP_FILE_BYTES + 1024)
    (sec_dir / "oversized.json").write_text(
        json.dumps({"project": "oversized", "phase": "clean", "friction_summary": big_pad}),
        encoding="utf-8",
    )

    (sec_dir / "corrupt.json").write_text("{not valid json", encoding="utf-8")
    (sec_dir / "array.json").write_text("[1, 2, 3]", encoding="utf-8")
    (sec_dir / ".hidden.json").write_text(
        json.dumps({"project": ".hidden", "phase": "clean", "round": 1}), encoding="utf-8"
    )

    _write_json(
        sec_dir / "stale-crash.json",
        {
            "project": "stale-crash",
            "running": True,
            "round": 1,
            "phase": "waiting_crews",
            "history": [
                {
                    "round": 1,
                    "counts": {"high": 2},
                    "matching_count": 2,
                    "ticket_keys": ["TKT-0500"],
                }
            ],
            "active_ticket_keys": ["TKT-0500"],
            "started_at": "2026-12-13T09:00:00Z",
            "updated_at": "2026-12-13T09:05:00Z",
        },
    )

    external_dir = tmp_path / "external-ref-loops"
    external_dir.mkdir()
    _write_json(external_dir / "sneaky.json", {"project": "sneaky", "phase": "clean", "round": 1})
    settings.refactor_loops_dir.symlink_to(external_dir)

    client = TestClient(create_app(settings))
    resp = client.get("/api/audit-loops")
    assert resp.status_code == 200
    body = resp.json()

    assert body["total_count"] == 1
    assert body["active_count"] == 0
    recovered = body["loops"][0]
    assert recovered["project"] == "stale-crash"
    assert recovered["running"] is False
    assert recovered["phase"] == "stopped"
    assert recovered["active_ticket_keys"] == []
    assert "interrupted by a server restart" in (recovered["friction_summary"] or "")


# ---------------------------------------------------------------------------
# 3. Static CSS, HTML, Modularity, Contrast & Cache-Control Guardrails (DES-7)
# ---------------------------------------------------------------------------


def test_audit_loops_css_tokens_radii_hover_cls_and_file_budgets(tmp_path: Path) -> None:
    css_path = STATIC_DIR / "css" / "25-audit-loops-meta.css"
    js_path = STATIC_DIR / "js" / "38g-audit-loops-meta.js"
    svg_js_path = STATIC_DIR / "js" / "38h-audit-loops-meta-svg.js"
    collector_path = REPO_ROOT / "src" / "nostromo_hq" / "collectors" / "audit_loops.py"
    models_path = REPO_ROOT / "src" / "nostromo_hq" / "models" / "audit_loops.py"
    routes_path = REPO_ROOT / "src" / "nostromo_hq" / "routes" / "audit_loops.py"

    for path in (css_path, js_path, svg_js_path, collector_path, models_path, routes_path):
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{path.name} exceeded 800-line modularity budget ({line_count})"

    css_text = css_path.read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css_text), "Hard-coded hex color in CSS"
    assert not re.search(r"\brgba?\s*\(", css_text), "Hard-coded rgb()/rgba() in CSS"
    assert "999px" not in css_text, "Disallowed 999px pill radius in CSS"
    for expected in (
        "grid-column: span 12;",
        "border-radius: 12px;",
        "border-radius: 8px;",
        "border-radius: 6px;",
        "border-radius: 4px;",
        "border-radius: 50%;",
    ):
        assert expected in css_text

    hover_blocks = re.findall(r":hover[^{]*\{([^}]*)\}", css_text, re.DOTALL)
    assert hover_blocks
    for block in hover_blocks:
        for prop in ("padding", "border-width", "margin", "font-size", "display"):
            assert not re.search(rf"\b{prop}\s*:", block), f"Hover CLS mutation '{prop}' found"

    for path in (js_path, svg_js_path):
        js_text = path.read_text(encoding="utf-8")
        assert 'setAttribute("title"' not in js_text
        assert ".title =" not in js_text

    client = TestClient(create_app(_make_settings(tmp_path)))
    for url in ("/", "/static/app.js", "/static/styles.css"):
        r = client.get(url)
        assert r.status_code == 200
        assert r.headers.get("cache-control") == "no-cache"


def test_audit_loops_dual_theme_wcag_aa_contrast_and_bounce_derivation() -> None:
    """DES-7: Prove WCAG AA (>= 4.5:1) for every token pair in Dark & Light themes + bounce math."""
    base_css = (STATIC_DIR / "css" / "01-styles-part.css").read_text(encoding="utf-8")
    light_match = re.search(r'html\[data-theme="light"\]\s*\{([^}]+)\}', base_css, re.DOTALL)
    dark_match = re.search(r":root\s*\{([^}]+)\}", base_css, re.DOTALL)
    assert light_match and dark_match

    light = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", light_match.group(1)))
    dark = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", dark_match.group(1)))

    pairings = [
        ("--text-primary", "--bg-panel"),
        ("--text-primary", "--bg-card"),
        ("--text-primary", "--bg-hover"),
        ("--text-secondary", "--bg-card"),
        ("--text-muted", "--bg-card"),
        ("--text-muted", "--bg-input"),
        ("--ok-text", "--ok-bg"),
        ("--info-text", "--info-bg"),
        ("--meta-text", "--meta-bg"),
        ("--warn-text", "--warn-bg"),
        ("--danger-text", "--danger-bg"),
        ("--neutral-text", "--neutral-bg"),
    ]
    for theme_name, palette in (("dark", dark), ("light", light)):
        for fg_tok, bg_tok in pairings:
            ratio = _contrast_ratio(palette[fg_tok], palette[bg_tok])
            assert ratio >= 4.5, (
                f"{theme_name} theme {fg_tok} on {bg_tok} contrast {ratio:.2f} < 4.5"
            )

    assert _derive_bounce_count(phase="auditing", round_num=1, history=[]) == 0
    assert (
        _derive_bounce_count(
            phase="clean",
            round_num=1,
            history=[AuditLoopHistoryEntry(round=1, matching_count=0, ticket_keys=[])],
        )
        == 0
    )
    assert (
        _derive_bounce_count(
            phase="fixing",
            round_num=1,
            history=[AuditLoopHistoryEntry(round=1, matching_count=5, ticket_keys=[])],
        )
        == 1
    )
    assert (
        _derive_bounce_count(
            phase="waiting_crews",
            round_num=1,
            history=[AuditLoopHistoryEntry(round=1, matching_count=5, ticket_keys=["TKT-1"])],
        )
        == 1
    )
    assert (
        _derive_bounce_count(
            phase="clean",
            round_num=3,
            history=[
                AuditLoopHistoryEntry(round=1, matching_count=9, ticket_keys=["TKT-1"]),
                AuditLoopHistoryEntry(round=2, matching_count=2, ticket_keys=["TKT-2"]),
                AuditLoopHistoryEntry(round=3, matching_count=0, ticket_keys=[]),
            ],
        )
        == 2
    )


# ---------------------------------------------------------------------------
# 4. Node VM / DOM Rendering & Behavioral Verification (DES-1..DES-8 + GÖDEL)
# ---------------------------------------------------------------------------


def test_audit_loops_meta_frontend_des1_to_des8_and_godel_in_node() -> None:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("node binary not available for JS harness")

    app_js = materialized_app_js_path(STATIC_DIR)
    chk = subprocess.run(
        [node_bin, "--check", str(app_js)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert chk.returncode == 0, f"app.js syntax check failed:\n{chk.stderr}"

    proc = subprocess.run(
        [node_bin, str(HARNESS_PATH), str(app_js)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "ALL_DES_AND_GODEL_OK" in proc.stdout


def test_audit_loop_graph_nodes_wire_real_report_modal_handlers() -> None:
    svg_js = (STATIC_DIR / "js" / "38h-audit-loops-meta-svg.js").read_text(encoding="utf-8")
    assert "openProjectRefactorAuditReport" in svg_js
    assert "openProjectSecurityAuditReport" in svg_js
    assert "openRefactorAuditModal" not in svg_js
    assert "openSecurityAuditModal" not in svg_js
