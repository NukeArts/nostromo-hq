"""QA GÖDEL adversarial regression tests for TKT-0107 (Ticket Effort & Nightly Advisor)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.ticket_estimator import (
    MAX_CREW_STATE_BYTES,
    MAX_ESTIMATE_MINUTES,
    MIN_ESTIMATE_MINUTES,
    estimate_ticket,
    load_telemetry_baseline,
)
from nostromo_hq.collectors.tickets import create_ticket
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketDetailProxy, TicketEstimate, TicketSummary

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"


def _make_settings(tmp_path: Path) -> DashboardSettings:
    ws = tmp_path / "workspace"
    ws.mkdir(exist_ok=True)
    crew_state_dir = tmp_path / "crew-state"
    crew_state_dir.mkdir(exist_ok=True)
    return DashboardSettings(
        workspace_dir=ws,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=crew_state_dir,
        metrics_history_db=tmp_path / "metrics.db",
        metrics_sample_interval_sec=0.0,
    )


def _ticket_dict(
    ticket_id: int = 1,
    *,
    project: str = "nostromo-hq",
    ticket_type: str = "task",
    title: str = "Sample task",
    description: str = "",
    status: str = "open",
    overnight: bool = False,
    branch: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": ticket_id,
        "ticket_key": f"TKT-{ticket_id:04d}",
        "project": project,
        "type": ticket_type,
        "title": title,
        "description": description,
        "status": status,
        "priority": 0,
        "overnight": overnight,
        "branch": branch,
        "commit_hash": None,
        "created_at": "2026-12-13T10:00:00Z",
        "updated_at": "2026-12-13T10:05:00Z",
    }
    if extra:
        data.update(extra)
    return data


def _find_node_binary() -> str:
    direct = shutil.which("node")
    if direct:
        return direct
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in sorted(
            cache_root.glob("archive-v0/*/lib/python*/site-packages/playwright/driver/node")
        ):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    raise AssertionError("Node.js runtime not found for GÖDEL JS verification")


def _parse_css_tokens(css_text: str, selector: str) -> dict[str, str]:
    pattern = re.compile(rf"{re.escape(selector)}\s*\{{([^}}]+)\}}", re.MULTILINE)
    match = pattern.search(css_text)
    assert match is not None, f"Could not locate {selector} block in CSS"
    tokens: dict[str, str] = {}
    for name, value in re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", match.group(1)):
        tokens[name.strip()] = value.strip()
    return tokens


def _srgb(hex_pair: str) -> float:
    val = int(hex_pair, 16) / 255.0
    return val / 12.92 if val <= 0.03928 else ((val + 0.055) / 1.055) ** 2.4


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    fg = fg_hex.lstrip("#")
    bg = bg_hex.lstrip("#")
    l1 = 0.2126 * _srgb(fg[0:2]) + 0.7152 * _srgb(fg[2:4]) + 0.0722 * _srgb(fg[4:6])
    l2 = 0.2126 * _srgb(bg[0:2]) + 0.7152 * _srgb(bg[2:4]) + 0.0722 * _srgb(bg[4:6])
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def test_godel_probe_1_route_precedence_and_status_lifecycle_transitions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 1: /api/tickets/estimates precedence plus open<->done and create transitions."""
    settings = _make_settings(tmp_path)
    ticket_state = {
        "open_tkt": _ticket_dict(
            1,
            ticket_type="refactor",
            title="Refactor internal batch collector",
            description="- Split monolith\n- Clean up internal scripts\n- Add unit tests",
            status="open",
        ),
        "blocked_tkt": _ticket_dict(
            2,
            ticket_type="bug",
            title="Fix tooltip clipping on Boss card hover",
            status="blocked",
        ),
        "done_tkt": _ticket_dict(3, ticket_type="task", title="Shipped item", status="done"),
    }
    upstream_urls: list[str] = []

    def fake_request_json(
        url: str,
        *,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        timeout: float = 4.5,
    ) -> dict[str, Any]:
        upstream_urls.append(f"{method} {url}")
        if method == "GET" and url.endswith("/api/tickets"):
            return {
                "tickets": list(ticket_state.values()),
                "total": len(ticket_state),
                "projects": ["nostromo-hq"],
            }
        if method == "POST" and url.endswith("/api/tickets"):
            assert body is not None
            return _ticket_dict(
                4,
                project=str(body["project"]),
                ticket_type=str(body["type"]),
                title=str(body["title"]),
                description=str(body["description"]),
                status="open",
            )
        if method == "PATCH" and url.endswith("/api/tickets/TKT-0001"):
            assert body is not None
            return {**ticket_state["open_tkt"], "status": body["status"], "context": []}
        if method == "PATCH" and url.endswith("/api/tickets/TKT-0003"):
            assert body is not None
            return {**ticket_state["done_tkt"], "status": body["status"], "context": []}
        if method == "GET" and url.endswith("/api/tickets/TKT-0002"):
            return {**ticket_state["blocked_tkt"], "context": []}
        raise AssertionError(f"Unexpected upstream call: {method} {url}")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fake_request_json)

    app = create_app(settings=settings)
    with TestClient(app) as client:
        # /api/tickets/estimates must NEVER proxy /api/tickets/estimates upstream as a ticket_id
        resp = client.get("/api/tickets/estimates")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert set(body["estimates"].keys()) == {"TKT-0001", "TKT-0002"}
        assert not any(u.endswith("/api/tickets/estimates") for u in upstream_urls)

        # Open -> Done strips estimate cleanly
        closed = client.patch("/api/tickets/TKT-0001/status", json={"status": "done"})
        assert closed.status_code == 200
        assert closed.json()["estimate"] is None

        # Done -> Open (reopen) attaches a fresh estimate immediately
        reopened = client.patch("/api/tickets/TKT-0003/status", json={"status": "open"})
        assert reopened.status_code == 200
        assert reopened.json()["estimate"] is not None
        assert reopened.json()["estimate"]["est_minutes_min"] >= 1

        # create_ticket() attaches a fresh estimate on creation
        created = create_ticket(
            settings,
            project="nostromo-hq",
            ticket_type="bug",
            title="Fix dark mode modal hover flicker",
            description="Button hover shifts layout in dark mode.",
        )
        assert created.estimate is not None
        assert created.estimate.human_benefit == "high"
        assert created.estimate.recommend_overnight is False


