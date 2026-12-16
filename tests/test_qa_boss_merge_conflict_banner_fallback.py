"""QA GÖDEL Check adversarial regression tests for TKT-0026 Boss merge conflict banner."""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import find_node_binary as _find_node_binary


def _run_node_harness(app_js: str, harness_js: str) -> subprocess.CompletedProcess[str]:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for QA frontend adversarial probes"
    return subprocess.run(
        [node_bin, "-e", harness_js],
        input=app_js,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 3 & 4 (Frontend): Dunder Filename Corruption & Boilerplate Skip
# ---------------------------------------------------------------------------


def test_qa_godel_comment_fallback_preserves_python_dunder_filenames(tmp_path: Path) -> None:
    """GÖDEL Defect Probe: Fallback comment parser must NOT corrupt __init__.py -> init.py."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                allow_insecure_bind=True,
            )
        )
    )
    app_js = client.get("/static/app.js").text

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

const start = js.indexOf("const MERGE_CONFLICT_COMMENT_RE =");
const end = js.indexOf("function clearFallbackFrictionToggles(", start);
assert.ok(start !== -1 && end !== -1, "Could not locate fallback helpers");

const mod = { exports: {} };
vm.runInNewContext(
  `const MAX_FRICTION_FALLBACK_CHARS = 1000;\n${js.slice(start, end)}\n` +
    `module.exports = { cleanMergeConflictCommentLine, extractMergeConflictFallbackFromContext };`,
  { module: mod, exports: mod.exports }
);
const { extractMergeConflictFallbackFromContext } = mod.exports;

const detail = {
  id: 99,
  ticket_key: "TKT-0099",
  context: [
    {
      id: 1,
      role: "boss",
      kind: "comment",
      content:
        "**Merge conflict needs your review on `feat/TKT-0099-dunder`:**\n\n" +
        "- **Non-tiny merge conflict** (3 file(s) (src/nostromo_hq/__init__.py, " +
        "src/nostromo_hq/collectors/__init__.py, src/nostromo_hq/__main__.py), " +
        "backticked `__init__.py` and `tests/test__foo__bar.py`, 5 hunk(s)); aborted.\n" +
        "- `main` was left completely untouched (`git rebase --abort`).\n" +
        "- Reopen the ticket when ready to re-run cleanly on top of latest `main`.",
    },
  ],
};

const extracted = extractMergeConflictFallbackFromContext(detail);
assert.ok(
  extracted.includes("src/nostromo_hq/__init__.py"),
  `Expected src/nostromo_hq/__init__.py to stay intact, got: ${extracted}`
);
assert.ok(
  extracted.includes("src/nostromo_hq/collectors/__init__.py"),
  `Expected src/nostromo_hq/collectors/__init__.py to stay intact, got: ${extracted}`
);
assert.ok(
  extracted.includes("src/nostromo_hq/__main__.py"),
  `Expected src/nostromo_hq/__main__.py to stay intact, got: ${extracted}`
);
assert.ok(
  extracted.includes("`__init__.py`"),
  `Expected backticked __init__.py to stay intact, got: ${extracted}`
);
assert.ok(
  extracted.includes("`tests/test__foo__bar.py`"),
  `Expected tests/test__foo__bar.py to stay intact, got: ${extracted}`
);
assert.ok(!extracted.includes("**"), `Bold markers must be stripped: ${extracted}`);
console.log("DUNDER_FILENAMES_PRESERVED");
"""
    result = _run_node_harness(app_js, harness)
    assert result.returncode == 0, (
        f"Dunder filename regression failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "DUNDER_FILENAMES_PRESERVED" in result.stdout


def test_qa_godel_fallback_role_spoofing_boilerplate_skip_xss_and_redos(tmp_path: Path) -> None:
    """Probes 3, 4 & 5: Role/kind spoofing, boilerplate-only skip, XSS in comments, ReDoS."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                allow_insecure_bind=True,
            )
        )
    )
    app_js = client.get("/static/app.js").text

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

const btStart = js.indexOf("function indexBacktickRuns(");
const btEnd = js.indexOf("function findClosingBold(", btStart);
const spanStart = js.indexOf("function forEachInlineBacktickSpan(");
const spanEnd = js.indexOf("function unwrapVerdictParenthetical(", spanStart);
const frStart = js.indexOf("const BOSS_FRICTION_CLAMP_CHARS =");
const frEnd = js.indexOf("function clearFallbackFrictionToggles(", frStart);
assert.ok(btStart !== -1 && btEnd !== -1 && spanStart !== -1 && spanEnd !== -1);
assert.ok(frStart !== -1 && frEnd !== -1);

function el(tag, className, text) {
  return { tagName: tag.toUpperCase(), className, textContent: String(text ?? "") };
}
const document = {
  createDocumentFragment() {
    return { children: [], appendChild(c) { this.children.push(c); return c; } };
  },
  createTextNode(t) { return { nodeType: 3, textContent: String(t ?? "") }; },
};

const mod = { exports: {} };
vm.runInNewContext(
  js.slice(btStart, btEnd) + "\n" +
    js.slice(spanStart, spanEnd) + "\n" +
    "const RUN_NOTE_TICKET_RE = /^TKT-\\d+$/;\n" +
    "const RUN_NOTE_SHA_RE = " +
    "/^(?=[0-9a-f]{7}$)(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}$/;\n" +
    js.slice(frStart, frEnd) + "\n" +
    "module.exports = { renderBossFrictionTokens, " +
    "extractMergeConflictFallbackFromContext, MERGE_CONFLICT_BOILERPLATE_RE };",
  { module: mod, exports: mod.exports, el, document }
);

const {
  renderBossFrictionTokens,
  extractMergeConflictFallbackFromContext,
  MERGE_CONFLICT_BOILERPLATE_RE,
} = mod.exports;

// 1. Newest boss comment is boilerplate-only; must skip it and pick prior substantive boss comment
//    while ignoring dev/qa/user/system and non-comment kinds (status_change, note)
const detailBoilerplateSkip = {
  id: 50,
  context: [
    {
      role: "BOSS ",
      kind: " COMMENT",
      content:
        "**Merge conflict needs your review on `feat/TKT-0050`:**\n" +
        "- Non-tiny merge conflict in crew.py (4 hunks, 120 lines); aborted.\n" +
        "- `main` was left completely untouched (`git rebase --abort`).",
    },
    {
      role: "boss",
      kind: "comment",
      content:
        "- `main` was left completely untouched (`git rebase --abort`).\n" +
        "- Reopen the ticket when ready to re-run cleanly.",
    },
    {
      role: "boss",
      kind: "status_change",
      content: "Merge conflict status_change event must be ignored",
    },
    {
      role: "dev",
      kind: "comment",
      content: "Dev comment about merge conflict in decoy_dev.py must be ignored",
    },
    {
      role: "qa",
      kind: "comment",
      content: "QA comment about merge conflict in decoy_qa.py must be ignored",
    },
    {
      role: "user",
      kind: "comment",
      content: "User comment about merge conflict in decoy_user.py must be ignored",
    },
  ],
};
const picked = extractMergeConflictFallbackFromContext(detailBoilerplateSkip);
assert.ok(picked.includes("crew.py"), `Expected prior substantive boss comment, got: ${picked}`);
assert.ok(!picked.includes("decoy_"), `Must ignore non-boss roles: ${picked}`);
assert.ok(!picked.includes("status_change"), `Must ignore non-comment kinds: ${picked}`);

// 2. Heading-only boss conflict comment falls back cleanly to heading (without trailing colon)
const detailHeadingOnly = {
  id: 51,
  context: [
    {
      role: "boss",
      kind: "comment",
      content:
        "**Merge conflict needs your review on `feat/TKT-0051`:**\n" +
        "- `main` was left completely untouched (`git rebase --abort`).\n" +
        "- Reopen the ticket when ready.",
    },
  ],
};
const headingPicked = extractMergeConflictFallbackFromContext(detailHeadingOnly);
assert.strictEqual(headingPicked, "Merge conflict needs your review on `feat/TKT-0051`");

// 3. Oversized 50KB comment is capped at 1000 chars ending with ellipsis
const detailHuge = {
  id: 52,
  context: [
    {
      role: "boss",
      kind: "comment",
      content: "- Non-tiny merge conflict: " + "z".repeat(50000),
    },
  ],
};
const hugePicked = extractMergeConflictFallbackFromContext(detailHuge);
assert.strictEqual(hugePicked.length, 1000);
assert.ok(hugePicked.endsWith("…"));

// 4. XSS in fallback comment + truncated backtick + double backticks + blocked SHA prefixes
const xssComment = extractMergeConflictFallbackFromContext({
  id: 53,
  context: [
    {
      role: "boss",
      kind: "comment",
      content:
        "- Non-tiny merge conflict with <img src=x onerror=alert(1)> <svg onload=alert(2)> " +
        "and ``code with ` tick`` and #1a2b3c4 /1a2b3c4 foo-1a2b3c4 " +
        "foo_1a2b3c4 9085869 abcdefa 2283e07 " +
        "and truncated `VIRTUAL_ENV=/home/agent/foo.py…",
    },
  ],
});
const frag = renderBossFrictionTokens(xssComment);
const codeNodes = frag.children.filter((n) => n.tagName === "CODE");
assert.strictEqual(
  frag.children.some((n) => n.tagName === "IMG" || n.tagName === "SVG" || n.tagName === "SCRIPT"),
  false
);
const shaChips = codeNodes
  .filter((n) => n.className.includes("note-token-sha"))
  .map((n) => n.textContent);
assert.deepStrictEqual(shaChips, ["2283e07"]);
assert.ok(
  codeNodes.some((n) => n.textContent === "code with ` tick"),
  "Double backtick span must be preserved"
);
assert.ok(
  codeNodes.some((n) => n.textContent === "VIRTUAL_ENV=/home/agent/foo.py"),
  "Unbalanced trailing backtick must not suppress subsequent path chip"
);

// 5. ReDoS resistance on 50KB adversarial strings (< 250ms)
const t0 = Date.now();
renderBossFrictionTokens("a".repeat(50000) + ".py " + "git rebase" + " --flag".repeat(4000));
renderBossFrictionTokens("src/" + "a/".repeat(20000) + "!");
renderBossFrictionTokens("`".repeat(10000) + "app.js");
MERGE_CONFLICT_BOILERPLATE_RE.test("main " + "a".repeat(50000) + "x");
const elapsedMs = Date.now() - t0;
assert.ok(elapsedMs < 250, `Expected linear-time tokenization, took ${elapsedMs}ms`);

console.log("ALL_GODEL_FALLBACK_XSS_REDOS_PROBES_PASSED");
"""
    result = _run_node_harness(app_js, harness)
    assert result.returncode == 0, (
        f"Fallback/XSS/ReDoS probe failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "ALL_GODEL_FALLBACK_XSS_REDOS_PROBES_PASSED" in result.stdout
