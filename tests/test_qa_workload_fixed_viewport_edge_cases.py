"""Adversarial QA GÖDEL Check regression tests for TKT-0020 (Cycle 1)."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _load_dev_test_helpers() -> tuple[str, object, object]:
    helper_path = Path(__file__).with_name("test_workload_fixed_viewport_retention_and_freeze.py")
    spec = importlib.util.spec_from_file_location("_tkt0020_dev_helpers", helper_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._RUNTIME_HARNESS_PREFIX, mod._contrast_ratio, mod._extract_css_rule_block


_RUNTIME_HARNESS_PREFIX, _contrast_ratio, _extract_css_rule_block = _load_dev_test_helpers()


def _make_client(tmp_path: Path) -> TestClient:
    ws_dir = tmp_path / "workspaces"
    ws_dir.mkdir(exist_ok=True)
    settings = DashboardSettings(
        workspaces_dir=ws_dir,
        telemetry_path=tmp_path / "runs.jsonl",
        host_pulse_bin=str(tmp_path / "missing-host-pulse"),
        workload_user="agent",
    )
    return TestClient(create_app(settings))


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path.home() / ".antigravity-ide-server",
        Path("/usr/local"),
        Path("/opt"),
    ):
        if not root.exists():
            continue
        for candidate in root.rglob("node"):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


def _run_node(tmp_path: Path, body_js: str) -> dict[str, object]:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required for QA runtime probes"
    client = _make_client(tmp_path)
    app_js = client.get("/static/app.js?v=25").text
    app_js_file = tmp_path / "app_qa_probe.js"
    app_js_file.write_text(app_js, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, "-e", _RUNTIME_HARNESS_PREFIX + "\n" + body_js],
        env={**os.environ, "APP_JS_PATH": str(app_js_file)},
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"QA Node probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)


def test_qa_godel_pid_reuse_category_split_empty_container_id_and_malformed_fields(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: PID reuse, category split, fallback container keys & malformed payloads."""
    body_js = r"""
// 1. Same PID + same command disappears and reappears within 59s -> transitions back to Live
const origProc = mkProc(7777, "pytest", "uv run pytest tests/test_reappear.py");
const t0 = fakeNowMs;
hq.renderWorkloads(mkWorkloads([origProc]), t0);
const keyOrig = hq.buildWorkloadEntryKey({ kind: "process", data: origProc });
const firstSeenBefore = hq.state.workloadScopes.overview.entries.get(keyOrig).firstSeenAtMs;

fakeNowMs += 10000;
hq.renderWorkloads(mkWorkloads([]), fakeNowMs);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-exited").length, 1);

// Reappears at +59000ms (just before 60s TTL) -> transitions cleanly back to Live, no duplicate
fakeNowMs += 59000;
hq.renderWorkloads(mkWorkloads([origProc]), fakeNowMs);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row").length, 1);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-live").length, 1);
const entryAfter = hq.state.workloadScopes.overview.entries.get(keyOrig);
assert.strictEqual(entryAfter.firstSeenAtMs, firstSeenBefore, "firstSeenAtMs preserved on revive");
assert.strictEqual(entryAfter.exitedAtMs, null, "exitedAtMs cleared on revive");

// 2. Same PID reused with same command string under DIFFERENT category -> distinct entries
fakeNowMs += 2000;
hq.renderWorkloads(mkWorkloads([]), fakeNowMs); // origProc (pytest) exits
fakeNowMs += 2000;
const diffCatProc = mkProc(7777, "chromium", "uv run pytest tests/test_reappear.py");
hq.renderWorkloads(mkWorkloads([diffCatProc]), fakeNowMs);
const catRows = workloadsList.querySelectorAll(".workload-row");
assert.strictEqual(catRows.length, 2, "Category change on same PID must not collide");
assert.strictEqual(catRows[0].getAttribute("data-workload-state"), "live");
assert.strictEqual(catRows[1].getAttribute("data-workload-state"), "exited");

// 3. Containers with empty id fall back to distinct names/image keys; malformed proc fields safe
const emptyIdCtrA = { id: "", names: ["worker-a"], image: "img:1", status: "", state: "" };
const emptyIdCtrB = { id: "", names: ["worker-b"], image: "img:2", status: null, state: null };
const malformedProc = {
  pid: 8888,
  category: "pytest",
  command: null,
  elapsed_seconds: Number.NaN,
  cpu_percent: null,
  mem_percent: undefined,
};
fakeNowMs += 1000;
hq.renderWorkloads(mkWorkloads([malformedProc], [emptyIdCtrA, emptyIdCtrB]), fakeNowMs);
const liveRows = workloadsList.querySelectorAll(".workload-row.is-live");
assert.strictEqual(liveRows.length, 3);
assert.ok(!workloadsList.textContent.includes("NaN"), "Malformed fields must never render NaN");
assert.ok(workloadsList.textContent.includes("(no command)"), "Null command renders safe fallback");

console.log(JSON.stringify({ ok: true, liveRowCount: liveRows.length }));
"""
    out = _run_node(tmp_path, body_js)
    assert out["ok"] is True
    assert out["liveRowCount"] == 3