def test_godel_probe_2_hostile_crew_state_symlinks_nan_tz_and_oversized_files(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: Broken symlinks, dirs named *.json, NaN/Inf, >512KB, and mixed TZ."""
    settings = _make_settings(tmp_path)

    # 1. Broken symlink ending in .json
    (settings.crew_state_dir / "broken.json").symlink_to(tmp_path / "does-not-exist.json")

    # 2. Subdirectory masquerading as a .json file
    (settings.crew_state_dir / "subdir.json").mkdir()

    # 3. Oversized file (> MAX_CREW_STATE_BYTES)
    oversized_payload = json.dumps(
        {
            "project": "nostromo-hq",
            "status": "succeeded",
            "total_duration_sec": 1200,
            "padding": "x" * (MAX_CREW_STATE_BYTES + 1024),
        }
    )
    (settings.crew_state_dir / "oversized.json").write_text(oversized_payload, encoding="utf-8")

    # 4. Non-standard JSON NaN / Infinity / -Infinity and negative timestamp delta
    (settings.crew_state_dir / "nan.json").write_text(
        '{"project":"nostromo-hq","status":"succeeded","total_duration_sec":NaN}',
        encoding="utf-8",
    )
    (settings.crew_state_dir / "inf.json").write_text(
        '{"project":"nostromo-hq","status":"succeeded","total_duration_sec":Infinity}',
        encoding="utf-8",
    )
    (settings.crew_state_dir / "reversed_ts.json").write_text(
        json.dumps(
            {
                "project": "nostromo-hq",
                "status": "succeeded",
                "started_at": "2026-12-13T12:00:00Z",
                "finished_at": "2026-12-13T11:30:00Z",
            }
        ),
        encoding="utf-8",
    )

    # 5. Valid mixed naive/aware timestamp pair (30 min apart) must parse without TypeError
    (settings.crew_state_dir / "mixed_tz_valid.json").write_text(
        json.dumps(
            {
                "project": "nostromo-hq",
                "status": "SUCCEEDED",
                "branch": "fix/TKT-0099-tz",
                "started_at": "2026-12-13T10:00:00",
                "finished_at": "2026-12-13T12:30:00+02:00",
            }
        ),
        encoding="utf-8",
    )

    # 6. Extreme runs.jsonl: 100% failure rate + 50 dev cycles + non-string fields
    lines = [
        json.dumps(
            {
                "project": "nostromo-hq",
                "role": "dev",
                "status": "FAIL",
                "notes": "TKT-0001 cycle",
            }
        )
        for _ in range(50)
    ]
    lines.append(json.dumps({"project": "nostromo-hq", "role": None, "status": 500, "notes": []}))
    settings.telemetry_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    baseline = load_telemetry_baseline(settings)
    # Only mixed_tz_valid.json (30.0 min) should survive duration filtering
    assert baseline.total_duration_samples == 1
    assert baseline.by_project_type[("nostromo-hq", "bug")] == [pytest.approx(30.0)]

    # Huge unicode/emoji description must execute fast (no ReDoS) and stay clamped in [1, 240]
    huge_ticket = TicketSummary.model_validate(
        _ticket_dict(
            99,
            project="nostromo-hq",
            ticket_type="refactor",
            title="🚀 テスト " + ("refactor " * 50),
            description=("— " + ("a" * 500) + "\n") * 80,
        )
    )
    t0 = time.monotonic()
    est = estimate_ticket(huge_ticket, baseline=baseline)
    elapsed = time.monotonic() - t0
    assert elapsed < 0.5, f"Estimator took too long on huge input ({elapsed:.2f}s)"
    assert (
        MIN_ESTIMATE_MINUTES <= est.est_minutes_min <= est.est_minutes_max <= MAX_ESTIMATE_MINUTES
    )


def test_godel_probe_3_foreign_schema_scalars_and_inverted_bounds() -> None:
    """GÖDEL Probe 3: Hostile upstream estimate shapes and inverted bounds degrade safely."""
    for hostile_estimate in (None, "30m", 42, ["high"], {"effort": "XL"}, {"complexity": "bogus"}):
        raw = _ticket_dict(
            10,
            extra={
                "estimate": hostile_estimate,
                "tkt_0106_story_points": 8,
                "unknown_upstream_flag": True,
            },
        )
        summary = TicketSummary.model_validate(raw)
        assert summary.estimate is None

        detail = TicketDetailProxy.model_validate({**raw, "context": []})
        assert detail.estimate is None

    # Inverted bounds on direct TicketEstimate validation clamp est_minutes_max >= est_minutes_min
    clamped = TicketEstimate.model_validate(
        {
            "complexity": "medium",
            "est_minutes_min": 45,
            "est_minutes_max": 12,
            "est_label": "~45m",
            "human_benefit": "medium",
            "recommend_overnight": False,
            "recommendation_label": "Daytime",
            "recommendation_reason": "Clamped.",
            "calibration_source": "default",
            "sample_count": 0,
            "extra_ignored_field": "ok",
        }
    )
    assert clamped.est_minutes_min == 45
    assert clamped.est_minutes_max == 45


def test_godel_probe_4_frontend_error_recovery_ticket_switch_running_and_xss(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: Error recovery, mid-flight ticket switch, running suppression, & XSS."""
    app = create_app(settings=_make_settings(tmp_path))
    with TestClient(app) as client:
        bundled_js = client.get("/static/app.js").text

    probe_js = r"""
const __results = {};
(async () => {
  const xssReason = '<img src=x onerror="window.__xss=1"> Internal refactor';
  const nightlyEst = {
    complexity: "high",
    est_minutes_min: 35,
    est_minutes_max: 45,
    est_label: "~40m",
    human_benefit: "low",
    recommend_overnight: true,
    recommendation_label: "Overnight",
    recommendation_reason: xssReason,
    calibration_source: "telemetry",
    sample_count: 4,
  };
  const t1 = {
    id: 1, ticket_key: "TKT-0201", project: "nostromo-hq", type: "refactor",
    title: "Refactor pipeline", description: "Split monolith.", status: "open",
    priority: 0, overnight: false, branch: null, commit_hash: null,
    created_at: "2026-12-13T00:00:00Z", updated_at: "2026-12-13T00:00:00Z",
    estimate: nightlyEst, context: [],
  };
  const t2 = {
    id: 2, ticket_key: "TKT-0202", project: "nostromo-hq", type: "bug",
    title: "UI bug", description: "Tooltip clip.", status: "open",
    priority: 0, overnight: false, branch: null, commit_hash: null,
    created_at: "2026-12-13T00:00:00Z", updated_at: "2026-12-13T00:00:00Z",
    estimate: {
      complexity: "low", est_minutes_min: 10, est_minutes_max: 16, est_label: "~13m",
      human_benefit: "high", recommend_overnight: false, recommendation_label: "Daytime",
      recommendation_reason: "High UI value.", calibration_source: "default", sample_count: 0,
    },
    context: [],
  };
  const tBadEst = {
    ...t2, id: 3, ticket_key: "TKT-0203",
    estimate: { est_minutes_min: 50, est_minutes_max: 10, est_label: "" },
  };

  const findByClass = (root, cls) => {
    const out = [];
    const walk = (n) => {
      if (!n) return;
      if (n.classList && n.classList.contains(cls)) out.push(n);
      for (const c of (n.children || [])) walk(c);
    };
    walk(root);
    return out;
  };

  // (a) Invalid inverted estimate with empty label is safely ignored
  __results.badEstNormalized = normalizeTicketEstimate(tBadEst.estimate);

  // (b) Active running crew suppresses Nightly? pill hint AND detail Move CTA
  state.latestCrew = {
    runs: [
      {
        ticket_id: 1, ticket_key: "TKT-0201", project: "nostromo-hq",
        status: "running", role: "dev",
      },
    ],
  };
  state.latestTickets = {
    status: "ok", total: 2, by_status: { open: 2 },
    projects: ["nostromo-hq"], tickets: [t1, t2],
  };
  renderBossTicketList(state.latestTickets);
  const runningPill = findByClass(els.bossTicketList.children[0], "boss-ticket-estimate-pill")[0];
  __results.runningCardPillText = runningPill ? runningPill.textContent : null;
  __results.runningCardPillNightlyClass = Boolean(
    runningPill && runningPill.classList.contains("is-nightly-rec")
  );
  state.selectedBossTicketId = t1.id;
  state.selectedBossTicketDetail = t1;
  renderBossTicketDetail(t1);
  const advisor = document.getElementById("boss-effort-advisor");
  __results.runningDetailMoveBtnPresent = Boolean(
    findByClass(advisor, "boss-effort-advisor-btn")[0]
  );
  // Reason rendered strictly as textContent (zero XSS)
  const reasonNode = findByClass(advisor, "boss-effort-advisor-reason")[0];
  __results.reasonLiteral = reasonNode ? reasonNode.textContent : null;
  __results.xssExecuted = Boolean(window.__xss);

  // Clear running crew for CTA probes
  state.latestCrew = { runs: [] };
  renderBossTicketDetail(t1);

  // (c) HTTP 500 failure on Move to Overnight surfaces error & unsticks button
  globalThis.fetch = () => Promise.resolve({
    ok: false,
    status: 500,
    json: async () => ({ detail: "Upstream tickets DB locked" }),
  });
  const btnBeforeFail = findByClass(advisor, "boss-effort-advisor-btn")[0];
  btnBeforeFail.dispatchClick();
  await new Promise((r) => setTimeout(r, 20));
  const btnAfterFail = findByClass(advisor, "boss-effort-advisor-btn")[0];
  __results.afterFailErrorText = els.bossDialogueError.textContent;
  __results.afterFailBtnDisabled = Boolean(btnAfterFail && btnAfterFail.disabled);
  __results.afterFailBtnText = btnAfterFail ? btnAfterFail.textContent : null;
  __results.afterFailLockCleared = !state.bossOvernightTicketIds.has("1");

  // (d) Mid-flight ticket switch + null-estimate response does NOT corrupt Ticket 2
  let resolveT1 = null;
  let postCount = 0;
  globalThis.fetch = (url) => {
    const s = String(url);
    if (s.endsWith("/overnight")) {
      postCount += 1;
      return new Promise((resolve) => {
        resolveT1 = () => resolve({
          ok: true,
          status: 200,
          // Simulate upstream response omitting estimate (null-safe hydration test)
          json: async () => ({ ...t1, overnight: true, estimate: null }),
        });
      });
    }
    return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
  };

  // Click Move to Overnight on T1, then immediately click top Overnight button (interleaved lock!)
  btnAfterFail.dispatchClick();
  els.bossOvernightTicketBtn.dispatchClick();
  __results.interleavedPostCount = postCount;

  // Switch selection to T2 while T1 is still in flight
  state.selectedBossTicketId = t2.id;
  state.selectedBossTicketDetail = t2;
  renderBossTicketDetail(t2);
  resolveT1();
  await new Promise((r) => setTimeout(r, 20));
  __results.selectedAfterSwitch = state.selectedBossTicketDetail.ticket_key;
  __results.t1LockReleasedAfterSwitch = !state.bossOvernightTicketIds.has("1");

  // (e) Null-safe estimate preservation when /overnight returns estimate: null on active ticket
  state.selectedBossTicketId = t1.id;
  state.selectedBossTicketDetail = { ...t1, overnight: false };
  renderBossTicketDetail(state.selectedBossTicketDetail);
  const btnNullResp = findByClass(advisor, "boss-effort-advisor-btn")[0];
  btnNullResp.dispatchClick();
  resolveT1();
  await new Promise((r) => setTimeout(r, 20));
  __results.preservedEstimateAfterNullOvernightResp = Boolean(
    state.selectedBossTicketDetail && state.selectedBossTicketDetail.estimate
  );
  __results.advisorStillVisibleAfterNullResp = !advisor.classList.contains("hidden");

  console.log(JSON.stringify(__results));
})().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""
    closing_idx = bundled_js.rfind("})();")
    assert closing_idx != -1
    instrumented_js = bundled_js[:closing_idx] + "\n" + probe_js + "\n})();\n"

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(0, "utf8");
function makeNode(tag, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1, tagName: String(tag || "div").toUpperCase(), id, type: "", value: "",
    disabled: false, hidden: false, checked: false, open: false,
    scrollTop: 0, scrollLeft: 0, scrollHeight: 100, clientHeight: 100,
    dataset: {}, style: {}, children: [], parentNode: null, parentElement: null, _text: "",
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const tok of String(v || "").split(/\s+/).filter(Boolean)) classes.add(tok);
    },
    classList: {
      add(...xs) { for (const x of xs) if (x) classes.add(x); },
      remove(...xs) { for (const x of xs) classes.delete(x); },
      toggle(x, force) {
        if (force === undefined) {
          if (classes.has(x)) { classes.delete(x); return false; }
          classes.add(x); return true;
        }
        if (force) classes.add(x); else classes.delete(x);
        return Boolean(force);
      },
      contains(x) { return classes.has(x); },
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join(" ");
    },
    set textContent(v) { this.children = []; this._text = String(v ?? ""); },
    get firstChild() { return this.children[0] || null; },
    appendChild(child) {
      if (!child) return child;
      if (child.__isFrag) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      child.parentNode = this; child.parentElement = this;
      this.children.push(child); return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) this.children.splice(idx, 1);
      return child;
    },
    replaceChildren(...nodes) {
      this.children = []; this._text = "";
      for (const n of nodes) if (n) this.appendChild(n);
    },
    setAttribute(k, v) { attrs.set(k, String(v)); if (k === "id") this.id = String(v); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    dispatchClick() {
      for (const fn of (listeners.get("click") || [])) {
        fn({ preventDefault() {}, stopPropagation() {}, target: this, currentTarget: this });
      }
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
    getBoundingClientRect() {
      return { top: 0, left: 0, right: 100, bottom: 20, width: 100, height: 20 };
    },
  };
}
const byId = new Map();
const doc = {
  body: makeNode("body"), documentElement: makeNode("html"),
  getElementById(id) {
    if (!byId.has(id)) byId.set(id, makeNode(id.includes("btn") ? "button" : "div", id));
    return byId.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createTextNode(text) {
    const n = makeNode("#text"); n.nodeType = 3; n._text = String(text ?? ""); return n;
  },
  createDocumentFragment() {
    return { __isFrag: true, children: [], appendChild(c) { this.children.push(c); return c; } };
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const win = {
  document: doc,
  location: {
    hash: "#boss", origin: "http://127.0.0.1:8080", hostname: "127.0.0.1", protocol: "http:",
  },
  history: { replaceState() {}, pushState() {}, state: null },
  innerWidth: 390, innerHeight: 844,
  addEventListener() {},
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  localStorage: { getItem() { return null; }, setItem() {} },
  fetch: () => Promise.resolve({ ok: false, status: 503, json: async () => ({}) }),
  setTimeout, clearTimeout, setInterval: () => 0, clearInterval() {},
  requestAnimationFrame: (fn) => setTimeout(fn, 0),
};
const ctx = vm.createContext({
  window: win, document: doc, localStorage: win.localStorage,
  navigator: { userAgent: "node-vm" }, Element: Object, HTMLElement: Object, Node: Object,
  console, setTimeout, clearTimeout, setInterval: win.setInterval, clearInterval: win.clearInterval,
  requestAnimationFrame: win.requestAnimationFrame, URLSearchParams, fetch: win.fetch, process,
});
ctx.globalThis = ctx;
vm.runInContext(code, ctx, { timeout: 5000 });
"""
    proc = subprocess.run(
        [_find_node_binary(), "-e", harness],
        input=instrumented_js,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    data = json.loads([line for line in proc.stdout.splitlines() if line.strip()][-1])

    assert data["badEstNormalized"] is None
    assert data["runningCardPillText"] == "~40m"
    assert data["runningCardPillNightlyClass"] is False
    assert data["runningDetailMoveBtnPresent"] is False
    assert data["reasonLiteral"] == '<img src=x onerror="window.__xss=1"> Internal refactor'
    assert data["xssExecuted"] is False
    assert "Upstream tickets DB locked" in data["afterFailErrorText"]
    assert data["afterFailBtnDisabled"] is False
    assert data["afterFailBtnText"] == "Move to Overnight"
    assert data["afterFailLockCleared"] is True
    assert data["interleavedPostCount"] == 1
    assert data["selectedAfterSwitch"] == "TKT-0202"
    assert data["t1LockReleasedAfterSwitch"] is True
    assert data["preservedEstimateAfterNullOvernightResp"] is True
    assert data["advisorStillVisibleAfterNullResp"] is True


def test_godel_probe_5_dual_theme_wcag_aa_zero_hover_cls_tooltip_and_mobile_390px() -> None:
    """GÖDEL Probe 5: WCAG AA contrast (Dark & Light), 0px hover CLS, unclipped tooltip, 390px."""
    tokens_css = (STATIC_DIR / "css" / "tokens-and-header.css").read_text(encoding="utf-8")
    tooltip_css = (STATIC_DIR / "css" / "pipeline-and-workflow-graph.css").read_text(
        encoding="utf-8"
    )
    est_css = (STATIC_DIR / "css" / "ticket-estimator.css").read_text(encoding="utf-8")

    light_tokens = _parse_css_tokens(tokens_css, 'html[data-theme="light"]')
    dark_tokens = _parse_css_tokens(tokens_css, ":root")

    # All 12 foreground/background pairings in ticket-estimator.css must meet WCAG AA >= 4.5:1
    pairs = (
        ("--text-secondary", "--bg-input"),
        ("--warn-text", "--warn-bg"),
        ("--text-primary", "--bg-input"),
        ("--text-muted", "--bg-card"),
        ("--text-primary", "--bg-card"),
        ("--warn-text", "--bg-card"),
        ("--ok-text", "--ok-bg"),
        ("--neutral-text", "--neutral-bg"),
        ("--text-muted", "--bg-input"),
        ("--info-text", "--info-bg"),
    )
    for theme_name, token_map in (("light", light_tokens), ("dark", dark_tokens)):
        for fg_var, bg_var in pairs:
            ratio = _contrast_ratio(token_map[fg_var], token_map[bg_var])
            assert ratio >= 4.5, (
                f"WCAG AA contrast failure in {theme_name}: {fg_var} on {bg_var} = {ratio:.2f}:1"
            )

    # Zero hover layout shift: no :hover geometry mutations in ticket-estimator.css
    assert ":hover" not in est_css

    # Unclipped tooltip invariant on .nostromo-tooltip
    tip_block = re.search(r"\.nostromo-tooltip\s*\{([^}]+)\}", tooltip_css)
    assert tip_block is not None
    assert "line-clamp" not in tip_block.group(1)
    assert "white-space: pre-line;" in tip_block.group(1)
    assert "overflow-wrap: anywhere;" in tip_block.group(1)

    # Mobile 390x844 stacking & overflow containment
    mobile_block = re.search(r"@media\s*\(max-width:\s*720px\)\s*\{([\s\S]+)\}\s*$", est_css)
    assert mobile_block is not None
    mobile_rules = mobile_block.group(1)
    assert "flex-direction: column;" in mobile_rules
    assert "align-items: stretch;" in mobile_rules
    assert "width: 100%;" in mobile_rules
    assert "min-height: 36px;" in mobile_rules
    assert "max-width: 100%;" in est_css
    assert "min-width: 0;" in est_css
    assert "overflow-wrap: anywhere;" in est_css
