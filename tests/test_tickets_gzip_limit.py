"""Deterministic regression tests for bounded gzip decompression in tickets proxy (TKT-0311)."""

from __future__ import annotations

import gzip
import io
import json
import tracemalloc
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from nostromo_hq.collectors import tickets as tickets_mod
from nostromo_hq.collectors.tickets import (
    MAX_TICKETS_RESPONSE_BYTES,
    TicketsServiceError,
    _request_json,
    clear_tickets_overview_cache,
    collect_tickets_overview,
)
from nostromo_hq.config import DashboardSettings


class _FakeResponse:
    """Minimal urllib response mock supporting context manager and bounded read(n)."""

    def __init__(
        self,
        body: bytes,
        headers: dict[str, str] | Message | None = None,
        *,
        accept_read_size: bool = True,
    ) -> None:
        self._buf = io.BytesIO(body)
        self.headers = headers if headers is not None else {}
        self._accept_read_size = accept_read_size

    def read(self, amt: int = -1) -> bytes:
        if not self._accept_read_size:
            raise TypeError("read() takes no arguments")
        return self._buf.read(amt)

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class _FakeNoArgReadResponse:
    """Response mock whose read() rejects a size arg (triggers TypeError fallback)."""

    def __init__(self, body: bytes, headers: dict[str, str] | None = None) -> None:
        self._body = body
        self.headers = headers if headers is not None else {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeNoArgReadResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _mock_urlopen(monkeypatch: pytest.MonkeyPatch, response: Any) -> None:
    def fake_urlopen(_req: Any, timeout: float = 4.5) -> Any:
        del timeout
        return response

    monkeypatch.setattr(tickets_mod, "urlopen", fake_urlopen)


def test_gzip_bomb_is_rejected_without_calling_gzip_decompress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Small gzip payload expanding past 10 MiB fails 502 without unbounded decompression."""
    # ~11 MiB of zeros compresses to ~11 KiB
    compressed_bomb = gzip.compress(b"\x00" * (MAX_TICKETS_RESPONSE_BYTES + 1024 * 1024))
    assert len(compressed_bomb) < 64 * 1024

    def forbid_gzip_decompress(_data: bytes) -> bytes:
        raise AssertionError("gzip.decompress must not be called on untrusted response bytes")

    monkeypatch.setattr(gzip, "decompress", forbid_gzip_decompress)

    read_sizes: list[int | None] = []
    real_gzip_file = gzip.GzipFile

    class _TrackingGzipFile(real_gzip_file):  # type: ignore[misc]
        def read(self, size: int = -1) -> bytes:
            read_sizes.append(size)
            return super().read(size)

    monkeypatch.setattr(tickets_mod.gzip, "GzipFile", _TrackingGzipFile)
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(compressed_bomb, headers={"Content-Encoding": "gzip"}),
    )

    with pytest.raises(TicketsServiceError) as exc_info:
        _request_json("http://127.0.0.1:8081/api/tickets")

    assert exc_info.value.status_code == 502
    assert "exceeded 10 MiB limit" in exc_info.value.detail
    assert read_sizes == [MAX_TICKETS_RESPONSE_BYTES + 1]


def test_valid_gzip_and_plain_json_responses_parse(monkeypatch: pytest.MonkeyPatch) -> None:
    """Valid gzip JSON and plain uncompressed JSON both parse normally."""
    payload = {"tickets": [], "total": 0, "projects": ["nostromo-hq"]}
    raw_json = json.dumps(payload).encode("utf-8")

    _mock_urlopen(
        monkeypatch,
        _FakeResponse(gzip.compress(raw_json), headers={"Content-Encoding": "gzip"}),
    )
    assert _request_json("http://127.0.0.1:8081/api/tickets") == payload

    _mock_urlopen(monkeypatch, _FakeResponse(raw_json, headers={}))
    assert _request_json("http://127.0.0.1:8081/api/tickets") == payload


def test_corrupt_and_truncated_gzip_raise_502_invalid_gzip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Corrupt bytes and truncated gzip streams both map to 502 Invalid gzip response."""
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(b"not-a-valid-gzip-stream", headers={"Content-Encoding": "gzip"}),
    )
    with pytest.raises(TicketsServiceError) as corrupt_exc:
        _request_json("http://127.0.0.1:8081/api/tickets")
    assert corrupt_exc.value.status_code == 502
    assert "Invalid gzip response" in corrupt_exc.value.detail

    valid_gz = gzip.compress(b'{"tickets": [], "total": 0}')
    truncated_gz = valid_gz[:-6]
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(truncated_gz, headers={"Content-Encoding": "gzip"}),
    )
    with pytest.raises(TicketsServiceError) as trunc_exc:
        _request_json("http://127.0.0.1:8081/api/tickets")
    assert trunc_exc.value.status_code == 502
    assert "Invalid gzip response" in trunc_exc.value.detail


