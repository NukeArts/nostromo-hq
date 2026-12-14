"""Shared pytest isolation fixtures and helpers for nostromo-hq."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from nostromo_hq.collectors.tickets import clear_tickets_overview_cache
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import (
    FAKE_DOM_JS_PATH,
    find_node_binary,
    make_settings,
)


@pytest.fixture(autouse=True)
def _isolate_host_power_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests deterministic regardless of the host's live power-profile.json setting."""
    monkeypatch.setattr(
        "nostromo_hq.config.DEFAULT_POWER_PROFILE_FILE",
        tmp_path / "_isolated_power_profile.json",
    )


@pytest.fixture(autouse=True)
def _isolate_host_codex_sessions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests deterministic regardless of live host ~/.codex/sessions JSONL files."""
    monkeypatch.setattr(
        "nostromo_hq.config.DEFAULT_CODEX_SESSIONS_DIR",
        tmp_path / "_isolated_codex_sessions",
    )


@pytest.fixture(autouse=True)
def _isolate_tickets_overview_cache() -> Iterator[None]:
    """Keep cached /api/tickets snapshots isolated across tests."""
    clear_tickets_overview_cache()
    yield
    clear_tickets_overview_cache()


@pytest.fixture
def dashboard_settings(tmp_path: Path) -> DashboardSettings:
    """Provide an isolated DashboardSettings instance rooted in ``tmp_path``."""
    return make_settings(tmp_path)


@pytest.fixture
def make_settings_factory() -> Callable[..., DashboardSettings]:
    """Return the shared ``make_settings(tmp_path, **overrides)`` factory."""
    return make_settings


@pytest.fixture
def node_binary() -> str:
    """Return a local Node.js runtime path, skipping the test if unavailable."""
    found = find_node_binary()
    if found is None:
        pytest.skip("Node.js runtime not available")
    return found


@pytest.fixture
def fake_dom_js_path() -> Path:
    """Return the filesystem path to the reusable ``tests/_fake_dom.js`` harness."""
    return FAKE_DOM_JS_PATH
