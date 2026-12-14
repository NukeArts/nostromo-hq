"""QA adversarial probes for TKT-0206 route decomposition."""

from __future__ import annotations

from collections import Counter

from fastapi.routing import APIRoute

from nostromo_hq.app import create_app
from tests._test_helpers import make_settings


def _routes(tmp_path):  # type: ignore[no-untyped-def]
    app = create_app(make_settings(tmp_path))
    return [r for r in app.routes if isinstance(r, APIRoute)]


def test_no_duplicate_method_path_after_split(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """A split must not register the same endpoint twice (shadowed handler)."""
    counts = Counter((m, r.path) for r in _routes(tmp_path) for m in r.methods)
    assert [k for k, v in counts.items() if v > 1] == []


def test_operation_ids_unique_and_core_routes_present(tmp_path) -> None:  # type: ignore[no-untyped-def]
    routes = _routes(tmp_path)
    ids = [r.unique_id for r in routes]
    assert len(ids) == len(set(ids))
    paths = {r.path for r in routes}
    for p in (
        "/api/tickets",
        "/api/crew",
        "/api/timeline",
        "/api/autopilot",
        "/api/projects/{project_name}/git/diff",
        "/api/projects/{project_name}/git/stash",
        "/api/projects/{project_name}/git/discard",
    ):
        assert p in paths, p


def test_two_apps_are_isolated(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Repeated create_app must not leak route state between instances."""
    a = _routes(tmp_path)
    b = _routes(tmp_path)
    assert len(a) == len(b)