def test_qa_godel_exact_ttl_boundary_clock_skew_and_frozen_over_ttl_resume(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: 59999ms vs 60000ms boundary, clock skew clamping, frozen > 60s resume."""
    body_js = r"""
const p1 = mkProc(6101, "pytest", "pytest tests/test_ttl_boundary.py");
hq.renderWorkloads(mkWorkloads([p1]), fakeNowMs);
const key1 = hq.buildWorkloadEntryKey({ kind: "process", data: p1 });

// Expand p1 so we can also assert expandedKeys cleanup on TTL expiry
workloadsList.querySelector(".workload-cmd-btn").click();
assert.strictEqual(hq.state.workloadScopes.overview.expandedKeys.has(key1), true);

// Exit at tExit
fakeNowMs += 5000;
const tExit = fakeNowMs;
hq.renderWorkloads(mkWorkloads([]), tExit);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-exited").length, 1);

// Backward clock skew (-12345ms) and non-finite inputs must clamp to 0s and never prune
assert.strictEqual(hq.formatWorkloadExitedLabel(tExit, tExit - 12345), "Exited · 0s ago");
assert.strictEqual(hq.formatWorkloadExitedLabel(Number.NaN, tExit), "Exited · 0s ago");
assert.strictEqual(
  hq.formatWorkloadExitedLabel(tExit, Number.POSITIVE_INFINITY),
  "Exited · 0s ago"
);
hq.tickWorkloadExitedLabels(tExit - 5000);
assert.strictEqual(
  workloadsList.querySelectorAll(".workload-row.is-exited").length,
  1,
  "Backward clock skew must not prune exited entry"
);
assert.strictEqual(
  workloadsList.querySelector("[data-workload-exited-at]").textContent,
  "Exited · 0s ago"
);

// Exact boundary: 59999ms stays visible as 59s ago
hq.tickWorkloadExitedLabels(tExit + 59999);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-exited").length, 1);
assert.strictEqual(
  workloadsList.querySelector("[data-workload-exited-at]").textContent,
  "Exited · 59s ago"
);

// Exact boundary: 60000ms prunes row AND cleans up expandedKeys
hq.tickWorkloadExitedLabels(tExit + 60000);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row").length, 0);
assert.strictEqual(
  hq.state.workloadScopes.overview.expandedKeys.has(key1),
  false,
  "Expired entry must be purged from expandedKeys to avoid unbounded growth"
);

// Frozen for > 60s while another workload exits mid-freeze:
// Resume must prune expired entry (> 60s) while keeping freshly exited (< 60s) entry
fakeNowMs = tExit + 61000;
const pOld = mkProc(6102, "pytest", "pytest tests/test_old_exited.py");
const pMid = mkProc(6103, "chromium", "chromium --headless mid");
hq.renderWorkloads(mkWorkloads([pOld, pMid]), fakeNowMs);
fakeNowMs += 2000;
hq.renderWorkloads(mkWorkloads([pMid]), fakeNowMs); // pOld exits at T+0

// Freeze overview -> ticker must stop because no unfrozen exited workloads remain
workloadsFreezeBtn.click();
assert.strictEqual(activeIntervals.size, 0, "Freezing the sole exited scope must stop 1s ticker");

// Advance 50s -> pMid exits at T+50s while overview is frozen
fakeNowMs += 50000;
hq.renderWorkloads(mkWorkloads([]), fakeNowMs);

// Advance +20s -> pOld is now 70s exited (expired), pMid is 20s exited (still fresh)
fakeNowMs += 20000;
hq.tickWorkloadExitedLabels(fakeNowMs);
// While frozen, snapshot is unchanged (still shows pMid live + pOld exited)
assert.strictEqual(workloadsList.querySelectorAll(".workload-row").length, 2);

// Resume -> pOld pruned, pMid retained as Exited · 20s ago, and 1s ticker restarts!
workloadsFreezeBtn.click();
const rowsAfterResume = workloadsList.querySelectorAll(".workload-row");
assert.strictEqual(rowsAfterResume.length, 1);
assert.strictEqual(rowsAfterResume[0].getAttribute("data-workload-state"), "exited");
assert.ok(rowsAfterResume[0].textContent.includes("chromium --headless mid"));
assert.strictEqual(
  workloadsList.querySelector("[data-workload-exited-at]").textContent,
  "Exited · 20s ago"
);
assert.strictEqual(
  activeIntervals.size,
  1,
  "Resuming with unexpired exited rows restarts 1s ticker"
);

console.log(JSON.stringify({ ok: true, resumedRows: rowsAfterResume.length }));
"""
    out = _run_node(tmp_path, body_js)
    assert out["ok"] is True
    assert out["resumedRows"] == 1


def test_qa_godel_cap_all_exit_prototype_scopes_and_frozen_clear_live_resurrection(
    tmp_path: Path,
) -> None:
    """GÖDEL Probes 3 & 4: 22-live-all-exit cap, prototype scope keys, frozen Clear + revive."""
    body_js = r"""
// 1. 22 live workloads all exit simultaneously -> cleanly capped to 20 deterministically
const live22 = [];
for (let i = 1; i <= 22; i += 1) {
  live22.push({ kind: "process", data: mkProc(9100 + i, "pytest", `pytest batch_${i}.py`) });
}
const rLive = hq.reconcileWorkloadScope("all-exit", live22, fakeNowMs);
assert.strictEqual(rLive.length, 22);
fakeNowMs += 1000;
const rAllExited = hq.reconcileWorkloadScope("all-exit", [], fakeNowMs);
assert.strictEqual(rAllExited.length, 20, "22 exited workloads must cap cleanly at 20");
assert.strictEqual(rAllExited.every((e) => e.status === "exited"), true);

// 2. Prototype-polluting scope names and command keys never pollute Object.prototype
for (const trickyScope of ["__proto__", "constructor", "toString", "hasOwnProperty"]) {
  const res = hq.reconcileWorkloadScope(
    trickyScope,
    [{ kind: "process", data: mkProc(9201, "pytest", `${trickyScope} <script>x</script>`) }],
    fakeNowMs
  );
  assert.strictEqual(res.length, 1);
}
assert.strictEqual(({}).entries, undefined, "Object.prototype must never be polluted");
assert.strictEqual(({}).frozen, undefined, "Object.prototype must never be polluted");

// 3. Frozen Clear recent + background live resurrection:
// Overview has [pA (live), pB (exited)] -> Freeze -> poll revives pB & adds pC -> Clear recent
// while frozen removes pB from frozen snapshot only; Resume brings back live pB + live pC!
const pA = mkProc(9301, "pytest", "pytest tests/test_a.py");
const pB = mkProc(9302, "pytest", "pytest tests/test_b.py");
const pC = mkProc(9303, "chromium", "chromium --headless c");
hq.renderWorkloads(mkWorkloads([pA, pB]), fakeNowMs);
fakeNowMs += 3000;
hq.renderWorkloads(mkWorkloads([pA]), fakeNowMs); // pB exits

workloadsFreezeBtn.click(); // Frozen snapshot: [pA (live), pB (exited)]
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-live").length, 1);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-exited").length, 1);

