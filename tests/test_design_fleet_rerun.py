"""Deterministic tests for TKT-0336 Design Studio Phase 1 (axes, Art Director & fleet rerun)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import design_fleet_rerun as fleet_mod
from nostromo_hq.collectors import design_studio_common as dsc
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketSummary

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 32


def _make_client(
    tmp_path: Path,
    *,
    workspace_dir: Path | None = None,
    design_chat_runner: Any = None,
) -> TestClient:
    ws = workspace_dir or (tmp_path / "workspace")
    ws.mkdir(parents=True, exist_ok=True)
    return TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=ws,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                autopilot_state_dir=tmp_path / "autopilot-state",
                allow_insecure_bind=True,
            ),
            design_chat_runner=design_chat_runner,
            design_chat_timeout_seconds=5.0,
        )
    )


def _seed_workspace(ws: Path) -> None:
    """Create a realistic workspace with web UI, extension, ops, CLI-only, and protected repos."""
    # 1. Consumer web app with existing .design/refs/
    web = ws / "atelier-shop"
    (web / "static").mkdir(parents=True)
    (web / "static" / "index.html").write_text("<html><body>Shop</body></html>", encoding="utf-8")
    (web / ".design" / "refs").mkdir(parents=True)
    (web / ".design" / "refs" / "mood-1.png").write_bytes(PNG_BYTES)

    # 2. Browser extension
    ext = ws / "yt-debloat"
    (ext / "extension").mkdir(parents=True)
    (ext / "extension" / "manifest.json").write_text('{"manifest_version": 3}', encoding="utf-8")
    (ext / "extension" / "popup.html").write_text(
        "<html><body>Popup</body></html>", encoding="utf-8"
    )

    # 3. Ops dashboard
    hq = ws / "nostromo-hq"
    (hq / "src" / "nostromo_hq" / "static").mkdir(parents=True)
    (hq / "src" / "nostromo_hq" / "static" / "index.html").write_text("<html/>", encoding="utf-8")

    # 4. Pure CLI / backend-only daemon (ineligible)
    cli = ws / "host-pulse"
    (cli / "src" / "host_pulse").mkdir(parents=True)
    (cli / "src" / "host_pulse" / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (cli / "pyproject.toml").write_text("[project]\nname='host-pulse'\n", encoding="utf-8")

    # 5. Protected control-plane repo (ineligible even if it contains HTML files)
    meta = ws / "nostromo-meta"
    (meta / "static").mkdir(parents=True)
    (meta / "static" / "index.html").write_text("<html>meta</html>", encoding="utf-8")


# ---------------------------------------------------------------------------
# AC-1 & AC-2: Breakout Axes Frontmatter Round-Trip & Legacy Compatibility
# ---------------------------------------------------------------------------


def test_breakout_axes_frontmatter_roundtrip_and_refs_preservation(tmp_path: Path) -> None:
    """PUT/GET design endpoints round-trip all breakout axes without clobbering body or refs."""
    ws = tmp_path / "workspace"
    app_dir = ws / "studio-app"
    (app_dir / ".design" / "refs").mkdir(parents=True)
    ref_file = app_dir / ".design" / "refs" / "poster-ref.png"
    ref_file.write_bytes(PNG_BYTES)

    client = _make_client(tmp_path, workspace_dir=ws)
    payload = {
        "mode": "custom",
        "default_theme": "light",
        "brand_markdown": "# Studio App\n\nKeep this body intact.\n",
        "archetype": "neo-brutalist-poster",
        "boldness": "experimental",
        "composition": "asymmetric-split",
        "shape_language": "razor-sharp",
        "depth_and_shadow": "hard-offset",
        "surface_material": "ink-print",
        "typography_voice": "expressive-display",
    }
    r_put = client.put("/api/projects/studio-app/design/brand", json=payload)
    assert r_put.status_code == 200
    design = r_put.json()["design"]
    assert design["archetype"] == "neo-brutalist-poster"
    assert design["boldness"] == "experimental"
    assert design["composition"] == "asymmetric-split"
    assert design["shape_language"] == "razor-sharp"
    assert design["depth_and_shadow"] == "hard-offset"
    assert design["surface_material"] == "ink-print"
    assert design["typography_voice"] == "expressive-display"
    assert "Keep this body intact." in design["brand_markdown"]
    assert len(design["refs"]) == 1
    assert ref_file.exists() and ref_file.read_bytes() == PNG_BYTES

    r_get = client.get("/api/projects/studio-app/design")
    assert r_get.status_code == 200
    fetched = r_get.json()
    for key in (
        "archetype",
        "boldness",
        "composition",
        "shape_language",
        "depth_and_shadow",
        "surface_material",
        "typography_voice",
    ):
        assert fetched[key] == payload[key]


def test_legacy_brand_md_partial_missing_frontmatter_and_layout_rhythm(tmp_path: Path) -> None:
    """Legacy BRAND.md files without new keys or with partial/unknown values parse cleanly."""
    ws = tmp_path / "workspace"

    # Legacy without frontmatter
    legacy_plain = ws / "legacy-plain"
    (legacy_plain / ".design").mkdir(parents=True)
    (legacy_plain / ".design" / "BRAND.md").write_text(
        "# Old Brief\n\nPlain body.\n", encoding="utf-8"
    )

    # Partial frontmatter + unknown axis value + legacy layout_rhythm
    legacy_partial = ws / "legacy-partial"
    (legacy_partial / ".design").mkdir(parents=True)
    (legacy_partial / ".design" / "BRAND.md").write_text(
        "---\nmode: custom\ndefault_theme: light\narchetype: unknown-vibe\n"
        "layout_rhythm: swiss-grid\nboldness: experimental\n---\n\n# Partial\n",
        encoding="utf-8",
    )

    client = _make_client(tmp_path, workspace_dir=ws)

    d_plain = client.get("/api/projects/legacy-plain/design").json()
    assert d_plain["mode"] == "custom"
    assert d_plain["archetype"] == ""
    assert d_plain["boldness"] == "distinctive"
    assert d_plain["composition"] == ""

    d_partial = client.get("/api/projects/legacy-partial/design").json()
    assert d_partial["mode"] == "custom"
    assert d_partial["default_theme"] == "light"
    assert d_partial["archetype"] == ""  # unknown value safely ignored
    assert d_partial["boldness"] == "experimental"
    assert d_partial["composition"] == "swiss-grid"  # mapped from legacy layout_rhythm
    assert d_partial["layout_rhythm"] == "swiss-grid"

    # Saving without explicitly specifying boldness preserves existing boldness: experimental
    r_save = client.put(
        "/api/projects/legacy-partial/design/brand",
        json={
            "mode": "custom",
            "default_theme": "light",
            "brand_markdown": d_partial["brand_markdown"],
            "layout_rhythm": "swiss-grid",
        },
    )
    assert r_save.status_code == 200
    assert r_save.json()["design"]["boldness"] == "experimental"


def test_extra_forbid_on_request_models_accepts_axes_and_rejects_unknown_keys(
    tmp_path: Path,
) -> None:
    """Request models accept breakout axes + layout_rhythm and reject unknown keys with 422."""
    ws = tmp_path / "workspace"
    (ws / "demo").mkdir(parents=True)
    client = _make_client(tmp_path, workspace_dir=ws)

    r_bad_save = client.put(
        "/api/projects/demo/design/brand",
        json={"mode": "custom", "brand_markdown": "# Hi", "unknown_extra_key": "nope"},
    )
    assert r_bad_save.status_code == 422

    r_bad_chat = client.post(
        "/api/projects/demo/design/chat",
        json={"mood": "editorial", "unexpected_field": 123},
    )
    assert r_bad_chat.status_code == 422

    r_bad_fleet = client.post(
        "/api/design/fleet-rerun",
        json={"projects": ["demo"], "not_a_real_field": True},
    )
    assert r_bad_fleet.status_code == 422


# ---------------------------------------------------------------------------
# AC-3: Anti-AI-Slop Art Director Prompt Injection
# ---------------------------------------------------------------------------


def test_design_chat_injects_anti_slop_art_director_prompt_and_axes(tmp_path: Path) -> None:
    """POST /design/chat injects Anti-AI-Slop rules, self-hosted .woff2, and breakout axes."""
    ws = tmp_path / "workspace"
    (ws / "craft-ui").mkdir(parents=True)
    captured: dict[str, Any] = {}

    def _fake_runner(argv: list[str], cwd: Path, timeout: float) -> str:
        captured["prompt"] = argv[argv.index("-p") + 1]
        return json.dumps(
            {
                "reply": "Proposed a sculpted ceramic floating studio canvas.",
                "proposal": {
                    "palette_hexes": ["#F2EFE9", "#FFFFFF", "#1D1B18", "#2A5C45"],
                    "typography": "Bricolage Grotesque / DM Sans / JetBrains Mono (.woff2)",
                    "mood_summary": "Warm sculptural studio.",
                    "style_rules": ["Self-host .woff2 in static/fonts/"],
                    "default_theme": "light",
                },
            }
        )

    client = _make_client(tmp_path, workspace_dir=ws, design_chat_runner=_fake_runner)
    resp = client.post(
        "/api/projects/craft-ui/design/chat",
        json={
            "mood": "warm-club-brand-shop",
            "default_theme": "light",
            "archetype": "soft-sculptural",
            "boldness": "experimental",
            "composition": "floating-object",
            "shape_language": "sculptural-organic",
            "depth_and_shadow": "warm-diffused",
            "surface_material": "warm-ceramic",
            "typography_voice": "sculptural-display",
        },
    )
    assert resp.status_code == 200
    prompt = captured["prompt"]
    assert "Inter-only" in prompt
    assert "purple-to-cyan" in prompt
    assert "uniform nested card grids" in prompt
    assert "neon glass" in prompt
    assert "enterprise spaceship cockpit" in prompt
    assert ".woff2" in prompt
    assert "archetype: soft-sculptural" in prompt
    assert "boldness: experimental" in prompt
    assert "composition: floating-object" in prompt
    assert "shape_language: sculptural-organic" in prompt
    assert "depth_and_shadow: warm-diffused" in prompt
    assert "surface_material: warm-ceramic" in prompt
    assert "typography_voice: sculptural-display" in prompt

    # Synthesized fallback BRAND.md (when LLM omits brand_markdown) persists axes + .woff2 rule
    brand_md = resp.json()["proposal"]["brand_markdown"]
    assert "archetype: soft-sculptural" in brand_md
    assert "boldness: experimental" in brand_md
    assert ".woff2" in brand_md


# ---------------------------------------------------------------------------
# AC-4: GET /api/design/fleet-candidates
# ---------------------------------------------------------------------------


def test_fleet_candidates_detects_ui_eligibility_and_recommendations(tmp_path: Path) -> None:
    """GET /api/design/fleet-candidates classifies web, extension, CLI, and protected repos."""
    ws = tmp_path / "workspace"
    _seed_workspace(ws)
    client = _make_client(tmp_path, workspace_dir=ws)

    resp = client.get("/api/design/fleet-candidates")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_count"] == 5
    assert data["eligible_count"] == 3
    assert data["skipped_count"] == 2

    by_name = {c["project"]: c for c in data["candidates"]}
    assert by_name["atelier-shop"]["eligible"] is True
    assert by_name["atelier-shop"]["recommended_archetype"] == "warm-atelier"
    assert by_name["atelier-shop"]["has_refs"] is True
    assert by_name["atelier-shop"]["refs_count"] == 1

    assert by_name["yt-debloat"]["eligible"] is True
    assert by_name["yt-debloat"]["recommended_archetype"] == "swiss-hardware"
    assert any(s.startswith("extension:") for s in by_name["yt-debloat"]["ui_signals"])

    assert by_name["nostromo-hq"]["eligible"] is True
    assert by_name["nostromo-hq"]["recommended_archetype"] == "obsidian-instrument"

    assert by_name["host-pulse"]["eligible"] is False
    assert "CLI/backend-only" in (by_name["host-pulse"]["skip_reason"] or "")

    assert by_name["nostromo-meta"]["eligible"] is False
    assert "Protected control-plane" in (by_name["nostromo-meta"]["skip_reason"] or "")


# ---------------------------------------------------------------------------
# AC-5 & AC-7: POST /api/design/fleet-rerun (Safety, Refs, Dedup & .woff2)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_name",
    ["../outside", "foo/bar", ".hidden", "bad\\slash", "null\x00byte", ".."],
)
def test_fleet_rerun_rejects_path_traversal_and_invalid_project_names(
    tmp_path: Path, bad_name: str
) -> None:
    """POST /api/design/fleet-rerun rejects invalid/path-traversal project names with HTTP 400."""
    ws = tmp_path / "workspace"
    _seed_workspace(ws)
    client = _make_client(tmp_path, workspace_dir=ws)

    resp = client.post(
        "/api/design/fleet-rerun",
        json={"projects": ["atelier-shop", bad_name], "create_tickets": False},
    )
    assert resp.status_code == 400
    # Must fail before mutating any valid sibling project
    assert not (ws / "atelier-shop" / ".design" / "BRAND.md").exists()


def test_fleet_rerun_writes_brand_preserves_refs_skips_ineligible_and_deduplicates_tickets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fleet rerun skips protected/CLI repos, preserves refs, and deduplicates active tickets."""
    ws = tmp_path / "workspace"
    _seed_workspace(ws)
    created_calls: list[dict[str, Any]] = []

    def _fake_list_tickets(_settings: DashboardSettings, project: str) -> list[TicketSummary]:
        if project == "atelier-shop":
            # Active restyle ticket -> must deduplicate!
            return [
                TicketSummary(
                    id=9001,
                    ticket_key="TKT-9001",
                    project="atelier-shop",
                    type="task",
                    title="Restyle atelier-shop using .design/BRAND.md",
                    status="in_progress",
                    created_at="2026-12-16T00:00:00Z",
                    updated_at="2026-12-16T00:00:00Z",
                )
            ]
        if project == "yt-debloat":
            # Only a historical DONE restyle ticket -> must NOT block new ticket creation!
            return [
                TicketSummary(
                    id=100,
                    ticket_key="TKT-0100",
                    project="yt-debloat",
                    type="task",
                    title="Restyle yt-debloat using .design/BRAND.md",
                    status="done",
                    created_at="2026-12-15T00:00:00Z",
                    updated_at="2026-12-15T00:00:00Z",
                )
            ]
        return []

    def _fake_create_ticket(
        _settings: DashboardSettings,
        *,
        project: str,
        title: str,
        description: str = "",
        ticket_type: str = "task",
        overnight: bool = False,
    ) -> TicketSummary:
        created_calls.append(
            {
                "project": project,
                "title": title,
                "description": description,
                "ticket_type": ticket_type,
                "overnight": overnight,
            }
        )
        idx = len(created_calls)
        return TicketSummary(
            id=9100 + idx,
            ticket_key=f"TKT-NEW-{idx}",
            project=project,
            type=ticket_type,
            title=title,
            status="open",
            created_at="2026-12-16T01:00:00Z",
            updated_at="2026-12-16T01:00:00Z",
        )

    monkeypatch.setattr(fleet_mod, "list_project_tickets", _fake_list_tickets)
    monkeypatch.setattr(fleet_mod, "create_ticket", _fake_create_ticket)

    client = _make_client(tmp_path, workspace_dir=ws)
    resp = client.post(
        "/api/design/fleet-rerun",
        json={
            "projects": [
                "atelier-shop",
                "yt-debloat",
                "nostromo-hq",
                "host-pulse",
                "nostromo-meta",
                "does-not-exist",
            ],
            "overrides": [
                {
                    "project": "yt-debloat",
                    "archetype": "swiss-hardware",
                    "boldness": "experimental",
                }
            ],
            "create_tickets": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["updated_count"] == 3
    assert body["tickets_created"] == 2
    assert body["tickets_deduplicated"] == 1
    assert body["skipped_count"] == 3
    assert body["error_count"] == 0

    by_proj = {item["project"]: item for item in body["results"]}

    # Protected & CLI & missing repos skipped without writing BRAND.md
    assert by_proj["nostromo-meta"]["status"] == "skipped"
    assert not (ws / "nostromo-meta" / ".design" / "BRAND.md").exists()
    assert by_proj["host-pulse"]["status"] == "skipped"
    assert not (ws / "host-pulse" / ".design" / "BRAND.md").exists()
    assert by_proj["does-not-exist"]["status"] == "skipped"

    # atelier-shop: BRAND.md written, refs preserved, active ticket deduplicated
    assert by_proj["atelier-shop"]["status"] == "updated"
    assert by_proj["atelier-shop"]["brand_written"] is True
    assert by_proj["atelier-shop"]["refs_preserved"] == 1
    assert by_proj["atelier-shop"]["existing_ticket_id"] == "TKT-9001"
    assert by_proj["atelier-shop"]["ticket_id"] is None
    assert (ws / "atelier-shop" / ".design" / "refs" / "mood-1.png").read_bytes() == PNG_BYTES
    shop_brand = (ws / "atelier-shop" / ".design" / "BRAND.md").read_text(encoding="utf-8")
    assert dsc.parse_brand_axes(shop_brand)["archetype"] == "warm-atelier"

    # yt-debloat: extension font dir + override applied + new ticket created despite done ticket
    assert by_proj["yt-debloat"]["status"] == "queued"
    assert by_proj["yt-debloat"]["archetype"] == "swiss-hardware"
    assert by_proj["yt-debloat"]["boldness"] == "experimental"
    ext_ticket = next(c for c in created_calls if c["project"] == "yt-debloat")
    assert "extension/fonts/" in ext_ticket["description"]
    assert ".woff2" in ext_ticket["description"]

    # nostromo-hq: web static/fonts/ instruction in ticket body
    hq_ticket = next(c for c in created_calls if c["project"] == "nostromo-hq")
    assert "static/fonts/" in hq_ticket["description"]
    assert ".woff2" in hq_ticket["description"]


def test_fleet_rerun_dry_run_does_not_write_files_or_create_tickets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dry-run mode evaluates targets without writing BRAND.md or calling ticket APIs."""
    ws = tmp_path / "workspace"
    _seed_workspace(ws)

    def _fail_if_called(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Ticket API must not be called during dry_run")

    monkeypatch.setattr(fleet_mod, "list_project_tickets", _fail_if_called)
    monkeypatch.setattr(fleet_mod, "create_ticket", _fail_if_called)

    client = _make_client(tmp_path, workspace_dir=ws)
    resp = client.post("/api/design/fleet-rerun", json={"dry_run": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["dry_run"] is True
    assert body["updated_count"] == 0
    assert body["tickets_created"] == 0
    assert len(body["results"]) == 3
    assert all(r["brand_written"] is False for r in body["results"])
    assert not (ws / "atelier-shop" / ".design" / "BRAND.md").exists()


# ---------------------------------------------------------------------------
# GÖDEL Check: Adversarial Boundary & Soundness Probes
# ---------------------------------------------------------------------------


def test_godel_layout_rhythm_cannot_inject_yaml_frontmatter_or_flip_mode(
    tmp_path: Path,
) -> None:
    """Newlines in layout_rhythm must never inject YAML frontmatter keys or flip mode/theme."""
    ws = tmp_path / "workspace"
    app_dir = ws / "inject-check"
    (app_dir / "static").mkdir(parents=True)
    (app_dir / "static" / "index.html").write_text("<html><body>Hi</body></html>", encoding="utf-8")
    client = _make_client(tmp_path, workspace_dir=ws)

    malicious_rhythm = "r\nmode: pragmatic\ndefault_theme: light\n---\n# hi"
    assert len(malicious_rhythm) <= 64

    # Probe 1a: PUT /api/projects/{project}/design/brand
    r_put = client.put(
        "/api/projects/inject-check/design/brand",
        json={
            "mode": "custom",
            "default_theme": "dark",
            "brand_markdown": "# Inject Check\n\nBody.\n",
            "archetype": "obsidian-instrument",
            "layout_rhythm": malicious_rhythm,
            "shape_language": "machined-hardware",
            "typography_voice": "swiss-grotesk-mono",
        },
    )
    if r_put.status_code == 200:
        fetched = client.get("/api/projects/inject-check/design").json()
        assert fetched["mode"] == "custom"
        assert fetched["default_theme"] == "dark"
        assert fetched["shape_language"] == "machined-hardware"
        assert fetched["typography_voice"] == "swiss-grotesk-mono"
    else:
        assert r_put.status_code in {400, 422}

    # Probe 1b: POST /api/design/fleet-rerun
    r_fleet = client.post(
        "/api/design/fleet-rerun",
        json={
            "projects": ["inject-check"],
            "default_theme": "dark",
            "layout_rhythm": malicious_rhythm,
            "shape_language": "razor-sharp",
            "create_tickets": False,
        },
    )
    if r_fleet.status_code == 200:
        fetched = client.get("/api/projects/inject-check/design").json()
        assert fetched["mode"] == "custom"
        assert fetched["default_theme"] == "dark"
        assert fetched["shape_language"] == "razor-sharp"
    else:
        assert r_fleet.status_code in {400, 422}


def test_godel_protected_repo_cannot_be_bypassed_via_workspace_symlink_alias(
    tmp_path: Path,
) -> None:
    """An in-workspace symlink aliasing nostromo-meta must never allow fleet-rerun writes."""
    ws = tmp_path / "workspace"
    _seed_workspace(ws)
    alias = ws / "meta-alias"
    alias.symlink_to(ws / "nostromo-meta")

    client = _make_client(tmp_path, workspace_dir=ws)
    resp = client.post(
        "/api/design/fleet-rerun",
        json={"projects": ["meta-alias"], "create_tickets": False},
    )
    assert not (ws / "nostromo-meta" / ".design" / "BRAND.md").exists()
    if resp.status_code == 200:
        item = resp.json()["results"][0]
        assert item["status"] == "skipped"
    else:
        assert resp.status_code in {400, 404}


def test_godel_override_path_traversal_and_nested_extra_forbid(tmp_path: Path) -> None:
    """Overrides validate project names up-front and enforce extra='forbid' on nested objects."""
    ws = tmp_path / "workspace"
    _seed_workspace(ws)
    client = _make_client(tmp_path, workspace_dir=ws)

    # Path traversal inside overrides[].project must reject with 400 before touching sibling repos
    r_trav = client.post(
        "/api/design/fleet-rerun",
        json={
            "projects": ["atelier-shop"],
            "overrides": [{"project": "../outside", "archetype": "swiss-hardware"}],
            "create_tickets": False,
        },
    )
    assert r_trav.status_code == 400
    assert not (ws / "atelier-shop" / ".design" / "BRAND.md").exists()

    # Unknown field inside nested override object must reject with 422
    r_extra = client.post(
        "/api/design/fleet-rerun",
        json={
            "overrides": [{"project": "atelier-shop", "bogus_nested_key": "nope"}],
            "create_tickets": False,
        },
    )
    assert r_extra.status_code == 422


def test_godel_ticket_service_error_isolation_and_blocked_status_dedup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket API error on one project isolates to error_count; blocked/creative-refresh dedups."""
    ws = tmp_path / "workspace"
    _seed_workspace(ws)
    created: list[str] = []

    def _fake_list(_settings: DashboardSettings, project: str) -> list[TicketSummary]:
        if project == "atelier-shop":
            raise fleet_mod.TicketsServiceError(503, "tickets service unavailable")
        if project == "yt-debloat":
            return [
                TicketSummary(
                    id=501,
                    ticket_key="TKT-0501",
                    project="yt-debloat",
                    type="task",
                    title="CREATIVE REFRESH for popup UI",
                    status="blocked",
                    created_at="2026-12-16T00:00:00Z",
                    updated_at="2026-12-16T00:00:00Z",
                )
            ]
        return []

    def _fake_create(
        _settings: DashboardSettings,
        *,
        project: str,
        title: str,
        description: str = "",
        ticket_type: str = "task",
        overnight: bool = False,
    ) -> TicketSummary:
        created.append(project)
        return TicketSummary(
            id=9200,
            ticket_key="TKT-9200",
            project=project,
            type=ticket_type,
            title=title,
            status="open",
            created_at="2026-12-16T01:00:00Z",
            updated_at="2026-12-16T01:00:00Z",
        )

    monkeypatch.setattr(fleet_mod, "list_project_tickets", _fake_list)
    monkeypatch.setattr(fleet_mod, "create_ticket", _fake_create)

    client = _make_client(tmp_path, workspace_dir=ws)
    resp = client.post(
        "/api/design/fleet-rerun",
        json={"projects": ["atelier-shop", "yt-debloat", "nostromo-hq"], "create_tickets": True},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["error_count"] == 1
    assert body["tickets_deduplicated"] == 1
    assert body["tickets_created"] == 1
    assert created == ["nostromo-hq"]
    by_proj = {r["project"]: r for r in body["results"]}
    assert by_proj["atelier-shop"]["status"] == "error"
    assert by_proj["atelier-shop"]["brand_written"] is True
    assert by_proj["yt-debloat"]["existing_ticket_id"] == "TKT-0501"
    assert by_proj["nostromo-hq"]["ticket_id"] == "TKT-9200"


def test_design_chat_and_frontmatter_helpers_block_multiline_layout_rhythm(tmp_path: Path) -> None:
    """Chat endpoint rejects multiline layout_rhythm (422) and helpers sanitize defensively."""
    ws = tmp_path / "workspace"
    app_dir = ws / "chat-inject"
    (app_dir / "static").mkdir(parents=True)
    (app_dir / "static" / "index.html").write_text("<html></html>", encoding="utf-8")
    client = _make_client(tmp_path, workspace_dir=ws)

    resp = client.post(
        "/api/projects/chat-inject/design/chat",
        json={"layout_rhythm": "dense\nmode: pragmatic\n---", "default_theme": "dark"},
    )
    assert resp.status_code == 422

    normalized = dsc._normalize_custom_brand_markdown(
        "# Body\n",
        "dark",
        axes={"layout_rhythm": "dense\nmode: pragmatic\n---", "shape_language": "razor-sharp"},
    )
    mode, theme, _ = dsc._parse_brand_metadata(normalized)
    assert mode == "custom"
    assert theme == "dark"
    assert dsc.parse_brand_axes(normalized)["shape_language"] == "razor-sharp"


def test_evaluate_candidate_rejects_resolved_protected_repo_symlink(tmp_path: Path) -> None:
    """_evaluate_candidate blocks protected repos even when passed a symlinked alias dir."""
    ws = tmp_path / "workspace"
    _seed_workspace(ws)
    alias = ws / "meta-alias"
    alias.symlink_to(ws / "nostromo-meta")

    cand = fleet_mod._evaluate_candidate("meta-alias", alias)
    assert cand.eligible is False
    assert cand.skip_reason is not None
    assert "nostromo-meta" in cand.skip_reason
