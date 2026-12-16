const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let nativeTitleAssignments = 0;
let reducedMotion = false;
const scrollCalls = [];

// Track timers so Probe 6 can verify timer cancellation deterministically
let nextTimerId = 100;
const activeTimers = new Map();
const clearedTimerIds = [];
function trackedSetTimeout(fn, delay) {
  if (delay === 0) {
    return setTimeout(fn, 0);
  }
  const id = nextTimerId++;
  activeTimers.set(id, { fn, delay });
  return id;
}
function trackedClearTimeout(id) {
  if (activeTimers.has(id)) {
    activeTimers.delete(id);
    clearedTimerIds.push(id);
  }
  clearTimeout(id);
}

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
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
    get title() {
      return attrs.get("title") || "";
    },
    set title(v) {
      nativeTitleAssignments += 1;
      attrs.set("title", String(v));
    },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlAssignments += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const t of String(v || "").split(/\s+/).filter(Boolean)) classes.add(t);
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get firstChild() { return this.children[0] || null; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
      return child;
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      if (child) {
        child.parentNode = this;
        child.parentElement = this;
        this.children.push(child);
      }
      return child;
    },
    setAttribute(k, v) {
      if (k === "title") nativeTitleAssignments += 1;
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c); else classes.delete(c);
        return next;
      },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      for (const fn of listeners.get(evt.type) || []) fn(evt);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent({ type: "click", target: this, preventDefault() {} });
    },
    focus() {},
    scrollIntoView(opts) {
      scrollCalls.push({
        key: attrs.get("data-context-entry-key") || this.id || this.tagName,
        opts,
      });
    },
    closest() { return null; },
    getBoundingClientRect() {
      return { top: 60, left: 100, bottom: 90, right: 260, width: 160, height: 30 };
    },
  };
}

function walkNodes(root, acc = []) {
  if (!root) return acc;
  acc.push(root);
  if (Array.isArray(root.children)) {
    for (const c of root.children) walkNodes(c, acc);
  }
  return acc;
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag = id.endsWith("-btn") ? "button" : id.endsWith("-input") ? "textarea" : "div";
    byId.set(id, createElementMock(tag, id));
  }
  return byId.get(id);
}

const tabBtns = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((tab) => {
  const btn = createElementMock("button", `tab-${tab}`);
  btn.dataset.tab = tab;
  byId.set(btn.id, btn);
  return btn;
});
const tabPanels = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((tab) => {
  const panel = createElementMock("section", `panel-tab-${tab}`);
  byId.set(panel.id, panel);
  return panel;
});

const documentMock = {
  body: createElementMock("body"),
  documentElement: { clientWidth: 1440, clientHeight: 900, scrollWidth: 1440 },
  activeElement: null,
  getElementById(id) {
    // TKT-0340 suppresses Fix Cycle banner when #boss-workflow-graph is visible; omit graph to test fallback spotlight
    if (id === "boss-workflow-graph" || id === "boss-crew-stepper") return null;
    return getOrCreateById(id);
  },
  createElement(tag) { return createElementMock(tag); },
  createTextNode(text) { return { nodeType: 3, textContent: String(text ?? "") }; },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(child) {
        if (child && child.nodeType === 11) {
          for (const c of child.children) this.children.push(c);
          child.children = [];
          return child;
        }
        if (child) this.children.push(child);
        return child;
      },
    };
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]" || sel === ".tab-btn") return tabBtns;
    if (sel === ".tab-panel") return tabPanels;
    return [];
  },
  querySelector() { return null; },
  addEventListener() {},
};

const { ticketsById, crewRuns, buildDashboardPayload } = require("./_boss_fix_loop_spotlight_fixtures.js");

async function fetchMock(url) {
  const path = String(url);
  if (path.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboardPayload(); } };
  }
  const ticketMatch = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (ticketMatch) {
    const detail = ticketsById[ticketMatch[1]];
    return {
      ok: Boolean(detail),
      status: detail ? 200 : 404,
      async json() { return detail || { detail: "Not found" }; },
    };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    addEventListener() {},
    setTimeout: trackedSetTimeout,
    clearTimeout: trackedClearTimeout,
    setInterval() { return 1; },
    clearInterval() {},
    requestAnimationFrame(fn) { fn(); },
    matchMedia(q) {
      return {
        matches: q.includes("prefers-reduced-motion") ? reducedMotion : false,
        addEventListener() {},
      };
    },
    getSelection() { return { isCollapsed: true }; },
  },
  document: documentMock,
  fetch: fetchMock,
  console,
  setTimeout: trackedSetTimeout,
  clearTimeout: trackedClearTimeout,
  setInterval() { return 1; },
  clearInterval() {},
  requestAnimationFrame(fn) { fn(); },
  URLSearchParams,
  AbortController,
};
sandbox.window.document = documentMock;
sandbox.globalThis = sandbox;

