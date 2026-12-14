"""Shared helpers and fake-DOM preamble for TKT-0039 Autopilot QA edge-case tests."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)
from tests._test_helpers import make_settings

_DOM_HARNESS_PREAMBLE = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const js = fs.readFileSync(process.argv[2], "utf8");

class MockClassList {
  constructor(el) { this.el = el; this.set = new Set(); }
  _sync(cls) { this.set = new Set(String(cls || "").split(/\s+/).filter(Boolean)); }
  _write() { this.el._className = Array.from(this.set).join(" "); }
  add(...names) { names.forEach((n) => n && this.set.add(n)); this._write(); }
  remove(...names) { names.forEach((n) => n && this.set.delete(n)); this._write(); }
  toggle(name, force) {
    if (force === undefined) {
      if (this.set.has(name)) this.set.delete(name); else this.set.add(name);
    } else if (force) {
      this.set.add(name);
    } else {
      this.set.delete(name);
    }
    this._write();
    return this.set.has(name);
  }
  contains(name) { return this.set.has(name); }
}

class MockElement {
  constructor(tag, id = "") {
    this.tagName = tag.toUpperCase();
    this.nodeType = 1;
    this.id = id;
    this.children = [];
    this.parentNode = null;
    this.parentElement = null;
    this.attrs = {};
    this.dataset = {};
    this.style = {};
    this.listeners = {};
    this._textContent = "";
    this._className = "";
    this.classList = new MockClassList(this);
    this.disabled = false;
    this.checked = false;
    this.value = "";
    this.hidden = false;
    this.tabIndex = 0;
    this.isConnected = true;
  }
  get className() { return this._className; }
  set className(val) {
    this._className = String(val || "");
    this.classList._sync(this._className);
  }
  get firstChild() { return this.children[0] || null; }
  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this._textContent + this.children.map((c) => c.textContent).join("");
  }
  set textContent(val) {
    this._textContent = String(val ?? "");
    this.children.forEach((c) => { c.parentNode = null; c.parentElement = null; });
    this.children = [];
  }
  appendChild(child) {
    if (child.parentNode && child.parentNode !== this) {
      const idx = child.parentNode.children.indexOf(child);
      if (idx !== -1) child.parentNode.children.splice(idx, 1);
    }
    child.parentNode = this;
    child.parentElement = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx !== -1) {
      this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
    }
    return child;
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === "class") this.className = v;
    if (k.startsWith("data-")) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[camel] = String(v);
    }
  }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(evt, fn) { (this.listeners[evt] = this.listeners[evt] || []).push(fn); }
  dispatchEvent(evt, payload = {}) {
    const fns = this.listeners[evt] || [];
    for (const fn of fns) fn({ target: this, preventDefault() {}, ...payload });
  }
  click() {
    if (this.disabled) return;
    this.dispatchEvent("click");
  }
  focus() { documentMock.activeElement = this; }
  getBoundingClientRect() {
    return { top: 100, left: 100, bottom: 134, right: 200, width: 100, height: 34 };
  }
}

const byId = new Map();
function makeEl(id, tag = "div", cls = "") {
  const node = new MockElement(tag, id);
  if (cls) node.className = cls;
  if (id) byId.set(id, node);
  return node;
}

const rootBody = makeEl("body", "body");
rootBody.appendChild(makeEl("nostromo-tooltip", "div", "nostromo-tooltip hidden"));

function buildAutopilotClusterDom(scope) {
  const controls = makeEl(`${scope}-autopilot-controls`, "div", "autopilot-controls");
  const toggleWrap = makeEl(
    `${scope}-autopilot-toggle-wrap`,
    "label",
    "toggle-control autopilot-toggle is-paused"
  );
  const dot = makeEl(`${scope}-autopilot-dot`, "span", "autopilot-dot is-paused");
  const label = makeEl(`${scope}-autopilot-label`, "span", "autopilot-label");
  const sw = makeEl(`${scope}-autopilot-switch`, "input", "autopilot-switch");
  sw.setAttribute("role", "switch");
  sw.disabled = true;
  toggleWrap.appendChild(dot);
  toggleWrap.appendChild(label);
  toggleWrap.appendChild(sw);

  const meta = makeEl(`${scope}-autopilot-meta`, "span", "autopilot-meta mono");
  const sweepWrap = makeEl(
    `${scope}-autopilot-sweep-wrap`,
    "span",
    "autopilot-sweep-wrap is-disabled"
  );
  const sweepBtn = makeEl(
    `${scope}-autopilot-sweep-btn`,
    "button",
    "btn-ghost autopilot-sweep-btn"
  );
  sweepBtn.disabled = true;
  sweepWrap.appendChild(sweepBtn);

  controls.appendChild(toggleWrap);
  controls.appendChild(meta);
  controls.appendChild(sweepWrap);
  return controls;
}

const ovSection = makeEl("overview-active-crews", "section", "panel overview-active-crews");
const ovHeader = makeEl("", "div", "overview-active-crews-header");
ovHeader.appendChild(makeEl("overview-active-crews-title", "h2", "panel-title"));
ovHeader.appendChild(makeEl("overview-active-crews-badge", "span", "badge badge-neutral"));
ovHeader.appendChild(buildAutopilotClusterDom("overview"));
ovSection.appendChild(ovHeader);
ovSection.appendChild(
  makeEl(
    "overview-active-crews-notice",
    "div",
    "alert-banner overview-active-crews-alert hidden"
  )
);
ovSection.appendChild(makeEl("overview-active-crews-grid", "div", "overview-active-crews-grid"));
rootBody.appendChild(ovSection);

const bossSection = makeEl("boss-active-crews", "section", "panel boss-active-crews is-idle");
const bossHeader = makeEl("", "div", "boss-active-crews-header");
const bossHeaderLeft = makeEl("", "div", "boss-active-crews-header-left");
bossHeaderLeft.appendChild(makeEl("boss-active-crews-dot", "span", "boss-active-crews-dot"));
bossHeaderLeft.appendChild(makeEl("boss-active-crews-title", "h2", "boss-active-crews-title"));
bossHeaderLeft.appendChild(makeEl("boss-active-crews-summary", "span", "panel-meta mono"));
bossHeaderLeft.appendChild(makeEl("boss-active-crews-badge", "span", "badge badge-neutral"));
bossHeader.appendChild(bossHeaderLeft);
bossHeader.appendChild(buildAutopilotClusterDom("boss"));
bossSection.appendChild(bossHeader);
bossSection.appendChild(
  makeEl("boss-active-crews-notice", "div", "alert-banner boss-active-crews-alert hidden")
);
bossSection.appendChild(makeEl("boss-active-crews-grid", "div", "boss-active-crews-grid hidden"));
rootBody.appendChild(bossSection);

const documentMock = {
  body: rootBody,
  activeElement: null,
  getElementById(id) {
    if (!byId.has(id)) makeEl(id, "div");
    return byId.get(id);
  },
  querySelector(sel) {
    if (sel === ".panel-workloads") {
      return makeEl("workloads-panel", "section", "panel panel-workloads");
    }
    return null;
  },
  querySelectorAll() { return []; },
  createElement(tag) { return new MockElement(tag); },
  createDocumentFragment() {
    return { children: [], appendChild(c) { this.children.push(c); return c; } };
  },
  addEventListener() {},
};
"""


def _completed(stdout: str = "", stderr: str = "", returncode: int = 0) -> Any:
    return subprocess.CompletedProcess(
        args=["systemctl"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _make_settings(tmp_path: Path, autopilot_dir: Path | None = None) -> DashboardSettings:
    ws = tmp_path / "workspace"
    ws.mkdir(exist_ok=True)
    return make_settings(
        tmp_path,
        workspace_dir=ws,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_log_dir=tmp_path / "crew-logs",
        crew_state_dir=tmp_path / "crew-state",
        autopilot_state_dir=autopilot_dir if autopilot_dir is not None else tmp_path / "ap-state",
        subprocess_timeout=2.5,
    )


def _stub_non_autopilot_collectors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "abc1234")
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", lambda _s: MetricsPayload(status="ok"))
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads", lambda _s: WorkloadsPayload(status="ok", user="agent")
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="http://127.0.0.1:8081"),
    )