// Background poll while frozen: pB comes back live, pC starts, pA stays live
fakeNowMs += 4000;
hq.renderWorkloads(mkWorkloads([pA, pB, pC]), fakeNowMs);

// Click Clear recent while frozen -> clears exited pB from frozen snapshot, keeps live pA
workloadsClearBtn.click();
assert.strictEqual(workloadsList.querySelectorAll(".workload-row").length, 1);
assert.ok(workloadsList.textContent.includes("test_a.py"));
assert.strictEqual(workloadsClearBtn.disabled, true);

// Resume -> reconciles with live buffer [pA, pB, pC] (live pB was NOT wiped by Clear recent!)
workloadsFreezeBtn.click();
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-live").length, 3);
assert.ok(workloadsList.textContent.includes("test_b.py"));
assert.ok(workloadsList.textContent.includes("chromium --headless c"));

console.log(JSON.stringify({ ok: true, liveAfterResume: 3 }));
"""
    out = _run_node(tmp_path, body_js)
    assert out["ok"] is True
    assert out["liveAfterResume"] == 3


def test_qa_godel_expand_lifecycle_and_scroll_reset_to_zero(tmp_path: Path) -> None:
    """GÖDEL Probes 5 & 6: Expand persists Live->Exited->Live, Clear purges, scroll->0 sticks."""
    body_js = r"""
const procs = [];
for (let i = 1; i <= 6; i += 1) {
  const cmd = `pytest tests/test_scroll_${i}.py --tok=${"q".repeat(120)}`;
  procs.push(mkProc(9400 + i, "pytest", cmd));
}
hq.renderWorkloads(mkWorkloads(procs), fakeNowMs);

