"""Shared pytest isolation fixtures for nostromo-hq."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_host_power_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests deterministic regardless of the host's live power-profile.json setting."""
    monkeypatch.setattr(
        "nostromo_hq.config.DEFAULT_POWER_PROFILE_FILE",
        tmp_path / "_isolated_power_profile.json",
    )
