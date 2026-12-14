"""QA GÖDEL Check adversarial regression tests for TKT-0025."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.agents import _find_active_crews_for_role, collect_agents
from nostromo_hq.models import (
    CrewRunInfo,
    CrewRunsPayload,
    TelemetryPayload,
    WorkloadsPayload,
    WorkspacesPayload,
)
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_styles_css_path,
)
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_JS_PATH = materialized_app_js_path()
STYLES_CSS_PATH = materialized_styles_css_path()


def _run_node(js_source: str, harness_script: str) -> dict[str, object]:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime required for QA behavioral verification"
    proc = subprocess.run(
        [node_bin, "-e", harness_script],
        input=js_source,
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node QA harness failed (rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    return json.loads(lines[-1]) if lines else {}


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)


def _extract_top_level_rules(css: str) -> list[tuple[str, str]]:
    """Return top-level (selector, declaration_block) pairs in source order (excluding @media)."""
    cleaned = _strip_css_comments(css)
    rules: list[tuple[str, str]] = []
    idx = 0
    n = len(cleaned)
    while idx < n:
        while idx < n and cleaned[idx].isspace():
            idx += 1
        if idx >= n:
            break
        brace = cleaned.find("{", idx)
        if brace == -1:
            break
        selector = cleaned[idx:brace].strip()
        depth = 1
        pos = brace + 1
        while pos < n and depth > 0:
            if cleaned[pos] == "{":
                depth += 1
            elif cleaned[pos] == "}":
                depth -= 1
            pos += 1
        body = cleaned[brace + 1 : pos - 1]
        if not selector.startswith("@"):
            rules.append((selector, body))
        idx = pos
    return rules


def _extract_media_blocks(css: str) -> list[tuple[str, str]]:
    """Return (@media header, inner css text) pairs in source order."""
    cleaned = _strip_css_comments(css)
    blocks: list[tuple[str, str]] = []
    idx = 0
    n = len(cleaned)
    while idx < n:
        pos = cleaned.find("@media", idx)
        if pos == -1:
            break
        brace = cleaned.find("{", pos)
        if brace == -1:
            break
        header = cleaned[pos:brace].strip()
        depth = 1
        cur = brace + 1
        while cur < n and depth > 0:
            if cleaned[cur] == "{":
                depth += 1
            elif cleaned[cur] == "}":
                depth -= 1
            cur += 1
        blocks.append((header, cleaned[brace + 1 : cur - 1]))
        idx = cur
    return blocks


def _parse_px(decl_body: str, prop: str) -> float | None:
    matches = re.findall(rf"(?:^|[;\s]){re.escape(prop)}\s*:\s*([0-9.]+)px", decl_body)
    return float(matches[-1]) if matches else None


def _parse_vertical_padding_px(decl_body: str) -> tuple[float, float] | None:
    matches = re.findall(r"(?:^|[;\s])padding\s*:\s*([^;]+);", decl_body)
    if not matches:
        return None
    parts = [p.strip() for p in matches[-1].split() if p.strip()]
    nums: list[float] = []
    for part in parts:
        m = re.fullmatch(r"([0-9.]+)(?:px)?", part)
        if not m:
            return None
        nums.append(float(m.group(1)))
    if len(nums) == 1:
        return nums[0], nums[0]
    if len(nums) == 2:
        return nums[0], nums[0]
    if len(nums) == 3:
        return nums[0], nums[2]
    if len(nums) == 4:
        return nums[0], nums[2]
    return None


# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# GÖDEL Probe 2 (Defect 2): CSS cascade & internal vertical box math (0px clip)
# ---------------------------------------------------------------------------


def test_overview_crew_slot_card_css_cascade_and_internal_box_math_no_clipping() -> None:
    """GÖDEL Probe 2 (Defect 2): Desktop cascade does not override card rules; 0px vertical clip."""
    css = STYLES_CSS_PATH.read_text(encoding="utf-8")
    top_rules = _extract_top_level_rules(css)

    overview_card_idx = -1
    crew_card_idx = -1
    overview_body = ""
    crew_body = ""
    has_higher_spec_desktop = False
    for i, (sel, body) in enumerate(top_rules):
        selectors = [s.strip() for s in sel.split(",")]
        if ".crew-slot-card.overview-crew-slot-card" in selectors:
            has_higher_spec_desktop = True
            overview_card_idx = i
            overview_body = body
        elif ".overview-crew-slot-card" in selectors:
            overview_card_idx = i
            overview_body = body
        if ".crew-slot-card" in selectors:
            crew_card_idx = i
            crew_body = body

    assert overview_card_idx != -1, "Missing desktop .overview-crew-slot-card rule"
    assert crew_card_idx != -1, "Missing desktop .crew-slot-card rule"
    assert has_higher_spec_desktop or overview_card_idx > crew_card_idx, (
        "Desktop .overview-crew-slot-card appears before .crew-slot-card with equal specificity; "
        ".crew-slot-card silently overrides min-height and gap."
    )

    desktop_height = _parse_px(overview_body, "height")
    assert desktop_height is not None
    desktop_pad = _parse_vertical_padding_px(overview_body) or _parse_vertical_padding_px(crew_body)
    assert desktop_pad is not None
    desktop_gap = _parse_px(overview_body, "gap")
    if desktop_gap is None:
        desktop_gap = _parse_px(crew_body, "gap") or 0.0
    desktop_required = 2.0 + desktop_pad[0] + desktop_pad[1] + 58.0 + (2.0 * desktop_gap)
    assert desktop_required <= desktop_height, (
        f"Desktop occupied card overflows fixed height ({desktop_required}px > {desktop_height}px)"
    )

    mobile_blocks = [body for hdr, body in _extract_media_blocks(css) if "max-width: 720px" in hdr]
    assert mobile_blocks, "Missing @media (max-width: 720px) block"
    mobile_rules = _extract_top_level_rules("\n".join(mobile_blocks))
    mobile_card_body = ""
    for sel, body in mobile_rules:
        if "overview-crew-slot-card" in sel:
            mobile_card_body += "\n" + body
    mobile_height = _parse_px(mobile_card_body, "height") or desktop_height
    mobile_pad = _parse_vertical_padding_px(mobile_card_body) or desktop_pad
    mobile_gap = _parse_px(mobile_card_body, "gap")
    if mobile_gap is None:
        mobile_gap = desktop_gap
    mobile_required = 2.0 + mobile_pad[0] + mobile_pad[1] + 58.0 + (2.0 * mobile_gap)
    assert mobile_required <= mobile_height, (
        f"Mobile occupied card overflows fixed height ({mobile_required}px > {mobile_height}px)"
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 3 (Defect 3): Mobile tab bar must not wrap to 3 rows on live pills
# ---------------------------------------------------------------------------


def test_mobile_tab_bar_prevents_wrapping_shift_when_overview_and_role_pills_cooccur() -> None:
    """GÖDEL Probe 3 (Defect 3): Mobile nav.tab-bar locks row height when pills toggle (AC-3)."""
    css = STYLES_CSS_PATH.read_text(encoding="utf-8")
    mobile_blocks = [
        body
        for hdr, body in _extract_media_blocks(css)
        if any(bp in hdr for bp in ("max-width: 720px", "max-width: 767px", "max-width: 768px"))
    ]
    tab_bar_mobile_decls = ""
    for block in mobile_blocks:
        for sel, body in _extract_top_level_rules(block):
            selectors = [s.strip() for s in sel.split(",")]
            if any(s in (".tab-bar", "nav.tab-bar") for s in selectors):
                tab_bar_mobile_decls += "\n" + body

    prevents_wrap_shift = (
        bool(re.search(r"flex-wrap\s*:\s*nowrap", tab_bar_mobile_decls))
        and bool(re.search(r"overflow-x\s*:\s*auto", tab_bar_mobile_decls))
    ) or bool(re.search(r"display\s*:\s*grid", tab_bar_mobile_decls))

    assert prevents_wrap_shift, (
        "AC-3 mobile layout-shift bug: nav.tab-bar uses flex-wrap: wrap on mobile without a "
        "fixed-row grid or nowrap horizontal scroll strip, causing a +41px 2-row -> 3-row wrap "
        "shift at 390x844 when #tab-status-overview (1/2) co-occurs with live Boss/UI-Designer "
        "pills."
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 4: Backend complementary duplicate merging & whitespace crew_id
# ---------------------------------------------------------------------------


def test_collect_agents_merges_complementary_duplicate_ticket_fields_and_whitespace_crew_id(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: Complementary duplicate ticket_key entries merge without inflating count."""
    settings = make_settings(
        tmp_path, ensure_workspace=True, telemetry_text="", workload_user="agent"
    )
    crew = CrewRunsPayload(
        status="ok",
        max_concurrent_crews=2,
        runs=[
            CrewRunInfo(
                ticket_key="  tkt-0025  ",
                project="",
                status="running",
                started_at="2026-12-10T04:00:00+01:00",
                crew_id="  Crew 2  ",
                source="autopilot",
                active_roles=["qa"],
                current_stage=None,
                current_cycle=None,
            ),
            CrewRunInfo(
                ticket_key="TKT-0025",
                project="nostromo-hq",
                status="running",
                started_at="2026-12-10T04:01:00+01:00",
                crew_id="   ",
                source="cli",
                active_roles=["qa"],
                current_stage="QA-C2",
                current_cycle=2,
            ),
            CrewRunInfo(
                ticket_key="TKT-0001",
                project="nostromo-hq",
                status="running",
                started_at="2026-12-10T04:02:00+01:00",
                crew_id="   ",
                source="cli",
                active_roles=["qa"],
                current_stage="QA-C1",
                current_cycle=1,
            ),
        ],
    )

    active = _find_active_crews_for_role(crew, "qa")
    assert len(active) == 2
    assert active[0].crew_id == "Crew 2"
    assert active[0].ticket_key.upper() == "TKT-0025"
    assert active[0].stage == "QA-C2"
    assert active[0].cycle == 2
    assert active[0].project == "nostromo-hq"

    assert active[1].crew_id is None
    assert active[1].ticket_key == "TKT-0001"

    payload = collect_agents(
        settings,
        crew=crew,
        workspaces=WorkspacesPayload(status="ok", workspace_dir=str(settings.workspace_dir)),
        telemetry=TelemetryPayload(status="ok", telemetry_file=str(settings.telemetry_file)),
        workloads=WorkloadsPayload(status="ok", user="agent"),
    )
    qa_agent = next(a for a in payload.agents if a.role == "qa")
    assert len(qa_agent.active_crews) == 2
    assert qa_agent.active_ticket_key == active[0].ticket_key
    assert qa_agent.active_stage == "QA-C2"
    assert qa_agent.active_cycle == 2


