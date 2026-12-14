"""Tests for Tailscale hosts, Libraries KPI cross-mode switches, and tooltip hover-intent."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nostromo_hq import security
from nostromo_hq.security import _LOCAL_HOSTNAME, is_allowed_host
from tests._test_helpers import find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLTIPS_JS = REPO_ROOT / "src" / "nostromo_hq" / "static" / "js" / "tooltips.js"
DEPENDENCIES_JS = REPO_ROOT / "src" / "nostromo_hq" / "static" / "js" / "dependencies.js"
DEPENDENCIES_RENDER_JS = (
    REPO_ROOT / "src" / "nostromo_hq" / "static" / "js" / "dependencies-render.js"
)


@pytest.mark.parametrize(
    "host",
    [
        "100.64.0.1:8080",
        "100.100.50.10:8080",
        "100.127.255.254:8080",
        *(
            [
                f"{_LOCAL_HOSTNAME}.local:8080"
                if not _LOCAL_HOSTNAME.endswith(".local")
                else f"{_LOCAL_HOSTNAME}:8080"
            ]
            if _LOCAL_HOSTNAME
            else []
        ),
    ],
)
def test_tailscale_hosts_allowed(host: str) -> None:
    assert is_allowed_host(host) is True


def test_tailscale_magicdns_requires_explicit_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        security,
        "_DEFAULT_ALLOWED_HOSTNAMES",
        security._build_default_allowed_hostnames("pinned-host"),
    )
    assert is_allowed_host("factory.tail0000.ts.net") is False
    assert is_allowed_host("factory.tail0000.ts.net:8080") is False
    assert is_allowed_host("factory.local:8080") is False
    assert is_allowed_host("factory.tail0000.ts.net", ("factory.tail0000.ts.net",)) is True
    assert is_allowed_host("factory.tail0000.ts.net:8080", ("factory.tail0000.ts.net",)) is True


@pytest.mark.parametrize(
    "host",
    [
        "100.63.255.255:8080",
        "100.128.0.0:8080",
        ".ts.net",
        "bad..host.ts.net",
        "evil-ts.net:8080",
        "attacker.tail0000.ts.net:8080",
        "attacker.local:8080",
        "attacker.example.com:8080",
    ],
)
def test_non_tailscale_hosts_rejected(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        security,
        "_DEFAULT_ALLOWED_HOSTNAMES",
        security._build_default_allowed_hostnames("pinned-host"),
    )
    assert is_allowed_host(host) is False


def test_tooltip_hover_intent_prevents_drive_by_flashing() -> None:
    node = find_node_binary()
    if node is None:
        pytest.skip("Node.js binary not available for JS VM tests")
    js_probe = r"""
const fs = require("fs");
const vm = require("vm");

const code = fs.readFileSync(process.argv[1], "utf8");
const listeners = new Map();
let nowMs = 1000;
let nextTimerId = 1;
const timers = new Map();

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add: (...c) => c.forEach((x) => set.add(x)),
    remove: (...c) => c.forEach((x) => set.delete(x)),
    contains: (c) => set.has(c),
    toggle: (c, force) => {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
  };
}

function makeEl(tag, cls = "", attrs = {}) {
  const attrMap = new Map(Object.entries(attrs));
  return {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    isConnected: true,
    classList: makeClassList(cls ? cls.split(/\s+/) : []),
    style: { left: "0px", top: "0px" },
    textContent: "",
    id: "",
    parentNode: null,
    parentElement: null,
    getAttribute: (k) => (attrMap.has(k) ? attrMap.get(k) : null),
    setAttribute: (k, v) => attrMap.set(k, String(v)),
    removeAttribute: (k) => attrMap.delete(k),
    getBoundingClientRect: () => ({
      left: 40, top: 100, right: 120, bottom: 130, width: 80, height: 30,
    }),
    closest: () => null,
    matches: () => true,
  };
}

let tipEl = null;
const doc = {
  body: { appendChild: (node) => { tipEl = node; node.parentNode = doc.body; } },
  getElementById: (id) => (tipEl && tipEl.id === id ? tipEl : null),
  addEventListener: (ev, fn) => {
    if (!listeners.has(ev)) listeners.set(ev, []);
    listeners.get(ev).push(fn);
  },
};

function emit(ev, payload) {
  for (const fn of listeners.get(ev) || []) fn(payload);
}

function advance(ms) {
  nowMs += ms;
  let ran = true;
  while (ran) {
    ran = false;
    for (const [id, entry] of [...timers.entries()]) {
      if (entry.at <= nowMs) {
        timers.delete(id);
        entry.fn();
        ran = true;
      }
    }
  }
}

const sandbox = {
  Date: { now: () => nowMs },
  document: doc,
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    setTimeout: (fn, delay) => {
      const id = nextTimerId++;
      timers.set(id, { at: nowMs + Math.max(0, Number(delay) || 0), fn });
      return id;
    },
    clearTimeout: (id) => timers.delete(id),
    addEventListener: () => {},
  },
  el: (tag, cls) => makeEl(tag, cls),
  state: { activeTab: "overview" },
};

vm.runInNewContext(code + "\ninitDarkTooltipController();", sandbox);

const btnA = makeEl("button", "", { "data-tooltip": "Alpha tooltip" });
const btnB = makeEl("button", "", { "data-tooltip": "Beta tooltip" });

// 1. Rapid drive-by sweep (< 320ms): MUST NOT show tooltip
emit("mouseover", { target: btnA });
advance(150);
const visibleDuringSweep = Boolean(tipEl && !tipEl.classList.contains("hidden"));
emit("mouseout", { target: btnA, relatedTarget: null });
advance(500);
const visibleAfterCancel = Boolean(tipEl && !tipEl.classList.contains("hidden"));

