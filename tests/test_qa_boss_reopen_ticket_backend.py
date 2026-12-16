"""QA Reviewer GÖDEL Check adversarial edge-case & regression tests for TKT-0028."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.tickets import (
    TicketsServiceError,
    post_ticket_dialogue,
    update_ticket_status,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketDialogueMessageCreate, TicketStatusUpdate


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            tickets_api_url="http://127.0.0.1:8081",
            allow_insecure_bind=True,
        )
    )
    return TestClient(app)


def _sample_ticket_detail(
    ticket_id: int = 28,
    status: str = "open",
    updated_at: str = "2026-12-10T04:30:00Z",
) -> dict[str, Any]:
    return {
        "id": ticket_id,
        "ticket_key": f"TKT-{ticket_id:04d}",
        "project": "nostromo-hq",
        "type": "feature",
        "title": "Reopen Ticket QA probe",
        "description": "QA adversarial probe.",
        "status": status,
        "branch": f"feat/TKT-{ticket_id:04d}",
        "commit_hash": None,
        "created_at": "2026-12-10T03:00:00Z",
        "updated_at": updated_at,
        "context": [],
    }


# ---------------------------------------------------------------------------
# Backend GÖDEL Probes: Non-object JSON, non-UTF-8, structured 422, encoding
# ---------------------------------------------------------------------------


def test_qa_backend_patch_status_adversarial_upstream_shapes_and_encoding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probe 5 (GÖDEL): Bad JSON shapes, non-UTF-8, structured 422, 4xx->502, encoding."""
    settings = DashboardSettings(tickets_api_url="http://127.0.0.1:8081", allow_insecure_bind=True)
    client = _make_client(tmp_path)

    # 1. Non-object JSON payloads (null, list, scalar) map cleanly to 502
    for bad_shape in (None, [], 42, "open"):
        with monkeypatch.context() as mp:
            mp.setattr(
                "nostromo_hq.collectors.tickets._request_json",
                lambda _url, *, _val=bad_shape, **_kw: _val,
            )
            resp = client.patch("/api/tickets/28/status", json={"status": "open"})
            assert resp.status_code == 502

    # 2. Invalid UTF-8 bytes from upstream urlopen map to 502
    class _BadUtf8Resp:
        def __enter__(self) -> _BadUtf8Resp:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def read(self) -> bytes:
            return b"\xff\xfe\xfd"

    with monkeypatch.context() as mp:
        mp.setattr(
            "nostromo_hq.collectors.tickets.urlopen",
            lambda _req, timeout=4.5: _BadUtf8Resp(),
        )
        with pytest.raises(TicketsServiceError) as utf8_exc:
            update_ticket_status(settings, "28", TicketStatusUpdate(status="open"))
        assert utf8_exc.value.status_code == 502

    # 3. Upstream FastAPI structured list `detail` on 422 degrades cleanly to string detail
    def _http_422_list(req: Any, timeout: float = 4.5) -> Any:
        raise HTTPError(
            req.full_url,
            422,
            "Unprocessable Entity",
            hdrs=None,  # type: ignore[arg-type]
            fp=BytesIO(b'{"detail": [{"loc": ["body", "status"], "msg": "bad"}]}'),
        )

    with monkeypatch.context() as mp:
        mp.setattr("nostromo_hq.collectors.tickets.urlopen", _http_422_list)
        resp_422 = client.patch("/api/tickets/28/status", json={"status": "open"})
        assert resp_422.status_code == 422
        assert isinstance(resp_422.json()["detail"], str)

    # 4. Unexpected upstream 4xx (401/403/409/429) map to 502 Bad Gateway
    for unexpected_code in (401, 403, 409, 429):
        with monkeypatch.context() as mp:
            mp.setattr(
                "nostromo_hq.collectors.tickets._request_json",
                lambda _url, *, _c=unexpected_code, **_kw: (_ for _ in ()).throw(
                    TicketsServiceError(_c, f"Upstream {_c}")
                ),
            )
            resp_other = client.patch("/api/tickets/28/status", json={"status": "open"})
            assert resp_other.status_code == 502

    # 5. Query/fragment characters are URL-encoded (no query-string injection)
    captured_urls: list[str] = []

    def _capture_url(url: str, **_kw: Any) -> dict[str, Any]:
        captured_urls.append(url)
        return _sample_ticket_detail(28, status="open")

    with monkeypatch.context() as mp:
        mp.setattr("nostromo_hq.collectors.tickets._request_json", _capture_url)
        update_ticket_status(
            settings,
            "TKT-0028?status=done#frag",
            TicketStatusUpdate(status="open"),
        )
    assert captured_urls == ["http://127.0.0.1:8081/api/tickets/TKT-0028%3Fstatus%3Ddone%23frag"]

    # 6. Percent-encoded traversal (%2e%2e) is rejected with 422 at the FastAPI boundary
    assert client.patch("/api/tickets/%2e%2e/status", json={"status": "open"}).status_code == 422

    # 7. Empty / null / malformed JSON request bodies return 422
    json_hdr = {"Content-Type": "application/json"}
    assert client.patch("/api/tickets/28/status", content=b"", headers=json_hdr).status_code == 422
    assert (
        client.patch("/api/tickets/28/status", content=b"null", headers=json_hdr).status_code == 422
    )
    assert (
        client.patch("/api/tickets/28/status", content=b"{bad", headers=json_hdr).status_code == 422
    )

    # 8. Existing POST dialogue caller still maps connectivity errors to 503 (AC-1.4)
    with monkeypatch.context() as mp:
        mp.setattr(
            "nostromo_hq.collectors.tickets.urlopen",
            lambda _req, timeout=4.5: (_ for _ in ()).throw(TimeoutError("timeout")),
        )
        with pytest.raises(TicketsServiceError) as post_exc:
            post_ticket_dialogue(
                settings,
                "28",
                TicketDialogueMessageCreate(role="boss", content="Checking status"),
            )
        assert post_exc.value.status_code == 503


