"""QA GÖDEL Check adversarial regression tests for TKT-0113 (IDE Live Mirror & 1-Click Continue)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.ide_mirror import (
    HANDOFF_MAX_UTF8_BYTES,
    IdeMirrorError,
    build_ide_handoff_snapshot,
    collect_ide_live_session,
)
from nostromo_hq.collectors.uber_agent import UberAgentError, UberAgentManager
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import UberAgentMessageRequest
from tests._static_bundle import materialized_app_js_path


def _make_settings(tmp_path: Path, brain_dir: Path | None = None) -> DashboardSettings:
    return DashboardSettings(
        workspace_dir=tmp_path / "workspace",
        telemetry_file=tmp_path / "runs.jsonl",
        uber_agent_chat_file=tmp_path / "uber-chat.json",
        uber_agent_uploads_dir=tmp_path / "uber-uploads",
        ide_brain_dir=brain_dir if brain_dir is not None else (tmp_path / "ide-brain"),
        metrics_history_db=tmp_path / "metrics.db",
        metrics_sample_interval_sec=0.0,
    )


def _write_transcript(
    brain_dir: Path,
    conversation_id: str,
    events: list[dict[str, Any]],
    *,
    mtime_epoch: float | None = None,
) -> Path:
    path = brain_dir / conversation_id / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(ev, ensure_ascii=False) for ev in events]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    if mtime_epoch is not None:
        os.utime(path, (mtime_epoch, mtime_epoch))
    return path


def _find_node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in sorted(
            cache_root.glob("archive-v0/*/lib/python*/site-packages/playwright/driver/node")
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def test_godel_intermediate_symlinks_and_api_schema_boundaries(tmp_path: Path) -> None:
    """GÖDEL Probe 1: Intermediate .system_generated/logs symlinks & strict API schema guards."""
    brain_dir = tmp_path / "brain"
    _write_transcript(
        brain_dir,
        "clean-session",
        [
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": "2026-12-13T19:00:00Z",
                "content": "<USER_REQUEST>Legit session</USER_REQUEST>",
            },
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-12-13T19:00:05Z",
                "content": "Legit reply",
            },
        ],
    )

    outside_root = tmp_path / "outside-vault"
    outside_logs = outside_root / "logs"
    outside_logs.mkdir(parents=True)
    (outside_logs / "transcript.jsonl").write_text(
        json.dumps(
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "content": "SENSITIVE_OUTSIDE_DATA",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    # Case A: .system_generated itself is a symlink pointing outside brain_dir
    sys_link_dir = brain_dir / "sys-symlink-conv"
    sys_link_dir.mkdir(parents=True)
    os.symlink(outside_root, sys_link_dir / ".system_generated")

    # Case B: .system_generated/logs is a symlink pointing outside brain_dir
    logs_link_parent = brain_dir / "logs-symlink-conv" / ".system_generated"
    logs_link_parent.mkdir(parents=True)
    os.symlink(outside_logs, logs_link_parent / "logs")

    app = create_app(_make_settings(tmp_path, brain_dir))
    client = TestClient(app)

    # Discovery must never include intermediate symlink sessions or leak outside content.
    listing = client.get("/api/uber-agent/ide-live")
    assert listing.status_code == 200
    assert [s["conversation_id"] for s in listing.json()["available_sessions"]] == ["clean-session"]
    assert "SENSITIVE_OUTSIDE_DATA" not in listing.text

    for bad_conv in ("sys-symlink-conv", "logs-symlink-conv"):
        assert client.get(f"/api/uber-agent/ide-live?conversation_id={bad_conv}").status_code == 400
        assert (
            client.post(
                "/api/uber-agent/handoff-from-ide", json={"conversation_id": bad_conv}
            ).status_code
            == 400
        )
        with pytest.raises(IdeMirrorError) as exc_info:
            collect_ide_live_session(_make_settings(tmp_path, brain_dir), conversation_id=bad_conv)
        assert exc_info.value.status_code == 400

    # Length, empty string, extra-field mass assignment, and limit bounds.
    overlong_id = "a" * 129
    assert client.get(f"/api/uber-agent/ide-live?conversation_id={overlong_id}").status_code == 400
    assert client.post(
        "/api/uber-agent/handoff-from-ide", json={"conversation_id": overlong_id}
    ).status_code in {400, 422}
    assert (
        client.post("/api/uber-agent/handoff-from-ide", json={"conversation_id": ""}).status_code
        == 400
    )
    assert (
        client.post(
            "/api/uber-agent/handoff-from-ide",
            json={"conversation_id": "clean-session", "unexpected_field": True},
        ).status_code
        == 422
    )
    assert client.get("/api/uber-agent/ide-live?limit=0").status_code == 422
    assert client.get("/api/uber-agent/ide-live?limit=101").status_code == 422


def test_godel_tail_seek_mid_write_eof_giant_single_line_and_perf(tmp_path: Path) -> None:
    """GÖDEL Probe 2: Live partial EOF JSON, >512 KiB single line, and <50ms multi-MiB seek."""
    brain_dir = tmp_path / "brain"
    now = datetime(2026, 12, 13, 19, 30, 0, tzinfo=UTC)

    # 1. Partial JSON object at EOF (mid-write flush by live IDE without newline)
    partial_path = brain_dir / "mid-write-conv" / ".system_generated" / "logs" / "transcript.jsonl"
    partial_path.parent.mkdir(parents=True)
    complete_lines = [
        json.dumps(
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": "2026-12-13T19:29:50Z",
                "content": "<USER_REQUEST>Run live build</USER_REQUEST>",
            }
        ),
        json.dumps(
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-12-13T19:29:55Z",
                "content": "Build passed.",
            }
        ),
    ]
    partial_tail = '{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "Streaming...'
    partial_path.write_text("\n".join(complete_lines) + "\n" + partial_tail, encoding="utf-8")

    partial_payload = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir), conversation_id="mid-write-conv", now=now
    )
    assert partial_payload.available is True
    assert len(partial_payload.messages) == 2
    assert partial_payload.messages[-1].content == "Build passed."

    # 2. Single trailing JSONL line > 512 KiB (no newline inside last 512 KiB)
    giant_line_path = (
        brain_dir / "giant-single-line" / ".system_generated" / "logs" / "transcript.jsonl"
    )
    giant_line_path.parent.mkdir(parents=True)
    giant_line_path.write_text(
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "content": "X" * (600 * 1024),
            }
        )
        + "\n",
        encoding="utf-8",
    )
    giant_payload = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir), conversation_id="giant-single-line", now=now
    )
    assert giant_payload.available is True
    assert giant_payload.messages == []
    assert giant_payload.status == "idle"
    app = create_app(_make_settings(tmp_path, brain_dir))
    client = TestClient(app)
    assert (
        client.post(
            "/api/uber-agent/handoff-from-ide", json={"conversation_id": "giant-single-line"}
        ).status_code
        == 404
    )

    # 3. >1.5 MiB transcript where 512 KiB seek lands inside multibyte UTF-8 -> <50 ms & no U+FFFD
    huge_path = brain_dir / "perf-multibyte" / ".system_generated" / "logs" / "transcript.jsonl"
    huge_path.parent.mkdir(parents=True)
    emoji_chunk = "🚀日本語🧪" * 180
    huge_lines: list[str] = []
    for idx in range(700):
        huge_lines.append(
            json.dumps(
                {
                    "step_index": idx,
                    "type": "USER_INPUT" if idx % 2 == 0 else "PLANNER_RESPONSE",
                    "source": "USER_EXPLICIT" if idx % 2 == 0 else "MODEL",
                    "status": "DONE",
                    "created_at": "2026-12-13T19:00:00Z",
                    "content": (
                        f"<USER_REQUEST>Msg {idx} {emoji_chunk}</USER_REQUEST>"
                        if idx % 2 == 0
                        else f"Reply {idx} {emoji_chunk}"
                    ),
                },
                ensure_ascii=False,
            )
        )
    huge_path.write_text("\n".join(huge_lines) + "\n", encoding="utf-8")
    assert huge_path.stat().st_size > 1_500_000

    t0 = time.perf_counter()
    perf_payload = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir),
        conversation_id="perf-multibyte",
        limit=12,
        now=now,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0, f"512 KiB tail seek exceeded 50 ms budget ({elapsed_ms:.1f} ms)"
    assert len(perf_payload.messages) == 12
    for msg in perf_payload.messages:
        assert "\ufffd" not in msg.content


def test_godel_handoff_pluralization_tool_fallback_preflight_and_reset(tmp_path: Path) -> None:
    """GÖDEL Probe 3: Handoff pluralization grammar, tool-only fallback, preflight & reset."""
    brain_dir = tmp_path / "brain"

    # Case 1: Single visible turn -> must say "1 recent turn ready" (NOT "1 recent turns")
    _write_transcript(
        brain_dir,
        "one-turn-conv",
        [
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": "2026-12-13T19:10:00Z",
                "content": "<USER_REQUEST>Only one turn</USER_REQUEST>",
            }
        ],
    )
    p1 = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir), conversation_id="one-turn-conv"
    )
    _ctx1, summary1 = build_ide_handoff_snapshot(p1)
    assert "1 recent turn ready" in summary1, f"Broken singular pluralization: {summary1!r}"

    # Case 2: Two visible turns -> must say "2 recent turns ready" (NOT "2 recent turn")
    _write_transcript(
        brain_dir,
        "two-turn-conv",
        [
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": "2026-12-13T19:11:00Z",
                "content": "<USER_REQUEST>First turn</USER_REQUEST>",
            },
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-12-13T19:11:05Z",
                "content": "Second turn",
            },
        ],
    )
    p2 = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir), conversation_id="two-turn-conv"
    )
    _ctx2, summary2 = build_ide_handoff_snapshot(p2)
    assert "2 recent turns ready" in summary2, f"Broken pluralization: {summary2!r}"

    # Case 3: Tool-only session (0 visible text turns) -> fallback + "0 recent turns ready"
    _write_transcript(
        brain_dir,
        "tool-only-conv",
        [
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-12-13T19:12:00Z",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/repo/src/ide_mirror.py"}},
                ],
                "content": "",
            }
        ],
    )
    p_tool = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir), conversation_id="tool-only-conv"
    )
    ctx_tool, summary_tool = build_ide_handoff_snapshot(p_tool)
    assert len(ctx_tool.encode("utf-8")) <= HANDOFF_MAX_UTF8_BYTES
    assert "Recent IDE tool activity:" in ctx_tool
    assert "read_file: ide_mirror.py" in ctx_tool
    assert "0 recent turns ready" in summary_tool, f"Broken zero pluralization: {summary_tool!r}"

    # Case 4: Preflight failure (invalid attachment) preserves handoff_context; reset clears it.
    captured: list[str] = []

    async def fake_runner(argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        captured.append(argv[argv.index("-p") + 1])
        yield json.dumps({"type": "init", "conversation_id": "uber-1"}) + "\n"
        yield json.dumps({"type": "result", "result": "ok"}) + "\n"

    async def _run() -> None:
        settings = _make_settings(tmp_path, brain_dir)
        mgr = UberAgentManager(settings, runner=fake_runner)
        mgr.handoff_from_ide(conversation_id="two-turn-conv")
        assert mgr.get_state().handoff_context is not None

        with pytest.raises(UberAgentError) as exc_info:
            await mgr.start_turn(
                UberAgentMessageRequest(message="Try with bad upload", attachments=["../evil.png"])
            )
        assert exc_info.value.status_code == 400
        # Failed preflight must NOT consume pending handoff_context.
        assert mgr.get_state().handoff_context is not None

        # Explicit reset must clear pending handoff_context.
        reset_state = mgr.reset()
        assert reset_state.handoff_context is None

        await mgr.start_turn(UberAgentMessageRequest(message="Fresh chat after reset"))
        for _ in range(50):
            if mgr.get_state().status != "running":
                break
            await asyncio.sleep(0.02)
        assert len(captured) == 1
        assert "[Imported Antigravity IDE conversation context]" not in captured[0]

    asyncio.run(_run())


_NODE_GODEL_IDE_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const appJsPath = process.argv[2];
const scenario = process.argv[3];
const code = fs.readFileSync(appJsPath, "utf8");

const byId = Object.create(null);
const fetchLog = [];
const activeIntervals = new Map();
let nextIntervalId = 1;

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { cls.forEach((c) => set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains(c) { return set.has(c); },
    toArray() { return Array.from(set); },
  };
}

function isHiddenInAncestors(node) {
  let curr = node;
  while (curr) {
    if (curr.classList && curr.classList.contains("hidden")) return true;
    curr = curr.parentElement;
  }
  return false;
}

function makeNode(tag, id = "", classes = []) {
  const attrs = new Map();
  const listeners = new Map();
  const children = [];
  const node = {
    nodeType: 1,
    tagName: String(tag || "div").toUpperCase(),
    id,
    value: "",
    disabled: false,
    _scrollTop: 0,
    _visibleScrollHeight: 2400,
    _visibleClientHeight: 500,
    style: {},
    dataset: {},
    parentElement: null,
    parentNode: null,
    classList: makeClassList(classes),
    children,
    childNodes: children,
    get scrollHeight() {
      // Real browsers report 0 scrollHeight when display:none (.hidden ancestor).
      return isHiddenInAncestors(node) ? 0 : node._visibleScrollHeight;
    },
    set scrollHeight(v) { node._visibleScrollHeight = v; },
    get clientHeight() {
      return isHiddenInAncestors(node) ? 0 : node._visibleClientHeight;
    },
    set clientHeight(v) { node._visibleClientHeight = v; },
    get scrollTop() { return node._scrollTop; },
    set scrollTop(v) {
      const maxTop = Math.max(0, node.scrollHeight - node.clientHeight);
      node._scrollTop = Math.max(0, Math.min(Number(v) || 0, maxTop));
    },
    get className() { return node.classList.toArray().join(" "); },
    set className(v) {
      node.classList = makeClassList(String(v || "").split(/\s+/).filter(Boolean));
    },
    get textContent() {
      if (node._text !== undefined) return node._text;
      return children.map((c) => c.textContent || "").join("");
    },
    set textContent(v) {
      children.length = 0;
      node._text = String(v === null || v === undefined ? "" : v);
    },
    get firstChild() { return children[0] || null; },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        for (const sub of [...child.childNodes]) node.appendChild(sub);
        child.childNodes.length = 0;
        return child;
      }
      if (node._text !== undefined) delete node._text;
      child.parentNode = node;
      child.parentElement = node;
      children.push(child);
      if (child.id) byId[child.id] = child;
      return child;
    },
    removeChild(child) {
      const idx = children.indexOf(child);
      if (idx >= 0) {
        children.splice(idx, 1);
        child.parentNode = null;
        child.parentElement = null;
      }
      return child;
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "id") { node.id = String(v); byId[node.id] = node; }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(event) {
      const e = Object.assign({
        target: node,
        currentTarget: node,
        preventDefault() {},
        stopPropagation() {},
      }, event || {});
      for (const fn of listeners.get(e.type) || []) fn(e);
    },
    focus() { documentMock.activeElement = node; },
    click() { node.dispatchEvent({ type: "click" }); },
    scrollTo(opts) { if (opts && typeof opts.top === "number") node.scrollTop = opts.top; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
  if (id) byId[id] = node;
  return node;
}

const domIds = [
  ["div", "overall-health-badge"], ["time", "last-updated"], ["div", "live-refresh-pill"],
  ["button", "live-refresh-toggle"], ["span", "live-refresh-label"], ["select", "refresh-interval"],
  ["button", "refresh-btn"], ["div", "global-error-banner"],
  ["select", "filter-project"], ["select", "filter-role"], ["select", "filter-crew"],
  ["select", "filter-status"], ["button", "filter-reset-btn"], ["tbody", "telemetry-table-body"],
  ["div", "panel-tab-overview"], ["section", "panel-tab-boss"],
  ["section", "panel-tab-ui-designer"], ["section", "panel-tab-dev"],
  ["section", "panel-tab-qa"], ["section", "panel-tab-ui-grader"],
  ["div", "boss-agent-core"], ["div", "nostromo-tooltip", ["hidden"]],
  ["button", "uber-agent-toggle-btn"], ["span", "uber-agent-trigger-dot", ["hidden"]],
  ["aside", "uber-agent-drawer", ["uber-drawer", "hidden"]],
  ["span", "uber-agent-chat-title", ["hidden"]],
  ["button", "uber-agent-new-chat-btn"], ["button", "uber-agent-close-btn"],
  ["div", "uber-agent-reset-confirm", ["hidden"]], ["button", "uber-agent-reset-confirm-btn"],
  ["button", "uber-agent-reset-cancel-btn"],
  ["div", "uber-chat-thread-wrap"], ["div", "uber-agent-thread"],
  ["button", "uber-agent-scroll-bottom-btn", ["hidden"]],
  ["div", "uber-agent-error", ["hidden"]],
  ["span", "uber-agent-error-text"], ["button", "uber-agent-error-dismiss"],
  ["div", "uber-composer-dock"], ["form", "uber-agent-composer-form"],
  ["input", "uber-agent-file-input"], ["div", "uber-agent-attachments-preview", ["hidden"]],
  ["textarea", "uber-agent-input"], ["button", "uber-agent-attach-btn"],
  ["button", "uber-agent-context-btn"], ["span", "uber-agent-context-label"],
  ["button", "uber-agent-submit-btn"], ["span", "uber-agent-submit-icon"],
  ["div", "uber-agent-lightbox", ["hidden"]], ["button", "uber-agent-lightbox-close"],
  ["img", "uber-agent-lightbox-img"],
  ["div", "uber-mode-switcher"], ["button", "uber-mode-tab-chat", ["is-active"]],
  ["button", "uber-mode-tab-ide"], ["span", "uber-ide-live-dot", ["hidden"]],
  ["div", "uber-ide-pane", ["hidden"]], ["div", "uber-ide-session-bar"],
  ["span", "uber-ide-session-title"], ["select", "uber-ide-session-select", ["hidden"]],
  ["span", "uber-ide-status-meta"], ["div", "uber-ide-activity-bar", ["hidden"]],
  ["span", "uber-ide-activity-text"], ["div", "uber-ide-thread"],
  ["button", "uber-ide-scroll-bottom-btn", ["hidden"]],
  ["div", "uber-ide-action-dock", ["hidden"]], ["button", "uber-ide-handoff-btn"],
];
for (const [tag, id, cls] of domIds) makeNode(tag, id, cls || []);
// Wire real parent hierarchy for #uber-ide-pane -> #uber-ide-thread
byId["uber-ide-pane"].appendChild(byId["uber-ide-thread"]);

const documentMock = {
  body: makeNode("body"),
  documentElement: makeNode("html"),
  activeElement: null,
  getElementById(id) { return byId[id] || null; },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  createTextNode(t) { return { nodeType: 3, textContent: String(t) }; },
  createDocumentFragment() {
    const childNodes = [];
    return { nodeType: 11, childNodes, appendChild(c) { childNodes.push(c); return c; } };
  },
  addEventListener() {},
};

const sessionsList = [
  {
    conversation_id: "session-A",
    snippet: "Session A",
    updated_at: "2026-12-13T19:00:00Z",
    status: "idle",
  },
  {
    conversation_id: "session-B",
    snippet: "Session B",
    updated_at: "2026-12-13T18:55:00Z",
    status: "idle",
  },
];
const payloadBySession = {
  "session-A": {
    available: true,
    status: "idle",
    conversation_id: "session-A",
    session_title: "Session A",
    updated_at: "2026-12-13T19:00:00Z",
    activity_ticker: null,
    messages: Array.from({ length: 12 }, (_, idx) => ({
      id: `a-${idx}`,
      role: idx % 2 === 0 ? "user" : "assistant",
      content: `Session A message ${idx}`,
      timestamp: "2026-12-13T19:00:00Z",
      steps: [],
    })),
    available_sessions: sessionsList,
  },
  "session-B": {
    available: true,
    status: "idle",
    conversation_id: "session-B",
    session_title: "Session B",
    updated_at: "2026-12-13T18:55:00Z",
    activity_ticker: null,
    messages: [
      {
        id: "b-0",
        role: "user",
        content: "Session B unique prompt",
        timestamp: "2026-12-13T18:55:00Z",
        steps: [],
      },
    ],
    available_sessions: sessionsList,
  },
};

let holdNextIdeFetch = false;
let releaseHeldFetch = null;

const setIntervalMock = (fn, ms) => {
  const id = nextIntervalId++;
  activeIntervals.set(id, { fn, ms });
  return id;
};
const clearIntervalMock = (id) => { activeIntervals.delete(id); };

const sandbox = {
  console,
  document: documentMock,
  window: {
    innerWidth: 390,
    innerHeight: 844,
    scrollY: 0,
    location: { hash: "", pathname: "/", search: "", hostname: "localhost", protocol: "http:" },
    history: { state: null, pushState() {}, replaceState() {}, back() {} },
    addEventListener() {},
    scrollTo() {},
    matchMedia: () => ({ matches: false }),
    setTimeout, clearTimeout,
    setInterval: setIntervalMock,
    clearInterval: clearIntervalMock,
  },
  localStorage: { getItem: () => null, setItem() {} },
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: async (url, opts = {}) => {
    fetchLog.push({ url, method: opts.method || "GET", body: opts.body || null });
    if (url.startsWith("/api/uber-agent/ide-live")) {
      const qs = url.includes("?") ? url.split("?")[1] : "";
      const params = new URLSearchParams(qs);
      const cid = params.get("conversation_id") || "session-A";
      const data = payloadBySession[cid] || payloadBySession["session-A"];
      if (holdNextIdeFetch) {
        holdNextIdeFetch = false;
        await new Promise((resolve) => { releaseHeldFetch = resolve; });
      }
      return { ok: true, status: 200, json: async () => data };
    }
    if (url === "/api/uber-agent/handoff-from-ide") {
      return {
        ok: true,
        status: 200,
        json: async () => ({ status: "idle", messages: [] }),
      };
    }
    if (url === "/api/uber-agent/state") {
      return { ok: true, status: 200, json: async () => ({ status: "idle", messages: [] }) };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  },
  URLSearchParams, Intl, Date, Map, Set, RegExp, Math, JSON,
  String, Number, Boolean, Array, Object, Error, Promise,
  setTimeout, clearTimeout,
  setInterval: setIntervalMock,
  clearInterval: clearIntervalMock,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

async function flush() {
  for (let i = 0; i < 16; i += 1) await Promise.resolve();
}

(async () => {
  vm.runInContext(code, sandbox);
  await flush();

  if (scenario === "hidden-prefetch-scroll") {
    // 1. Open drawer in Uber Chat -> silent prefetch renders while #uber-ide-pane is .hidden
    byId["uber-agent-toggle-btn"].click();
    await flush();
    const scrollTopWhileHidden = byId["uber-ide-thread"].scrollTop;

    // 2. Click IDE Live tab -> pane becomes visible (scrollHeight=2400, clientHeight=500)
    byId["uber-mode-tab-ide"].click();
    await flush();

    console.log(JSON.stringify({
      scrollTopWhileHidden,
      scrollTopAfterSwitchToIde: byId["uber-ide-thread"].scrollTop,
      scrollHeightAfterSwitchToIde: byId["uber-ide-thread"].scrollHeight,
      clientHeightAfterSwitchToIde: byId["uber-ide-thread"].clientHeight,
    }));
    return;
  }

  if (scenario === "session-switch-race") {
    // 1. Open drawer and enter IDE Live mode on Session A
    byId["uber-agent-toggle-btn"].click();
    await flush();
    byId["uber-mode-tab-ide"].click();
    await flush();

    // 2. Start a 3s poll for Session A and hold it in flight
    holdNextIdeFetch = true;
    const pollEntry = Array.from(activeIntervals.values()).find((i) => i.ms === 3000);
    pollEntry.fn();
    await flush();

    // 3. While Session A poll is in flight, user switches dropdown to Session B
    const sel = byId["uber-ide-session-select"];
    sel.value = "session-B";
    sel.dispatchEvent({ type: "change" });
    await flush();

    // 4. Now the stale Session A poll resolves
    if (releaseHeldFetch) releaseHeldFetch();
    await flush();

    // 5. Click Continue in Uber Chat -> check what conversation_id gets posted
    byId["uber-ide-handoff-btn"].click();
    await flush();

    const sessionBFetches = fetchLog.filter((f) =>
      f.url.includes("conversation_id=session-B")
    ).length;
    const handoffPost = fetchLog.find((f) => f.url === "/api/uber-agent/handoff-from-ide");
    console.log(JSON.stringify({
      sessionBFetches,
      selectValueAfterRace: sel.value,
      threadTextAfterRace: byId["uber-ide-thread"].textContent,
      handoffPostedBody: handoffPost ? JSON.parse(handoffPost.body) : null,
    }));
  }
})();
"""