async function flush() {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

function findTicketButtonByKey(ticketList, key) {
  return walkNodes(ticketList).find((n) => n.tagName === "BUTTON" && n.textContent.includes(key));
}

function getJumpButtons(actionsSlot) {
  return walkNodes(actionsSlot).filter(
    (n) => n.tagName === "BUTTON" && n.classList.contains("crew-friction-jump-btn")
  );
}

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flush();

  const ticketList = getOrCreateById("boss-ticket-list");
  const ticketListDisclosure = getOrCreateById("boss-ticket-list-disclosure");
  const friction = getOrCreateById("boss-crew-friction");
  const frictionLabel = getOrCreateById("boss-crew-friction-label");
  const frictionText = getOrCreateById("boss-crew-friction-text");
  const frictionActions = getOrCreateById("boss-crew-friction-actions");
  const modeChat = getOrCreateById("boss-dialogue-mode-chat");
  const modeAll = getOrCreateById("boss-dialogue-mode-all");
  const dialogueHeading = getOrCreateById("boss-dialogue-heading");
  const dialogueThread = getOrCreateById("boss-dialogue-thread");
  const refreshBtn = getOrCreateById("refresh-btn");

  // Expand ticket list so all 16 fixtures are clickable
  const showAllBtn = walkNodes(ticketListDisclosure).find((n) => n.tagName === "BUTTON");
  if (showAllBtn) {
    showAllBtn.click();
    await flush();
  }

  // 1. Cycle 1 -> NO spotlight
  findTicketButtonByKey(ticketList, "TKT-0101").click();
  await flush();
  assert.strictEqual(friction.classList.contains("hidden"), true, "Cycle 1 must hide spotlight");
  assert.strictEqual(getJumpButtons(frictionActions).length, 0);

  // 2. Cycle 2 (autopilot, friction_summary=null), QA FAIL + UI PASS, deep timeline jump (Probe 4)
  findTicketButtonByKey(ticketList, "TKT-0102").click();
  await flush();
  assert.strictEqual(friction.classList.contains("hidden"), false);
  assert.strictEqual(friction.classList.contains("is-warn"), true);
  assert.strictEqual(friction.classList.contains("is-fix-loop-spotlight"), true);
  assert.strictEqual(friction.getAttribute("role"), "status");
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.strictEqual(
    frictionText.textContent,
    "QA C1 Fail: DEF-1: Jump handler missing in app.js when truncated · UI Grader C1: Pass"
  );
  // Inline code chip rendered safely via DOM node
  const t2CodeNodes = walkNodes(frictionText).filter((n) => n.tagName === "CODE");
  assert.ok(
    t2CodeNodes.some((n) => n.textContent === "app.js"),
    "app.js must render as inline code chip"
  );
  // Zero raw enum strings
  assert.ok(!frictionText.textContent.includes("qa_report"));
  assert.ok(!frictionText.textContent.includes("ui_grade"));
  assert.ok(!frictionText.textContent.includes("ui_grader"));

  const t2JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t2JumpBtns.length, 1);
  assert.strictEqual(t2JumpBtns[0].textContent, "View C1 Report");
  assert.strictEqual(
    t2JumpBtns[0].getAttribute("aria-label"),
    "View Cycle 1 QA Report in Full Timeline"
  );

  // Initially in Author Dialogue mode (only 2 dialogue messages)
  assert.strictEqual(modeChat.classList.contains("is-active"), true);
  assert.strictEqual(modeAll.classList.contains("is-active"), false);
  assert.strictEqual(dialogueThread.children.length, 2);

  // Click View C1 Report -> atomic switch + expand thread + expand report + scroll + highlight
  const scrollBefore = scrollCalls.length;
  t2JumpBtns[0].click();
  assert.strictEqual(modeChat.classList.contains("is-active"), false);
  assert.strictEqual(modeChat.getAttribute("aria-pressed"), "false");
  assert.strictEqual(modeAll.classList.contains("is-active"), true);
  assert.strictEqual(modeAll.getAttribute("aria-pressed"), "true");
  assert.strictEqual(dialogueHeading.textContent, "Full Ticket Timeline");
  assert.strictEqual(dialogueThread.children.length, 12, "Must expand truncated 12-entry thread");

  const targetQaLi = dialogueThread.children[3];
  const targetQaKey = targetQaLi.getAttribute("data-context-entry-key");
  assert.ok(targetQaKey && targetQaKey.includes("203"), `Unexpected target key: ${targetQaKey}`);
  assert.strictEqual(targetQaLi.classList.contains("is-spotlight-target"), true);
  assert.strictEqual(scrollCalls.length, scrollBefore + 1);
  assert.strictEqual(scrollCalls[scrollCalls.length - 1].key, targetQaKey);
  assert.strictEqual(scrollCalls[scrollCalls.length - 1].opts.behavior, "smooth");
  assert.strictEqual(scrollCalls[scrollCalls.length - 1].opts.block, "start");

  // Target report's clamped markdown body is expanded (Show less, aria-expanded=true)
  const targetQaToggle = walkNodes(targetQaLi).find(
    (n) => n.tagName === "BUTTON" && n.classList.contains("btn-text-toggle")
  );
  assert.ok(targetQaToggle, "Clamped QA report must have toggle button");
  assert.strictEqual(targetQaToggle.textContent, "Show less");
  assert.strictEqual(targetQaToggle.getAttribute("aria-expanded"), "true");
  const targetQaBody = walkNodes(targetQaLi).find((n) =>
    n.classList.contains("boss-dialogue-msg-body")
  );
  assert.strictEqual(targetQaBody.classList.contains("md-clamped-msg"), false);

  // Background poll MUST NOT re-scroll or re-collapse expanded report (Probe 4)
  const scrollAfterJump = scrollCalls.length;
  refreshBtn.click();
  await flush();
  assert.strictEqual(scrollCalls.length, scrollAfterJump, "Poll must never hijack scroll");
  const polledQaLi = dialogueThread.children[3];
  const polledToggle = walkNodes(polledQaLi).find(
    (n) => n.tagName === "BUTTON" && n.classList.contains("btn-text-toggle")
  );
  assert.strictEqual(polledToggle.textContent, "Show less", "Poll must preserve expanded report");
  assert.strictEqual(
    polledQaLi.classList.contains("is-spotlight-target"),
    false,
    "Poll must not re-fire highlight"
  );

  // Rapid ticket switch before timer fires MUST cancel timer & never leak highlight (Probe 6)
  reducedMotion = true;
  const t2JumpBtnsAgain = getJumpButtons(frictionActions);
  t2JumpBtnsAgain[0].click();
  assert.strictEqual(
    scrollCalls[scrollCalls.length - 1].opts.behavior,
    "auto",
    "Must respect reduced motion"
  );
  const pendingTimerCount = activeTimers.size;
  assert.ok(pendingTimerCount >= 1, "Highlight clear timer must be active");
  const clearedBeforeSwitch = clearedTimerIds.length;

  // Switch immediately to TKT-0103 BEFORE firing the timer
  findTicketButtonByKey(ticketList, "TKT-0103").click();
  await flush();
  assert.ok(
    clearedTimerIds.length > clearedBeforeSwitch,
    "Ticket switch must cancel pending highlight timer"
  );
  assert.strictEqual(
    dialogueThread.children.some((li) => li.classList.contains("is-spotlight-target")),
    false,
    "Highlight must never leak onto newly selected ticket"
  );
  reducedMotion = false;

  // 3. Cycle 2 (cli, friction_summary=null), QA PASS + UI FAIL (Tier 2 list item)
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.strictEqual(
    frictionText.textContent,
    "UI Grader C1 Fail: Defect: Jump button tap target is 24px on 390x844 viewport · QA C1: Pass"
  );
  const t3JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t3JumpBtns.length, 1);
  assert.strictEqual(t3JumpBtns[0].textContent, "View C1 Report");
  assert.strictEqual(
    t3JumpBtns[0].getAttribute("aria-label"),
    "View Cycle 1 UI Grade in Full Timeline"
  );

  // 4. Cycle 2 (ui), BOTH QA FAIL (Tier 3 table) & UI FAIL (Tier 1 heading) -> 2 jump buttons
  findTicketButtonByKey(ticketList, "TKT-0104").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.ok(
    frictionText.textContent.includes(
      "QA C1 Fail: AC-2: Missing defect headline extractor for table rows"
    ),
    frictionText.textContent
  );
  assert.ok(
    frictionText.textContent.includes(
      "UI Grader C1 Fail: UI-DEF-1: Spotlight exceeds desktop height budget"
    ),
    frictionText.textContent
  );
  const t4JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t4JumpBtns.length, 2);
  assert.strictEqual(t4JumpBtns[0].textContent, "View QA Report");
  assert.strictEqual(t4JumpBtns[1].textContent, "View UI Grade");
  assert.strictEqual(
    t4JumpBtns[0].getAttribute("aria-label"),
    "View Cycle 1 QA Report in Full Timeline"
  );
  assert.strictEqual(
    t4JumpBtns[1].getAttribute("aria-label"),
    "View Cycle 1 UI Grade in Full Timeline"
  );

  // Clicking View QA Report then View UI Grade targets each card; Show more coexists if clamped
  const t4Toggle = walkNodes(frictionActions).find(
    (n) => n.tagName === "BUTTON" && n.classList.contains("btn-text-toggle")
  );
  assert.ok(
    t4Toggle,
    "Long dual-fail summary should include Show more toggle alongside jump buttons"
  );
  assert.strictEqual(t4Toggle.textContent, "Show more");
  t4Toggle.click();
  assert.strictEqual(t4Toggle.textContent, "Show less");

  t4JumpBtns[0].click();
  assert.strictEqual(dialogueThread.children[0].classList.contains("is-spotlight-target"), true);
  assert.strictEqual(dialogueThread.children[1].classList.contains("is-spotlight-target"), false);
  getJumpButtons(frictionActions)[1].click();
  assert.strictEqual(dialogueThread.children[0].classList.contains("is-spotlight-target"), false);
  assert.strictEqual(dialogueThread.children[1].classList.contains("is-spotlight-target"), true);

  // Firing the highlight timeout clears .is-spotlight-target cleanly
  for (const [tid, rec] of Array.from(activeTimers.entries())) {
    if (rec.delay === 2600) {
      activeTimers.delete(tid);
      rec.fn();
    }
  }
  assert.strictEqual(
    dialogueThread.children[1].classList.contains("is-spotlight-target"),
    false,
    "Highlight timeout must clear .is-spotlight-target"
  );

  // 5. GÖDEL Probe 1: Cycle 3 (max_cycles=4) -> C2 UI FAIL + C2 QA PASS, never resurrect C1
  findTicketButtonByKey(ticketList, "TKT-0105").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 3");
  assert.strictEqual(
    frictionText.textContent,
    "UI Grader C2 Fail: UI-2: Cycle 2 horizontal overflow on 390px · QA C2: Pass"
  );
  assert.ok(!frictionText.textContent.includes("DEF-1"), "Must never resurrect stale C1 QA FAIL");
  const t5JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t5JumpBtns.length, 1);
  assert.strictEqual(t5JumpBtns[0].textContent, "View C2 Report");
  assert.strictEqual(
    t5JumpBtns[0].getAttribute("aria-label"),
    "View Cycle 2 UI Grade in Full Timeline"
  );
  t5JumpBtns[0].click();
  assert.strictEqual(
    dialogueThread.children[3].classList.contains("is-spotlight-target"),
    true,
    "Must jump to C2 UI Grade (index 3), not C1 QA Report (index 0)"
  );

  // 6. Cycle 4 (max_cycles=5) -> dynamic Fix Cycle 4 & View C3 Report
  findTicketButtonByKey(ticketList, "TKT-0106").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 4");
  assert.strictEqual(frictionText.textContent, "QA C3 Fail: Probe 3: Timer race on Cycle 3");
  const t6JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t6JumpBtns.length, 1);
  assert.strictEqual(t6JumpBtns[0].textContent, "View C3 Report");

  // 7. Cycle 5 (max_cycles=6), unstructured failing report -> fallback copy + jump button kept
  findTicketButtonByKey(ticketList, "TKT-0107").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 5");
  assert.strictEqual(frictionText.textContent, "Looping to Cycle 5 after Cycle 4 review");
  const t7JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t7JumpBtns.length, 1, "Fallback with failing report must keep jump button");
  assert.strictEqual(t7JumpBtns[0].textContent, "View C4 Report");

  // 8. Cycle 2 with NO failing report -> fallback copy + 0 jump buttons
  findTicketButtonByKey(ticketList, "TKT-0108").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.strictEqual(frictionText.textContent, "Looping to Cycle 2 after Cycle 1 review");
  assert.strictEqual(getJumpButtons(frictionActions).length, 0);

  // 9. GÖDEL Probe 2: Reopened ticket + skip_ui: true -> ignores pre-reopen & ui_grade
  findTicketButtonByKey(ticketList, "TKT-0109").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.strictEqual(frictionText.textContent, "Looping to Cycle 2 after Cycle 1 review");
  assert.ok(!frictionText.textContent.includes("Pre-reopen"), "Must ignore pre-reopen reports");
  assert.ok(!frictionText.textContent.includes("UI-10"), "Must ignore ui_grade when skip_ui=true");
  assert.strictEqual(getJumpButtons(frictionActions).length, 0);

  // 10-14, 17-18. GÖDEL Probe 3: Dismissal & Terminal Precedence Matrix
  for (const key of ["TKT-0110", "TKT-0111", "TKT-0112", "TKT-0114", "TKT-0117", "TKT-0118"]) {
    findTicketButtonByKey(ticketList, key).click();
    await flush();
    assert.strictEqual(
      friction.classList.contains("hidden"),
      true,
      `Spotlight must dismiss cleanly for ${key}`
    );
  }

  // 13. Failed run with current_cycle=2 -> strict red .is-danger precedence
  findTicketButtonByKey(ticketList, "TKT-0113").click();
  await flush();
  assert.strictEqual(friction.classList.contains("hidden"), false);
  assert.strictEqual(friction.classList.contains("is-danger"), true);
  assert.strictEqual(friction.classList.contains("is-fix-loop-spotlight"), false);
  assert.strictEqual(friction.getAttribute("role"), "alert");
  assert.strictEqual(frictionLabel.textContent, "✕ Merge Conflict");
  assert.strictEqual(getJumpButtons(frictionActions).length, 0);

  // 15. GÖDEL Probe 5: Adversarial XSS, unbalanced backticks, Non-Blocking skip, PASS w/ FAIL
  findTicketButtonByKey(ticketList, "TKT-0115").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.ok(!frictionText.textContent.includes("DEF-0"), "Must skip Non-Blocking heading");
  assert.ok(frictionText.textContent.includes("DEF-1: Handle <img src=x onerror=alert(1)>"));
  assert.ok(frictionText.textContent.includes("<script>alert(2)</script>"));
  assert.ok(frictionText.textContent.includes("`unbalanced"));
  assert.ok(
    frictionText.textContent.includes("UI Grader C1: Pass"),
    "PASS mentioning FAIL must stay Pass"
  );
  const xssNodes = walkNodes(frictionText);
  assert.strictEqual(
    xssNodes.some((n) => n.tagName === "IMG" || n.tagName === "SCRIPT"),
    false,
    "XSS tags must never instantiate DOM elements"
  );

  // 16. Legacy fallback when current_cycle is undefined
  findTicketButtonByKey(ticketList, "TKT-0116").click();
  await flush();
  assert.strictEqual(friction.classList.contains("is-warn"), true);
  assert.strictEqual(friction.classList.contains("is-fix-loop-spotlight"), false);
  assert.strictEqual(frictionLabel.textContent, "⚠ Fix Loop");
  assert.strictEqual(frictionText.textContent, "Fix loop 2/3: QA failed Cycle 1 → Dev fixing");

  assert.strictEqual(innerHtmlAssignments, 0, "Zero innerHTML assignments permitted");
  assert.strictEqual(nativeTitleAssignments, 0, "Zero native title assignments permitted");

  console.log("ALL_FIX_LOOP_SPOTLIGHT_NODE_DOM_ASSERTIONS_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
