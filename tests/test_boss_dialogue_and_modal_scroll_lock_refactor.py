"""Regression tests for TKT-0226: deduplicated Boss dialogue builder & unified modal scroll lock."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from nostromo_hq.static_assets import JS_BUNDLE_ORDER

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static" / "js"


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime (PATH or Playwright bundled driver)."""
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        if root.exists():
            for match in sorted(root.rglob("playwright/driver/node")):
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    return None


def test_boss_ticket_detail_delegates_to_build_boss_dialogue_entry_node() -> None:
    """boss-ticket-detail.js must delegate entry rendering to buildBossDialogueEntryNode."""
    detail_src = (JS_DIR / "boss-ticket-detail.js").read_text(encoding="utf-8")
    triage_src = (JS_DIR / "boss-dialogue-triage.js").read_text(encoding="utf-8")

    assert "function buildBossDialogueEntryNode(" in triage_src
    assert "buildBossDialogueEntryNode(detail, entry, origIdx" in detail_src
    assert "boss-dialogue-msg-header" not in detail_src
    assert "boss-dialogue-meta-group" not in detail_src
    assert JS_BUNDLE_ORDER.index("boss-dialogue-triage.js") < JS_BUNDLE_ORDER.index(
        "boss-ticket-detail.js"
    )


def test_modal_scroll_lock_is_consolidated_in_single_module() -> None:
    """Scroll lock helpers live solely in modal-scroll-lock.js before project-modal.js."""
    lock_src = (JS_DIR / "modal-scroll-lock.js").read_text(encoding="utf-8")
    overnight_src = (JS_DIR / "overnight-pool.js").read_text(encoding="utf-8")
    project_modal_src = (JS_DIR / "project-modal.js").read_text(encoding="utf-8")
    audit_shared_src = (JS_DIR / "audit-modal-shared.js").read_text(encoding="utf-8")

    assert "modal-scroll-lock.js" in JS_BUNDLE_ORDER
    assert JS_BUNDLE_ORDER.index("modal-scroll-lock.js") + 1 == JS_BUNDLE_ORDER.index(
        "project-modal.js"
    )

    assert "function syncModalBodyScrollLock()" in lock_src
    assert "function syncModalBodyLock()" in lock_src
    assert "function initModalScrollLock()" in lock_src
    assert '"wheel"' not in lock_src and "'wheel'" not in lock_src

    assert "function syncModalBodyScrollLock" not in overnight_src
    assert "function initModalScrollLock" not in overnight_src
    assert "function syncModalBodyLock" not in project_modal_src
    assert "_syncAuditModalBodyLocks" not in audit_shared_src


