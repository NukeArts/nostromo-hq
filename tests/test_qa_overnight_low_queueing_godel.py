"""Adversarial QA GÖDEL Check regression tests for TKT-0298 overnight LOW queueing."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import tickets
from nostromo_hq.collectors.overnight_pool import (
    load_overnight_pool_state,
    overnight_low_queue_enabled,
    update_overnight_pool_state,
)
from nostromo_hq.collectors.quality_chain import QualityChainManager
from nostromo_hq.models.agents import OvernightPoolUpdate
from tests._test_helpers import make_settings
from tests.test_quality_chain import _FakeCveManager, _FakeLoopManager, _wait_chain_terminal


def _make_overnight_app(
    tmp_path: Path, *, projects: tuple[str, ...] = ("demo-app",)
) -> tuple[TestClient, QualityChainManager, dict[str, Path]]:
    settings = make_settings(tmp_path, projects=projects)
    app = create_app(settings)
    manager = app.state.quality_chain_manager
    manager._head_resolver = lambda _dir: "c" * 40
    manager._refactor_mgr = _FakeLoopManager()
    manager._security_mgr = _FakeLoopManager()
    manager._cve_mgr = _FakeCveManager()
    manager._poll_interval_sec = 0.01
    boards: dict[str, Path] = {}
    for proj in projects:
        board = settings.workspace_dir / proj / ".agent-board"
        board.mkdir(exist_ok=True)
        boards[proj] = board
    return TestClient(app), manager, boards


def _ticket_row(ticket_id: int, **fields: Any) -> dict[str, Any]:
    return {
        "id": ticket_id,
        "ticket_key": f"TKT-{ticket_id:04d}",
        "project": "demo-app",
        "type": "task",
        "status": "open",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
        **fields,
    }


def test_godel_medium_plus_in_report_blocks_low_queueing_even_when_loops_report_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unstated invariant: persisted MEDIUM+ findings on disk must abort LOW queueing."""
    client, manager, boards = _make_overnight_app(tmp_path)
    board = boards["demo-app"]
    (board / "REFACTOR_AUDIT.md").write_text(
        "#### [MEDIUM] Unresolved medium refactor debt\n#### [LOW] Minor naming cleanup\n"
    )
    (board / "SECURITY_AUDIT.md").write_text("#### [LOW] Tighten docs note\n")

    created: list[dict[str, Any]] = []

    def fake_request(_url: str, *, method: str = "GET", body: Any = None, **_kw: Any) -> Any:
        if method == "POST":
            created.append(body)
            return _ticket_row(1, **body)
        return {"tickets": [], "total": 0}

    monkeypatch.setattr(tickets, "_request_json", fake_request)

    res = client.post("/api/quality-chains/run-overnight", json={"target_severity": "low"})
    assert res.status_code == 200
    assert res.json()["started"] == ["demo-app"]

    terminal = _wait_chain_terminal(manager, "demo-app")
    assert terminal["stage"] == "failed"
    assert "MEDIUM or higher" in (terminal["last_error"] or "")
    assert created == []
    assert manager._states["demo-app"].get("last_overnight_low_commit") is None


