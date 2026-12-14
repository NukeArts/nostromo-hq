"""Deterministic regression & structural checks for TKT-0248 backend refactor."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

from nostromo_hq.collectors._audit_base import FixTicketBatchSpec
from nostromo_hq.collectors.crew_history import StageSynthesisContext, _synthesize_stage_history
from nostromo_hq.collectors.cve_watchdog import DriftTicketContext, _create_or_reuse_drift_ticket
from nostromo_hq.collectors.dependencies_parsers import (
    _collect_uv_local_direct_deps,
    _parse_v2_lock_packages,
    parse_package_lock_json,
    parse_uv_lock,
)
from nostromo_hq.collectors.metrics_history import MetricsHistoryStore
from nostromo_hq.collectors.quality_chain import QualityChainManager
from nostromo_hq.collectors.timeline_sources import (
    _extract_transcript_turn_spans,
    _parse_crew_state_file,
)
from nostromo_hq.collectors.uber_handoff import _collect_handoff_context_sections
from nostromo_hq.collectors.workloads import _classify_agent_process_group
from nostromo_hq.models import UberAgentMessage, UberAgentState

REPO_ROOT = Path(__file__).resolve().parents[1]


def _max_nesting_depth(node: ast.AST) -> int:
    compound = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)

    def _walk(curr: ast.AST, depth: int) -> int:
        best = depth
        for child in ast.iter_child_nodes(curr):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            next_depth = depth + 1 if isinstance(child, compound) else depth
            best = max(best, _walk(child, next_depth))
        return best

    return _walk(node, 0)


def _get_func_node(rel_path: str, func_name: str) -> ast.FunctionDef:
    tree = ast.parse((REPO_ROOT / rel_path).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == func_name:
            return node
    raise AssertionError(f"Function {func_name} not found in {rel_path}")


def test_uv_lock_and_npm_v2_helpers() -> None:
    direct = _collect_uv_local_direct_deps(
        {
            "dependencies": [{"name": "FastAPI"}],
            "dev-dependencies": {"dev": [{"name": "PyTest"}]},
        }
    )
    assert direct == {"fastapi", "pytest"}

    uv_text = """
[[package]]
name = "demo"
version = "0.1.0"
source = { virtual = "." }
dependencies = [{ name = "FastAPI" }]

