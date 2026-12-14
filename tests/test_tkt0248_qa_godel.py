"""Adversarial GÖDEL regression tests for TKT-0248 backend pipeline refactor."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI, HTTPException

from nostromo_hq.collectors import TicketsServiceError
from nostromo_hq.collectors.cve_watchdog import (
    DriftTicketContext,
    _create_or_reuse_drift_ticket,
)
from nostromo_hq.collectors.dependencies import _discover_project_manifests
from nostromo_hq.collectors.dependencies_parsers import (
    _collect_uv_local_direct_deps,
    _parse_v2_lock_packages,
    parse_uv_lock,
)
from nostromo_hq.collectors.timeline_sources import (
    _extract_transcript_turn_spans,
    _is_process_alive,
    _parse_crew_state_file,
)
from nostromo_hq.collectors.uber_handoff import _pack_handoff_turns
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import UberAgentMessage
from nostromo_hq.routes.dependencies import register_dependencies_routes
from nostromo_hq.routes.tickets import _call_tickets_action


def test_godel_manifest_discovery_symlink_escape_and_exact_cap(tmp_path: Path) -> None:
    """Symlinks outside project_root must be ignored and must not consume max_files slots."""
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_manifest = outside / "pyproject.toml"
    outside_manifest.write_text('[project]\nname = "secret"\n', encoding="utf-8")

    project = tmp_path / "proj"
    project.mkdir()
    (project / "pyproject.toml").write_text('[project]\nname = "root"\n', encoding="utf-8")
    sub = project / "sub"
    sub.mkdir()
    (sub / "package.json").write_text('{"name": "sub"}', encoding="utf-8")

    # Symlinked file escaping root, symlinked dir escaping root, and dangling symlink.
    (project / "requirements.txt").symlink_to(outside_manifest)
    (project / "escape_dir").symlink_to(outside)
    (project / "uv.lock").symlink_to(tmp_path / "does-not-exist.lock")

    # Exact cap == 2 valid manifests: no truncation warning should be emitted.
    found_exact, warnings_exact = _discover_project_manifests(project, max_files=2, max_depth=3)
    assert warnings_exact == []
    assert sorted(rel for _, rel, _ in found_exact) == ["pyproject.toml", "sub/package.json"]

    # Cap == 1 with 2 valid manifests: truncation warning must be emitted and return 1 item.
    found_capped, warnings_capped = _discover_project_manifests(project, max_files=1, max_depth=3)
    assert any("Reached manifest scan cap (1 files)" in w for w in warnings_capped)
    assert len(found_capped) == 1


def test_godel_lockfile_parsers_nested_scopes_links_and_malformed_uv() -> None:
    """Nested node_modules scoped packages, workspace links, and malformed uv.lock entries."""
    pkgs, direct = _parse_v2_lock_packages(
        {
            "": {"dependencies": {"@Scope/Pkg": "^1.0.0"}},
            "packages/local-ws": {"version": "0.0.1"},  # no node_modules marker
            "node_modules/local-link": {"version": "1.0.0", "link": True},
            "node_modules/outer/node_modules/@scope/pkg": {
                "version": "1.2.3",
                "resolved": "https://registry.example.test/@scope/pkg/-/pkg-1.2.3.tgz",
            },
        },
        "package-lock.json",
    )
    assert direct == {"@scope/pkg"}
    assert len(pkgs) == 1
    assert pkgs[0].name == "@scope/pkg"
    assert pkgs[0].source == "registry.example.test"

    # Malformed dev-dependencies entries should never raise.
    direct_uv = _collect_uv_local_direct_deps(
        {
            "dependencies": ["not-a-dict", {"name": 123}, {"name": "Starlette"}],
            "dev-dependencies": {
                "bad": "not-a-list",
                "ok": [{"name": "Ruff"}, {"missing": "name"}],
            },
        }
    )
    assert direct_uv == {"starlette", "ruff"}

    # Non-local git source must not be misclassified as local.
    uv_pkgs, uv_direct = parse_uv_lock(
        """
