"""Regression tests for TKT-0375: Uber Agent file permissions and symlink hardening."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from nostromo_hq.collectors import uber_agent_io
from nostromo_hq.collectors.uber_agent import UberAgentError, UberAgentManager
from nostromo_hq.collectors.uber_agent_io import _atomic_write_bytes
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import UberAgentMessage, UberAgentState

REPO_ROOT = Path(__file__).resolve().parents[1]
VALID_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _mode_bits(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def test_atomic_write_bytes_enforces_0700_dir_and_0600_file_under_permissive_umask(
    tmp_path: Path,
) -> None:
    target = tmp_path / "uber-storage" / "uber-agent-chat.json"
    old_umask = os.umask(0o022)
    try:
        _atomic_write_bytes(target, b'{"ok": true}')
    finally:
        os.umask(old_umask)

    assert target.read_bytes() == b'{"ok": true}'
    assert _mode_bits(target.parent) == 0o700
    assert _mode_bits(target) == 0o600
    assert not list(target.parent.glob("*.tmp.*"))


def test_atomic_write_bytes_tightens_existing_looser_dir_and_file_modes(tmp_path: Path) -> None:
    parent = tmp_path / "existing-dir"
    parent.mkdir(mode=0o755)
    os.chmod(parent, 0o755)
    target = parent / "state.json"
    target.write_bytes(b"old")
    os.chmod(target, 0o644)

    old_umask = os.umask(0o022)
    try:
        _atomic_write_bytes(target, b"new")
    finally:
        os.umask(old_umask)

    assert target.read_bytes() == b"new"
    assert _mode_bits(parent) == 0o700
    assert _mode_bits(target) == 0o600


def test_atomic_write_bytes_respects_explicit_mode_under_permissive_umask(
    tmp_path: Path,
) -> None:
    target = tmp_path / "custom-mode" / "file.bin"
    old_umask = os.umask(0o022)
    try:
        _atomic_write_bytes(target, b"abc", mode=0o640)
    finally:
        os.umask(old_umask)

    assert _mode_bits(target.parent) == 0o700
    assert _mode_bits(target) == 0o640


def test_atomic_write_bytes_rejects_symlink_target_without_temp_files(tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"original-secret")
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(mode=0o700)
    link_target = storage_dir / "uber-agent-chat.json"
    link_target.symlink_to(victim)

    with pytest.raises(UberAgentError) as exc_info:
        _atomic_write_bytes(link_target, b"overwritten")

    assert exc_info.value.status_code == 400
    assert "Symlinks are not permitted" in exc_info.value.detail
    assert victim.read_bytes() == b"original-secret"
    assert list(storage_dir.glob("*.tmp.*")) == []


def test_atomic_write_bytes_rejects_symlink_parent_without_temp_files(tmp_path: Path) -> None:
    real_dir = tmp_path / "real-dir"
    real_dir.mkdir(mode=0o755)
    link_dir = tmp_path / "link-dir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    target = link_dir / "uber-agent-chat.json"

    with pytest.raises(UberAgentError) as exc_info:
        _atomic_write_bytes(target, b"payload")

    assert exc_info.value.status_code == 400
    assert "Symlinks are not permitted" in exc_info.value.detail
    assert list(real_dir.iterdir()) == []


def test_atomic_write_bytes_closes_fd_and_cleans_tmp_on_fdopen_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "fdopen-fail" / "state.json"
    closed_fds: list[int] = []
    real_close = os.close

    def tracking_close(fd: int) -> None:
        closed_fds.append(fd)
        real_close(fd)

    def boom_fdopen(_fd: int, _mode: str) -> object:
        raise OSError("simulated fdopen failure")

    monkeypatch.setattr(uber_agent_io.os, "fdopen", boom_fdopen)
    monkeypatch.setattr(uber_agent_io.os, "close", tracking_close)

    with pytest.raises(OSError, match="simulated fdopen failure"):
        _atomic_write_bytes(target, b"payload")

    assert len(closed_fds) == 1
    assert not target.exists()
    assert list(target.parent.glob("*.tmp.*")) == []


def test_atomic_write_bytes_cleans_tmp_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "replace-fail" / "state.json"

    def boom_replace(_src: Path, _dst: Path) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(uber_agent_io.os, "replace", boom_replace)

    with pytest.raises(OSError, match="simulated replace failure"):
        _atomic_write_bytes(target, b"payload")

    assert not target.exists()
    assert list(target.parent.glob("*.tmp.*")) == []


def test_uber_agent_manager_persists_chat_state_and_uploads_with_0600_0700(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "hq-state"
    state_dir.mkdir(mode=0o755)
    os.chmod(state_dir, 0o755)
    uploads_dir = tmp_path / "uber-uploads"
    uploads_dir.mkdir(mode=0o755)
    os.chmod(uploads_dir, 0o755)

    settings = DashboardSettings(
        uber_agent_chat_file=state_dir / "uber-agent-chat.json",
        uber_agent_sessions_dir=tmp_path / "uber-sessions",
        uber_agent_uploads_dir=uploads_dir,
        transcripts_dir=tmp_path / "transcripts",
        ide_brain_dir=tmp_path / "brain",
    )
    manager = UberAgentManager(settings)

    old_umask = os.umask(0o022)
    try:
        state = UberAgentState(
            messages=[
                UberAgentMessage(
                    id="m1",
                    role="user",
                    content="hello secret chat",
                    timestamp="2026-12-16T08:00:00+01:00",
                )
            ]
        )
        manager._persist_state_unlocked(state, require_active_write=True)
        attachment = manager.save_upload(VALID_PNG, original_name="shot.png")
    finally:
        os.umask(old_umask)

    assert _mode_bits(settings.uber_agent_chat_file.parent) == 0o700
    assert _mode_bits(settings.uber_agent_chat_file) == 0o600
    assert not list(settings.uber_agent_chat_file.parent.glob("*.tmp.*"))

    saved_upload = settings.uber_agent_uploads_dir / attachment.filename
    assert saved_upload.is_file()
    assert _mode_bits(settings.uber_agent_uploads_dir) == 0o700
    assert _mode_bits(saved_upload) == 0o600
    assert not list(settings.uber_agent_uploads_dir.glob("*.tmp.*"))


def test_uber_agent_manager_rejects_symlink_chat_state_file(tmp_path: Path) -> None:
    victim = tmp_path / "victim.json"
    victim.write_text('{"keep": true}', encoding="utf-8")
    state_dir = tmp_path / "hq-state"
    state_dir.mkdir(mode=0o700)
    chat_link = state_dir / "uber-agent-chat.json"
    chat_link.symlink_to(victim)

    settings = DashboardSettings(
        uber_agent_chat_file=chat_link,
        uber_agent_sessions_dir=tmp_path / "uber-sessions",
        uber_agent_uploads_dir=tmp_path / "uber-uploads",
        transcripts_dir=tmp_path / "transcripts",
        ide_brain_dir=tmp_path / "brain",
    )
    manager = UberAgentManager(settings)

    with pytest.raises(UberAgentError) as exc_info:
        manager._persist_state_unlocked(
            UberAgentState(
                messages=[
                    UberAgentMessage(
                        id="m1",
                        role="user",
                        content="hi",
                        timestamp="2026-12-16T08:00:00+01:00",
                    )
                ]
            ),
            require_active_write=True,
        )

    assert exc_info.value.status_code == 400
    assert victim.read_text(encoding="utf-8") == '{"keep": true}'
    assert not list(state_dir.glob("*.tmp.*"))


def test_systemd_unit_enforces_umask_0077_in_service_section() -> None:
    unit_path = REPO_ROOT / "deploy" / "systemd" / "nostromo-hq.service"
    lines = unit_path.read_text(encoding="utf-8").splitlines()

    in_service = False
    service_lines: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            in_service = stripped == "[Service]"
            continue
        if in_service:
            service_lines.append(stripped)

    assert "UMask=0077" in service_lines
