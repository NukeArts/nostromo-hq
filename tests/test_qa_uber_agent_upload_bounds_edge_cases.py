"""GÖDEL Check adversarial regression tests for TKT-0310 Uber Agent upload storage bounds."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from nostromo_hq.collectors import uber_agent
from nostromo_hq.collectors.uber_agent import (
    MAX_UPLOAD_BYTES,
    UberAgentError,
    UberAgentManager,
)
from tests._test_helpers import make_settings

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _seed_upload(path: Path, size: int, age_order: int) -> None:
    with path.open("wb") as upload:
        upload.truncate(size)
    timestamp = 1_700_000_000 + age_order
    os.utime(path, (timestamp, timestamp))


def test_upload_invalid_payloads_do_not_trigger_eviction(tmp_path: Path) -> None:
    """GÖDEL Probe 1: Empty, invalid, or oversized uploads must never evict stored files."""
    manager = UberAgentManager(make_settings(tmp_path))
    uploads = manager.uploads_dir
    uploads.mkdir(parents=True)
    existing = [uploads / f"{i:03}.png" for i in range(uber_agent.MAX_UPLOADS_FILES)]
    for i, path in enumerate(existing):
        _seed_upload(path, 16, i)

    for bad_payload in (b"", b"not-an-image", PNG_BYTES + b"\x00" * MAX_UPLOAD_BYTES):
        with pytest.raises(UberAgentError) as exc_info:
            manager.save_upload(bad_payload)
        assert exc_info.value.status_code == 400

    assert set(uploads.iterdir()) == set(existing)


@pytest.mark.parametrize(
    ("existing_count", "expected_evicted"),
    [(199, 0), (204, 5)],
    ids=["exactly-at-count-cap", "preexisting-count-overflow"],
)
def test_upload_count_cap_exact_boundary_and_overflow_drain(
    tmp_path: Path, existing_count: int, expected_evicted: int
) -> None:
    """GÖDEL Probe 2: 199->200 evicts 0 files; pre-existing overflow (>200) drains oldest first."""
    manager = UberAgentManager(make_settings(tmp_path))
    uploads = manager.uploads_dir
    uploads.mkdir(parents=True)
    existing = [uploads / f"{i:03}.png" for i in range(existing_count)]
    for i, path in enumerate(existing):
        _seed_upload(path, 4, i)

    attachment = manager.save_upload(PNG_BYTES)
    saved = uploads / attachment.filename

    assert set(uploads.iterdir()) == {*existing[expected_evicted:], saved}
    assert len(list(uploads.iterdir())) == uber_agent.MAX_UPLOADS_FILES
    assert saved.read_bytes() == PNG_BYTES


@pytest.mark.parametrize("can_recover", [True, False], ids=["byte-cap-recover", "byte-cap-507"])
def test_upload_byte_cap_unlink_failure_and_concurrent_disappearance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, can_recover: bool
) -> None:
    """GÖDEL Probe 3: Byte-cap eviction handles PermissionError + FileNotFoundError races."""
    manager = UberAgentManager(make_settings(tmp_path))
    uploads = manager.uploads_dir
    uploads.mkdir(parents=True)
    outside = tmp_path / "outside.png"
    outside.write_bytes(PNG_BYTES)
    link = uploads / "keep_link.png"
    link.symlink_to(outside)
    subdir = uploads / "keep_dir"
    subdir.mkdir()

    incoming_size = len(PNG_BYTES)
    protected = uploads / "a_protected.png"
    vanished = uploads / "b_vanished.png"
    removable = uploads / "c_removable.png"
    newest = uploads / "d_newest.png"

    if can_recover:
        byte_cap = incoming_size + 100
        _seed_upload(protected, 60, 0)
        _seed_upload(vanished, 30, 1)
        _seed_upload(removable, 50, 2)
        _seed_upload(newest, 40, 3)
    else:
        byte_cap = incoming_size + 50
        _seed_upload(protected, 60, 0)
        _seed_upload(vanished, 20, 1)
        _seed_upload(removable, 20, 2)
        _seed_upload(newest, 20, 3)

    real_unlink = Path.unlink

    def scripted_unlink(path: Path, missing_ok: bool = False) -> None:
        if path == protected:
            raise PermissionError("locked file")
        if path == vanished:
            real_unlink(path, missing_ok=True)
            raise FileNotFoundError("already removed concurrently")
        real_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(uber_agent, "MAX_UPLOADS_TOTAL_BYTES", byte_cap)
    monkeypatch.setattr(Path, "unlink", scripted_unlink)

    if can_recover:
        attachment = manager.save_upload(PNG_BYTES)
        saved = uploads / attachment.filename
        assert set(uploads.iterdir()) == {link, subdir, protected, newest, saved}
        regular_bytes = sum(
            p.lstat().st_size for p in uploads.iterdir() if not p.is_symlink() and p.is_file()
        )
        assert regular_bytes <= byte_cap
        assert saved.read_bytes() == PNG_BYTES
    else:
        with pytest.raises(UberAgentError) as exc_info:
            manager.save_upload(PNG_BYTES)
        assert exc_info.value.status_code == 507
        assert set(uploads.iterdir()) == {link, subdir, protected}


def test_upload_mtime_tie_and_combined_count_plus_byte_eviction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GÖDEL Probe 4: Equal mtime_ns breaks ties deterministically and satisfies both caps."""
    manager = UberAgentManager(make_settings(tmp_path))
    uploads = manager.uploads_dir
    uploads.mkdir(parents=True)
    incoming_size = len(PNG_BYTES)

    first = uploads / "01_small.png"
    second = uploads / "02_large.png"
    third = uploads / "03_keep.png"
    for path, size in ((first, 4), (second, 80), (third, 20)):
        _seed_upload(path, size, 0)

    monkeypatch.setattr(uber_agent, "MAX_UPLOADS_FILES", 3)
    monkeypatch.setattr(uber_agent, "MAX_UPLOADS_TOTAL_BYTES", incoming_size + 40)

    attachment = manager.save_upload(PNG_BYTES)
    saved = uploads / attachment.filename

    assert set(uploads.iterdir()) == {third, saved}
    assert third.stat().st_size + saved.stat().st_size <= incoming_size + 40
    assert saved.read_bytes() == PNG_BYTES