// 2. Deliberate hover (>= 320ms): MUST show tooltip
emit("mouseover", { target: btnA });
advance(310);
const visibleJustBeforeIntent = Boolean(tipEl && !tipEl.classList.contains("hidden"));
advance(20);
const textAfterIntent = tipEl && !tipEl.classList.contains("hidden") ? tipEl.textContent : "";

// 3. Warm switch to sibling trigger (90ms)
emit("mouseout", { target: btnA, relatedTarget: btnB });
emit("mouseover", { target: btnB });
advance(100);
const textAfterWarmSwitch = tipEl && !tipEl.classList.contains("hidden") ? tipEl.textContent : "";

// 4. Pointerdown hides immediately
emit("pointerdown", {});
const hiddenAfterClick = Boolean(tipEl && tipEl.classList.contains("hidden"));

console.log(JSON.stringify({
  visibleDuringSweep,
  visibleAfterCancel,
  visibleJustBeforeIntent,
  textAfterIntent,
  textAfterWarmSwitch,
  hiddenAfterClick,
}));
"""
    proc = subprocess.run(
        [node, "-e", js_probe, str(TOOLTIPS_JS)],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    res = json.loads(proc.stdout.strip())
    assert res["visibleDuringSweep"] is False
    assert res["visibleAfterCancel"] is False
    assert res["visibleJustBeforeIntent"] is False
    assert res["textAfterIntent"] == "Alpha tooltip"
    assert res["textAfterWarmSwitch"] == "Beta tooltip"
    assert res["hiddenAfterClick"] is True


def test_dependencies_kpi_drift_switches_out_of_advisories_view() -> None:
    node = find_node_binary()
    if node is None:
        pytest.skip("Node.js binary not available for JS VM tests")
    js_probe = r"""
const fs = require("fs");
const vm = require("vm");

const depsCode = fs.readFileSync(process.argv[1], "utf8");
const renderCode = fs.readFileSync(process.argv[2], "utf8");

function makeEl(id = "") {
  const attrs = new Map();
  const classes = new Set();
  const handlers = new Map();
  return {
    id,
    value: "",
    textContent: "",
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      contains: (c) => classes.has(c),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) { classes.delete(c); return false; }
          classes.add(c); return true;
        }
        if (force) classes.add(c); else classes.delete(c);
        return Boolean(force);
      },
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => (attrs.has(k) ? attrs.get(k) : null),
    addEventListener: (ev, fn) => handlers.set(ev, fn),
    click: () => { if (handlers.has("click")) handlers.get("click")({}); },
    querySelectorAll: () => [],
  };
}

const byId = new Map();
const reg = (id) => { const n = makeEl(id); byId.set(id, n); return n; };
const kpiDrift = reg("deps-kpi-drift");
const directToggle = reg("deps-direct-toggle");
const driftToggle = reg("deps-drift-toggle");
reg("deps-kpi-unique");
reg("deps-kpi-projects");
reg("deps-kpi-unique-val");
reg("deps-kpi-unique-sub");
reg("deps-kpi-projects-val");
reg("deps-kpi-projects-sub");
reg("deps-kpi-drift-val");
reg("deps-kpi-drift-sub");
reg("deps-kpi-advisories-val");

const testBody = `
  bindDependenciesEvents();
  depsUi.viewMode = "advisories";
  depsUi.driftOnly = true;
  depsUi.data = {
    summary: {
      unique_packages: 10, direct_packages: 4, transitive_packages: 6,
      projects_scanned: 2, version_drift_count: 3, advisory_count: 0,
    },
    packages: [],
  };
  renderDependenciesKpis(getDepsDom(), [], []);
  const driftActiveInAdvisories = kpiDrift.classList.contains("is-active");

  kpiDrift.click();
  const afterKpiDrift = { viewMode: depsUi.viewMode, driftOnly: depsUi.driftOnly };

  depsUi.viewMode = "advisories";
  depsUi.directOnly = false;
  directToggle.click();
  const afterDirectToggle = { viewMode: depsUi.viewMode, directOnly: depsUi.directOnly };

  depsUi.viewMode = "advisories";
  depsUi.driftOnly = false;
  driftToggle.click();
  const afterDriftToggle = { viewMode: depsUi.viewMode, driftOnly: depsUi.driftOnly };

  __result = {
    driftActiveInAdvisories,
    afterKpiDrift,
    afterDirectToggle,
    afterDriftToggle,
  };
`;

const sandbox = {
  document: { getElementById: (id) => byId.get(id) || null },
  window: {},
  state: {},
  kpiDrift,
  directToggle,
  driftToggle,
  __result: null,
  renderDependenciesModal: () => {},
};

vm.runInNewContext(depsCode + "\n" + renderCode + "\n" + testBody, sandbox);
console.log(JSON.stringify(sandbox.__result));
"""
    proc = subprocess.run(
        [node, "-e", js_probe, str(DEPENDENCIES_JS), str(DEPENDENCIES_RENDER_JS)],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    res = json.loads(proc.stdout.strip())
    assert res["driftActiveInAdvisories"] is False
    assert res["afterKpiDrift"] == {"viewMode": "fleet", "driftOnly": True}
    assert res["afterDirectToggle"] == {"viewMode": "fleet", "directOnly": True}
    assert res["afterDriftToggle"] == {"viewMode": "fleet", "driftOnly": True}