def test_exact_cap_accepted_and_cap_plus_one_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Decompressed payload exactly at MAX_TICKETS_RESPONSE_BYTES passes; cap+1 fails with 502."""
    prefix = b'{"ok":true,"pad":"'
    suffix = b'"}'
    exact_pad_len = MAX_TICKETS_RESPONSE_BYTES - len(prefix) - len(suffix)
    exact_payload = prefix + (b"a" * exact_pad_len) + suffix
    assert len(exact_payload) == MAX_TICKETS_RESPONSE_BYTES

    _mock_urlopen(
        monkeypatch,
        _FakeResponse(gzip.compress(exact_payload), headers={"Content-Encoding": "gzip"}),
    )
    parsed = _request_json("http://127.0.0.1:8081/api/tickets")
    assert parsed["ok"] is True
    assert len(parsed["pad"]) == exact_pad_len

    over_payload = prefix + (b"a" * (exact_pad_len + 1)) + suffix
    assert len(over_payload) == MAX_TICKETS_RESPONSE_BYTES + 1
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(gzip.compress(over_payload), headers={"Content-Encoding": "gzip"}),
    )
    with pytest.raises(TicketsServiceError) as exc_info:
        _request_json("http://127.0.0.1:8081/api/tickets")
    assert exc_info.value.status_code == 502
    assert "exceeded 10 MiB limit" in exc_info.value.detail


def test_multi_member_gzip_valid_and_oversized(monkeypatch: pytest.MonkeyPatch) -> None:
    """Multi-member gzip streams parse when within cap and reject when combined size exceeds cap."""
    valid_multi = gzip.compress(b'{"a": ') + gzip.compress(b"123}")
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(valid_multi, headers={"Content-Encoding": "gzip"}),
    )
    assert _request_json("http://127.0.0.1:8081/api/tickets") == {"a": 123}

    # Two 6 MiB members = 12 MiB combined (> 10 MiB cap)
    half_over = b"0" * (6 * 1024 * 1024)
    oversized_multi = gzip.compress(half_over) + gzip.compress(half_over)
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(oversized_multi, headers={"Content-Encoding": "gzip"}),
    )
    with pytest.raises(TicketsServiceError) as exc_info:
        _request_json("http://127.0.0.1:8081/api/tickets")
    assert exc_info.value.status_code == 502
    assert "exceeded 10 MiB limit" in exc_info.value.detail


def test_content_encoding_casing_and_whitespace(monkeypatch: pytest.MonkeyPatch) -> None:
    """Content-Encoding matching handles mixed case and surrounding whitespace."""
    headers = Message()
    headers["content-encoding"] = "  GzIp  "
    raw_gz = gzip.compress(b'{"status": "ok"}')
    _mock_urlopen(monkeypatch, _FakeResponse(raw_gz, headers=headers))
    assert _request_json("http://127.0.0.1:8081/api/tickets") == {"status": "ok"}


def test_read_without_size_arg_typeerror_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mocked responses whose read() rejects a size arg fall back cleanly and enforce gzip cap."""
    raw_gz = gzip.compress(b'{"fallback": true}')
    _mock_urlopen(
        monkeypatch,
        _FakeNoArgReadResponse(raw_gz, headers={"Content-Encoding": "gzip"}),
    )
    assert _request_json("http://127.0.0.1:8081/api/tickets") == {"fallback": True}

    bomb = gzip.compress(b"\x00" * (MAX_TICKETS_RESPONSE_BYTES + 1))
    _mock_urlopen(
        monkeypatch,
        _FakeNoArgReadResponse(bomb, headers={"Content-Encoding": "gzip"}),
    )
    with pytest.raises(TicketsServiceError) as exc_info:
        _request_json("http://127.0.0.1:8081/api/tickets")
    assert exc_info.value.status_code == 502
    assert "exceeded 10 MiB limit" in exc_info.value.detail