// Expand row 1 and verify persistence across Live -> Exited -> Live
workloadsList.querySelector(".workload-cmd-btn").click();
assert.strictEqual(workloadsList.querySelectorAll(".workload-cmd-full").length, 1);

fakeNowMs += 3000;
hq.renderWorkloads(mkWorkloads(procs.slice(1)), fakeNowMs); // row 1 exits
assert.strictEqual(
  workloadsList.querySelectorAll(".workload-cmd-full").length,
  1,
  "Expanded command must stay expanded across Live -> Exited transition"
);

fakeNowMs += 3000;
hq.renderWorkloads(mkWorkloads(procs), fakeNowMs); // row 1 revives
assert.strictEqual(
  workloadsList.querySelectorAll(".workload-cmd-full").length,
  1,
  "Expanded command must stay expanded across Exited -> Live revival"
);

// Scroll overview bay to 80 -> poll preserves 80
workloadsList.scrollTop = 80;
workloadsList.dispatchEvent("scroll");
fakeNowMs += 2000;
hq.renderWorkloads(mkWorkloads(procs), fakeNowMs);
assert.strictEqual(workloadsList.scrollTop, 80, "Poll must preserve non-zero scrollTop");

// Scroll back to 0 (with scroll event) -> poll must keep scrollTop at 0 (no snap back to 80!)
workloadsList.scrollTop = 0;
workloadsList.dispatchEvent("scroll");
fakeNowMs += 2000;
hq.renderWorkloads(mkWorkloads(procs), fakeNowMs);
assert.strictEqual(
  workloadsList.scrollTop,
  0,
  "Scrolling back to 0 must not snap back to previous scrollTop on next poll"
);

// Clear recent purges expandedKeys of exited items only
fakeNowMs += 2000;
hq.renderWorkloads(mkWorkloads(procs.slice(1)), fakeNowMs); // row 1 exits while expanded
const exitedKey = hq.buildWorkloadEntryKey({ kind: "process", data: procs[0] });
assert.strictEqual(hq.state.workloadScopes.overview.expandedKeys.has(exitedKey), true);
workloadsClearBtn.click();
assert.strictEqual(
  hq.state.workloadScopes.overview.expandedKeys.has(exitedKey),
  false,
  "Clear recent must purge exited key from expandedKeys"
);

console.log(JSON.stringify({ ok: true, finalScrollTop: workloadsList.scrollTop }));
"""
    out = _run_node(tmp_path, body_js)
    assert out["ok"] is True
    assert out["finalScrollTop"] == 0


def test_qa_godel_css_containment_disabled_contrast_cache_and_backend_scope_boundary(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 7: CSS containment, disabled WCAG contrast, no stale ?v=24 & backend intact."""
    client = _make_client(tmp_path)
    index_html = client.get("/").text
    css = client.get("/static/styles.css?v=25").text

    # No stale ?v=24 references in index.html
    assert "?v=24" not in index_html
    assert "/static/styles.css?v=25" in index_html
    assert "/static/app.js?v=25" in index_html

    # Disabled .btn-ghost keeps opacity: 1 and WCAG AA >= 4.5:1 on panel surface
    btn_ghost_disabled = _extract_css_rule_block(css, ".btn-ghost:disabled")
    assert "opacity: 1;" in btn_ghost_disabled
    assert "color: var(--text-muted);" in btn_ghost_disabled
    assert _contrast_ratio("#93a7bf", "#121a24") >= 4.5

    # Expanded command box prevents horizontal overflow on 300+ char unbroken tokens
    cmd_full = _extract_css_rule_block(css, ".workload-cmd-full")
    assert "white-space: pre-wrap;" in cmd_full
    assert "overflow-wrap: anywhere;" in cmd_full
    assert "word-break: break-word;" in cmd_full
    assert "user-select: text;" in cmd_full

    # Mobile rules guarantee >= 34px touch targets for cmd expand and header buttons
    assert re.search(
        r"@media\s*\(max-width:\s*900px\)\s*\{[\s\S]*?\.workload-cmd-btn\s*\{[^}]*min-height:\s*34px;",
        css,
    )
    assert re.search(
        r"@media\s*\(max-width:\s*640px\)\s*\{[\s\S]*?\.workload-freeze-btn,\s*\.workload-clear-btn\s*\{[^}]*min-height:\s*34px;",
        css,
    )

    # Out-of-scope backend files must be completely untouched vs main
    diff_stat = subprocess.run(
        [
            "git",
            "diff",
            "--name-only",
            "main...HEAD",
            "--",
            "src/nostromo_hq/collectors/",
            "src/nostromo_hq/models.py",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert diff_stat.stdout.strip() == "", (
        f"Out-of-scope backend files were modified:\n{diff_stat.stdout}"
    )
