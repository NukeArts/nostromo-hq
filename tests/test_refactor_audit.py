"""Tests for Refactor Auditor routes, finding parser, fix dispatcher & standalone tracking."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.refactor_audit import RefactorAuditManager
from nostromo_hq.collectors.security_audit import parse_audit_findings
from nostromo_hq.collectors.tickets import TicketsServiceError
from nostromo_hq.collectors.timeline import collect_timeline
from nostromo_hq.collectors.workloads import collect_agent_resources
from nostromo_hq.collectors.workloads_proc import detect_standalone_agent_roots
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import StandaloneAgentRun, TicketSummary
from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import find_node_binary as _find_node_binary

SAMPLE_REFACTOR_MD = """# Readability & Refactoring Audit Report — `demo-app`

## 1. Executive Summary
- **Critical:** 1, **High:** 1, **Medium:** 1, **Low:** 1, **Info:** 1

## 2. Findings

#### [CRITICAL] Split 1,450-Line Monolith API Router
- **Location:** `src/demo_app/api.py:1-1450` (`create_app`)
- **Category:** File Size / Single Responsibility
- **Root Cause:** All domain routes, validation helpers, and background workers live in one file.
- **Impact & Scenario:** High merge-conflict risk and hard review across unrelated features.
- **Remediation:** Extract domain routers:
  ```python
  #### not a finding heading inside code fence
  def register_users_routes(app): ...
  ```

---

#### [HIGH] Flatten Deeply Nested Sync Handler
- **Location:** `src/demo_app/sync.py:88-215` (`sync_all`)
- **Category:** Cognitive Complexity / Nesting
- **Root Cause:** Five nested try/if/for blocks obscure error recovery paths.
- **Impact & Scenario:** Subtle state corruption bugs during partial retries.
- **Remediation:** Introduce early returns and extract `_sync_single_item`.

---

#### [MEDIUM] Deduplicate Config Path Validation
- **Location:** `src/demo_app/paths.py:12-60` (`resolve_target`)
- **Category:** Duplicated Logic
- **Root Cause:** Same symlink and containment checks copy-pasted in four endpoints.
- **Impact & Scenario:** Security check drift if one copy is updated without the others.
- **Remediation:** Consolidate into a shared `_resolve_safe_child` helper.

---

#### [LOW] Rename Ambiguous Helper Variable
- **Location:** `src/demo_app/utils.py:14` (`compute_delta`)
- **Category:** Naming Clarity
- **Root Cause:** Single-letter variable names hide unit semantics (ms vs sec).
- **Impact & Scenario:** Reader confusion when adjusting timeouts.
- **Remediation:** Rename `d` to `elapsed_seconds`.

---

#### [INFO] Document Module Boundary Diagram
- **Location:** `README.md:1`
- **Category:** Architecture Documentation
- **Root Cause:** New collector boundary is undocumented.
- **Impact & Scenario:** Slower onboarding for new contributors.
- **Remediation:** Add a short module map section.

---

