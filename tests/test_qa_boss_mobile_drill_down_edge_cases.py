"""QA GÖDEL Check adversarial regression tests for TKT-0027 (Boss mobile drill-down)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
        )
    )
    return TestClient(app)


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime (including Playwright's bundled node)."""
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def _run_node(js_source: str, harness_script: str) -> dict[str, object]:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime required for QA behavioral verification"
    proc = subprocess.run(
        [node_bin, "-e", harness_script],
        input=js_source,
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node QA harness failed (rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    return json.loads(lines[-1]) if lines else {}


_COMPLETE_DOM_PREAMBLE = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

function buildHarness({
  width = 390,
  height = 844,
  useMatchMedia = true,
  simulateLayoutScrollClamp = false,
  initialTickets = null,
  initialRuns = null,
} = {}) {
  let mobileMatches = width <= 767;
  let reducedMotion = false;
  let currentScrollY = 0;
  const scrollToCalls = [];
  const scrollIntoViewCalls = [];
  const focusedElements = [];
  const listenerLog = new Map();

  function createEl(tagName, id = "") {
    const attrs = new Map();
    const classes = new Set();
    const listeners = new Map();
    const node = {
      nodeType: tagName === "#fragment" ? 11 : 1,
      tagName: tagName.toUpperCase(),
      id,
      value: "",
      checked: false,
      disabled: false,
      open: false,
      hidden: false,
      tabIndex: 0,
      type: "",
      scrollTop: 0,
      scrollHeight: 0,
      isContentEditable: false,
      dataset: {},
      style: {},
      children: [],
      parentNode: null,
      parentElement: null,
      _text: "",
      get textContent() {
        if (this.children.length > 0) {
          return this.children.map((c) => c.textContent).join("");
        }
        return this._text;
      },
      set textContent(v) {
        this._text = String(v ?? "");
        this.children = [];
      },
      get className() {
        return Array.from(classes).join(" ");
      },
      set className(v) {
        classes.clear();
        for (const c of String(v || "").split(/\s+/).filter(Boolean)) {
          classes.add(c);
        }
      },
      classList: {
        add(...cs) { cs.forEach((c) => classes.add(c)); },
        remove(...cs) { cs.forEach((c) => classes.delete(c)); },
        toggle(c, force) {
          if (force === undefined) {
            if (classes.has(c)) { classes.delete(c); return false; }
            classes.add(c);
            return true;
          }
          if (force) classes.add(c);
          else classes.delete(c);
          return Boolean(force);
        },
        contains(c) { return classes.has(c); },
      },
      appendChild(child) {
        if (child && child.nodeType === 11) {
          const kids = child.children.splice(0);
          for (const kid of kids) {
            node.appendChild(kid);
          }
          return child;
        }
        if (child && typeof child === "object") {
          child.parentNode = node;
          child.parentElement = node;
          node.children.push(child);
        }
        return child;
      },
      removeChild(child) {
        const idx = node.children.indexOf(child);
        if (idx >= 0) {
          node.children.splice(idx, 1);
          child.parentNode = null;
          child.parentElement = null;
        }
        return child;
      },
      get firstChild() { return node.children[0] || null; },
      setAttribute(k, v) {
        const val = String(v);
        attrs.set(k, val);
        if (k.startsWith("data-")) {
          const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
          node.dataset[camel] = val;
        }
      },
      getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
      removeAttribute(k) { attrs.delete(k); },
      hasAttribute(k) { return attrs.has(k); },
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
        if (id) {
          const key = `${id}:${type}`;
          if (!listenerLog.has(key)) listenerLog.set(key, []);
          listenerLog.get(key).push((new Error().stack || "").split("\n")[2]?.trim() || "");
        }
      },
      getListenerCount(type) {
        return (listeners.get(type) || []).length;
      },
      click() {
        for (const fn of (listeners.get("click") || []).slice()) {
          fn({ type: "click", target: node, currentTarget: node, preventDefault() {} });
        }
      },
      focus(opts) {
        focusedElements.push({ id: node.id, className: node.className, opts: opts || null });
      },
      scrollIntoView(opts) {
        const detailEl = byId.get("boss-dialogue-detail");
        const detailHidden = detailEl ? detailEl.classList.contains("hidden") : true;
        scrollIntoViewCalls.push({ id: node.id, opts: opts || null, detailHidden });
        if (simulateLayoutScrollClamp) {
          currentScrollY = detailHidden ? 0 : 368;
        }
      },
      querySelector(sel) {
        const all = [];
        (function walk(n) {
          for (const c of n.children || []) {
            all.push(c);
            walk(c);
          }
        })(node);
        if (sel === ".boss-ticket-card.is-selected") {
          return (
            all.find(
              (el) =>
                el.classList &&
                el.classList.contains("boss-ticket-card") &&
                el.classList.contains("is-selected")
            ) || null
          );
        }
        if (sel === "button") {
          return all.find((el) => el.tagName === "BUTTON") || null;
        }
        return null;
      },
      closest() { return null; },
      getBoundingClientRect() {
        return { top: 20, left: 10, bottom: 60, right: 200, width: 190, height: 40 };
      },
    };
    return node;
  }

  const byId = new Map();
  function getById(id) {
    if (!byId.has(id)) {
      const tag = id.endsWith("-btn") ? "button" : "div";
      byId.set(id, createEl(tag, id));
    }
    return byId.get(id);
  }

  getById("boss-tickets-panel").setAttribute("data-mobile-view", "list");
  getById("boss-dialogue-detail").classList.add("hidden");
  getById("boss-tickets-notice").classList.add("hidden");
  getById("boss-dialogue-error").classList.add("hidden");
  getById("nostromo-tooltip").classList.add("hidden");

  const tabButtons = ["overview", "boss", "dev", "qa", "ui-grader"].map((tab) => {
    const b = getById(`tab-${tab}`);
    b.dataset.tab = tab;
    return b;
  });

  let ticketsList = initialTickets || [
    {
      id: 1, ticket_key: "TKT-0001", project: "nostromo-hq",
      type: "feature", status: "open", title: "Alpha ticket — mobile check", branch: "feat/t1",
    },
    {
      id: 2, ticket_key: "TKT-0002", project: "nostromo-hq",
      type: "bug", status: "in_progress",
      title: "Beta <script>alert(1)</script> 🚀", branch: "feat/t2",
    },
    {
      id: 3, ticket_key: "TKT-0003", project: "nostromo-hq",
      type: "feature", status: "done", title: "Gamma completed ticket", branch: "feat/t3",
    },
  ];
  let crewRuns = initialRuns || [
    {
      ticket_id: 1, ticket_key: "TKT-0001", project: "nostromo-hq", crew_id: "Crew 1",
      source: "boss_ui", status: "running", pid: 101, current_stage: "DEV-C1",
      current_cycle: 1, max_cycles: 3, active_roles: ["dev"], started_at: "2026-12-10T01:00:00Z",
    },
    {
      ticket_id: 2, ticket_key: "TKT-0002", project: "nostromo-hq", crew_id: "Crew 2",
      source: "autopilot", status: "running", pid: 102, current_stage: "QA-C1",
      current_cycle: 1, max_cycles: 3, active_roles: ["qa"], started_at: "2026-12-10T01:05:00Z",
    },
  ];
  const failTicketIds = new Set();
  const pendingResolvers = [];
  let deferTicketFetch = false;
  let ticketsMeta = { status: "ok", error: null };

  function buildDashboardPayload() {
    const byStatus = { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 };
    for (const t of ticketsList) {
      byStatus[t.status] = (byStatus[t.status] || 0) + 1;
    }
    return {
      generated_at: "2026-12-10T01:10:00Z",
      metrics: { status: "ok", error: null, cpu: {}, memory: {}, disk: {}, load_avg: {} },
      workspaces: { status: "ok", error: null, projects: [] },
      telemetry: {
        status: "ok", error: null, summary: {}, runs: [],
        projects: [], roles: [], statuses: [],
      },
      workloads: {
        status: "ok", error: null, user: "agent",
        counts: { pytest: 0, chromium: 0, podman: 0 }, processes: [],
      },
      agents: { status: "ok", error: null, roles: {} },
      crew: {
        status: "ok", error: null, max_concurrent_crews: 2,
        active_projects: ["nostromo-hq"], runs: crewRuns,
      },
      tickets: {
        status: ticketsMeta.status, error: ticketsMeta.error, total: ticketsList.length,
        by_status: byStatus, tickets: ticketsList,
      },
      git_commit: "abc1234",
      host_uptime_seconds: 1200,
    };
  }

  async function fetchMock(url) {
    const u = String(url);
    if (u.startsWith("/api/dashboard")) {
      return { ok: true, status: 200, async json() { return buildDashboardPayload(); } };
    }
    const m = u.match(/^\/api\/tickets\/(\d+)$/);
    if (m) {
      const tid = Number(m[1]);
      if (deferTicketFetch) {
        await new Promise((resolve) => pendingResolvers.push(resolve));
      }
      if (failTicketIds.has(tid)) {
        return {
          ok: false, status: 503,
          async json() { return { detail: "ticket service down" }; },
        };
      }
      const found = ticketsList.find((t) => t.id === tid) || {
        id: tid, ticket_key: `TKT-000${tid}`, project: "nostromo-hq",
        type: "feature", status: "open", title: `Ticket ${tid}`,
      };
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            ...found,
            description: `Markdown **reasoning** for ${found.ticket_key} with \`code\`.`,
            context: [
              {
                id: tid * 100 + 1,
                role: "boss",
                kind: "comment",
                content: `Boss note for **${found.ticket_key}**`,
                created_at: "2026-12-10T01:01:00Z",
              },
              {
                id: tid * 100 + 2,
                role: "system",
                kind: "status_change",
                content: "in_progress",
                created_at: "2026-12-10T01:02:00Z",
              },
            ],
          };
        },
      };
    }
    return { ok: false, status: 404, async json() { return { detail: "not found" }; } };
  }

  const winObj = {
    get scrollY() { return currentScrollY; },
    innerWidth: width,
    innerHeight: height,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    scrollTo(opts) {
      scrollToCalls.push(opts);
      if (opts && typeof opts.top === "number") currentScrollY = opts.top;
    },
    setInterval() { return 1; },
    clearInterval() {},
    addEventListener() {},
  };
  if (useMatchMedia) {
    winObj.matchMedia = (q) => {
      if (q.includes("max-width: 767px")) return { matches: mobileMatches };
      if (q.includes("prefers-reduced-motion")) return { matches: reducedMotion };
      return { matches: false };
    };
  }

  const sandbox = {
    window: winObj,
    document: {
      activeElement: null,
      body: createEl("body"),
      getElementById: getById,
      querySelector() { return createEl("section"); },
      querySelectorAll(sel) { return sel === ".tab-btn[data-tab]" ? tabButtons : []; },
      createElement: (tag) => createEl(tag),
      createDocumentFragment: () => createEl("#fragment"),
      createTextNode: (text) => ({ nodeType: 3, textContent: String(text) }),
      addEventListener() {},
    },
    fetch: fetchMock,
    URLSearchParams,
    console,
    setTimeout,
    clearTimeout,
  };

  async function flush() {
    for (let i = 0; i < 6; i += 1) {
      await new Promise((r) => setTimeout(r, 0));
    }
  }

  function walk(el) {
    const out = [];
    (function visit(n) {
      for (const c of n.children || []) {
        out.push(c);
        visit(c);
      }
    })(el);
    return out;
  }

  return {
    sandbox,
    getById,
    flush,
    walk,
    scrollToCalls,
    scrollIntoViewCalls,
    focusedElements,
    listenerLog,
    failTicketIds,
    pendingResolvers,
    setScrollY(v) { currentScrollY = v; },
    getScrollY() { return currentScrollY; },
    setViewportWidth(w) {
      winObj.innerWidth = w;
      mobileMatches = w > 0 && w <= 767;
    },
    setReducedMotion(v) { reducedMotion = v; },
    setDeferFetch(v) { deferTicketFetch = v; },
    setTickets(arr) { ticketsList = arr; },
    setTicketsMeta(meta) { ticketsMeta = { ...ticketsMeta, ...meta }; },
    setRuns(arr) { crewRuns = arr; },
    boot() { vm.runInNewContext(js, sandbox, { filename: "app.js" }); },
  };
}
"""


def test_qa_godel_back_button_listener_not_duplicated_across_renders_and_polls(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1 (Defect 1): #boss-mobile-back-btn must bind click ONCE, never per render."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _COMPLETE_DOM_PREAMBLE
        + r"""