def test_compressed_size_check_runs_before_decompression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Oversized compressed bodies are rejected before gzip.GzipFile is even invoked."""
    oversized_raw = b"x" * (MAX_TICKETS_RESPONSE_BYTES + 1)

    def forbid_gzip_file(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("GzipFile must not be called when compressed body exceeds limit")

    monkeypatch.setattr(tickets_mod.gzip, "GzipFile", forbid_gzip_file)
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(oversized_raw, headers={"Content-Encoding": "gzip"}),
    )

    with pytest.raises(TicketsServiceError) as exc_info:
        _request_json("http://127.0.0.1:8081/api/tickets")
    assert exc_info.value.status_code == 502
    assert "exceeded 10 MiB limit" in exc_info.value.detail


# ---------------------------------------------------------------------------
# QA GÖDEL Check — Adversarial boundary, framing, memory & resilience probes
# ---------------------------------------------------------------------------


def test_godel_large_gzip_bomb_bounds_peak_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 100 MiB gzip bomb must be rejected without materializing anywhere near 100 MiB."""
    bomb_uncompressed_bytes = 100 * 1024 * 1024
    # Compress in chunks so test setup itself stays fast and lightweight.
    buf = io.BytesIO()
    chunk = b"\x00" * (1024 * 1024)
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=6) as gz:
        for _ in range(100):
            gz.write(chunk)
    compressed_bomb = buf.getvalue()
    assert len(compressed_bomb) < 512 * 1024

    _mock_urlopen(
        monkeypatch,
        _FakeResponse(compressed_bomb, headers={"Content-Encoding": "gzip"}),
    )

    was_tracing = tracemalloc.is_tracing()
    if not was_tracing:
        tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        with pytest.raises(TicketsServiceError) as exc_info:
            _request_json("http://127.0.0.1:8081/api/tickets")
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        if not was_tracing:
            tracemalloc.stop()

    assert exc_info.value.status_code == 502
    assert "exceeded 10 MiB limit" in exc_info.value.detail
    # Peak Python heap during bounded read(10 MiB + 1) must stay far below the 100 MiB bomb size.
    assert peak_bytes < bomb_uncompressed_bytes // 2


def test_godel_truncated_crc_empty_and_trailing_garbage_gzip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed gzip framing variants all map to 502 (never 503 or unhandled exceptions)."""
    valid_gz = gzip.compress(b'{"tickets": [], "total": 0}')

    # 1. Truncated header (5 bytes), 2. Truncated mid-stream (12 bytes),
    # 3. Flipped bit in CRC32 trailer, 4. Trailing non-gzip garbage after valid member.
    bad_crc = bytearray(valid_gz)
    bad_crc[-6] ^= 0xFF
    bad_gzip_cases = [
        valid_gz[:5],
        valid_gz[:12],
        bytes(bad_crc),
        valid_gz + b"TRAILING_GARBAGE",
    ]
    for raw_body in bad_gzip_cases:
        _mock_urlopen(
            monkeypatch,
            _FakeResponse(raw_body, headers={"Content-Encoding": "gzip"}),
        )
        with pytest.raises(TicketsServiceError) as exc_info:
            _request_json("http://127.0.0.1:8081/api/tickets")
        assert exc_info.value.status_code == 502
        assert "Invalid gzip response" in exc_info.value.detail

    # 5. Empty body with Content-Encoding: gzip -> 502 Invalid JSON (not 503 / crash).
    _mock_urlopen(monkeypatch, _FakeResponse(b"", headers={"Content-Encoding": "gzip"}))
    with pytest.raises(TicketsServiceError) as empty_exc:
        _request_json("http://127.0.0.1:8081/api/tickets")
    assert empty_exc.value.status_code == 502
    assert "Invalid JSON" in empty_exc.value.detail

    # 6. Valid gzip wrapping invalid UTF-8 bytes -> 502 Invalid JSON.
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(gzip.compress(b"\xff\xfe\xfd"), headers={"Content-Encoding": "gzip"}),
    )
    with pytest.raises(TicketsServiceError) as utf8_exc:
        _request_json("http://127.0.0.1:8081/api/tickets")
    assert utf8_exc.value.status_code == 502
    assert "Invalid JSON" in utf8_exc.value.detail


def test_godel_multi_member_exact_boundary_and_corrupt_second_member(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multi-member streams enforce exact cap+1 boundary and reject corrupt trailing members."""
    prefix = b'{"ok":true,"pad":"'
    suffix = b'"}'
    total_pad = MAX_TICKETS_RESPONSE_BYTES - len(prefix) - len(suffix)
    half_pad = total_pad // 2
    rem_pad = total_pad - half_pad

    # Exact cap split across 2 gzip members -> accepted.
    part1 = prefix + (b"x" * half_pad)
    part2 = (b"y" * rem_pad) + suffix
    assert len(part1) + len(part2) == MAX_TICKETS_RESPONSE_BYTES
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(
            gzip.compress(part1) + gzip.compress(part2),
            headers={"Content-Encoding": "gzip"},
        ),
    )
    parsed = _request_json("http://127.0.0.1:8081/api/tickets")
    assert parsed["ok"] is True
    assert len(parsed["pad"]) == total_pad

    # Cap + 1 split across 2 gzip members -> rejected 502.
    part2_over = (b"y" * (rem_pad + 1)) + suffix
    assert len(part1) + len(part2_over) == MAX_TICKETS_RESPONSE_BYTES + 1
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(
            gzip.compress(part1) + gzip.compress(part2_over),
            headers={"Content-Encoding": "gzip"},
        ),
    )
    with pytest.raises(TicketsServiceError) as over_exc:
        _request_json("http://127.0.0.1:8081/api/tickets")
    assert over_exc.value.status_code == 502
    assert "exceeded 10 MiB limit" in over_exc.value.detail

    # Valid first member + truncated second member -> 502 Invalid gzip response.
    member1 = gzip.compress(b'{"ok": true}')
    member2_trunc = gzip.compress(b" ")[:-5]
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(member1 + member2_trunc, headers={"Content-Encoding": "gzip"}),
    )
    with pytest.raises(TicketsServiceError) as corrupt_exc:
        _request_json("http://127.0.0.1:8081/api/tickets")
    assert corrupt_exc.value.status_code == 502
    assert "Invalid gzip response" in corrupt_exc.value.detail