[[package]]
name = "custom-lib"
version = "0.4.0"
source = { git = "https://git.example.test/org/custom-lib.git" }
""",
        "uv.lock",
    )
    assert uv_direct == set()
    assert len(uv_pkgs) == 1
    assert uv_pkgs[0].source == "git.example.test"


def test_godel_timeline_bool_pid_dead_pid_and_reversed_transcript_bounds(tmp_path: Path) -> None:
    """Bool PID must not act as PID 1; dead PID flips running->failed; inverted spans dropped."""
    assert _is_process_alive(True) is True
    assert _is_process_alive(False) is True
    assert _is_process_alive(0) is False
    assert _is_process_alive(1) is False

    state_file = tmp_path / "TKT-9999.json"
    state_file.write_text(
        '{"crew_id": "Crew 6", "ticket_key": "TKT-9999", "status": "running", "pid": 1, '
        '"updated_at": "2026-12-14T10:10:00Z", "stage_timings": ['
        '{"stage": "DEV-C1", "started_at": "2026-12-14T10:00:00Z"}]}',
        encoding="utf-8",
    )
    spans = _parse_crew_state_file(state_file, now_ts=1797243600.0)
    assert len(spans) == 1
    assert spans[0].is_live is False
    assert spans[0].outcome == "failed"

    # Reversed completed_at < created_at and missing completed_at before USER_INPUT boundary
    # must not produce inverted or cross-turn cloud intervals.
    cloud, local, tokens, min_ts, max_ts = _extract_transcript_turn_spans(
        [
            {
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-14T10:05:00Z",
                "completed_at": "2026-12-14T10:04:00Z",
                "input_tokens": 50,
            },
            {
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-14T10:06:00Z",
            },
            {
                "type": "USER_INPUT",
                "created_at": "2026-12-14T10:09:00Z",
                "content": "next turn",
            },
        ]
    )
    assert cloud == []
    assert local == []
    assert len(tokens) == 1
    assert min_ts is not None and max_ts is not None and min_ts <= max_ts


def test_godel_drift_context_frozen_and_in_batch_idempotency(tmp_path: Path) -> None:
    """DriftTicketContext is frozen yet deduplicates repeat calls within the same batch."""
    settings = DashboardSettings(workspace_dir=tmp_path)
    ctx = DriftTicketContext(
        pkg_name="fastapi",
        ecosystem="pypi",
        norm_pkg="fastapi",
        target_version="0.115.0",
        title="[Dependencies][Drift] Align fastapi to 0.115.0",
        fleet_summary="0.110.0, 0.115.0",
        overnight=False,
        existing_tickets={},
    )
    with pytest.raises(FrozenInstanceError):
        ctx.overnight = True  # type: ignore[misc]

    created_calls: list[str] = []

    def _fake_create_ticket(_settings: DashboardSettings, **kwargs: object) -> SimpleNamespace:
        created_calls.append(str(kwargs["project"]))
        return SimpleNamespace(ticket_key="TKT-5555")

    with patch(
        "nostromo_hq.collectors.cve_watchdog.create_ticket", side_effect=_fake_create_ticket
    ):
        first = _create_or_reuse_drift_ticket(settings, "demo-proj", [("0.110.0", "uv.lock")], ctx)
        second = _create_or_reuse_drift_ticket(
            settings, "demo-proj", [("0.110.0", "pyproject.toml")], ctx
        )

    assert first.status == "created"
    assert first.ticket_id == "TKT-5555"
    assert second.status == "reused"
    assert second.ticket_id == "TKT-5555"
    assert created_calls == ["demo-proj"]


def test_godel_uber_handoff_utf8_byte_budget_and_route_aliases(tmp_path: Path) -> None:
    """Multibyte UTF-8 packing respects byte cap; stacked dependency route aliases stay mounted."""
    turns = [
        UberAgentMessage(
            id="m1",
            role="user",
            content="🚀" * 40,
            timestamp="2026-12-14T10:00:00Z",
        )
    ]
    packed = _pack_handoff_turns(turns, remaining_budget=40)
    assert len(packed) == 1
    assert len(packed[0].encode("utf-8")) <= 40

    # Budget too small for prefix + 16 bytes returns empty list cleanly.
    assert _pack_handoff_turns(turns, remaining_budget=10) == []

    # Stacked route aliases in routes/dependencies.py must all remain registered.
    app = FastAPI()
    register_dependencies_routes(app, settings=DashboardSettings(workspace_dir=tmp_path))
    paths = {getattr(route, "path", "") for route in app.routes}
    for expected in (
        "/api/dependencies/cve-status",
        "/api/dependencies/cve-report",
        "/api/dependencies/cve-scan",
        "/api/dependencies/cve-check",
        "/api/dependencies/cve-ticket",
        "/api/dependencies/create-tickets",
    ):
        assert expected in paths

    # Ticket route helper must preserve TicketsServiceError status_code and detail.
    with pytest.raises(HTTPException) as exc_info:
        _call_tickets_action(lambda: (_ for _ in ()).throw(TicketsServiceError(409, "conflict")))
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "conflict"
