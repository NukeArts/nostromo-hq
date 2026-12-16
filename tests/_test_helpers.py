"""Shared deterministic test helpers for nostromo-hq."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import is_loopback_host

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
FAKE_DOM_JS_PATH = TESTS_DIR / "_fake_dom.js"
BOSS_MOCK_DOM_JS_PATH = TESTS_DIR / "_boss_mock_dom.js"

RGBTuple = tuple[int | float, int | float, int | float]


def make_settings(
    tmp_path: Path,
    *,
    ensure_workspace: bool = False,
    projects: Sequence[str] = (),
    ensure_crew_state: bool = False,
    telemetry_records: Sequence[dict[str, Any]] | None = None,
    telemetry_text: str | None = None,
    create_crew_bin: bool = False,
    **overrides: Any,
) -> DashboardSettings:
    """Create an isolated DashboardSettings instance rooted under ``tmp_path``."""
    defaults: dict[str, Any] = {
        "workspace_dir": tmp_path / "workspace",
        "telemetry_file": tmp_path / "runs.jsonl",
        "runs_jsonl_path": tmp_path / "runs.jsonl",
        "crew_log_dir": tmp_path / "crew-runs",
        "crew_state_dir": tmp_path / "crew-state",
        "crew_timeline_path": tmp_path / "crew-timeline.jsonl",
        "transcripts_dir": tmp_path / "brain",
        "ide_brain_dir": tmp_path / "ide-brain",
        "proc_net_dev_path": tmp_path / "proc_net_dev",
        "net_counters_path": tmp_path / "net-counters.jsonl",
        "repo_dir": tmp_path / "repo",
        "proc_uptime_path": tmp_path / "proc_uptime",
        "autopilot_state_dir": tmp_path / "autopilot",
        "uber_agent_chat_file": tmp_path / "uber-chat.json",
        "uber_agent_uploads_dir": tmp_path / "uber-uploads",
        "archive_dir": tmp_path / "archive",
        "metrics_history_db": tmp_path / "metrics.db",
        "metrics_sample_interval_sec": 0.0,
        "power_profile_file": tmp_path / "power-profile.json",
        "security_loops_dir": tmp_path / "security-loops",
        "refactor_loops_dir": tmp_path / "refactor-loops",
        "quality_chains_dir": tmp_path / "quality-chains",
        "cve_cache_dir": tmp_path / "cve-cache",
        "cve_report_file": tmp_path / "cve-report.json",
        "cve_watch_config_file": tmp_path / "cve-watch-config.json",
    }
    defaults.update(overrides)
    # Isolated loopback test fixtures opt into local-dev mode unless overridden.
    if "allow_insecure_bind" not in overrides and is_loopback_host(
        str(defaults.get("host", "127.0.0.1"))
    ):
        defaults["allow_insecure_bind"] = True
    if ensure_workspace or projects:
        ws = Path(defaults["workspace_dir"])
        ws.mkdir(parents=True, exist_ok=True)
        for proj in projects:
            (ws / proj).mkdir(parents=True, exist_ok=True)
    if ensure_crew_state:
        Path(defaults["crew_state_dir"]).mkdir(parents=True, exist_ok=True)
    if telemetry_text is not None:
        tel = Path(defaults["telemetry_file"])
        tel.parent.mkdir(parents=True, exist_ok=True)
        tel.write_text(telemetry_text, encoding="utf-8")
    elif telemetry_records is not None:
        tel = Path(defaults["telemetry_file"])
        tel.parent.mkdir(parents=True, exist_ok=True)
        payload = (
            "\n".join(json.dumps(r) for r in telemetry_records) + "\n" if telemetry_records else ""
        )
        tel.write_text(payload, encoding="utf-8")
    if create_crew_bin and "crew_bin" not in overrides:
        crew_bin = tmp_path / "bin" / "nostromo-crew"
        crew_bin.parent.mkdir(parents=True, exist_ok=True)
        crew_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        crew_bin.chmod(0o755)
        defaults["crew_bin"] = str(crew_bin)
    return DashboardSettings(**defaults)


def find_node_binary() -> str | None:
    """Locate a local Node.js runtime (including Playwright's bundled driver)."""
    found = shutil.which("node")
    if found:
        return found

    uv_cache = Path.home() / ".cache" / "uv"
    if uv_cache.exists():
        for candidate in sorted(
            uv_cache.glob("archive-v0/*/lib/python*/site-packages/playwright/driver/node")
        ):
            if candidate.is_file():
                return str(candidate)

    for root in (Path.home() / ".local", Path("/usr/local")):
        if root.exists():
            for candidate in sorted(root.rglob("playwright/driver/node")):
                if candidate.is_file():
                    return str(candidate)
    return None


def run_node_js(
    script: str,
    timeout: int = 30,
    *,
    args: Sequence[str] = (),
    parse_json: bool = False,
    skip_if_missing: bool = True,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str] | Any:
    """Execute an inline Node.js script with an explicit timeout and clear diagnostics."""
    node_bin = find_node_binary()
    if node_bin is None:
        if skip_if_missing:
            pytest.skip("Node.js runtime not available")
        raise AssertionError("Node.js runtime not found for V8 runtime verification")

    proc = subprocess.run(
        [node_bin, "-e", script, *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        env=env,
        cwd=cwd,
    )
    assert proc.returncode == 0, (
        f"Node.js harness failed (exit {proc.returncode}):\n"
        f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    )
    if parse_json:
        return json.loads(proc.stdout)
    return proc


def run_node_json(
    script: str,
    timeout: int = 30,
    *,
    args: Sequence[str] = (),
    skip_if_missing: bool = True,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> Any:
    """Execute a Node.js script that prints JSON to stdout and return the decoded value."""
    return run_node_js(
        script,
        timeout=timeout,
        args=args,
        parse_json=True,
        skip_if_missing=skip_if_missing,
        env=env,
        cwd=cwd,
    )


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    """Parse a ``#RRGGBB`` or ``#RGB`` hex string into an ``(r, g, b)`` tuple."""
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(ch * 2 for ch in cleaned)
    if len(cleaned) != 6:
        raise ValueError(f"Expected 3- or 6-digit hex color, got {hex_color!r}")
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def relative_luminance(color: str | RGBTuple) -> float:
    """Compute WCAG 2.1 relative luminance for a hex string or 0-255 ``(r, g, b)`` tuple."""
    rgb = hex_to_rgb(color) if isinstance(color, str) else color

    def _linearize(channel: int | float) -> float:
        srgb = float(channel) / 255.0
        return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _linearize(r) + 0.7152 * _linearize(g) + 0.0722 * _linearize(b)


def contrast_ratio(hex_fg: str | RGBTuple, hex_bg: str | RGBTuple) -> float:
    """Compute WCAG 2.1 contrast ratio between foreground and background colors."""
    l1 = relative_luminance(hex_fg)
    l2 = relative_luminance(hex_bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def read_fake_dom_js() -> str:
    """Return the reusable fake-DOM harness source from ``tests/_fake_dom.js``."""
    return FAKE_DOM_JS_PATH.read_text(encoding="utf-8")