def test_godel_ide_tab_first_switch_scrolls_to_bottom_after_hidden_prefetch(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: Switching to IDE Live after hidden prefetch must scroll to live bottom."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")

    app_js = materialized_app_js_path()
    harness = tmp_path / "godel_hidden_prefetch_scroll.js"
    harness.write_text(_NODE_GODEL_IDE_HARNESS, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(harness), str(app_js), "hidden-prefetch-scroll"],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    res = json.loads(proc.stdout.strip())
    expected_bottom = res["scrollHeightAfterSwitchToIde"] - res["clientHeightAfterSwitchToIde"]
    assert res["scrollTopAfterSwitchToIde"] >= expected_bottom - 48, (
        f"IDE Live landed at scrollTop={res['scrollTopAfterSwitchToIde']} instead of bottom "
        f"(~{expected_bottom}) because silent prefetch cached lastThreadSignature while hidden."
    )


def test_godel_session_switch_during_inflight_poll_not_dropped_or_mismatched(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 5: User session switch during 3s poll must not be dropped or snap dropdown."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")

    app_js = materialized_app_js_path()
    harness = tmp_path / "godel_session_switch_race.js"
    harness.write_text(_NODE_GODEL_IDE_HARNESS, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(harness), str(app_js), "session-switch-race"],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    res = json.loads(proc.stdout.strip())
    assert res["sessionBFetches"] >= 1, "Explicit switch to session-B was silently dropped."
    assert res["selectValueAfterRace"] == "session-B", (
        f"Stale poll snapped dropdown back to {res['selectValueAfterRace']!r}."
    )
    assert "Session B unique prompt" in res["threadTextAfterRace"], (
        "Thread rendered stale Session A content instead of selected Session B."
    )
    assert res["handoffPostedBody"] == {"conversation_id": "session-B"}
