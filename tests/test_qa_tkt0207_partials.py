"""Integration checks for HTML partial boundaries and deployment changes."""

import hashlib
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import DashboardSettings, create_app
from nostromo_hq.static_assets import read_assembled_index_html

STATIC = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def test_multiline_manifest_only_changes_existing_intertag_whitespace() -> None:
    """Several partials open containers closed in later files. Compare all markup."""
    index = (STATIC / "index.html").read_text(encoding="utf-8")
    directives = re.findall(r"^ +<!-- @include (partials/[^ ]+) -->\n", index, re.MULTILINE)
    assert len(directives) == 11
    compact = index
    for target in directives:
        content = (STATIC / target).read_text(encoding="utf-8")
        compact = re.sub(
            rf"^ +<!-- @include {re.escape(target)} -->\n",
            lambda _, markup=content: markup,
            compact,
            flags=re.MULTILINE,
        )

    def fragments(html: str) -> list[str]:
        return re.split(r"(?<=>)[ \t\n]+(?=<)", html)

    assert fragments(read_assembled_index_html(STATIC)) == fragments(compact)


def test_stale_quota_file_cannot_mask_missing_or_replaced_partial(tmp_path: Path) -> None:
    """Simulate an in-place upgrade with a leftover numbered file and a warm read."""
    shutil.copyfile(STATIC / "index.html", tmp_path / "index.html")
    parts = shutil.copytree(STATIC / "partials", tmp_path / "partials")
    current = parts / "modal-usage-quotas.html"
    stale = parts / ("05d-" + current.name)
    stale.write_text("obsolete quota markup", encoding="utf-8")
    initial = read_assembled_index_html(tmp_path)
    assert "obsolete quota markup" not in initial
    current.unlink()
    with pytest.raises(FileNotFoundError, match=re.escape(current.name)):
        read_assembled_index_html(tmp_path)
    current.write_text("<aside>Quota Δ</aside>", encoding="utf-8")
    recovered = read_assembled_index_html(tmp_path)
    assert recovered.count("<aside>Quota Δ</aside>") == 1
    assert "obsolete quota markup" not in recovered


def test_served_page_and_bundle_bytes_at_max_crew_capacity(monkeypatch) -> None:
    monkeypatch.setattr(
        "nostromo_hq.app.load_power_profile", lambda settings: SimpleNamespace(max_crews=8)
    )
    expected = read_assembled_index_html(STATIC)
    with TestClient(create_app(DashboardSettings(allow_insecure_bind=True))) as client:
        page = client.get("/")
        assert page.status_code == 200
        for asset in ("/static/styles.css", "/static/app.js"):
            versions = re.findall(rf'"{re.escape(asset)}\?v=([a-f0-9]{{8}})"', page.text)
            assert len(versions) == 1
            url = f"{asset}?v={versions[0]}"
            response = client.get(url)
            assert response.status_code == 200
            assert hashlib.sha256(response.content).hexdigest()[:8] == versions[0]
            expected = expected.replace(asset, url)
        # Only the crew grid is generated dynamically by the route.
        expected = expected.replace('data-max-slots="2"', 'data-max-slots="8"', 1)
        before, grid = expected.split("<!-- @overview-crew-slots -->")
        _, after = grid.split("<!-- /@overview-crew-slots -->")
        assert page.text.startswith(before)
        assert page.text.endswith(after)
        slots = page.text[len(before) : -len(after)]
        assert "data-crew-slot" not in slots
