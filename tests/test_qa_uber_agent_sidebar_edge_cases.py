"""QA GÖDEL Check adversarial regression tests for TKT-0081 (Uber Agent Chat Sidebar)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.uber_agent import (
    MAX_UPLOAD_BYTES,
    UberAgentError,
    UberAgentManager,
)
from nostromo_hq.models import UberAgentMessageRequest
from tests._static_bundle import (
    materialized_app_js_path,
)
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_godel_concurrent_single_flight_race_and_reset_atomicity(tmp_path: Path) -> None:
    """GÖDEL Probe 1: 8 simultaneous start_turn calls allow strictly 1 winner and 7 409s."""
    runner_calls = 0
    release = asyncio.Event()

    async def gated_runner(argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        nonlocal runner_calls
        runner_calls += 1
        yield json.dumps({"type": "init", "conversation_id": "race-conv-1"})
        while not release.is_set() and not stop_event.is_set():
            await asyncio.sleep(0.01)
        yield json.dumps({"type": "result", "result": "Only winner completed."})

    mgr = UberAgentManager(
        make_settings(tmp_path, uber_agent_chat_file=tmp_path / "uber-agent-chat.json"),
        runner=gated_runner,
    )

    async def _run() -> None:
        results = await asyncio.gather(
            *(
                mgr.start_turn(UberAgentMessageRequest(message=f"Turn attempt {idx}"))
                for idx in range(8)
            ),
            return_exceptions=True,
        )
        successes = [r for r in results if not isinstance(r, BaseException)]
        conflicts = [r for r in results if isinstance(r, UberAgentError) and r.status_code == 409]
        assert len(successes) == 1
        assert len(conflicts) == 7

        # Reset while running must also raise 409 without mutating messages.
        with pytest.raises(UberAgentError) as exc_info:
            mgr.reset()
        assert exc_info.value.status_code == 409

        release.set()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and mgr.get_state().status == "running":
            await asyncio.sleep(0.01)

        final = mgr.get_state()
        assert runner_calls == 1
        assert final.status == "idle"
        assert len(final.messages) == 2
        assert final.messages[1].content == "Only winner completed."

        # Idempotent stop_turn when already idle does not append duplicate messages.
        idle_after_stop = await mgr.stop_turn()
        assert idle_after_stop.status == "idle"
        assert len(idle_after_stop.messages) == 2

    asyncio.run(_run())


def test_godel_ndjson_malformed_truncated_multibyte_and_empty_error_result(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: Malformed/non-dict JSON, UTF-8 EOF without newline, and result is_error."""
    # Part A: Real subprocess outputting non-dict JSON, bad UTF-8, and trailing EOF line without \n
    fake_agy = tmp_path / "weird-ndjson-agy.py"
    fake_agy.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "sys.stdout.buffer.write(b'not-json\\n[]\\n123\\nnull\\n\"bare-string\"\\n')\n"
        "sys.stdout.buffer.write(b'\\xff\\xfeinvalid-utf8\\n')\n"
        "init_line = (json.dumps({'type': 'init', 'conversation_id': 'utf8-1'}) + '\\n')\n"
        "sys.stdout.buffer.write(init_line.encode('utf-8'))\n"
        "delta_line = json.dumps({'type': 'agent_response', 'text_delta': 'OK 🚀 日本語'})\n"
        "sys.stdout.buffer.write(delta_line.encode('utf-8'))\n"
        "sys.stdout.buffer.flush()\n",
        encoding="utf-8",
    )
    fake_agy.chmod(0o755)
    mgr_utf8 = UberAgentManager(
        make_settings(
            tmp_path / "utf8_case",
            uber_agent_chat_file=tmp_path / "utf8_case" / "uber-agent-chat.json",
            agy_bin=str(fake_agy),
        ),
        turn_timeout_seconds=5.0,
    )

    async def _run_utf8() -> None:
        await mgr_utf8.start_turn(UberAgentMessageRequest(message="Parse edge lines"))
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and mgr_utf8.get_state().status == "running":
            await asyncio.sleep(0.02)
        st = mgr_utf8.get_state()
        assert st.status == "idle"
        assert st.conversation_id == "utf8-1"
        assert st.messages[-1].content == "OK 🚀 日本語"

    asyncio.run(_run_utf8())

    # Part B: result event with is_error=True and no error/message/result key must NOT render "None"
    async def empty_err_runner(argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        yield json.dumps({"type": "result", "is_error": True})

    mgr_empty_err = UberAgentManager(
        make_settings(
            tmp_path / "empty_err_case",
            uber_agent_chat_file=tmp_path / "empty_err_case" / "uber-agent-chat.json",
        ),
        runner=empty_err_runner,
    )

    async def _run_empty_err() -> None:
        await mgr_empty_err.start_turn(UberAgentMessageRequest(message="Trigger empty error"))
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and mgr_empty_err.get_state().status == "running":
            await asyncio.sleep(0.01)
        st = mgr_empty_err.get_state()
        assert st.status == "error"
        assert st.error is not None
        assert st.error != "None", "Missing error detail on result.is_error stringified to 'None'"
        assert "error" in st.error.lower()

    asyncio.run(_run_empty_err())

    # Part C: result event with nested dict error must unwrap message cleanly, not Python repr
    async def dict_err_runner(argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        yield json.dumps({"type": "result", "is_error": True, "error": {"message": "Rate limited"}})

    mgr_dict_err = UberAgentManager(
        make_settings(
            tmp_path / "dict_err_case",
            uber_agent_chat_file=tmp_path / "dict_err_case" / "uber-agent-chat.json",
        ),
        runner=dict_err_runner,
    )

    async def _run_dict_err() -> None:
        await mgr_dict_err.start_turn(UberAgentMessageRequest(message="Trigger dict error"))
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and mgr_dict_err.get_state().status == "running":
            await asyncio.sleep(0.01)
        st = mgr_dict_err.get_state()
        assert st.status == "error"
        assert st.error == "Rate limited"

    asyncio.run(_run_dict_err())


def test_godel_subprocess_heavy_stderr_must_not_deadlock(tmp_path: Path) -> None:
    """GÖDEL Probe 3: Subprocess writing >256 KiB to stderr must not deadlock the pipe."""
    fake_agy = tmp_path / "noisy-stderr-agy.py"
    fake_agy.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "sys.stderr.write('boot warning\\n')\n"
        "sys.stderr.flush()\n"
        "print(json.dumps({'type': 'init', 'conversation_id': 'stderr-ok'}), flush=True)\n"
        "sys.stderr.write('W' * (512 * 1024) + '\\n')\n"
        "sys.stderr.flush()\n"
        "msg = 'Completed despite stderr'\n"
        "print(json.dumps({'type': 'agent_response', 'text_delta': msg}), flush=True)\n"
        "print(json.dumps({'type': 'result', 'result': msg}), flush=True)\n",
        encoding="utf-8",
    )
    fake_agy.chmod(0o755)

    settings = make_settings(
        tmp_path, uber_agent_chat_file=tmp_path / "uber-agent-chat.json", agy_bin=str(fake_agy)
    )
    mgr = UberAgentManager(settings, turn_timeout_seconds=2.5)

    async def _run() -> None:
        await mgr.start_turn(UberAgentMessageRequest(message="Noisy stderr test"))
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and mgr.get_state().status == "running":
            await asyncio.sleep(0.02)
        st = mgr.get_state()
        assert st.status == "idle", f"Expected idle, got status={st.status!r} error={st.error!r}"
        assert st.error is None
        assert st.messages[-1].content == "Completed despite stderr"

    asyncio.run(_run())


def test_godel_upload_exact_5mib_boundary_multipart_spoofing_and_message_symlink(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: Exact 5 MiB vs 5 MiB+1 boundary, multipart spoofing, symlink in message."""
    settings = make_settings(tmp_path, uber_agent_chat_file=tmp_path / "uber-agent-chat.json")
    app = create_app(settings)

    exact_5mib_png = PNG_BYTES + (b"\x00" * (MAX_UPLOAD_BYTES - len(PNG_BYTES)))
    over_5mib_png = exact_5mib_png + b"\x00"

    with TestClient(app) as client:
        # Exact 5 MiB raw upload succeeds
        r_exact = client.post(
            "/api/uber-agent/upload",
            content=exact_5mib_png,
            headers={"Content-Type": "image/png"},
        )
        assert r_exact.status_code == 201
        assert r_exact.json()["size_bytes"] == MAX_UPLOAD_BYTES

        # 5 MiB + 1 byte raw upload fails with 400
        r_over_raw = client.post(
            "/api/uber-agent/upload",
            content=over_5mib_png,
            headers={"Content-Type": "image/png"},
        )
        assert r_over_raw.status_code == 400

        # 5 MiB + 1 byte multipart upload ALSO fails with 400 (multipart overhead cannot bypass cap)
        r_over_mp = client.post(
            "/api/uber-agent/upload",
            files={"file": ("huge.png", over_5mib_png, "image/png")},
        )
        assert r_over_mp.status_code == 400

        # Multipart spoofed Content-Type: image/png with HTML/JS body rejected with 400
        r_spoof_mp = client.post(
            "/api/uber-agent/upload",
            files={"file": ("fake.png", b"<html><script>alert(1)</script></html>", "image/png")},
        )
        assert r_spoof_mp.status_code == 400

        # Valid UUID filename that is a symlink outside uploads dir rejected on POST /message
        outside_secret = tmp_path / "outside.png"
        outside_secret.write_bytes(PNG_BYTES)
        sym_name = "b" * 32 + ".png"
        (settings.uber_agent_uploads_dir / sym_name).symlink_to(outside_secret)

        r_msg_sym = client.post(
            "/api/uber-agent/message",
            json={"message": "Read symlink", "attachments": [sym_name]},
        )
        assert r_msg_sym.status_code == 404
        # State must remain untouched (no user message persisted on rejected attachment)
        assert client.get("/api/uber-agent/state").json()["messages"] == []

        # Nonexistent valid UUID filename also rejected cleanly on POST /message
        r_msg_missing = client.post(
            "/api/uber-agent/message",
            json={"message": "Missing file", "attachments": ["c" * 32 + ".png"]},
        )
        assert r_msg_missing.status_code == 404
        assert client.get("/api/uber-agent/state").json()["messages"] == []


_GODEL_FRONTEND_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const appJsPath = process.argv[2];
const mode = process.argv[3];
const code = fs.readFileSync(appJsPath, "utf8");

let innerHtmlSets = 0;
const byId = Object.create(null);
const docListeners = new Map();
const winListeners = new Map();
const intervalCallbacks = [];
const fetchCalls = [];
let nowMs = Date.parse("2026-12-12T18:00:05.000Z");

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

function makeNode(tag, id = "", classes = []) {
  const attrs = new Map();
  const listeners = new Map();
  const children = [];
  const node = {
    nodeType: 1,
    tagName: String(tag || "div").toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    hidden: false,
    open: false,
    tabIndex: 0,
    scrollTop: 0,
    scrollHeight: 400,
    clientHeight: 200,
    scrollWidth: 360,
    clientWidth: 360,
    style: {},
    dataset: {},
    parentElement: null,
    parentNode: null,
    classList: makeClassList(classes),
    children,
    childNodes: children,
    get className() { return node.classList.toArray().join(" "); },
    set className(val) {
      node.classList = makeClassList(String(val || "").split(/\s+/).filter(Boolean));
    },
    get textContent() {
      if (node._text !== undefined) return node._text;
      return children.map((c) => c.textContent || "").join("");
    },
    set textContent(val) {
      children.length = 0;
      node._text = String(val === null || val === undefined ? "" : val);
    },
    get firstChild() { return children[0] || null; },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlSets += 1; },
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
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        node.dataset[camel] = String(v);
      }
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
        defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
        stopPropagation() {},
      }, event || {});
      for (const fn of listeners.get(e.type) || []) fn(e);
      return !e.defaultPrevented;
    },
    focus() { documentMock.activeElement = node; },
    click() { node.dispatchEvent({ type: "click" }); },
    scrollTo(opts) {
      if (opts && typeof opts.top === "number") node.scrollTop = opts.top;
    },
    scrollIntoView() {},
    closest(selector) {
      let cur = node;
      const inputs = ["INPUT", "SELECT", "TEXTAREA"];
      while (cur) {
        if (selector === "input, select, textarea" && inputs.includes(cur.tagName)) {
          return cur;
        }
        cur = cur.parentElement;
      }
      return null;
    },
    querySelector(sel) {
      function walk(curr) {
        for (const c of curr.children || []) {
          if (c.nodeType !== 1) continue;
          if (sel.startsWith("#") && c.id === sel.slice(1)) return c;
          if (sel.startsWith(".") && c.classList && c.classList.contains(sel.slice(1))) return c;
          if (
            !sel.startsWith("#") && !sel.startsWith(".") && c.tagName === sel.toUpperCase()
          ) return c;
          const nested = walk(c);
          if (nested) return nested;
        }
        return null;
      }
      return walk(node);
    },
    querySelectorAll(sel) {
      const found = [];
      function walk(curr) {
        for (const c of curr.children || []) {
          if (c.nodeType !== 1) continue;
          if (sel.startsWith(".") && c.classList && c.classList.contains(sel.slice(1))) {
            found.push(c);
          } else if (sel.startsWith("#") && c.id === sel.slice(1)) {
            found.push(c);
          } else if (
            !sel.startsWith("#") && !sel.startsWith(".") && c.tagName === sel.toUpperCase()
          ) {
            found.push(c);
          }
          walk(c);
        }
      }
      walk(node);
      return found;
    },
  };
  if (id) byId[id] = node;
  return node;
}

const requiredIds = [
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
  ["button", "uber-agent-reset-cancel-btn"], ["div", "uber-agent-thread"],
  ["button", "uber-agent-scroll-bottom-btn", ["hidden"]],
  ["div", "uber-agent-error", ["hidden"]],
  ["span", "uber-agent-error-text"], ["button", "uber-agent-error-dismiss"],
  ["form", "uber-agent-composer-form"], ["input", "uber-agent-file-input"],
  ["div", "uber-agent-attachments-preview", ["hidden"]], ["textarea", "uber-agent-input"],
  ["button", "uber-agent-attach-btn"], ["button", "uber-agent-context-btn"],
  ["span", "uber-agent-context-label"], ["button", "uber-agent-submit-btn"],
  ["span", "uber-agent-submit-icon"], ["div", "uber-agent-lightbox", ["hidden"]],
  ["button", "uber-agent-lightbox-close"], ["img", "uber-agent-lightbox-img"],
];
for (const [tag, id, cls] of requiredIds) makeNode(tag, id, cls || []);

const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
  const b = makeNode("button", `tab-${t}`, ["tab-btn"]);
  b.dataset.tab = t;
  return b;
});

const documentMock = {
  body: makeNode("body"),
  activeElement: null,
  getElementById(id) { return byId[id] || null; },
  querySelector() { return null; },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]") return tabButtons;
    return [];
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  createTextNode(t) {
    return { nodeType: 3, textContent: String(t), parentElement: null, parentNode: null };
  },
  createDocumentFragment() {
    const frag = {
      nodeType: 11,
      childNodes: [],
      appendChild(child) {
        if (child && child.nodeType === 11) {
          for (const sub of [...child.childNodes]) frag.childNodes.push(sub);
          child.childNodes.length = 0;
          return child;
        }
        frag.childNodes.push(child);
        return child;
      },
    };
    return frag;
  },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatchEvent(event) {
    const e = Object.assign({
      target: documentMock.body,
      defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() {},
    }, event || {});
    for (const fn of docListeners.get(e.type) || []) fn(e);
    return !e.defaultPrevented;
  },
};

// Realistic browser History stack + location.hash + hashchange + popstate
const historyStack = [{ state: null, hash: "#overview" }];
let historyIndex = 0;
let currentScrollY = 120;

const locationMock = {
  get hash() { return historyStack[historyIndex].hash; },
  set hash(v) {
    historyStack.splice(historyIndex + 1);
    historyStack.push({ state: null, hash: String(v) });
    historyIndex = historyStack.length - 1;
    for (const fn of winListeners.get("hashchange") || []) fn({});
  },
};

const historyMock = {
  get state() { return historyStack[historyIndex].state; },
  pushState(s, _title, url) {
    const nextHash = typeof url === "string" && url ? url : historyStack[historyIndex].hash;
    historyStack.splice(historyIndex + 1);
    historyStack.push({ state: s, hash: nextHash });
    historyIndex = historyStack.length - 1;
  },
  replaceState(s, _title, url) {
    const nextHash = typeof url === "string" && url ? url : historyStack[historyIndex].hash;
    historyStack[historyIndex] = { state: s, hash: nextHash };
  },
  back() {
    if (historyIndex <= 0) return;
    const prevHash = historyStack[historyIndex].hash;
    historyIndex -= 1;
    const entry = historyStack[historyIndex];
    for (const fn of winListeners.get("popstate") || []) fn({ state: entry.state });
    if (entry.hash !== prevHash) {
      for (const fn of winListeners.get("hashchange") || []) fn({});
    }
  },
};

const windowMock = {
  innerWidth: mode === "desktop_history" || mode === "desktop_close_restore" ? 1440 : 390,
  innerHeight: mode === "desktop_history" || mode === "desktop_close_restore" ? 900 : 844,
  get scrollY() { return currentScrollY; },
  scrollTo(_x, y) { currentScrollY = y; },
  location: locationMock,
  history: historyMock,
  addEventListener(type, fn) {
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push(fn);
  },
  setInterval(fn, ms) {
    intervalCallbacks.push({ fn, ms });
    return intervalCallbacks.length;
  },
  clearInterval() {},
};

let serverUberState = {
  conversation_id: "conv-1",
  status: "idle",
  activity_ticker: null,
  started_at: null,
  partial_reply: "",
  active_steps: [],
  messages: [
    {
      id: "u1", role: "user", content: "Inspect TKT-0081",
      timestamp: "2026-12-12T18:00:00Z", attachments: [],
    },
    {
      id: "a1",
      role: "assistant",
      content:
        "See `TKT-0081` and [bad](javascript:alert(1)) <script>alert(1)</script> " +
        "<img src=x onerror=alert(1)>\n\n```js\nconst wideSwipeTest = 1234567890;\n```",
      timestamp: "2026-12-12T18:00:02Z",
      duration_seconds: 2.0,
      steps: [{ label: "Run <script>alert(2)</script>", tool: "run_command" }],
      interrupted: false,
    },
  ],
  error: null,
};

if (mode === "live_dom_preserve") {
  serverUberState = {
    conversation_id: "conv-live",
    status: "running",
    activity_ticker: "Analyzing logs",
    started_at: "2026-12-12T18:00:00.000Z",
    partial_reply: "Streaming line one with `TKT-0081`.",
    active_steps: [{ label: "Inspecting logs", tool: "read_file" }],
    messages: [
      {
        id: "u1", role: "user", content: "Check logs",
        timestamp: "2026-12-12T18:00:00Z", attachments: [],
      },
    ],
    error: null,
  };
}

if (mode === "live_step_transitions") {
  serverUberState = {
    conversation_id: "conv-steps",
    status: "running",
    activity_ticker: "Thinking…",
    started_at: "2026-12-12T18:00:00.000Z",
    partial_reply: "",
    active_steps: [],
    messages: [
      {
        id: "u1", role: "user", content: "Trace steps",
        timestamp: "2026-12-12T18:00:00Z", attachments: [],
      },
    ],
    error: null,
  };
}

const RealDate = Date;
function FakeDate(...args) {
  if (args.length === 0) return new RealDate(nowMs);
  return new RealDate(...args);
}
FakeDate.now = () => nowMs;
FakeDate.parse = RealDate.parse;
FakeDate.UTC = RealDate.UTC;
FakeDate.prototype = RealDate.prototype;

const sandbox = {
  window: windowMock,
  document: documentMock,
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: async (url, opts = {}) => {
    // Enforce real WHATWG Fetch Headers ByteString validation!
    if (opts && opts.headers) {
      new Headers(opts.headers);
    }
    fetchCalls.push({
      url: String(url),
      method: (opts.method || "GET").toUpperCase(),
      headers: opts.headers || {},
    });
    if (String(url).startsWith("/api/dashboard")) {
      return {
        ok: true, status: 200,
        json: async () => ({
          generated_at: "2026-12-12T18:00:05Z",
          metrics: { status: "ok" },
          workspaces: { status: "ok", projects: [] },
          telemetry: {
            status: "ok", runs: [], available_projects: [], available_roles: [],
            available_statuses: [], available_crews: [],
          },
          workloads: { status: "ok", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: {
            status: "ok",
            tickets: [{
              id: 81, ticket_key: "TKT-0081", project: "nostromo-hq",
              status: "in_review", title: "Uber",
            }],
            by_status: { in_review: 1 },
            projects: ["nostromo-hq"],
          },
          crew: { status: "ok", runs: [], active_projects: [] },
          autopilot: {
            enabled: true, paused: false, timer_active: true,
            sweep_running: false, pause_file: "/tmp/p",
          },
          containers: { available: true, containers: [] },
        }),
      };
    }
    if (String(url) === "/api/uber-agent/state") {
      return {
        ok: true, status: 200,
        json: async () => JSON.parse(JSON.stringify(serverUberState)),
      };
    }
    if (String(url) === "/api/uber-agent/upload") {
      return {
        ok: true, status: 201,
        json: async () => ({
          filename: "0123456789abcdef0123456789abcdef.png",
          url: "/api/uber-agent/uploads/0123456789abcdef0123456789abcdef.png",
          media_type: "image/png",
          size_bytes: 68,
          original_name: "Screenshot.png",
        }),
      };
    }
    return {
      ok: true, status: 200,
      json: async () => ({
        id: 81, ticket_key: "TKT-0081", project: "nostromo-hq", context: [],
      }),
    };
  },
  URLSearchParams, Intl, Date: FakeDate, Map, Set, RegExp, Math, JSON,
  String, Number, Boolean, Array, Object, Error, Promise,
  setTimeout, clearTimeout,
  setInterval: (fn, ms) => { intervalCallbacks.push({ fn, ms }); return intervalCallbacks.length; },
  clearInterval: () => {},
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

async function flush() {
  for (let i = 0; i < 12; i += 1) await Promise.resolve();
}

(async () => {
  vm.runInContext(code, sandbox);
  await flush();

  if (mode === "desktop_history") {
    byId["uber-agent-toggle-btn"].click();
    await flush();
    // Click TKT-0081 jump chip on desktop (drawer stays open)
    const ticketBtn = byId["uber-agent-thread"].querySelector(".note-token-ticket");
    if (ticketBtn) ticketBtn.click();
    await flush();
    const hashAfterJump = locationMock.hash;
    const bossActiveAfterJump = !byId["panel-tab-boss"].classList.contains("hidden");

    // Now close drawer via '×' button
    byId["uber-agent-close-btn"].click();
    await flush();
    const hashAfterClose = locationMock.hash;
    const bossActiveAfterClose = !byId["panel-tab-boss"].classList.contains("hidden");

    console.log(JSON.stringify({
      hashAfterJump,
      bossActiveAfterJump,
      hashAfterClose,
      bossActiveAfterClose,
    }));
    return;
  }

  if (mode === "unicode_upload") {
    byId["uber-agent-toggle-btn"].click();
    await flush();
    // Default macOS screenshot name with U+202F narrow no-break space
    const macFile = {
      name: "Screenshot 2026-12-12 at 8.00.00\u202fPM.png",
      type: "image/png",
      size: 68,
    };
    byId["uber-agent-input"].dispatchEvent({
      type: "paste",
      clipboardData: { items: [{ type: "image/png", getAsFile: () => macFile }] },
    });
    await flush();
    const uploadFetchCount = fetchCalls.filter((c) => c.url === "/api/uber-agent/upload").length;
    const previewEl = byId["uber-agent-attachments-preview"];
    const attachedCount = previewEl.querySelectorAll(".uber-attachment-item").length;
    const errorText = byId["uber-agent-error-text"].textContent;
    console.log(JSON.stringify({ uploadFetchCount, attachedCount, errorText }));
    return;
  }

  if (mode === "live_dom_preserve") {
    byId["uber-agent-toggle-btn"].click();
    await flush();
    const liveTurn = byId["uber-agent-thread"].querySelector("#uber-agent-live-turn");
    const bodyBefore = liveTurn ? liveTurn.querySelector(".uber-assistant-body") : null;
    const labelBefore = liveTurn ? liveTurn.querySelector(".uber-trace-label").textContent : "";

    // Advance clock by 2 seconds and run the 1s elapsed timer callback
    nowMs += 2000;
    const elapsedTimers = intervalCallbacks.filter((c) => c.ms === 1000);
    for (const t of elapsedTimers) t.fn();
    await flush();

    const liveTurnAfter = byId["uber-agent-thread"].querySelector("#uber-agent-live-turn");
    const bodyAfter = liveTurnAfter ? liveTurnAfter.querySelector(".uber-assistant-body") : null;
    const labelAfterNode = liveTurnAfter ? liveTurnAfter.querySelector(".uber-trace-label") : null;
    const labelAfter = labelAfterNode ? labelAfterNode.textContent : "";
    console.log(JSON.stringify({
      labelBefore,
      labelAfter,
      sameLiveTurnNode: liveTurn !== null && liveTurn === liveTurnAfter,
      sameAssistantBodyNode: bodyBefore !== null && bodyBefore === bodyAfter,
    }));
    return;
  }

  if (mode === "mobile_text_swipe_and_xss") {
    byId["uber-agent-toggle-btn"].click();
    await flush();
    const thread = byId["uber-agent-thread"];
    const scriptNodes = thread.querySelectorAll("script").length;
    const imgNodes = thread.querySelectorAll("img").length;
    const anchorHrefs = thread.querySelectorAll("a").map((a) => a.getAttribute("href") || "");

    const preNode = thread.querySelector("pre");
    const codeNode = preNode ? preNode.querySelector("code") : null;
    if (preNode) { preNode.scrollWidth = 900; preNode.clientWidth = 300; }
    // Simulate touch event targeting a Text node (nodeType === 3) inside <code> inside wide <pre>
    const textNode = {
      nodeType: 3,
      textContent: "const veryLongLineForHorizontalSwipeTesting = 1234567890;",
      parentElement: codeNode || preNode,
      parentNode: codeNode || preNode,
    };
    const drawer = byId["uber-agent-drawer"];
    drawer.dispatchEvent({
      type: "touchstart", target: textNode, touches: [{ clientX: 20, clientY: 200 }],
    });
    drawer.dispatchEvent({
      type: "touchmove", target: textNode, touches: [{ clientX: 160, clientY: 205 }],
    });
    drawer.dispatchEvent({ type: "touchend" });
    const stayedOpenOnTextNodePreSwipe = !drawer.classList.contains("hidden");

    console.log(JSON.stringify({
      innerHtmlSets,
      scriptNodes,
      imgNodes,
      anchorHrefs,
      stayedOpenOnTextNodePreSwipe,
    }));
    return;
  }

  if (mode === "live_step_transitions") {
    byId["uber-agent-toggle-btn"].click();
    await flush();
    const thread = byId["uber-agent-thread"];
    const toggle0 = thread.querySelector(".uber-trace-toggle");
    // Clicking toggle with 0 steps must keep aria-expanded=false
    if (toggle0) toggle0.click();
    const expandedWithZeroSteps = toggle0 ? toggle0.getAttribute("aria-expanded") : null;

    // Step 1 + partial_reply arrive via polling
    serverUberState.active_steps = [{ label: "Searching repo", tool: "grep" }];
    serverUberState.activity_ticker = "Searching repo";
    serverUberState.partial_reply = "Draft reply";
    const pollTimers = intervalCallbacks.filter((c) => c.ms === 1000);
    for (const t of pollTimers) t.fn();
    await flush();

    const bodyAfterStep1 = thread.querySelector(".uber-assistant-body");
    const toggle1 = thread.querySelector(".uber-trace-toggle");
    const staticAfterStep1 = toggle1
      ? toggle1.classList.contains("uber-trace-toggle-static")
      : true;
    // Expand trace steps
    if (toggle1) toggle1.click();
    const expandedAfterClick = toggle1 ? toggle1.getAttribute("aria-expanded") : null;
    const stepsEl1 = thread.querySelector(".uber-trace-steps");
    const stepsVisibleAfterClick = !stepsEl1.classList.contains("hidden");

    // Step 2 arrives while partial_reply is unchanged
    serverUberState.active_steps = [
      { label: "Searching repo", tool: "grep" },
      { label: "Reading app.py", tool: "read_file" },
    ];
    serverUberState.activity_ticker = "Reading app.py";
    nowMs += 1000;
    for (const t of pollTimers) t.fn();
    await flush();

    const bodyAfterStep2 = thread.querySelector(".uber-assistant-body");
    const stepItemsCount = thread.querySelectorAll(".uber-trace-step-item").length;
    const stepsEl2 = thread.querySelector(".uber-trace-steps");
    const stillExpandedAfterStep2 = !stepsEl2.classList.contains("hidden");

    // Now partial_reply grows
    serverUberState.partial_reply = "Draft reply + streamed delta";
    for (const t of pollTimers) t.fn();
    await flush();
    const bodyTextAfterDelta = thread.querySelector(".uber-assistant-body").textContent;

    console.log(JSON.stringify({
      expandedWithZeroSteps,
      staticAfterStep1,
      expandedAfterClick,
      stepsVisibleAfterClick,
      sameBodyAcrossStep2: bodyAfterStep1 !== null && bodyAfterStep1 === bodyAfterStep2,
      stepItemsCount,
      stillExpandedAfterStep2,
      bodyTextAfterDelta,
    }));
    return;
  }

  if (mode === "mobile_jump_and_back") {
    byId["uber-agent-toggle-btn"].click();
    await flush();
    const drawer = byId["uber-agent-drawer"];
    const ticketBtn = byId["uber-agent-thread"].querySelector(".note-token-ticket");
    if (ticketBtn) ticketBtn.click();
    await flush();
    const closedOnMobileJump = drawer.classList.contains("hidden");
    const hashAfterJump = locationMock.hash;
    const stateHasFlagAfterJump = Boolean(historyMock.state && historyMock.state.__uberAgentDrawer);
    const historyDepthAfterJump = historyStack.length;

    // Browser back returns cleanly to #overview without re-opening drawer
    historyMock.back();
    await flush();
    const hashAfterBack = locationMock.hash;
    const stillClosedAfterBack = drawer.classList.contains("hidden");

    console.log(JSON.stringify({
      closedOnMobileJump,
      hashAfterJump,
      stateHasFlagAfterJump,
      historyDepthAfterJump,
      hashAfterBack,
      stillClosedAfterBack,
    }));
    return;
  }

  if (mode === "desktop_close_restore") {
    currentScrollY = 240;
    byId["uber-agent-toggle-btn"].click();
    await flush();
    currentScrollY = 999;
    // Layered Escape: open lightbox -> Escape closes lightbox -> Escape closes drawer
    const imgBtn = byId["uber-agent-lightbox"];
    if (imgBtn) {
      // Simulate opening lightbox via state/helper by clicking an uploaded attachment preview
      const weirdFile = {
        name: "chart 100%\uD800.png",
        type: "image/png\r\nX-Injected: bad™",
        size: 68,
      };
      byId["uber-agent-input"].dispatchEvent({
        type: "paste",
        clipboardData: { items: [{ type: "image/png", getAsFile: () => weirdFile }] },
      });
      await flush();
    }
    const weirdUploadError = byId["uber-agent-error-text"].textContent;
    const weirdUploadCount = fetchCalls.filter((c) => c.url === "/api/uber-agent/upload").length;
    const previewBox = byId["uber-agent-attachments-preview"];
    const thumbBtn = previewBox.querySelector(".uber-attachment-thumb-btn");
    if (thumbBtn) thumbBtn.click();
    const lightboxOpenAfterThumb = !byId["uber-agent-lightbox"].classList.contains("hidden");

    // First Escape closes lightbox only, keeping drawer open
    documentMock.dispatchEvent({ type: "keydown", key: "Escape" });
    const lightboxClosedAfterEsc1 = byId["uber-agent-lightbox"].classList.contains("hidden");
    const drawerOpenAfterEsc1 = !byId["uber-agent-drawer"].classList.contains("hidden");

    // Second Escape closes drawer, pops history, and restores scrollY=240
    documentMock.dispatchEvent({ type: "keydown", key: "Escape" });
    await flush();
    const drawerClosedAfterEsc2 = byId["uber-agent-drawer"].classList.contains("hidden");
    const restoredScrollY = currentScrollY;
    const historyIndexAfterEsc2 = historyIndex;

    console.log(JSON.stringify({
      weirdUploadError,
      weirdUploadCount,
      lightboxOpenAfterThumb,
      lightboxClosedAfterEsc1,
      drawerOpenAfterEsc1,
      drawerClosedAfterEsc2,
      restoredScrollY,
      historyIndexAfterEsc2,
    }));
  }
})();
"""


def _run_frontend_godel(tmp_path: Path, mode: str) -> dict[str, object]:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")
    app_js = materialized_app_js_path()
    harness = tmp_path / f"godel_{mode}.js"
    harness.write_text(_GODEL_FRONTEND_HARNESS, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness), str(app_js), mode],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    return json.loads(proc.stdout.strip())


def test_godel_frontend_desktop_jump_chip_survives_drawer_close(tmp_path: Path) -> None:
    """GÖDEL Probe 5: Closing desktop drawer after jump-chip navigation must NOT rewind history."""
    res = _run_frontend_godel(tmp_path, "desktop_history")
    assert res["hashAfterJump"] == "#boss/TKT-0081"
    assert res["bossActiveAfterJump"] is True
    assert res["hashAfterClose"] == "#boss/TKT-0081", (
        f"Closing desktop Uber Agent drawer rewound URL hash to {res['hashAfterClose']!r}"
    )
    assert res["bossActiveAfterClose"] is True, (
        "Closing desktop Uber Agent drawer reverted active tab away from Boss!"
    )


def test_godel_frontend_unicode_screenshot_filename_upload_bytestring_safety(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 6: macOS/Unicode screenshot filenames must not crash fetch() Headers."""
    res = _run_frontend_godel(tmp_path, "unicode_upload")
    assert res["errorText"] == "", f"Unicode upload failed with error: {res['errorText']!r}"
    assert res["uploadFetchCount"] == 1
    assert res["attachedCount"] == 1


def test_godel_frontend_live_elapsed_tick_preserves_partial_reply_dom_node(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 7: 1s elapsed timer tick must update trace label without rebuilding reply DOM."""
    res = _run_frontend_godel(tmp_path, "live_dom_preserve")
    assert res["labelBefore"] != res["labelAfter"]
    assert res["sameLiveTurnNode"] is True
    assert res["sameAssistantBodyNode"] is True, (
        "1s elapsed tick destroyed and rebuilt .uber-assistant-body, wiping user text selection!"
    )


def test_godel_frontend_mobile_swipe_text_node_inside_wide_pre_and_xss_safety(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 8: Text-node touch inside wide <pre> must not dismiss drawer; zero XSS sinks."""
    res = _run_frontend_godel(tmp_path, "mobile_text_swipe_and_xss")
    assert res["innerHtmlSets"] == 0
    assert res["scriptNodes"] == 0
    assert res["imgNodes"] == 0
    assert all(not str(href).lower().startswith("javascript:") for href in res["anchorHrefs"])
    assert res["stayedOpenOnTextNodePreSwipe"] is True, (
        "Touch starting on a Text node inside wide <pre><code> dismissed the mobile drawer!"
    )


def _pid_is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def test_godel_orphan_grandchild_process_group_killed_on_stop_and_timeout(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 9 (Cycle 2): SIGTERM-ignoring grandchild dies on both stop_turn and timeout."""
    grandchild_script = tmp_path / "stubborn_grandchild.py"
    grandchild_script.write_text(
        "import os, pathlib, signal, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()), encoding='utf-8')\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )

    def _make_fake_agy(case_dir: Path) -> tuple[Path, Path]:
        case_dir.mkdir(parents=True, exist_ok=True)
        pid_file = case_dir / "grandchild.pid"
        fake_agy = case_dir / "spawn-grandchild-agy.py"
        fake_agy.write_text(
            "#!/usr/bin/env python3\n"
            "import json, signal, subprocess, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            f"subprocess.Popen([sys.executable, {str(grandchild_script)!r}, {str(pid_file)!r}])\n"
            "print(json.dumps({'type': 'init', 'conversation_id': 'pg-kill'}), flush=True)\n"
            "print(json.dumps({'type': 'agent_response', 'text_delta': 'Part'}), flush=True)\n"
            "time.sleep(60)\n",
            encoding="utf-8",
        )
        fake_agy.chmod(0o755)
        return fake_agy, pid_file

    async def _run() -> None:
        # Case A: stop_turn() kills entire process group including SIGTERM-ignoring grandchild
        stop_agy, stop_pid_file = _make_fake_agy(tmp_path / "stop_case")
        mgr_stop = UberAgentManager(
            make_settings(
                tmp_path / "stop_case",
                uber_agent_chat_file=tmp_path / "stop_case" / "uber-agent-chat.json",
                agy_bin=str(stop_agy),
            ),
            turn_timeout_seconds=10.0,
        )
        await mgr_stop.start_turn(UberAgentMessageRequest(message="Spawn and stop"))
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not stop_pid_file.exists():
            await asyncio.sleep(0.02)
        assert stop_pid_file.exists(), "Grandchild process did not start in time"
        stop_gc_pid = int(stop_pid_file.read_text(encoding="utf-8").strip())
        assert _pid_is_alive(stop_gc_pid)

        stopped_state = await mgr_stop.stop_turn()
        assert stopped_state.status == "idle"
        assert stopped_state.messages[-1].interrupted is True
        # Give OS brief moment to reap SIGKILLed grandchild
        kill_deadline = time.monotonic() + 2.0
        while time.monotonic() < kill_deadline and _pid_is_alive(stop_gc_pid):
            await asyncio.sleep(0.05)
        assert not _pid_is_alive(stop_gc_pid), f"Orphan grandchild PID {stop_gc_pid} survived stop!"

        # Case B: turn timeout kills entire process group including SIGTERM-ignoring grandchild
        to_agy, to_pid_file = _make_fake_agy(tmp_path / "timeout_case")
        mgr_to = UberAgentManager(
            make_settings(
                tmp_path / "timeout_case",
                uber_agent_chat_file=tmp_path / "timeout_case" / "uber-agent-chat.json",
                agy_bin=str(to_agy),
            ),
            turn_timeout_seconds=0.4,
        )
        await mgr_to.start_turn(UberAgentMessageRequest(message="Spawn and timeout"))
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not to_pid_file.exists():
            await asyncio.sleep(0.02)
        assert to_pid_file.exists(), "Timeout grandchild process did not start in time"
        to_gc_pid = int(to_pid_file.read_text(encoding="utf-8").strip())

        wait_deadline = time.monotonic() + 5.0
        while time.monotonic() < wait_deadline and mgr_to.get_state().status == "running":
            await asyncio.sleep(0.05)
        final_to = mgr_to.get_state()
        assert final_to.status == "error"
        assert final_to.error is not None and "timed out" in final_to.error.lower()

        kill_deadline = time.monotonic() + 2.0
        while time.monotonic() < kill_deadline and _pid_is_alive(to_gc_pid):
            await asyncio.sleep(0.05)
        assert not _pid_is_alive(to_gc_pid), f"Orphan grandchild PID {to_gc_pid} survived timeout!"

    asyncio.run(_run())


def test_godel_heavy_stderr_nonzero_exit_and_extract_error_edge_cases(tmp_path: Path) -> None:
    """GÖDEL Probe 10 (Cycle 2): Heavy stderr + non-zero exit drains cleanly; ANSI/empty errors."""
    fake_agy = tmp_path / "stderr-fail-agy.py"
    fake_agy.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "sys.stderr.write('noise ' * 60000 + '\\n')\n"
        "sys.stderr.write('FATAL_TAIL_ERROR_888\\n' * 1000)\n"
        "sys.stderr.flush()\n"
        "sys.exit(2)\n",
        encoding="utf-8",
    )
    fake_agy.chmod(0o755)
    mgr = UberAgentManager(
        make_settings(
            tmp_path / "stderr_fail",
            uber_agent_chat_file=tmp_path / "stderr_fail" / "uber-agent-chat.json",
            agy_bin=str(fake_agy),
        ),
        turn_timeout_seconds=4.0,
    )

    async def _run_stderr_fail() -> None:
        await mgr.start_turn(UberAgentMessageRequest(message="Trigger heavy stderr crash"))
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and mgr.get_state().status == "running":
            await asyncio.sleep(0.02)
        st = mgr.get_state()
        assert st.status == "error"
        assert st.error is not None
        assert "status 2" in st.error
        assert "FATAL_TAIL_ERROR_888" in st.error

    asyncio.run(_run_stderr_fail())

    # Edge cases for _extract_error_text via stream events: ANSI-only, empty dict, nested dict
    cases = [
        ({"type": "result", "status": "error", "error": "\x1b[31m   \x1b[0m"}, "returned an error"),
        ({"type": "result", "is_error": True, "error": {}}, "returned an error"),
        (
            {"type": "error", "error": {"error": {"detail": "\x1b[33mNested quota hit\x1b[0m"}}},
            "Nested quota hit",
        ),
    ]
    for idx, (event_payload, expected_substr) in enumerate(cases):

        async def _err_runner(
            argv: list[str],
            stop_event: asyncio.Event,
            payload: dict[str, object] = event_payload,
        ) -> AsyncIterator[str]:
            yield json.dumps(payload)

        case_mgr = UberAgentManager(
            make_settings(
                tmp_path / f"err_edge_{idx}",
                uber_agent_chat_file=tmp_path / f"err_edge_{idx}" / "uber-agent-chat.json",
            ),
            runner=_err_runner,
        )

        async def _run_case(
            m: UberAgentManager = case_mgr,
            exp: str = expected_substr,
            case_idx: int = idx,
        ) -> None:
            await m.start_turn(UberAgentMessageRequest(message=f"Case {case_idx}"))
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and m.get_state().status == "running":
                await asyncio.sleep(0.01)
            st = m.get_state()
            assert st.status == "error"
            assert st.error is not None
            assert "\x1b" not in st.error
            assert st.error != "None"
            assert exp in st.error

        asyncio.run(_run_case())


def test_godel_frontend_live_step_expansion_and_partial_reply_stability(tmp_path: Path) -> None:
    """GÖDEL Probe 11 (Cycle 2): Live 0->1->2 step transitions preserve expansion & reply DOM."""
    res = _run_frontend_godel(tmp_path, "live_step_transitions")
    assert res["expandedWithZeroSteps"] == "false"
    assert res["staticAfterStep1"] is False
    assert res["expandedAfterClick"] == "true"
    assert res["stepsVisibleAfterClick"] is True
    assert res["sameBodyAcrossStep2"] is True, (
        "Arriving tool step rebuilt .uber-assistant-body even when partial_reply was unchanged!"
    )
    assert res["stepItemsCount"] == 2
    assert res["stillExpandedAfterStep2"] is True
    assert "streamed delta" in str(res["bodyTextAfterDelta"])


def test_godel_frontend_mobile_jump_history_hygiene_and_weird_upload_headers(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 12 (Cycle 2): Mobile jump history, layered Escape, lone-surrogate & CRLF type."""
    mob = _run_frontend_godel(tmp_path, "mobile_jump_and_back")
    assert mob["closedOnMobileJump"] is True
    assert mob["hashAfterJump"] == "#boss/TKT-0081"
    assert mob["stateHasFlagAfterJump"] is False
    assert mob["historyDepthAfterJump"] == 2
    assert mob["hashAfterBack"] == "#overview"
    assert mob["stillClosedAfterBack"] is True

    desk = _run_frontend_godel(tmp_path, "desktop_close_restore")
    assert desk["weirdUploadError"] == ""
    assert desk["weirdUploadCount"] == 1
    assert desk["lightboxOpenAfterThumb"] is True
    assert desk["lightboxClosedAfterEsc1"] is True
    assert desk["drawerOpenAfterEsc1"] is True
    assert desk["drawerClosedAfterEsc2"] is True
    assert desk["restoredScrollY"] == 240
    assert desk["historyIndexAfterEsc2"] == 0

    # Backend also decodes malformed percent sequences and encoded backslash traversal safely
    app = create_app(
        make_settings(
            tmp_path / "weird_name_api",
            uber_agent_chat_file=tmp_path / "weird_name_api" / "uber-agent-chat.json",
        )
    )
    with TestClient(app) as client:
        r_weird = client.post(
            "/api/uber-agent/upload",
            content=PNG_BYTES,
            headers={
                "Content-Type": "image/png",
                "X-Upload-Filename": "..%5c..%5cchart%20100%25%ZZ.png",
            },
        )
        assert r_weird.status_code == 201
        assert r_weird.json()["original_name"] == "chart 100%%ZZ.png"