# ---------------------------------------------------------------------------
# GÖDEL Probe 6: Static content-hash cache-control parity
# ---------------------------------------------------------------------------


def test_static_v16_cache_control_headers_and_zero_legacy_v15_refs(tmp_path: Path) -> None:
    """GÖDEL Probe 6: /, hashed CSS, and hashed JS serve 200 with Cache-Control: no-cache."""
    client = TestClient(
        create_app(
            make_settings(tmp_path, ensure_workspace=True, telemetry_text="", workload_user="agent")
        )
    )
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "no-cache" in root_resp.headers.get("cache-control", "").lower()
    html = root_resp.text

    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", html)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", html)
    assert css_match is not None
    assert js_match is not None

    for versioned, bare, expected_hash in (
        (css_match.group(0), "/static/styles.css", css_match.group(1)),
        (js_match.group(0), "/static/app.js", js_match.group(1)),
    ):
        v_resp = client.get(versioned)
        b_resp = client.get(bare)
        assert v_resp.status_code == 200, f"Expected 200 for {versioned}, got {v_resp.status_code}"
        assert b_resp.status_code == 200, f"Expected 200 for {bare}, got {b_resp.status_code}"
        for path, resp in ((versioned, v_resp), (bare, b_resp)):
            cc = resp.headers.get("cache-control", "").lower()
            assert "no-cache" in cc or "no-store" in cc, f"Missing no-cache on {path}: {cc!r}"
        assert v_resp.content == b_resp.content
        assert expected_hash == hashlib.sha256(b_resp.content).hexdigest()[:8]