[[package]]
name = "fastapi"
version = "0.115.0"
source = { registry = "https://pypi.org/simple" }
"""
    pkgs, uv_direct = parse_uv_lock(uv_text, "uv.lock")
    assert uv_direct == {"fastapi"}
    assert len(pkgs) == 1
    assert pkgs[0].name == "fastapi"
    assert pkgs[0].version == "0.115.0"

    npm_pkgs, npm_direct = _parse_v2_lock_packages(
        {
            "": {"dependencies": {"React": "^19.0.0"}},
            "node_modules/react": {
                "version": "19.0.1",
                "resolved": "https://registry.npmjs.org/react/-/react-19.0.1.tgz",
            },
        },
        "package-lock.json",
    )
    assert npm_direct == {"react"}
    assert len(npm_pkgs) == 1
    assert npm_pkgs[0].version == "19.0.1"

    parsed_pkgs, parsed_direct = parse_package_lock_json(
        '{"packages": {"": {"devDependencies": {"vitest": "^2.0.0"}}, '
        '"node_modules/vitest": {"version": "2.1.0"}}}',
        "package-lock.json",
    )
    assert parsed_direct == {"vitest"}
    assert [p.name for p in parsed_pkgs] == ["vitest"]


def test_timeline_crew_state_and_transcript_helpers(tmp_path: Path) -> None:
    state_file = tmp_path / "TKT-0248.json"
    state_file.write_text(
        '{"crew_id": "Crew 6", "ticket_key": "TKT-0248", "project": "nostromo-hq", '
        '"status": "succeeded", "stage_timings": ['
        '{"stage": "DEV-C1", "started_at": "2026-12-14T10:00:00Z", '
        '"finished_at": "2026-12-14T10:05:00Z", "outcome": "ok"}]}',
        encoding="utf-8",
    )
    spans = _parse_crew_state_file(state_file, now_ts=1797243000.0)
    assert len(spans) == 1
    assert spans[0].crew_id == "Crew 6"
    assert spans[0].ticket_key == "TKT-0248"
    assert spans[0].stage == "DEV-C1"

    cloud, local, tokens, min_ts, max_ts = _extract_transcript_turn_spans(
        [
            {
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-14T10:00:00Z",
                "completed_at": "2026-12-14T10:00:10Z",
                "input_tokens": 100,
                "output_tokens": 25,
            },
            {
                "type": "GENERIC",
                "created_at": "2026-12-14T10:00:11Z",
                "completed_at": "2026-12-14T10:00:15Z",
                "content": "tool run",
            },
        ]
    )
    assert len(cloud) == 1
    assert len(local) == 1
    assert len(tokens) == 1
    assert min_ts is not None and max_ts is not None and max_ts > min_ts


def test_workloads_metrics_handoff_and_context_dataclasses(tmp_path: Path) -> None:
    procs = {
        10: {"cpu": 12.5, "rss_kb": 2048, "mem": 1.2, "comm": "pytest", "args": "pytest -q"},
        11: {"cpu": 5.0, "rss_kb": 1024, "mem": 0.5, "comm": "agy", "args": "/usr/bin/agy run"},
    }
    cpu, rss_kb, mem, tags = _classify_agent_process_group({10, 11}, procs, include_agy_tag=True)
    assert cpu == 17.5
    assert rss_kb == 3072
    assert round(mem, 1) == 1.7
    assert "agy" in tags

    pts = MetricsHistoryStore._downsample_history_rows(
        [(1000.0, 1.234, 2.0, 45.67, 12.34, 55.5, 60.0, 40.0, 0.0, 0.1, 0.2, 0.3, 10.0, 20.0, 990)]
    )
    assert len(pts) == 1
    assert pts[0].load_1m == 1.23
    assert pts[0].host_mem_pct == 45.7

    state = UberAgentState(conversation_id="conv-1")
    turns = [
        UberAgentMessage(
            id="m1",
            role="user",
            content="Check TKT-0248 please",
            timestamp="2026-12-14T10:00:00Z",
        )
    ]
    header, tickets, attachments = _collect_handoff_context_sections(
        state, turns, uploads_dir=tmp_path, is_delta=True
    )
    assert "TKT-0248" in tickets
    assert "delta (1 new turn)" in header
    assert attachments == []

    steps = _synthesize_stage_history(
        "DEV-C1",
        1,
        ["dev"],
        StageSynthesisContext(
            status="running",
            started_at="2026-12-14T10:00:00Z",
            updated_at="2026-12-14T10:01:00Z",
            finished_at=None,
            exit_code=None,
            skip_ui=True,
        ),
    )
    assert [s.stage for s in steps] == ["BOSS-PLAN", "DEV-C1"]

    assert DriftTicketContext.__dataclass_params__.frozen is True  # type: ignore[attr-defined]
    assert StageSynthesisContext.__dataclass_params__.frozen is True  # type: ignore[attr-defined]
    assert FixTicketBatchSpec.__dataclass_params__.frozen is True  # type: ignore[attr-defined]


def test_tkt0248_nesting_parameter_and_modularity_bounds() -> None:
    assert len(inspect.signature(_create_or_reuse_drift_ticket).parameters) == 4
    assert len(inspect.signature(_synthesize_stage_history).parameters) == 4
    assert len(inspect.signature(QualityChainManager._run_loop_stage).parameters) == 2

    nesting_targets = [
        ("src/nostromo_hq/collectors/dependencies_parsers.py", "parse_uv_lock", 3),
        ("src/nostromo_hq/collectors/dependencies_parsers.py", "parse_package_lock_json", 3),
        ("src/nostromo_hq/collectors/dependencies.py", "_discover_project_manifests", 3),
        ("src/nostromo_hq/collectors/timeline_sources.py", "_read_crew_state_dir", 3),
        ("src/nostromo_hq/collectors/timeline_sources.py", "_parse_transcript_file", 3),
        ("src/nostromo_hq/collectors/usage_quotas_transcripts.py", "parse_usage_transcript", 4),
    ]
    for rel_path, func_name, max_depth in nesting_targets:
        node = _get_func_node(rel_path, func_name)
        depth = _max_nesting_depth(node)
        assert depth <= max_depth, f"{rel_path}:{func_name} nesting depth {depth} > {max_depth}"

    route_targets = [
        ("src/nostromo_hq/routes/dependencies.py", "register_dependencies_routes", 80),
        ("src/nostromo_hq/routes/workspaces.py", "register_workspaces_routes", 80),
        ("src/nostromo_hq/routes/tickets.py", "register_tickets_routes", 80),
    ]
    for rel_path, func_name, max_lines in route_targets:
        node = _get_func_node(rel_path, func_name)
        span = (node.end_lineno or node.lineno) - node.lineno + 1
        assert span <= max_lines, f"{rel_path}:{func_name} is {span} lines (> {max_lines})"

    modified_modules = [
        "src/nostromo_hq/collectors/dependencies_parsers.py",
        "src/nostromo_hq/collectors/dependencies.py",
        "src/nostromo_hq/collectors/timeline_sources.py",
        "src/nostromo_hq/collectors/usage_quotas_transcripts.py",
        "src/nostromo_hq/collectors/design_studio_chat.py",
        "src/nostromo_hq/collectors/workloads.py",
        "src/nostromo_hq/collectors/metrics_history.py",
        "src/nostromo_hq/collectors/uber_handoff.py",
        "src/nostromo_hq/collectors/agents.py",
        "src/nostromo_hq/collectors/cve_watchdog.py",
        "src/nostromo_hq/collectors/crew_history.py",
        "src/nostromo_hq/collectors/_audit_base.py",
        "src/nostromo_hq/collectors/quality_chain.py",
        "src/nostromo_hq/routes/dependencies.py",
        "src/nostromo_hq/routes/workspaces.py",
        "src/nostromo_hq/routes/tickets.py",
    ]
    for rel_path in modified_modules:
        line_count = len((REPO_ROOT / rel_path).read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{rel_path} has {line_count} lines (> 800)"