(async () => {
  const h = buildHarness({ width: 390, height: 844 });
  h.boot();
  await h.flush();

  // Happy-path render must complete with ZERO swallowed TypeErrors in boss-dialogue-error!
  assert.strictEqual(
    h.getById("boss-dialogue-error").classList.contains("hidden"),
    true,
    `Unexpected render error: ${h.getById("boss-dialogue-error").textContent}`
  );

  const backBtn = h.getById("boss-mobile-back-btn");
  const refreshBtn = h.getById("refresh-btn");
  const ticketList = h.getById("boss-ticket-list");

  // Open detail, trigger 3 background polling refreshes, and toggle dialogue mode twice.
  h.setScrollY(215);
  ticketList.children[0].click();
  await h.flush();

  for (let i = 0; i < 3; i += 1) {
    refreshBtn.click();
    await h.flush();
  }
  h.getById("boss-dialogue-mode-all").click();
  h.getById("boss-dialogue-mode-chat").click();

  const clickListenerCount = backBtn.getListenerCount("click");
  assert.strictEqual(
    clickListenerCount,
    1,
    `Expected 1 click listener on #boss-mobile-back-btn, got ${clickListenerCount} (leaked!)`
  );

  h.scrollToCalls.length = 0;
  backBtn.click();
  assert.strictEqual(
    h.scrollToCalls.length,
    1,
    `Single Back click must invoke window.scrollTo once, got ${h.scrollToCalls.length}`
  );
  assert.strictEqual(h.scrollToCalls[0].top, 215);

  console.log(
    JSON.stringify({ status: "ok", clickListenerCount, scrollToCount: h.scrollToCalls.length })
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    res = _run_node(js, script)
    assert res["status"] == "ok"
    assert res["clickListenerCount"] == 1
    assert res["scrollToCount"] == 1


def test_qa_godel_mobile_switch_to_503_ticket_does_not_show_stale_detail_or_duplicate_errors(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2 (Defect 2): 503 mobile switch hides stale detail & avoids duplicate errors."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _COMPLETE_DOM_PREAMBLE
        + r"""
(async () => {
  const h = buildHarness({ width: 390, height: 844 });
  h.boot();
  await h.flush();

  // Ticket #1 (TKT-0001) loaded cleanly in the background.
  assert.strictEqual(h.getById("boss-dialogue-detail").classList.contains("hidden"), false);
  assert.strictEqual(h.getById("boss-ticket-key").textContent, "TKT-0001");

  // User now taps Ticket #2 (TKT-0002), whose /api/tickets/2 fails with HTTP 503.
  h.failTicketIds.add(2);
  h.setScrollY(120);
  h.getById("boss-ticket-list").children[1].click();
  await h.flush();

  const panel = h.getById("boss-tickets-panel");
  const chip = h.getById("boss-mobile-detail-ticket-key");
  const detailPane = h.getById("boss-dialogue-detail");
  const detailKey = h.getById("boss-ticket-key");
  const ticketsNotice = h.getById("boss-tickets-notice");
  const dialogueError = h.getById("boss-dialogue-error");

  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(chip.textContent, "TKT-0002");

  // Invariant A: Never show stale TKT-0001 detail content under a TKT-0002 header bar!
  const staleDetailVisible =
    !detailPane.classList.contains("hidden") && detailKey.textContent !== "TKT-0002";
  assert.strictEqual(
    staleDetailVisible,
    false,
    `Stale detail (${detailKey.textContent}) stayed visible under bar for ${chip.textContent}`
  );

  // Invariant B: Exactly ONE visible error notice (no duplicate in notice + dialogueError).
  const ticketsNoticeVisible = !ticketsNotice.classList.contains("hidden");
  const dialogueErrorVisiblyShown =
    !detailPane.classList.contains("hidden") && !dialogueError.classList.contains("hidden");
  const visibleErrorCount = (ticketsNoticeVisible ? 1 : 0) + (dialogueErrorVisiblyShown ? 1 : 0);
  assert.strictEqual(
    visibleErrorCount,
    1,
    `Expected 1 visible error banner, got ${visibleErrorCount}`
  );

  // Escape hatch: tapping Back returns to "list" cleanly with errors cleared.
  h.getById("boss-mobile-back-btn").click();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), true);

  console.log(JSON.stringify({ status: "ok", visibleErrorCount }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    res = _run_node(js, script)
    assert res["status"] == "ok"


def test_qa_godel_full_render_probes_crew_retap_unicode_safety_and_desktop_boundary(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3: Full render across Crew re-tap, unicode/XSS, recovery & 768/1440px."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _COMPLETE_DOM_PREAMBLE
        + r"""
(async () => {
  // 1. Mobile 390x844 full render with markdown + unicode/XSS ticket titles
  const h = buildHarness({ width: 390, height: 844 });
  h.boot();
  await h.flush();

  const panel = h.getById("boss-tickets-panel");
  const activeCrews = h.getById("boss-active-crews");
  const dialogueError = h.getById("boss-dialogue-error");
  const detailKeyChip = h.getById("boss-mobile-detail-ticket-key");

  // Happy path must have ZERO silent exceptions
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(h.scrollIntoViewCalls.length, 0);

  // Probe 1b: Re-tapping Active Crew 1 for ALREADY selected TKT-0001 opens detail & scrolls
  h.setScrollY(240);
  let crewCards = h
    .walk(activeCrews)
    .filter((n) => n.classList && n.classList.contains("crew-slot-card"));
  assert.strictEqual(crewCards.length, 2);
  crewCards[0].click();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailKeyChip.textContent, "TKT-0001");
  assert.strictEqual(h.scrollIntoViewCalls.length, 1);
  await h.flush();
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);

  // Probe 4b: Switch Crew 1 -> Crew 2 in detail (unicode + script tag stays text-safe)
  h.setScrollY(42);
  crewCards = h
    .walk(activeCrews)
    .filter((n) => n.classList && n.classList.contains("crew-slot-card"));
  crewCards[1].click();
  await h.flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailKeyChip.textContent, "TKT-0002");
  const expectedBetaTitle = "Beta <script>alert(1)</script> 🚀";
  assert.strictEqual(h.getById("boss-ticket-title").textContent, expectedBetaTitle);
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);

  // Back must restore 240 (NOT 42)
  h.getById("boss-mobile-back-btn").click();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(h.scrollToCalls[h.scrollToCalls.length - 1].top, 240);

  // Probe 5: Deleted active ticket on refresh resets mobile "detail" -> "list"
  h.getById("boss-ticket-list").children[1].click();
  await h.flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  h.setTickets([
    {
      id: 1, ticket_key: "TKT-0001", project: "nostromo-hq",
      type: "feature", status: "open", title: "Alpha",
    },
  ]);
  h.getById("refresh-btn").click();
  await h.flush();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);

  // 2. Breakpoint 768px (tablet) & 1440px (desktop): zero mobile scrollIntoView, stays "list"
  for (const width of [768, 1440]) {
    const hd = buildHarness({ width, height: 900 });
    hd.boot();
    await hd.flush();
    assert.strictEqual(hd.getById("boss-dialogue-error").classList.contains("hidden"), true);
    hd.getById("boss-ticket-list").children[1].click();
    await hd.flush();
    assert.strictEqual(hd.getById("boss-tickets-panel").dataset.mobileView, "list");
    assert.strictEqual(hd.getById("boss-ticket-key").textContent, "TKT-0002");
    assert.strictEqual(hd.scrollIntoViewCalls.length, 0);
    assert.strictEqual(hd.scrollToCalls.length, 0);
  }

  console.log(JSON.stringify({ status: "ok" }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    res = _run_node(js, script)
    assert res["status"] == "ok"


class _BossTitleAttrAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_boss = 0
        self.titles_in_boss: list[tuple[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = dict(attrs)
        if amap.get("id") == "panel-tab-boss" or self._in_boss > 0:
            self._in_boss += 1
        if self._in_boss > 0 and "title" in amap:
            self.titles_in_boss.append((tag.lower(), amap.get("id")))

    def handle_endtag(self, tag: str) -> None:
        if self._in_boss > 0:
            self._in_boss -= 1


def test_qa_godel_css_breakpoint_isolation_and_hygiene_contracts(tmp_path: Path) -> None:
    """GÖDEL Probe 4: Verify data-mobile-view rules stay inside @media (max-width: 767px)."""
    client = _make_client(tmp_path)
    html = client.get("/").text
    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # Extract @media (max-width: 767px) block and verify ZERO data-mobile-view rules leak outside it
    match = re.search(r"@media\s*\(max-width:\s*767px\)\s*\{", css)
    assert match is not None
    depth = 0
    end = match.start()
    for i in range(match.end() - 1, len(css)):
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    css_outside_767 = css[: match.start()] + css[end:]
    assert "data-mobile-view" not in css_outside_767, (
        "data-mobile-view selector leaked outside @media (max-width: 767px)"
    )

    # Verify zero native title="..." anywhere in Boss panel HTML
    parser = _BossTitleAttrAuditParser()
    parser.feed(html)
    assert parser.titles_in_boss == []

    # Verify zero unsafe DOM injection sinks and content-hashed asset pins
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in js
    css_hash = hashlib.sha256(css.encode("utf-8")).hexdigest()[:8]
    js_hash = hashlib.sha256(js.encode("utf-8")).hexdigest()[:8]
    assert f"/static/styles.css?v={css_hash}" in html
    assert f"/static/app.js?v={js_hash}" in html


def test_qa_godel_async_fetch_race_and_slow_fetch_back_escape(tmp_path: Path) -> None:
    """GÖDEL Probe 5 (Cycle 2): Out-of-order fetch races & Back escape during pending fetch."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _COMPLETE_DOM_PREAMBLE
        + r"""
(async () => {
  const h = buildHarness({ width: 390, height: 844 });
  h.boot();
  await h.flush();

  const panel = h.getById("boss-tickets-panel");
  const chip = h.getById("boss-mobile-detail-ticket-key");
  const detailPane = h.getById("boss-dialogue-detail");
  const detailKey = h.getById("boss-ticket-key");
  const ticketsNotice = h.getById("boss-tickets-notice");
  const dialogueError = h.getById("boss-dialogue-error");

  // Part A: Rapid switch Ticket #2 (slow, later 503) -> Ticket #1 (fast, succeeds first).
  h.setScrollY(180);
  h.setDeferFetch(true);
  h.failTicketIds.add(2);
  h.getById("boss-ticket-list").children[1].click();
  // Synchronously switched to mobile detail for TKT-0002 with stale TKT-0001 detail hidden.
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(chip.textContent, "TKT-0002");
  assert.strictEqual(detailPane.classList.contains("hidden"), true);
  assert.strictEqual(h.pendingResolvers.length, 1);
  const resolveSlowTicket2 = h.pendingResolvers.shift();

  // User immediately taps Active Crew 1 (TKT-0001) before slow Ticket #2 finishes.
  h.setDeferFetch(false);
  const crewCards = h
    .walk(h.getById("boss-active-crews"))
    .filter((n) => n.classList && n.classList.contains("crew-slot-card"));
  crewCards[0].click();
  await h.flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(chip.textContent, "TKT-0001");
  assert.strictEqual(detailPane.classList.contains("hidden"), false);
  assert.strictEqual(detailKey.textContent, "TKT-0001");
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), true);

  // Now the stale slow Ticket #2 (503) completes out-of-order: MUST NOT clobber TKT-0001!
  resolveSlowTicket2();
  await h.flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(chip.textContent, "TKT-0001");
  assert.strictEqual(detailKey.textContent, "TKT-0001");
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), true);

  // Part B: Tap Ticket #2 (slow 503), then tap Back BEFORE fetch settles.
  h.getById("boss-mobile-back-btn").click();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(h.scrollToCalls[h.scrollToCalls.length - 1].top, 180);

  h.setDeferFetch(true);
  h.getById("boss-ticket-list").children[1].click();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(h.pendingResolvers.length, 1);
  const resolvePendingBack503 = h.pendingResolvers.shift();

  // Escape back to list immediately while fetch is still in-flight
  h.getById("boss-mobile-back-btn").click();
  assert.strictEqual(panel.dataset.mobileView, "list");

  // Pending 503 resolves after user is back in list: must NOT pollute #boss-tickets-notice!
  resolvePendingBack503();
  await h.flush();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), true);

  // Tapping Ticket #2 again once service recovers loads cleanly with zero leftover errors.
  h.failTicketIds.delete(2);
  h.setDeferFetch(false);
  h.getById("boss-ticket-list").children[1].click();
  await h.flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailPane.classList.contains("hidden"), false);
  assert.strictEqual(detailKey.textContent, "TKT-0002");
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), true);

  console.log(JSON.stringify({ status: "ok" }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    res = _run_node(js, script)
    assert res["status"] == "ok"


def test_qa_godel_same_ticket_503_in_detail_and_degraded_list_notice_preserved(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 6 (Cycle 2): Same-ticket 503 in detail & degraded list warning restore."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _COMPLETE_DOM_PREAMBLE
        + r"""
(async () => {
  const h = buildHarness({ width: 390, height: 844 });
  h.boot();
  await h.flush();

  const panel = h.getById("boss-tickets-panel");
  const detailPane = h.getById("boss-dialogue-detail");
  const ticketsNotice = h.getById("boss-tickets-notice");
  const dialogueError = h.getById("boss-dialogue-error");

  // Open already-loaded Ticket #1 in mobile detail.
  h.getById("boss-ticket-list").children[0].click();
  await h.flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailPane.classList.contains("hidden"), false);
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), true);

  // Part A: Same-ticket refresh fails with HTTP 503 while Ticket #1 is already visible.
  // Must keep Ticket #1 visible and surface EXACTLY 1 error banner (#boss-dialogue-error).
  h.failTicketIds.add(1);
  h.getById("refresh-btn").click();
  await h.flush();

  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailPane.classList.contains("hidden"), false);
  assert.strictEqual(h.getById("boss-ticket-key").textContent, "TKT-0001");
  assert.strictEqual(dialogueError.classList.contains("hidden"), false);
  assert.strictEqual(dialogueError.textContent.includes("503"), true);
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), true);

  // Part B: Degraded list-level collector warning MUST be restored after Back from 503 detail.
  h.failTicketIds.delete(1);
  h.getById("boss-mobile-back-btn").click();
  assert.strictEqual(panel.dataset.mobileView, "list");

  const degradedMsg = "Ticket collector degraded — showing cached snapshot";
  h.setTicketsMeta({ status: "degraded", error: degradedMsg });
  h.getById("refresh-btn").click();
  await h.flush();
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), false);
  assert.strictEqual(ticketsNotice.textContent, degradedMsg);

  // Switch to Ticket #2 which fails with 503 -> notice shows 503 while detail is hidden.
  h.failTicketIds.add(2);
  h.getById("boss-ticket-list").children[1].click();
  await h.flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailPane.classList.contains("hidden"), true);
  assert.strictEqual(ticketsNotice.textContent.includes("503"), true);

  // Back must clear the detail 503 notice and RESTORE the degraded list warning!
  h.getById("boss-mobile-back-btn").click();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), false);
  assert.strictEqual(ticketsNotice.textContent, degradedMsg);

  console.log(JSON.stringify({ status: "ok" }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    res = _run_node(js, script)
    assert res["status"] == "ok"


def test_qa_godel_matchmedia_fallback_viewport_rotation_and_empty_list_race(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 7 (Cycle 2): matchMedia-less fallback, rotation 390->768px & empty list."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _COMPLETE_DOM_PREAMBLE
        + r"""
(async () => {
  // Part A: No window.matchMedia -> fallback uses innerWidth > 0 && innerWidth <= 767.
  const h767 = buildHarness({ width: 767, height: 844, useMatchMedia: false });
  h767.boot();
  await h767.flush();
  h767.getById("boss-ticket-list").children[1].click();
  await h767.flush();
  assert.strictEqual(h767.getById("boss-tickets-panel").dataset.mobileView, "detail");
  // Ticket switch fires pre-fetch scroll + post-render scroll once detail unhides (UI-001).
  assert.strictEqual(h767.scrollIntoViewCalls.length, 2);

  for (const w of [768, 0]) {
    const hNonMobile = buildHarness({ width: w, height: 900, useMatchMedia: false });
    hNonMobile.boot();
    await hNonMobile.flush();
    hNonMobile.getById("boss-ticket-list").children[1].click();
    await hNonMobile.flush();
    assert.strictEqual(hNonMobile.getById("boss-tickets-panel").dataset.mobileView, "list");
    assert.strictEqual(hNonMobile.scrollIntoViewCalls.length, 0);
  }

  // Part B: Open mobile detail at 390px, rotate to tablet 768px, switch to 503 ticket.
  const hr = buildHarness({ width: 390, height: 844 });
  hr.boot();
  await hr.flush();
  hr.getById("boss-ticket-list").children[0].click();
  await hr.flush();
  assert.strictEqual(hr.getById("boss-tickets-panel").dataset.mobileView, "detail");
  const priorScrollIntoView = hr.scrollIntoViewCalls.length;

  hr.setViewportWidth(768);
  hr.failTicketIds.add(2);
  hr.getById("boss-ticket-list").children[1].click();
  await hr.flush();
  // At 768px: zero mobile scrollIntoView, stale TKT-0001 detail hidden, exactly 1 notice.
  assert.strictEqual(hr.scrollIntoViewCalls.length, priorScrollIntoView);
  assert.strictEqual(hr.getById("boss-dialogue-detail").classList.contains("hidden"), true);
  assert.strictEqual(hr.getById("boss-tickets-notice").classList.contains("hidden"), false);

  // Part C: Rotate back to 390px; while slow ticket fetch is pending, list empties (total=0).
  hr.setViewportWidth(390);
  hr.failTicketIds.delete(2);
  hr.setDeferFetch(true);
  hr.getById("boss-ticket-list").children[1].click();
  assert.strictEqual(hr.getById("boss-tickets-panel").dataset.mobileView, "detail");
  assert.strictEqual(hr.pendingResolvers.length, 1);
  const resolveStaleBeforeEmpty = hr.pendingResolvers.shift();

  hr.setTickets([]);
  hr.getById("refresh-btn").click();
  await hr.flush();
  assert.strictEqual(hr.getById("boss-tickets-panel").dataset.mobileView, "list");
  assert.strictEqual(hr.getById("boss-mobile-detail-ticket-key").textContent, "—");
  assert.strictEqual(hr.getById("boss-dialogue-detail").classList.contains("hidden"), true);

  // Stale detail fetch resolving after empty list MUST be ignored by bossTicketRequestSeq.
  resolveStaleBeforeEmpty();
  await hr.flush();
  assert.strictEqual(hr.getById("boss-tickets-panel").dataset.mobileView, "list");
  assert.strictEqual(hr.getById("boss-dialogue-detail").classList.contains("hidden"), true);
  assert.strictEqual(hr.getById("boss-mobile-detail-ticket-key").textContent, "—");

  console.log(JSON.stringify({ status: "ok" }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    res = _run_node(js, script)
    assert res["status"] == "ok"


def test_qa_godel_c3_mid_fetch_viewport_rotation_and_stale_200_post_render_scroll(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 8 (Cycle 3): Mid-fetch rotation 390<->768px & stale 200 race never re-scroll."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _COMPLETE_DOM_PREAMBLE
        + r"""
(async () => {
  // Part A: Start mobile switch at 390px, rotate to tablet 768px BEFORE fetch resolves.
  // Post-render scrollBossMobileDetailIntoView() MUST be skipped once viewport >= 768px.
  const h1 = buildHarness({ width: 390, height: 844 });
  h1.boot();
  await h1.flush();

  h1.setDeferFetch(true);
  h1.getById("boss-ticket-list").children[1].click(); // switch TKT-0001 -> TKT-0002
  assert.strictEqual(h1.scrollIntoViewCalls.length, 1);
  assert.strictEqual(h1.scrollIntoViewCalls[0].detailHidden, true);
  assert.strictEqual(h1.pendingResolvers.length, 1);

  h1.setViewportWidth(768);
  h1.setDeferFetch(false);
  h1.pendingResolvers.shift()();
  await h1.flush();
  assert.strictEqual(h1.getById("boss-ticket-key").textContent, "TKT-0002");
  assert.strictEqual(h1.getById("boss-dialogue-detail").classList.contains("hidden"), false);
  assert.strictEqual(
    h1.scrollIntoViewCalls.length,
    1,
    "Post-render scroll must NOT fire after rotating from 390px to 768px mid-fetch"
  );

  // Part B: Reverse rotation — start switch on tablet 768px (bossMobileView === "list"),
  // rotate to mobile 390px BEFORE fetch resolves. Must NOT hijack list view or scroll!
  const h2 = buildHarness({ width: 768, height: 1024 });
  h2.boot();
  await h2.flush();

  h2.setDeferFetch(true);
  h2.getById("boss-ticket-list").children[2].click(); // switch to TKT-0003 on tablet
  assert.strictEqual(h2.getById("boss-tickets-panel").dataset.mobileView, "list");
  assert.strictEqual(h2.scrollIntoViewCalls.length, 0);
  assert.strictEqual(h2.pendingResolvers.length, 1);

  h2.setViewportWidth(390);
  h2.setDeferFetch(false);
  h2.pendingResolvers.shift()();
  await h2.flush();
  assert.strictEqual(h2.getById("boss-tickets-panel").dataset.mobileView, "list");
  assert.strictEqual(h2.getById("boss-ticket-key").textContent, "TKT-0003");
  assert.strictEqual(
    h2.scrollIntoViewCalls.length,
    0,
    "Rotating 768px->390px mid-fetch must NOT trigger mobile scroll while in list view"
  );

  // Part C: Out-of-order HTTP 200 race — slow TKT-0002 then fast Crew 1 (TKT-0001).
  // Late TKT-0002 HTTP 200 MUST be dropped without firing a stale post-render scroll!
  const h3 = buildHarness({ width: 390, height: 844 });
  h3.boot();
  await h3.flush();

  h3.setDeferFetch(true);
  h3.getById("boss-ticket-list").children[1].click(); // slow TKT-0002 (pre-fetch scroll #1)
  assert.strictEqual(h3.pendingResolvers.length, 1);
  const resolveSlowTkt2 = h3.pendingResolvers.shift();

  h3.setDeferFetch(false);
  const crewCards = h3
    .walk(h3.getById("boss-active-crews"))
    .filter((n) => n.classList && n.classList.contains("crew-slot-card"));
  crewCards[0].click(); // fast TKT-0001 (pre-fetch #2 + post-render #3)
  await h3.flush();
  assert.strictEqual(h3.getById("boss-ticket-key").textContent, "TKT-0001");
  const scrollsAfterFastCrew1 = h3.scrollIntoViewCalls.length;
  assert.strictEqual(scrollsAfterFastCrew1, 3);
  assert.strictEqual(h3.scrollIntoViewCalls[2].detailHidden, false);

  resolveSlowTkt2();
  await h3.flush();
  assert.strictEqual(h3.getById("boss-ticket-key").textContent, "TKT-0001");
  assert.strictEqual(h3.getById("boss-mobile-detail-ticket-key").textContent, "TKT-0001");
  assert.strictEqual(
    h3.scrollIntoViewCalls.length,
    scrollsAfterFastCrew1,
    "Stale HTTP 200 must NOT fire a late post-render scrollIntoView"
  );

  console.log(JSON.stringify({ status: "ok" }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    res = _run_node(js, script)
    assert res["status"] == "ok"


def test_qa_godel_c3_reduced_motion_post_render_scroll_missing_api_and_copy(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 9 (Cycle 3): Reduced motion on post-render scroll, missing API & empty copy."""
    client = _make_client(tmp_path)
    html = client.get("/").text
    js = client.get("/static/app.js").text

    # Device-agnostic empty state copy (no desktop-only "on the left" wording on mobile)
    assert "on the left" not in html.lower()
    assert "Select a ticket to review its reasoning and start a Boss ↔ Author dialogue." in html

    script = (
        _COMPLETE_DOM_PREAMBLE
        + r"""
(async () => {
  const h = buildHarness({ width: 390, height: 844 });
  h.setReducedMotion(true);
  h.boot();
  await h.flush();

  // Ticket switch under prefers-reduced-motion: BOTH pre-fetch & post-render use behavior "auto"
  h.setScrollY(165);
  h.getById("boss-ticket-list").children[1].click(); // TKT-0002
  await h.flush();
  assert.strictEqual(h.scrollIntoViewCalls.length, 2);
  assert.strictEqual(h.scrollIntoViewCalls[0].detailHidden, true);
  assert.strictEqual(h.scrollIntoViewCalls[0].opts.behavior, "auto");
  assert.strictEqual(h.scrollIntoViewCalls[1].detailHidden, false);
  assert.strictEqual(h.scrollIntoViewCalls[1].opts.behavior, "auto");

  // Back button also uses behavior "auto" and restores 165
  h.getById("boss-mobile-back-btn").click();
  assert.strictEqual(h.scrollToCalls.length, 1);
  assert.strictEqual(h.scrollToCalls[0].top, 165);
  assert.strictEqual(h.scrollToCalls[0].behavior, "auto");

  // Missing scrollIntoView API on mobile detail bar must degrade safely without throwing
  h.getById("boss-mobile-detail-bar").scrollIntoView = undefined;
  h.getById("boss-ticket-list").children[2].click(); // TKT-0003
  await h.flush();
  assert.strictEqual(h.getById("boss-tickets-panel").dataset.mobileView, "detail");
  assert.strictEqual(h.getById("boss-ticket-key").textContent, "TKT-0003");
  assert.strictEqual(h.getById("boss-dialogue-error").classList.contains("hidden"), true);

  console.log(JSON.stringify({ status: "ok" }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    res = _run_node(js, script)
    assert res["status"] == "ok"


def test_qa_godel_c3_layout_scroll_clamp_simulation_and_poll_stability(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 10 (Cycle 3): Faithful UI-001 layout-height clamp model & poll stability."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _COMPLETE_DOM_PREAMBLE
        + r"""
(async () => {
  // simulateLayoutScrollClamp=true models real Chromium behavior:
  // scrollIntoView while #boss-dialogue-detail is hidden clamps scrollY to 0 (short doc);
  // scrollIntoView once #boss-dialogue-detail is visible lands scrollY at 368 (top of bar).
  const h = buildHarness({ width: 390, height: 844, simulateLayoutScrollClamp: true });
  h.boot();
  await h.flush();

  // 1. Ticket switch (TKT-0001 -> TKT-0002): must land at scrollY=368 (NOT stranded at 0!)
  h.getById("boss-ticket-list").children[1].click();
  await h.flush();
  assert.strictEqual(h.getScrollY(), 368, "Ticket switch stranded at scrollY=0 (UI-001)");

  // 2. Background poll while reading scrolled down at scrollY=480 must NOT jump scroll back!
  h.setScrollY(480);
  const scrollsBeforePoll = h.scrollIntoViewCalls.length;
  h.getById("refresh-btn").click();
  await h.flush();
  assert.strictEqual(h.scrollIntoViewCalls.length, scrollsBeforePoll);
  assert.strictEqual(h.getScrollY(), 480);

  // 3. Back to list, scroll to 140, tap Active Crew 1 -> lands at 368
  h.getById("boss-mobile-back-btn").click();
  h.setScrollY(140);
  let crewCards = h
    .walk(h.getById("boss-active-crews"))
    .filter((n) => n.classList && n.classList.contains("crew-slot-card"));
  crewCards[0].click(); // Crew 1 (TKT-0001)
  await h.flush();
  assert.strictEqual(h.getScrollY(), 368, "Active Crew 1 tap stranded at scrollY=0 (UI-001)");

  // 4. Scroll down in detail to 500, tap Active Crew 2 -> lands at 368; Back restores 140!
  h.setScrollY(500);
  crewCards = h
    .walk(h.getById("boss-active-crews"))
    .filter((n) => n.classList && n.classList.contains("crew-slot-card"));
  crewCards[1].click(); // Crew 2 (TKT-0002)
  await h.flush();
  assert.strictEqual(h.getScrollY(), 368, "Active Crew 2 switch stranded at scrollY=0 (UI-001)");
  h.getById("boss-mobile-back-btn").click();
  assert.strictEqual(h.getScrollY(), 140);

  // 5. HTTP 503 switch (TKT-0003) -> Back -> service recovers -> retry TKT-0003 lands at 368
  h.failTicketIds.add(3);
  h.getById("boss-ticket-list").children[2].click();
  await h.flush();
  assert.strictEqual(h.getById("boss-dialogue-detail").classList.contains("hidden"), true);
  h.getById("boss-mobile-back-btn").click();

  h.failTicketIds.delete(3);
  h.getById("boss-ticket-list").children[2].click();
  await h.flush();
  assert.strictEqual(h.getById("boss-dialogue-detail").classList.contains("hidden"), false);
  assert.strictEqual(h.getScrollY(), 368, "503 recovery retry stranded at scrollY=0 (UI-001)");

  console.log(JSON.stringify({ status: "ok" }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    res = _run_node(js, script)
    assert res["status"] == "ok"