def test_godel_missing_or_symlinked_report_fails_cleanly_without_creating_tickets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing or symlinked audit reports must fail LOW queueing safely without partial state."""
    client, manager, boards = _make_overnight_app(tmp_path)
    board = boards["demo-app"]
    (board / "REFACTOR_AUDIT.md").write_text("#### [LOW] Minor cleanup\n")
    outside = tmp_path / "outside_secret.md"
    outside.write_text("#### [LOW] Escaped symlink finding\n")
    (board / "SECURITY_AUDIT.md").symlink_to(outside)

    created: list[dict[str, Any]] = []
    monkeypatch.setattr(
        tickets,
        "_request_json",
        lambda _url, *, method="GET", body=None, **_kw: (
            created.append(body) or _ticket_row(1, **body)
            if method == "POST"
            else {"tickets": [], "total": 0}
        ),
    )

    res = client.post("/api/quality-chains/run-overnight", json={"target_severity": "low"})
    assert res.status_code == 200
    terminal = _wait_chain_terminal(manager, "demo-app")
    assert terminal["stage"] == "failed"
    assert (terminal["last_error"] or "").startswith("LOW queueing failed:")
    assert created == []
    assert manager._states["demo-app"].get("last_overnight_low_commit") is None


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"tickets": [], "total": 5},  # truncated pagination — must not infinite loop
        {"tickets": []},  # missing total
        {"total": 0},  # missing tickets
        None,  # non-dict payload
        {"tickets": "not-a-list", "total": 1},
    ],
)
def test_godel_list_project_tickets_rejects_malformed_or_truncated_pagination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_payload: Any
) -> None:
    """Malformed ticket API responses must raise 502 rather than looping or causing duplicates."""
    settings = make_settings(tmp_path, projects=("demo-app",))
    calls = 0

    def fake_request(_url: str, **_kw: Any) -> Any:
        nonlocal calls
        calls += 1
        assert calls <= 2, "Pagination loop did not terminate on malformed response"
        return bad_payload

    monkeypatch.setattr(tickets, "_request_json", fake_request)
    with pytest.raises(tickets.TicketsServiceError) as exc_info:
        tickets.list_project_tickets(settings, "demo-app")
    assert exc_info.value.status_code == 502


def test_godel_trigger_and_severity_boundaries_and_strict_api_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Manual chains and non-medium/low overnight chains must not trigger overnight LOW queueing."""
    client, manager, boards = _make_overnight_app(tmp_path)
    board = boards["demo-app"]
    (board / "REFACTOR_AUDIT.md").write_text("#### [LOW] Minor cleanup\n")
    (board / "SECURITY_AUDIT.md").write_text("#### [LOW] Minor security doc note\n")

    # Enable saved policy
    update_overnight_pool_state(
        manager._settings, OvernightPoolUpdate(queue_low_to_overnight_pool=True)
    )

    created: list[dict[str, Any]] = []
    monkeypatch.setattr(
        tickets,
        "_request_json",
        lambda _url, *, method="GET", body=None, **_kw: (
            created.append(body) or _ticket_row(1, **body)
            if method == "POST"
            else {"tickets": [], "total": 0}
        ),
    )

    # 1. Strict API validation rejects unsupported severities and non-bool policy values
    assert (
        client.post(
            "/api/quality-chains/run-overnight", json={"target_severity": "high"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/autopilot/overnight", json={"queue_low_to_overnight_pool": "true"}
        ).status_code
        == 422
    )
    assert (
        client.post("/api/autopilot/overnight", json={"queue_low_to_overnight_pool": 1}).status_code
        == 422
    )

    # 2. Manual chain with target_severity="low" runs loops at "low" and does NOT queue overnight
    res_manual = client.post(
        "/api/projects/demo-app/quality-chain/start",
        json={"trigger": "manual", "target_severity": "low", "force": True},
    )
    assert res_manual.status_code == 200
    assert _wait_chain_terminal(manager, "demo-app")["stage"] == "clean"
    assert manager._refactor_mgr.started_severities == ["low"]
    assert manager._security_mgr.started_severities == ["low"]
    assert created == []

    # 3. Overnight chain with target_severity="high" ignores saved LOW policy
    res_high = client.post(
        "/api/projects/demo-app/quality-chain/start",
        json={"trigger": "overnight", "target_severity": "high", "force": True},
    )
    assert res_high.status_code == 200
    assert _wait_chain_terminal(manager, "demo-app")["stage"] == "clean"
    assert manager._refactor_mgr.started_severities[-1] == "high"
    assert manager._security_mgr.started_severities[-1] == "high"
    assert created == []


def test_godel_done_batch_requeues_while_active_in_progress_case_variant_dedupes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Done batch tickets must not block fresh batches; active case-variants must dedupe."""
    client, manager, boards = _make_overnight_app(tmp_path)
    board = boards["demo-app"]
    (board / "REFACTOR_AUDIT.md").write_text("#### [LOW] Fresh refactor note\n")
    (board / "SECURITY_AUDIT.md").write_text("#### [LOW] Fresh security note\n")

    rows = [
        # Historical done Refactor batch should NOT block a new Refactor batch
        _ticket_row(1, title="[Refactor][LOW] Remaining audit findings", status="done"),
        # Active in_progress Security batch (mixed case) MUST block duplicate batch
        _ticket_row(2, title="[security][low] remaining audit findings", status="in_progress"),
    ]
    created: list[dict[str, Any]] = []

    def fake_request(_url: str, *, method: str = "GET", body: Any = None, **_kw: Any) -> Any:
        if method == "POST":
            created.append(body)
            row = _ticket_row(len(rows) + 1, **body)
            rows.append(row)
            return row
        return {"tickets": rows, "total": len(rows)}

    monkeypatch.setattr(tickets, "_request_json", fake_request)

    res = client.post("/api/quality-chains/run-overnight", json={"target_severity": "low"})
    assert res.status_code == 200
    assert _wait_chain_terminal(manager, "demo-app")["stage"] == "clean"
    assert [t["title"] for t in created] == ["[Refactor][LOW] Remaining audit findings"]
    assert created[0]["overnight"] is True


def test_godel_legacy_corrupt_overnight_config_and_multi_project_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Corrupt non-bool config defaults to False; multi-project batching stays isolated."""
    client, manager, boards = _make_overnight_app(tmp_path, projects=("alpha-app", "beta-app"))
    cfg_path = manager._settings.crew_state_dir.parent / "overnight-pool.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        json.dumps({"enabled": True, "queue_low_to_overnight_pool": "yes"}),
        encoding="utf-8",
    )
    assert overnight_low_queue_enabled(manager._settings) is False
    assert load_overnight_pool_state(manager._settings).queue_low_to_overnight_pool is False

    for proj in ("alpha-app", "beta-app"):
        (boards[proj] / "REFACTOR_AUDIT.md").write_text(f"#### [LOW] Cleanup for {proj}\n")
        (boards[proj] / "SECURITY_AUDIT.md").write_text(f"#### [LOW] Harden docs for {proj}\n")

    rows = [
        _ticket_row(
            1,
            project="alpha-app",
            title="[Refactor][LOW] Remaining audit findings",
            status="open",
        )
    ]
    created: list[dict[str, Any]] = []

    def fake_request(url: str, *, method: str = "GET", body: Any = None, **_kw: Any) -> Any:
        if method == "POST":
            created.append(body)
            row = _ticket_row(len(rows) + 1, **body)
            rows.append(row)
            return row
        query = parse_qs(urlsplit(url).query)
        proj_filter = (query.get("project") or [None])[0]
        matched = [r for r in rows if proj_filter is None or r["project"] == proj_filter]
        return {"tickets": matched, "total": len(matched)}

    monkeypatch.setattr(tickets, "_request_json", fake_request)

    res = client.post(
        "/api/quality-chains/run-overnight",
        json={"max_concurrent": 2, "target_severity": "low"},
    )
    assert res.status_code == 200
    assert sorted(res.json()["started"]) == ["alpha-app", "beta-app"]

    deadline = time.monotonic() + 5.0
    for proj in ("alpha-app", "beta-app"):
        remaining = max(0.5, deadline - time.monotonic())
        terminal = _wait_chain_terminal(manager, proj, timeout=remaining)
        assert terminal["stage"] == "clean"

    created_pairs = sorted((t["project"], t["title"]) for t in created)
    assert created_pairs == [
        ("alpha-app", "[Security][LOW] Remaining audit findings"),
        ("beta-app", "[Refactor][LOW] Remaining audit findings"),
        ("beta-app", "[Security][LOW] Remaining audit findings"),
    ]
    assert all(t["overnight"] is True for t in created)


def test_godel_overnight_pool_ui_markup_and_race_guard_wiring() -> None:
    """Verify UI toggle markup, accessibility attributes, and JS revision guard."""
    root = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"
    overview_html = (root / "partials" / "overview.html").read_text(encoding="utf-8")
    dom_refs_js = (root / "js" / "dom-refs.js").read_text(encoding="utf-8")
    overnight_js = (root / "js" / "overnight-pool.js").read_text(encoding="utf-8")

    assert 'id="overnight-queue-low-label"' in overview_html
    assert "Include Low Refactor &amp; Security" in overview_html
    assert 'id="overnight-queue-low-btn"' in overview_html
    assert 'aria-labelledby="overnight-queue-low-label"' in overview_html
    assert 'aria-pressed="false"' in overview_html
    assert 'overnightQueueLowBtn: document.getElementById("overnight-queue-low-btn")' in dom_refs_js
    assert "queue_low_to_overnight_pool" in overnight_js
    assert "settingsRevision" in overnight_js