def test_godel_content_encoding_and_fallback_compressed_cap_edges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify tab/newline header whitespace, missing headers, and TypeError fallback pre-cap."""
    headers = Message()
    headers["Content-Encoding"] = "\tGZIP\r\n"
    _mock_urlopen(
        monkeypatch,
        _FakeResponse(gzip.compress(b'{"trimmed": 1}'), headers=headers),
    )
    assert _request_json("http://127.0.0.1:8081/api/tickets") == {"trimmed": 1}

    # Missing headers attribute (None) must not crash on plain JSON.
    no_headers_resp = _FakeResponse(b'{"plain": true}', headers=None)
    no_headers_resp.headers = None  # type: ignore[assignment]
    _mock_urlopen(monkeypatch, no_headers_resp)
    assert _request_json("http://127.0.0.1:8081/api/tickets") == {"plain": True}

    # TypeError fallback on resp.read() still enforces compressed-size cap before GzipFile.
    def forbid_gzip_file(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("GzipFile must not run when fallback body exceeds compressed cap")

    monkeypatch.setattr(tickets_mod.gzip, "GzipFile", forbid_gzip_file)
    _mock_urlopen(
        monkeypatch,
        _FakeNoArgReadResponse(
            b"z" * (MAX_TICKETS_RESPONSE_BYTES + 1),
            headers={"Content-Encoding": "gzip"},
        ),
    )
    with pytest.raises(TicketsServiceError) as exc_info:
        _request_json("http://127.0.0.1:8081/api/tickets")
    assert exc_info.value.status_code == 502
    assert "exceeded 10 MiB limit" in exc_info.value.detail


def test_godel_overview_collector_survives_gzip_bomb_without_cache_poisoning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """collect_tickets_overview degrades cleanly on a gzip bomb and recovers on next valid call."""
    clear_tickets_overview_cache()
    settings = DashboardSettings(
        tickets_api_url="http://127.0.0.1:8081",
        telemetry_file=tmp_path / "runs.jsonl",
    )

    bomb = gzip.compress(b"\x00" * (MAX_TICKETS_RESPONSE_BYTES + 1024))
    _mock_urlopen(monkeypatch, _FakeResponse(bomb, headers={"Content-Encoding": "gzip"}))
    failed_payload = collect_tickets_overview(settings, bypass_cache=False)
    assert failed_payload.status == "unavailable"
    assert failed_payload.error is not None
    assert "exceeded 10 MiB limit" in failed_payload.error

    valid_body = gzip.compress(json.dumps({"tickets": [], "projects": ["nostromo-hq"]}).encode())
    _mock_urlopen(monkeypatch, _FakeResponse(valid_body, headers={"Content-Encoding": "gzip"}))
    recovered_payload = collect_tickets_overview(settings, bypass_cache=False)
    assert recovered_payload.status == "ok"
    assert recovered_payload.projects == ["nostromo-hq"]
    clear_tickets_overview_cache()