## 3. Systemic Recommendations
1. Keep every source file under 800 lines.
"""


def test_parse_refactor_audit_findings_and_ignore_fences() -> None:
    findings, counts = parse_audit_findings(SAMPLE_REFACTOR_MD)
    assert counts == {
        "critical": 1,
        "high": 1,
        "medium": 1,
        "low": 1,
        "info": 1,
        "total": 5,
    }
    assert len(findings) == 5
    assert findings[0]["severity"] == "critical"
    assert findings[0]["title"] == "Split 1,450-Line Monolith API Router"
    assert "api.py:1-1450" in findings[0]["location"]
    assert "Single Responsibility" in findings[0]["category"]
    assert "#### not a finding heading inside code fence" in findings[0]["body_markdown"]
    assert "Keep every source file under 800 lines" not in findings[-1]["body_markdown"]


def test_refactor_audit_endpoints_trigger_report_and_prevent_overlap(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    proj_dir = workspace / "demo-app"
    proj_dir.mkdir(parents=True)

    settings = DashboardSettings(
        workspace_dir=workspace,
        refactor_loops_dir=tmp_path / "refactor-loops",
        allow_insecure_bind=True,
    )
    app = create_app(settings=settings)

    gate = threading.Event()
    recorded_cmds: list[list[str]] = []

    def fake_runner(cmd: list[str], cwd: Path) -> tuple[int, str]:
        recorded_cmds.append(list(cmd))
        gate.wait(timeout=5.0)
        board = cwd / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "REFACTOR_AUDIT.md").write_text(SAMPLE_REFACTOR_MD, encoding="utf-8")
        return 0, ""

    app.state.refactor_audit_manager._command_runner = fake_runner
    client = TestClient(app)

    st0 = client.get("/api/projects/demo-app/refactor-audit")
    assert st0.status_code == 200
    assert st0.json()["running"] is False
    assert st0.json()["report_exists"] is False
    assert st0.json()["report_path"] == ".agent-board/REFACTOR_AUDIT.md"

    rep0 = client.get("/api/projects/demo-app/refactor-audit/report")
    assert rep0.status_code == 404

    start_resp = client.post(
        "/api/projects/demo-app/refactor-audit",
        json={"file_tickets": True},
    )
    assert start_resp.status_code == 200
    assert start_resp.json()["running"] is True
    assert start_resp.json()["file_tickets"] is True

    # Overlapping single-shot refactor audit rejected with 409
    overlap = client.post("/api/projects/demo-app/refactor-audit", json={})
    assert overlap.status_code == 409

    # Running refactor audit appears in /api/crew standalone_runs
    crew_resp = client.get("/api/crew")
    assert crew_resp.status_code == 200
    standalone = crew_resp.json()["standalone_runs"]
    assert any(
        r["agent_type"] == "refactor-auditor"
        and r["agent_label"] == "Refactor Auditor"
        and r["project"] == "demo-app"
        for r in standalone
    )

    gate.set()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        st_now = client.get("/api/projects/demo-app/refactor-audit").json()
        if not st_now["running"]:
            break
        time.sleep(0.02)

    st_done = client.get("/api/projects/demo-app/refactor-audit").json()
    assert st_done["running"] is False
    assert st_done["last_exit_code"] == 0
    assert st_done["report_exists"] is True
    assert st_done["severity_counts"]["total"] == 5
    assert "--file-tickets" in recorded_cmds[0]

    rep = client.get("/api/projects/demo-app/refactor-audit/report")
    assert rep.status_code == 200
    rep_data = rep.json()
    assert rep_data["filename"] == "REFACTOR_AUDIT.md"
    assert len(rep_data["findings"]) == 5


def test_refactor_audit_fix_creates_deduped_task_tickets_and_dispatches_crew(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    board = workspace / "demo-app" / ".agent-board"
    board.mkdir(parents=True)
    (board / "REFACTOR_AUDIT.md").write_text(SAMPLE_REFACTOR_MD, encoding="utf-8")

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    mgr = RefactorAuditManager(settings)

    existing_open = TicketSummary(
        id=10,
        ticket_key="TKT-0010",
        project="demo-app",
        title="[Refactor][CRITICAL] Split 1,450-Line Monolith API Router",
        description="Already tracked",
        type="task",
        status="open",
        created_at="2026-12-13T10:00:00Z",
        updated_at="2026-12-13T10:00:00Z",
    )
    existing_done = TicketSummary(
        id=11,
        ticket_key="TKT-0011",
        project="demo-app",
        title="[Refactor][HIGH] Flatten Deeply Nested Sync Handler",
        description="Previously done",
        type="task",
        status="done",
        created_at="2026-12-12T10:00:00Z",
        updated_at="2026-12-12T10:00:00Z",
    )

    created_payloads: list[dict[str, object]] = []
    bumped_keys: list[str] = []
    crew_starts: list[str] = []

    def fake_creator(**kwargs: object) -> SimpleNamespace:
        created_payloads.append(dict(kwargs))
        key = f"TKT-{200 + len(created_payloads):04d}"
        return SimpleNamespace(ticket_key=key)

    class FakeCrewManager:
        def start_for_ticket(self, key: str, _req: object) -> SimpleNamespace:
            crew_starts.append(key)
            if len(crew_starts) > 1:
                raise TicketsServiceError(409, "All crew slots busy")
            return SimpleNamespace(crew_id="Crew 1")

    res = mgr.create_fix_tickets(
        "demo-app",
        scope="medium_plus",
        start_crew=True,
        crew_manager=FakeCrewManager(),
        tickets_loader=lambda: [existing_open, existing_done],
        ticket_creator=fake_creator,
        ticket_bumper=lambda k: bumped_keys.append(k),
    )

    assert res["reused_count"] == 1
    assert res["created_count"] == 2
    assert res["started_count"] == 1
    assert res["queued_count"] == 2
    assert all(p["ticket_type"] == "task" for p in created_payloads)
    assert all(str(p["title"]).startswith("[Refactor][") for p in created_payloads)
    assert "REFACTOR_AUDIT.md" in str(created_payloads[0]["description"])
    assert bumped_keys == []


def test_refactor_audit_validation_traversal_symlinks_and_malformed_payloads(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    proj = workspace / "demo-app"
    proj.mkdir(parents=True)
    outside = tmp_path / "secret.md"
    outside.write_text("#### [HIGH] Secret Outside\n", encoding="utf-8")

    settings = DashboardSettings(
        workspace_dir=workspace,
        refactor_loops_dir=tmp_path / "refactor-loops",
        allow_insecure_bind=True,
    )
    app = create_app(settings=settings)
    client = TestClient(app)

    # Path traversal & invalid project names
    assert client.get("/api/projects/..%2Fetc/refactor-audit").status_code in {400, 404}
    assert client.get("/api/projects/bad$name/refactor-audit").status_code == 400
    assert client.get("/api/projects/nonexistent/refactor-audit").status_code == 404

    # Symlinked REFACTOR_AUDIT.md rejected
    board = proj / ".agent-board"
    board.mkdir()
    (board / "REFACTOR_AUDIT.md").symlink_to(outside)
    assert client.get("/api/projects/demo-app/refactor-audit").json()["report_exists"] is False
    assert client.get("/api/projects/demo-app/refactor-audit/report").status_code == 404

    # Malformed payloads -> 400
    assert (
        client.post(
            "/api/projects/demo-app/refactor-audit",
            content=b"{bad json",
            headers={"Content-Type": "application/json"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/demo-app/refactor-audit",
            json=["not", "an", "object"],
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/demo-app/refactor-audit",
            json={"file_tickets": "yes"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/demo-app/refactor-audit/fix",
            json={"finding_ids": "not-a-list"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/demo-app/refactor-audit/loop/start",
            json={"target_severity": "extreme", "max_rounds": 3},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/demo-app/refactor-audit/loop/start",
            json={"target_severity": "medium", "max_rounds": 9},
        ).status_code
        == 400
    )


def test_standalone_visibility_proc_workloads_and_timeline_isolation(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=workspace,
        refactor_loops_dir=tmp_path / "refactor-loops",
        security_loops_dir=tmp_path / "security-loops",
        allow_insecure_bind=True,
    )

    # 1. Process detection handles CLI flags cleanly alongside security-audit
    procs = {
        4100: {
            "pid": 4100,
            "ppid": 1,
            "cpu": 12.0,
            "mem": 1.2,
            "rss_kb": 40960,
            "comm": "python3",
            "args": (
                f"uv run --script /usr/local/bin/nostromo-refactor-audit "
                f"--scope src/ --max-tickets 3 --min-severity medium {workspace / 'demo-app'}"
            ),
        },
        4101: {
            "pid": 4101,
            "ppid": 4100,
            "cpu": 5.0,
            "mem": 0.5,
            "rss_kb": 16384,
            "comm": "agy",
            "args": "/usr/local/bin/agy --print refactor",
        },
        4200: {
            "pid": 4200,
            "ppid": 1,
            "cpu": 8.0,
            "mem": 0.9,
            "rss_kb": 32768,
            "comm": "python3",
            "args": f"nostromo-security-audit {workspace / 'demo-app'}",
        },
    }
    roots = detect_standalone_agent_roots(procs, workspace)
    by_type = {r["agent_type"]: r for r in roots}
    assert "refactor-auditor" in by_type
    assert "security-auditor" in by_type
    assert by_type["refactor-auditor"]["agent_label"] == "Refactor Auditor"
    assert by_type["refactor-auditor"]["project"] == "demo-app"

    # 2. Active Agent Workloads surfaces both side by side without collision
    ps_stdout = "\n".join(
        f"{p['pid']} {p['ppid']} {p['cpu']} {p['mem']} {p['rss_kb']} {p['comm']} {p['args']}"
        for p in procs.values()
    )
    resources, _ = collect_agent_resources(settings, [], ps_stdout_override=ps_stdout)
    group_keys = {r.group_key for r in resources}
    assert "standalone:refactor-auditor:demo-app" in group_keys
    assert "standalone:security-auditor:demo-app" in group_keys
    ref_res = next(r for r in resources if r.group_key == "standalone:refactor-auditor:demo-app")
    assert ref_res.label == "Refactor Auditor · demo-app"
    assert "agy" in ref_res.child_tags

    # 3. Timeline shows REFACTOR-AUDIT & SECURITY-AUDIT in Standalone lane + runs.jsonl backfill
    now_dt = datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC)
    runs_jsonl = tmp_path / "runs.jsonl"
    runs_jsonl.write_text(
        json.dumps(
            {
                "ts": (now_dt - timedelta(minutes=30)).isoformat(),
                "project": "demo-app",
                "role": "refactor-auditor",
                "status": "ok",
                "notes": "Completed readability audit",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    live_standalone = [
        StandaloneAgentRun(
            run_id="security-auditor:demo-app",
            agent_type="security-auditor",
            agent_label="Security Auditor",
            project="demo-app",
            status="running",
            started_at=(now_dt - timedelta(minutes=3)).isoformat(),
            source="ui",
        ),
        StandaloneAgentRun(
            run_id="refactor-audit-loop:demo-app",
            agent_type="refactor-auditor",
            agent_label="Refactor Loop",
            project="demo-app",
            status="running",
            started_at=(now_dt - timedelta(minutes=2)).isoformat(),
            source="ui",
            summary="Cycle 1/3 · Auditing",
        ),
    ]
    tl = collect_timeline(
        settings,
        hours=2,
        now=now_dt,
        crew_timeline_path=tmp_path / "missing-tl.jsonl",
        crew_state_dir=tmp_path / "missing-state",
        runs_jsonl_path=runs_jsonl,
        transcripts_dir=tmp_path / "missing-tr",
        proc_net_dev_path=tmp_path / "missing-net",
        net_counters_path=tmp_path / "net.jsonl",
        standalone_runs=live_standalone,
    )
    standalone_lane = next((lane for lane in tl.lanes if lane.crew_id == "Standalone"), None)
    assert standalone_lane is not None
    stages = {(sp.stage, sp.role, sp.is_live) for sp in standalone_lane.spans}
    assert ("SECURITY-AUDIT", "security-auditor", True) in stages
    assert ("REFACTOR-AUDIT", "refactor-auditor", True) in stages
    assert ("REFACTOR-AUDIT", "refactor-auditor", False) in stages


def test_refactor_audit_modal_is_direct_body_child_not_nested_in_hidden_backdrop(
    tmp_path: Path,
) -> None:
    """Regression test for Cycle 1 P0: #ref-audit-backdrop must sit directly under <body>."""
    settings = DashboardSettings(
        workspace_dir=tmp_path / "ws",
        refactor_loops_dir=tmp_path / "refactor-loops",
        allow_insecure_bind=True,
    )
    app = create_app(settings=settings)
    client = TestClient(app)
    resp = client.get("/")
    assert resp.status_code == 200

    void_tags = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }

    class _BackdropParentTracker(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.stack: list[tuple[str, str, set[str]]] = []
            self.ancestors_by_id: dict[str, list[tuple[str, str, set[str]]]] = {}

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            attr_map = dict(attrs)
            elem_id = attr_map.get("id") or ""
            classes = set((attr_map.get("class") or "").split())
            if elem_id in {
                "ref-audit-backdrop",
                "sec-audit-backdrop",
                "design-studio-backdrop",
                "project-overview-backdrop",
            }:
                self.ancestors_by_id[elem_id] = list(self.stack)
            if tag not in void_tags:
                self.stack.append((tag, elem_id, classes))

        def handle_endtag(self, tag: str) -> None:
            for idx in range(len(self.stack) - 1, -1, -1):
                if self.stack[idx][0] == tag:
                    del self.stack[idx:]
                    break

    tracker = _BackdropParentTracker()
    tracker.feed(resp.text)

    for modal_id in (
        "ref-audit-backdrop",
        "sec-audit-backdrop",
        "design-studio-backdrop",
        "project-overview-backdrop",
    ):
        assert modal_id in tracker.ancestors_by_id, f"Missing #{modal_id} in rendered HTML"
        ancestors = tracker.ancestors_by_id[modal_id]
        assert [tag for tag, _eid, _cls in ancestors] == ["html", "body"], (
            f"#{modal_id} must be a direct child of <body>, got ancestors={ancestors!r}"
        )
        assert all("hidden" not in cls for _tag, _eid, cls in ancestors)


def test_refactor_audit_ticket_status_labels_human_readable_title_case() -> None:
    """Regression test for Cycle 1 P1: finding ticket chips render Title Case, not snake_case."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    app_js = materialized_app_js_path()
    shared_modal_js = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "nostromo_hq"
        / "static"
        / "js"
        / "audit-modal-shared.js"
    )
    ref_js = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "nostromo_hq"
        / "static"
        / "js"
        / "refactor-audit.js"
    )
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const fullJs = fs.readFileSync(process.argv[1], "utf8");
const refSrc =
  fs.readFileSync(process.argv[2], "utf8") + "\n" + fs.readFileSync(process.argv[3], "utf8");

function extractConstBlock(startRe, endRe) {
  const sm = startRe.exec(fullJs);
  if (!sm) throw new Error("Missing start marker " + startRe);
  const rest = fullJs.slice(sm.index);
  const em = endRe.exec(rest);
  if (!em) throw new Error("Missing end marker " + endRe);
  return rest.slice(0, em.index + em[0].length);
}

const labelHelpers = extractConstBlock(
  /  const TICKET_STATUS_LABELS =/,
  /  function formatTicketStatusLabel\(status\) \{[\s\S]*?\n  \}/
);

class Elem {
  constructor(tag, cls = "", text = "") {
    this.tagName = String(tag).toUpperCase();
    this.className = cls;
    this.textContent = text;
    this.children = [];
    this.attrs = {};
    this.classList = { toggle() {}, add() {}, remove() {} };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener() {}
}

function collectTexts(node, out = []) {
  if (node.textContent) out.push(node.textContent);
  for (const c of node.children || []) collectTexts(c, out);
  return out;
}

const refBody = new Elem("div");
const sandbox = {
  els: { refAuditBody: refBody },
  state: { projectModalOpen: false, projectModalProject: "demo-app" },
  document: { createElement(t) { return new Elem(t); } },
  window: { setInterval() { return 1; }, clearInterval() {} },
  el(t, c, txt) { return new Elem(t, c, txt); },
  clearNode(n) { n.children = []; n.textContent = ""; },
  replaceNodeChildren(n, ...kids) { n.children = kids; },
  setCustomTooltip() {},
  hideDarkTooltip() {},
  getLiveCrewRuns() { return []; },
  renderSecAuditMarkdown() {},
};

vm.createContext(sandbox);
vm.runInContext(
  labelHelpers + "\n" + refSrc +
    "\nthis.__t = { refAuditUi, renderRefactorAuditModalBody, formatRefTicketStatus };",
  sandbox
);
const t = sandbox.__t;
t.refAuditUi.project = "demo-app";
t.refAuditUi.reportData = {
  project: "demo-app",
  content: "",
  severity_counts: { critical: 1, high: 1, medium: 1, low: 1, info: 0, total: 4 },
  findings: [
    {
      id: "C1",
      severity: "critical",
      title: "Alpha",
      existing_ticket_id: "TKT-0991",
      existing_ticket_status: "in_progress",
    },
    {
      id: "H1",
      severity: "high",
      title: "Beta",
      existing_ticket_id: "TKT-0992",
      existing_ticket_status: "in_review",
    },
    {
      id: "M1",
      severity: "medium",
      title: "Gamma",
      existing_ticket_id: "TKT-0993",
      existing_ticket_status: "open",
    },
    {
      id: "L1",
      severity: "low",
      title: "Delta",
      existing_ticket_id: "TKT-0994",
      existing_ticket_status: "done",
    },
  ],
};
t.renderRefactorAuditModalBody();
const texts = collectTexts(refBody);
const dump = JSON.stringify(texts);
assert(texts.includes("TKT-0991 · In Progress ↗"), "Expected In Progress, got: " + dump);
assert(texts.includes("TKT-0992 · In Review ↗"), "Expected In Review, got: " + dump);
assert(texts.includes("TKT-0993 · Open ↗"), "Expected Open, got: " + dump);
assert(texts.includes("TKT-0994 · Done ↗"), "Expected Done, got: " + dump);
assert(!texts.some((x) => /in_progress|in_review/.test(x)), "Raw snake_case leaked: " + dump);
assert.strictEqual(t.formatRefTicketStatus("blocked"), "Blocked");
console.log("OK");
"""
    proc = subprocess.run(
        [node, "-e", script, str(app_js), str(shared_modal_js), str(ref_js)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Node check failed:\n{proc.stdout}\n{proc.stderr}"
    assert "OK" in proc.stdout


def test_refactor_audit_css_mobile_wrap_prose_scaling_and_tap_targets() -> None:
    """Regression test for Cycle 2 UI findings: mobile action wrap, A+ prose scaling, 34px taps."""
    import re

    css_dir = Path(__file__).resolve().parent.parent / "src" / "nostromo_hq" / "static" / "css"
    css = (
        (css_dir / "audit-loop-shared.css").read_text(encoding="utf-8")
        + "\n"
        + (css_dir / "refactor-audit.css").read_text(encoding="utf-8")
    )

    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)
    assert not re.search(r"\b(?:rgba?|hsla?)\(", css)

    ref_meta_match = re.search(
        r"\.project-modal-ref-primary-row\s+\.project-modal-design-meta\s*\{([^}]+)\}", css
    )
    assert ref_meta_match is not None
    assert "flex: 1 1 auto" in ref_meta_match.group(1)
    assert "flex-wrap: wrap" in ref_meta_match.group(1)

    ref_actions_match = re.search(r"\.project-modal-ref-actions\s*\{([^}]+)\}", css)
    assert ref_actions_match is not None
    block = ref_actions_match.group(1)
    assert "flex: 0 0 auto" in block and "max-width: 100%" in block and "flex-wrap: wrap" in block

    base_prose = re.search(r"\.ref-audit-body\s+\.md-prose\s*\{[^}]*font-size:\s*([\d.]+)px", css)
    lg_prose = re.search(
        r"\.ref-audit-body\.is-font-lg\s+\.md-prose\s*\{[^}]*font-size:\s*([\d.]+)px", css
    )
    xl_prose = re.search(
        r"\.ref-audit-body\.is-font-xl\s+\.md-prose\s*\{[^}]*font-size:\s*([\d.]+)px", css
    )
    assert base_prose and lg_prose and xl_prose
    assert float(base_prose.group(1)) < float(lg_prose.group(1)) < float(xl_prose.group(1))

    mobile_idx = css.find("@media (max-width: 720px)")
    assert mobile_idx != -1
    mobile_css = css[mobile_idx:]
    for selector in (
        ".project-modal-ref-actions",
        ".ref-audit-font-btn",
        ".ref-finding-actions .workload-resource-ticket",
        "min-height: 34px",
    ):
        assert selector in mobile_css


def test_refactor_audit_report_fetch_guards_stale_project_switch() -> None:
    """Async report load must ignore stale responses/errors after switching projects or closing."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    shared_modal_js = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "nostromo_hq"
        / "static"
        / "js"
        / "audit-modal-shared.js"
    )
    ref_js = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "nostromo_hq"
        / "static"
        / "js"
        / "refactor-audit.js"
    )
    script = r"""
const fs = require("fs"), vm = require("vm"), assert = require("assert");
const refSrc =
  fs.readFileSync(process.argv[1], "utf8") + "\n" + fs.readFileSync(process.argv[2], "utf8");
class E {
  constructor(t = "div", c = "", x = "") {
    this.tagName = t.toUpperCase(); this.className = c; this.textContent = x;
    this.children = []; this.attrs = {}; this.classList = { toggle() {}, add() {}, remove() {} };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener() {}
  focus() {}
}
const pending = [], badge = new E("span"), feedback = new E("div"), body = new E("div");
const sandbox = {
  els: {
    refAuditBackdrop: new E(), refAuditModal: new E(), refAuditProjectBadge: badge,
    refAuditUpdatedMeta: new E("span"), refAuditFeedback: feedback, refAuditBody: body,
  },
  state: { projectModalOpen: true, projectModalProject: "proj-a" },
  document: { createElement: (t) => new E(t) },
  window: { setInterval: () => 1, clearInterval() {} },
  el: (t, c, x) => new E(t, c, x),
  clearNode: (n) => { n.children = []; n.textContent = ""; },
  replaceNodeChildren: (n, ...k) => { n.children = k; },
  setCustomTooltip() {}, hideDarkTooltip() {},
  getLiveCrewRuns: () => [], renderSecAuditMarkdown() {},
  fetch: (url) => new Promise((resolve, reject) => pending.push({ url, resolve, reject })),
};
vm.createContext(sandbox);
const tail =
  "\nthis.__t = { refAuditUi, openProjectRefactorAuditReport, closeRefactorAuditModal };";
vm.runInContext(refSrc + tail, sandbox);
const { refAuditUi, openProjectRefactorAuditReport, closeRefactorAuditModal } = sandbox.__t;
const okResp = (project, content) => ({
  ok: true, json: async () => ({ project, findings: [], content }),
});
(async () => {
  const p1 = openProjectRefactorAuditReport("proj-a");
  const p2 = openProjectRefactorAuditReport("proj-b");
  pending[0].resolve(okResp("proj-a", "stale"));
  pending[1].resolve(okResp("proj-b", "fresh"));
  await Promise.all([p1, p2]);
  assert.strictEqual(refAuditUi.reportData.project, "proj-b");
  assert.strictEqual(badge.textContent, "proj-b");
  const p3 = openProjectRefactorAuditReport("proj-c");
  closeRefactorAuditModal({ restoreFocus: false });
  pending[2].reject(new Error("stale failure"));
  await p3;
  assert.strictEqual(feedback.className, "alert-banner hidden");
  console.log("OK");
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run(
        [node, "-e", script, str(shared_modal_js), str(ref_js)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Node check failed:\n{proc.stdout}\n{proc.stderr}"
    assert "OK" in proc.stdout