@pytest.mark.parametrize(
    "control_id",
    [
        "28\n",
        "\r\n28",
        "28\t",
        "\x0b28",
    ],
)
def test_qa_backend_rejects_leading_and_trailing_control_chars_in_ticket_id(
    control_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Defect 4: Leading/trailing ASCII control bytes must return 422, not be stripped."""
    called = False

    def fail_if_called(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("Upstream request must not execute for control-char ticket ID")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fail_if_called)
    with pytest.raises(TicketsServiceError) as exc_info:
        update_ticket_status(DashboardSettings(), control_id, TicketStatusUpdate(status="open"))
    assert exc_info.value.status_code == 422
    assert not called


@pytest.mark.parametrize(
    ("encoded_id", "payload"),
    [
        ("28%0A", {"status": "open"}),
        ("%0D%0A28", {"status": "open"}),
        ("28%09", {"status": "open"}),
        ("28%0B", {"status": "open"}),
        ("28%7F", {"status": "open"}),
        ("%C2%A0", {"status": "open"}),
        ("TKT-0028", {"status": "OPEN"}),
        ("TKT-0028", {"status": "open", "force": True}),
    ],
)
def test_qa_godel_c2_http_encoded_control_chars_and_strict_schema_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    encoded_id: str,
    payload: dict[str, Any],
) -> None:
    """Cycle 2 GÖDEL Probe C: End-to-end HTTP PATCH rejects percent-encoded control chars,
    NBSP-only IDs, case-variant statuses, and extra keys with 422 before hitting upstream."""

    def _forbidden_request(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(f"Upstream request must not execute for ({encoded_id!r}, {payload!r})")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", _forbidden_request)
    client = _make_client(tmp_path)
    resp = client.patch(f"/api/tickets/{encoded_id}/status", json=payload)
    assert resp.status_code == 422, (
        f"Expected 422 for {encoded_id!r}/{payload!r}, got {resp.status_code}"
    )
