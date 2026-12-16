"""Deterministic unit tests for Boss ticket overview and author dialogue proxy."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.tickets import (
    TicketsServiceError,
    collect_tickets_overview,
    fetch_ticket_detail,
    post_ticket_dialogue,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketDialogueMessageCreate


def _sample_ticket_summary(ticket_id: int = 1, status: str = "open") -> dict[str, Any]:
    return {
        "id": ticket_id,
        "ticket_key": f"TKT-{ticket_id:04d}",
        "project": "nostromo-hq",
        "type": "task",
        "title": "Add R keyboard shortcut",
        "description": "Fast manual refresh from keyboard.",
        "status": status,
        "branch": f"task/TKT-{ticket_id:04d}-add-r-keyboard-shortcut",
        "commit_hash": None,
        "created_at": "2026-12-09T00:43:48Z",
        "updated_at": "2026-12-09T00:43:48Z",
    }


def test_collect_tickets_overview_success_and_status_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_request_json(url: str, **_: Any) -> dict[str, Any]:
        assert url == "http://127.0.0.1:8081/api/tickets"
        return {
            "tickets": [
                _sample_ticket_summary(1, "done"),
                _sample_ticket_summary(2, "open"),
            ],
            "total": 2,
            "projects": ["nostromo-hq"],
        }

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fake_request_json)
    payload = collect_tickets_overview(DashboardSettings())

    assert payload.status == "ok"
    assert payload.total == 2
    assert payload.by_status["open"] == 1
    assert payload.by_status["done"] == 1
    assert payload.by_status["blocked"] == 0
    assert payload.projects == ["nostromo-hq"]


def test_collect_tickets_overview_degrades_gracefully_when_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_request_json(_url: str, **_: Any) -> Any:
        raise TicketsServiceError(503, "Tickets service unreachable")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fail_request_json)
    payload = collect_tickets_overview(DashboardSettings())

    assert payload.status == "unavailable"
    assert payload.error == "Tickets service unreachable"
    assert payload.total == 0
    assert payload.tickets == []


def test_fetch_detail_and_post_dialogue_roundtrip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_request_json(
        url: str,
        *,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        timeout: float = 4.5,
    ) -> dict[str, Any]:
        captured.append((method, url, body))
        if method == "GET" and url.endswith("/api/tickets/2"):
            return {
                **_sample_ticket_summary(2, "open"),
                "context": [
                    {
                        "id": 10,
                        "ticket_id": 2,
                        "role": "boss",
                        "kind": "comment",
                        "content": "What motivated this ticket?",
                        "artifact_path": None,
                        "created_at": "2026-12-09T00:50:00Z",
                    }
                ],
            }
        if method == "POST" and url.endswith("/api/tickets/2/context"):
            assert body is not None
            return {
                "id": 11,
                "ticket_id": 2,
                "role": body["role"],
                "kind": body["kind"],
                "content": body["content"],
                "artifact_path": None,
                "created_at": "2026-12-09T00:51:00Z",
            }
        raise AssertionError(f"Unexpected call: {method} {url}")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fake_request_json)
    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        tickets_api_url="http://127.0.0.1:8081",
        allow_insecure_bind=True,
    )

    detail = fetch_ticket_detail(settings, "2")
    assert detail.ticket_key == "TKT-0002"
    assert len(detail.context) == 1

    posted = post_ticket_dialogue(
        settings,
        "2",
        TicketDialogueMessageCreate(role="user", content="Needed quick keyboard refresh."),
    )
    assert posted.role == "user"
    assert posted.kind == "comment"
    assert posted.content == "Needed quick keyboard refresh."

    # Exercise FastAPI endpoints directly too
    app = create_app(settings)
    client = TestClient(app)

    detail_resp = client.get("/api/tickets/2")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["ticket_key"] == "TKT-0002"

    post_resp = client.post(
        "/api/tickets/2/dialogue",
        json={"role": "boss", "content": "Makes sense, proceeding to SPEC."},
    )
    assert post_resp.status_code == 201
    assert post_resp.json()["role"] == "boss"

    bad_resp = client.post("/api/tickets/2/dialogue", json={"role": "boss", "content": "   "})
    assert bad_resp.status_code == 422


def test_collect_tickets_overview_caches_and_invalidates_on_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Overview reads coalesce within TTL and invalidate immediately after a ticket mutation."""
    calls = {"list": 0}

    def fake_request_json(
        url: str,
        *,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        timeout: float = 4.5,
    ) -> dict[str, Any]:
        del timeout
        if method == "GET" and url.endswith("/api/tickets"):
            calls["list"] += 1
            return {
                "tickets": [_sample_ticket_summary(1, "open" if calls["list"] == 1 else "done")],
                "total": 1,
                "projects": ["nostromo-hq"],
            }
        if method == "POST" and url.endswith("/api/tickets/1/context"):
            assert body is not None
            return {
                "id": 99,
                "ticket_id": 1,
                "role": body["role"],
                "kind": body["kind"],
                "content": body["content"],
                "artifact_path": None,
                "created_at": "2026-12-14T12:00:00Z",
            }
        raise AssertionError(f"Unexpected call: {method} {url}")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fake_request_json)
    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        tickets_api_url="http://127.0.0.1:8081",
        allow_insecure_bind=True,
    )

    first = collect_tickets_overview(settings)
    second = collect_tickets_overview(settings)
    assert calls["list"] == 1
    assert first.tickets[0].status == "open"
    assert second.tickets[0].status == "open"

    post_ticket_dialogue(
        settings,
        "1",
        TicketDialogueMessageCreate(role="boss", content="Trigger cache invalidation."),
    )
    after_mutation = collect_tickets_overview(settings)
    assert calls["list"] == 2
    assert after_mutation.tickets[0].status == "done"


def test_index_renders_dynamic_crew_slots_and_static_etag_gzip(tmp_path: Path) -> None:
    """GET / renders initial crew skeletons matching power profile; bundles serve ETag & gzip."""
    from nostromo_hq.collectors.power_profile import save_power_profile

    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        power_profile_file=tmp_path / "power-profile.json",
        allow_insecure_bind=True,
    )
    save_power_profile(settings, "full")

    client = TestClient(create_app(settings))
    index_full = client.get("/")
    assert index_full.status_code == 200
    assert 'data-max-slots="6"' in index_full.text
    assert 'data-crew-slot="Crew' not in index_full.text  # idle slots: one compact line
    assert 'id="overview-idle-slots-line"' in index_full.text

    save_power_profile(settings, "quiet")
    index_quiet = client.get("/")
    assert index_quiet.status_code == 200
    assert 'data-max-slots="1"' in index_quiet.text

    js_resp = client.get("/static/app.js", headers={"Accept-Encoding": "gzip"})
    assert js_resp.status_code == 200
    assert js_resp.headers.get("cache-control") == "no-cache"
    assert js_resp.headers.get("content-encoding") == "gzip"
    etag = js_resp.headers.get("etag")
    assert etag and etag.startswith('"') and etag.endswith('"')

    not_modified = client.get("/static/app.js", headers={"If-None-Match": etag})
    assert not_modified.status_code == 304
    assert not_modified.headers.get("etag") == etag