def test_modal_scroll_lock_vm_behavior_for_all_modals_and_stacking() -> None:
    """Verify unified scroll-lock sync across backdrops, flags, and stacking."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Expected Node.js for VM behavioral verification"

    lock_js_path = JS_DIR / "modal-scroll-lock.js"
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { cls.forEach((c) => set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    contains(c) { return set.has(c); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) { set.add(c); return true; }
      set.delete(c); return false;
    },
  };
}

function makeBackdrop(cls) {
  return { classList: makeClassList([cls, "hidden"]), hidden: false };
}

const projectBackdrop = makeBackdrop("project-modal-backdrop");
const dialogueBackdrop = makeBackdrop("boss-dialogue-modal-backdrop");
const dsBackdrop = makeBackdrop("ds-backdrop");
const boardLightbox = makeBackdrop("board-lightbox");
const uberLightbox = makeBackdrop("uber-lightbox");
const allBackdrops = [
  projectBackdrop,
  dialogueBackdrop,
  dsBackdrop,
  boardLightbox,
  uberLightbox,
];

const body = { classList: makeClassList() };
const documentElement = { classList: makeClassList() };
const observerCallbacks = [];
const observedTargets = [];

class FakeMutationObserver {
  constructor(cb) {
    this.cb = cb;
    observerCallbacks.push(cb);
  }
  observe(target) {
    observedTargets.push(target);
  }
}

const sandbox = {
  document: {
    body,
    documentElement,
    querySelectorAll(sel) {
      assert.ok(sel.includes(".project-modal-backdrop"));
      assert.ok(sel.includes(".boss-dialogue-modal-backdrop"));
      assert.ok(sel.includes(".ds-backdrop"));
      assert.ok(sel.includes(".board-lightbox"));
      assert.ok(sel.includes(".uber-lightbox"));
      return allBackdrops;
    },
  },
  MutationObserver: FakeMutationObserver,
  state: {
    projectModalOpen: false,
    bossDialogueModalOpen: false,
    metricsReportModalOpen: false,
    archivedProjectsModalOpen: false,
    dependenciesModalOpen: false,
    usageQuotasModalOpen: false,
    designStudio: { open: false },
    boardLightbox: { open: false },
    uberAgent: { lightboxOpen: false },
  },
};

const src = fs.readFileSync(process.argv[1], "utf8");
vm.createContext(sandbox);
// Wrap in IIFE with TDZ bindings declared *after* modal-scroll-lock.js to mirror bundle order.
vm.runInContext(
  `(function () {
${src}
const secAuditUi = { modalOpen: false };
const refAuditUi = { modalOpen: false };
const depsUi = { open: false };
const usageQuotasUi = { open: false };
this.__api = { syncModalBodyScrollLock, syncModalBodyLock, secAuditUi, refAuditUi };
}).call(this);`,
  sandbox
);

const api = sandbox.__api;
const assertLocked = (expected, label) => {
  assert.strictEqual(
    body.classList.contains("is-modal-open"),
    expected,
    `${label}: body.is-modal-open`
  );
  assert.strictEqual(
    body.classList.contains("has-open-modal"),
    expected,
    `${label}: body.has-open-modal`
  );
  assert.strictEqual(
    documentElement.classList.contains("is-modal-open"),
    expected,
    `${label}: html.is-modal-open`
  );
};

// 1. Initial boot observes all 5 modal backdrop types and starts unlocked
assert.strictEqual(observedTargets.length, 5);
assertLocked(false, "initial");

// 2. MutationObserver triggers unified lock for Design Studio and Board Lightbox backdrops
dsBackdrop.classList.remove("hidden");
observerCallbacks[0]();
assertLocked(true, "ds-backdrop open via observer");

// 3. Stacked modal: open Project Overview too, then close Design Studio -> stays locked
projectBackdrop.classList.remove("hidden");
dsBackdrop.classList.add("hidden");
observerCallbacks[0]();
assertLocked(true, "project-backdrop still open after ds-backdrop closes");

projectBackdrop.classList.add("hidden");
observerCallbacks[0]();
assertLocked(false, "all backdrops closed");

// 4. Previously omitted state flags lock both classes even without DOM backdrop visibility
for (const [label, enable, disable] of [
  [
    "metricsReportModalOpen",
    () => { sandbox.state.metricsReportModalOpen = true; },
    () => { sandbox.state.metricsReportModalOpen = false; },
  ],
  [
    "archivedProjectsModalOpen",
    () => { sandbox.state.archivedProjectsModalOpen = true; },
    () => { sandbox.state.archivedProjectsModalOpen = false; },
  ],
  [
    "designStudio.open",
    () => { sandbox.state.designStudio.open = true; },
    () => { sandbox.state.designStudio.open = false; },
  ],
  [
    "boardLightbox.open",
    () => { sandbox.state.boardLightbox.open = true; },
    () => { sandbox.state.boardLightbox.open = false; },
  ],
]) {
  enable();
  api.syncModalBodyLock();
  assertLocked(true, label + " open");
  disable();
  api.syncModalBodyLock();
  assertLocked(false, label + " closed");
}

console.log("MODAL_SCROLL_LOCK_OK");
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(lock_js_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM check failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    assert "MODAL_SCROLL_LOCK_OK" in proc.stdout
