"use strict";

const longPaddingLines = [
  "Line 1: Full reproduction steps and stack trace details for developer review.",
  "Line 2: Checked desktop 1440x900 and mobile 390x844 viewports thoroughly.",
  "Line 3: Verified contrast ratios and ARIA landmarks across active states.",
  "Line 4: Verified polling behavior does not reset state or scroll position.",
  "Line 5: Extra diagnostic evidence ensuring clamped markdown exceeds 4 lines and 280 chars.",
].join("\n\n");

function mkEntry(id, ticketId, role, kind, content, createdAt, extra = {}) {
  return { id, ticket_id: ticketId, role, kind, content, created_at: createdAt, ...extra };
}

// Build rich multi-ticket dataset covering all ACs & GÖDEL Probes 1..6
const ticketsById = {
  // 1. Cycle 1 running -> NO spotlight
  "1": {
    id: 1,
    ticket_key: "TKT-0101",
    project: "nostromo-hq",
    type: "feature",
    title: "Cycle 1 clean run",
    description: "Initial Cycle 1 development.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:05:00+01:00",
    context: [
      mkEntry(101, 1, "boss", "comment", "Spec ready.", "2026-12-10T01:01:00+01:00"),
    ],
  },

  // 2. Cycle 2 (autopilot, friction_summary: null), QA FAIL + UI PASS, 12 entries (Probe 4)
  "2": {
    id: 2,
    ticket_key: "TKT-0102",
    project: "nostromo-hq",
    type: "feature",
    title: "Autopilot C2 QA fail + deep timeline",
    description: "Deep timeline test.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      mkEntry(200, 2, "boss", "comment", "Kickoff discussion.", "2026-12-10T01:00:00+01:00"),
      mkEntry(
        201, 2, "system", "status_change",
        "Status changed from open to in_progress", "2026-12-10T01:02:00+01:00"
      ),
      mkEntry(202, 2, "dev", "dev_handoff", "Cycle 1 handoff.", "2026-12-10T01:10:00+01:00"),
      // Index 3: Failing QA report hidden behind DEFAULT_BOSS_DIALOGUE_LIMIT = 5 & clamped
      {
        id: 203,
        ticket_id: 2,
        role: "qa",
        kind: "qa_report",
        artifact_path: ".agent-board/QA_REPORT.md",
        content:
          "# QA Report — TKT-0102 (Cycle 1)\n\n" +
          "- **Verdict:** **Verdict: FAIL**\n\n" +
          "## Blocking Defects\n\n" +
          "### DEF-1 (Blocking — High): Jump handler missing in `app.js` when truncated\n\n" +
          longPaddingLines,
        created_at: "2026-12-10T01:20:00+01:00",
      },
      {
        id: 204,
        ticket_id: 2,
        role: "ui_grader",
        kind: "ui_grade",
        artifact_path: ".agent-board/UI_GRADE.md",
        content:
          "# UI Grade (Cycle 1)\n\n**Verdict: PASS**\n\n" +
          "All visual checks green; no fail states found.",
        created_at: "2026-12-10T01:25:00+01:00",
      },
      mkEntry(205, 2, "system", "git_event", "Commit 1a2b3c4", "2026-12-10T01:30:00+01:00"),
      mkEntry(206, 2, "system", "note", "Progress log 1", "2026-12-10T01:35:00+01:00"),
      mkEntry(207, 2, "system", "note", "Progress log 2", "2026-12-10T01:40:00+01:00"),
      mkEntry(208, 2, "system", "note", "Progress log 3", "2026-12-10T01:45:00+01:00"),
      mkEntry(209, 2, "system", "note", "Progress log 4", "2026-12-10T01:50:00+01:00"),
      mkEntry(210, 2, "system", "note", "Progress log 5", "2026-12-10T01:55:00+01:00"),
      mkEntry(211, 2, "user", "comment", "Thanks for fixing!", "2026-12-10T01:59:00+01:00"),
    ],
  },

  // 3. Cycle 2 (cli, friction_summary: null), QA PASS + UI FAIL (Tier 2 list item)
  "3": {
    id: 3,
    ticket_key: "TKT-0103",
    project: "nostromo-hq",
    type: "feature",
    title: "CLI C2 UI fail + QA pass",
    description: "CLI run test.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [
      {
        id: 301,
        ticket_id: 3,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 1)\n\nVerdict: PASS\n\n" +
          "All tests passed; checked FAIL recovery path.",
        created_at: "2026-12-10T01:15:00+01:00",
      },
      {
        id: 302,
        ticket_id: 3,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 1)\n\n- **Verdict:** **FAIL**\n\n" +
          "- **Defect (Blocking — Mobile):** Jump button tap target is 24px on `390x844`" +
          " viewport\n\n" +
          longPaddingLines,
        created_at: "2026-12-10T01:20:00+01:00",
      },
    ],
  },

  // 4. Cycle 2 (ui, generic friction_summary), BOTH QA FAIL & UI FAIL (Tier 3 + Tier 1)
  "4": {
    id: 4,
    ticket_key: "TKT-0104",
    project: "nostromo-hq",
    type: "feature",
    title: "UI C2 dual fail",
    description: "Both gates failed.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [
      {
        id: 401,
        ticket_id: 4,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 1)\n\n**Verdict: FAIL**\n\n" +
          "| Criterion | Status | Notes |\n" +
          "| --- | --- | --- |\n" +
          "| **AC-1** | **PASS** | Verified failure state |\n" +
          "| **AC-2** | **FAIL** | Missing defect headline extractor for table rows |\n\n" +
          longPaddingLines,
        created_at: "2026-12-10T01:15:00+01:00",
      },
      {
        id: 402,
        ticket_id: 4,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 1)\n\nVerdict: FAIL\n\n" +
          "### UI-DEF-1: Spotlight exceeds desktop height budget and clips secondary button" +
          " label\n\n" +
          longPaddingLines,
        created_at: "2026-12-10T01:20:00+01:00",
      },
    ],
  },

  // 5. GÖDEL Probe 1: Cycle 3 (max_cycles: 4), C1 QA FAIL + C1 UI PASS -> C2 QA PASS + C2 UI FAIL
  "5": {
    id: 5,
    ticket_key: "TKT-0105",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 1 multi-cycle stale report",
    description: "Must never resurrect C1 QA FAIL.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 501,
        ticket_id: 5,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n" +
          "### DEF-1: Old Cycle 1 QA bug must never resurrect",
        created_at: "2026-12-10T01:10:00+01:00",
      },
      {
        id: 502,
        ticket_id: 5,
        role: "ui_grader",
        kind: "ui_grade",
        content: "# UI Grade (Cycle 1)\n\nVerdict: PASS\n\nClean Cycle 1 UI.",
        created_at: "2026-12-10T01:12:00+01:00",
      },
      {
        id: 503,
        ticket_id: 5,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 2)\n\nVerdict: PASS\n\nCycle 1 QA bug fixed; zero failures.",
        created_at: "2026-12-10T01:40:00+01:00",
      },
      {
        id: 504,
        ticket_id: 5,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 2)\n\nVerdict: FAIL\n\n" +
          "### UI-2: Cycle 2 horizontal overflow on 390px",
        created_at: "2026-12-10T01:45:00+01:00",
      },
    ],
  },

  // 6. Arbitrary high cycle: Cycle 4 (max_cycles: 5)
  "6": {
    id: 6,
    ticket_key: "TKT-0106",
    project: "nostromo-hq",
    type: "feature",
    title: "Cycle 4 arbitrary max_cycles 5",
    description: "Dynamic prevCycle=3.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 601,
        ticket_id: 6,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 3)\n\nVerdict: FAIL\n\n" +
          "### Probe 3 (FAIL): Timer race on Cycle 3",
        created_at: "2026-12-10T01:50:00+01:00",
      },
    ],
  },

  // 7. Arbitrary high cycle: Cycle 5 (max_cycles: 6), unstructured FAIL -> fallback + jump btn
  "7": {
    id: 7,
    ticket_key: "TKT-0107",
    project: "nostromo-hq",
    type: "feature",
    title: "Cycle 5 fallback with unstructured fail report",
    description: "Dynamic prevCycle=4.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 701,
        ticket_id: 7,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 4)\n\nVerdict: FAIL\n\n" +
          "General prose without any structured defect heading or table.",
        created_at: "2026-12-10T01:50:00+01:00",
      },
    ],
  },

  // 8. Cycle 2 with NO failing report at all -> fallback + 0 jump buttons
  "8": {
    id: 8,
    ticket_key: "TKT-0108",
    project: "nostromo-hq",
    type: "feature",
    title: "Cycle 2 no failing report",
    description: "Fallback with 0 jump buttons.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      mkEntry(801, 8, "boss", "comment", "Spec attached.", "2026-12-10T01:00:00+01:00"),
    ],
  },

  // 9. GÖDEL Probe 2: Reopened ticket + skip_ui: true
  "9": {
    id: 9,
    ticket_key: "TKT-0109",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 2 reopened ticket + skip_ui",
    description: "Ignore pre-reopen reports and ui_grade when skip_ui=true.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T03:00:00+01:00",
    context: [
      {
        id: 901,
        ticket_id: 9,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n" +
          "### DEF-9: Pre-reopen QA defect must be ignored",
        created_at: "2026-12-10T01:10:00+01:00",
      },
      {
        id: 902,
        ticket_id: 9,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 1)\n\nVerdict: FAIL\n\n" +
          "### UI-9: Pre-reopen UI defect must be ignored",
        created_at: "2026-12-10T01:15:00+01:00",
      },
      {
        id: 903,
        ticket_id: 9,
        role: "system",
        kind: "status_change",
        content: "Status changed from done to open",
        created_at: "2026-12-10T02:00:00+01:00",
      },
      {
        id: 904,
        ticket_id: 9,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 1)\n\nVerdict: FAIL\n\n" +
          "### UI-10: Post-reopen UI defect must be ignored when skip_ui=true",
        created_at: "2026-12-10T02:20:00+01:00",
      },
    ],
  },

  // 10. GÖDEL Probe 3a: BOSS-SHIP active on Cycle 2 -> dismissed
  "10": {
    id: 10,
    ticket_key: "TKT-0110",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 3 BOSS-SHIP dismissal",
    description: "Dismissed when BOSS-SHIP is active.",
    status: "in_review",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1001,
        ticket_id: 10,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-1: Earlier fail",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },

  // 11. GÖDEL Probe 3b: stage_history verify passed for current_cycle -> dismissed
  "11": {
    id: 11,
    ticket_key: "TKT-0111",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 3 stage_history verify passed",
    description: "Dismissed when Cycle 2 verify passed.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1101,
        ticket_id: 11,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-1: Earlier fail",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },

  // 12. GÖDEL Probe 3c: detail.status === "done" -> dismissed
  "12": {
    id: 12,
    ticket_key: "TKT-0112",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 3 done status dismissal",
    description: "Dismissed when ticket is done.",
    status: "done",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1201,
        ticket_id: 12,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-1: Earlier fail",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },

  // 13. GÖDEL Probe 3d: status === "failed" on Cycle 2 -> strict red .is-danger precedence
  "13": {
    id: 13,
    ticket_key: "TKT-0113",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 3 failed terminal precedence",
    description: "Failed run on Cycle 2 keeps red danger banner.",
    status: "blocked",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1301,
        ticket_id: 13,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-1: Earlier fail",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },

  // 14. GÖDEL Probe 3e: context has passing Cycle 2 QA + UI reports -> dismissed
  "14": {
    id: 14,
    ticket_key: "TKT-0114",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 3 context current-cycle pass dismissal",
    description: "Dismissed when C2 QA + UI both pass in context.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1401,
        ticket_id: 14,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report — TKT-0114 (Cycle 2)\n\nVerdict: PASS\n\nAll tests green.",
        created_at: "2026-12-10T01:40:00+01:00",
      },
      {
        id: 1402,
        ticket_id: 14,
        role: "ui_grader",
        kind: "ui_grade",
        content: "# UI Grade — TKT-0114 (Cycle 2)\n\nVerdict: PASS\n\nAll visual checks green.",
        created_at: "2026-12-10T01:42:00+01:00",
      },
    ],
  },

  // 15. GÖDEL Probe 5: Adversarial XSS, unbalanced backticks, Non-Blocking skip, PASS w/ FAIL
  "15": {
    id: 15,
    ticket_key: "TKT-0115",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 5 adversarial XSS & Non-Blocking",
    description: "Adversarial content safety.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1501,
        ticket_id: 15,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 1)\n\n**Verdict: FAIL**\n\n" +
          "## Non-Blocking Suggestions\n\n" +
          "### DEF-0: Non-blocking nit must be skipped\n\n" +
          "## Blocking Defects\n\n" +
          "### DEF-1 (Blocking): Handle <img src=x onerror=alert(1)> " +
          "<script>alert(2)</script> `unbalanced\n",
        created_at: "2026-12-10T01:20:00+01:00",
      },
      {
        id: 1502,
        ticket_id: 15,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 1)\n\n- **Verdict:** **PASS**\n\n" +
          "Checked that FAIL and DEF-99 prose mentions never trigger false failures.",
        created_at: "2026-12-10T01:22:00+01:00",
      },
    ],
  },

  // 16. Legacy running run with missing current_cycle + friction_summary -> preserves "⚠ Fix Loop"
  "16": {
    id: 16,
    ticket_key: "TKT-0116",
    project: "nostromo-hq",
    type: "feature",
    title: "Legacy fix-loop fallback",
    description: "Missing current_cycle preserves legacy banner.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [],
  },
  // 17. Succeeded run on Cycle 2 with stale friction_summary -> dismissed
  "17": {
    id: 17,
    ticket_key: "TKT-0117",
    project: "nostromo-hq",
    type: "feature",
    title: "Succeeded run dismissal",
    description: "Succeeded run hides spotlight.",
    status: "in_review",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1701,
        ticket_id: 17,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-1: Earlier fail",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },
  // 18. skip_ui: true with passing Cycle 2 QA verdict in context -> dismissed
  "18": {
    id: 18,
    ticket_key: "TKT-0118",
    project: "nostromo-hq",
    type: "feature",
    title: "skip_ui C2 QA pass dismissal",
    description: "Dismissed when skip_ui=true and Cycle 2 QA passed.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1801,
        ticket_id: 18,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 2)\n\n- **Verdict:** **PASS**\n\nAll tests pass.",
        created_at: "2026-12-10T01:40:00+01:00",
      },
    ],
  },
};

const crewRuns = [
  {
    ticket_id: 1, ticket_key: "TKT-0101", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 1, max_cycles: 3,
    current_stage: "DEV-C1", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 2, ticket_key: "TKT-0102", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 3, ticket_key: "TKT-0103", project: "nostromo-hq",
    status: "running", source: "cli", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 4, ticket_key: "TKT-0104", project: "nostromo-hq",
    status: "running", source: "ui", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: "Fix loop 2/3: QA & UI Grader failed Cycle 1 → Dev fixing",
    failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 5, ticket_key: "TKT-0105", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 3, max_cycles: 4,
    current_stage: "DEV-C3", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 6, ticket_key: "TKT-0106", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 4, max_cycles: 5,
    current_stage: "DEV-C4", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 7, ticket_key: "TKT-0107", project: "nostromo-hq",
    status: "running", source: "cli", current_cycle: 5, max_cycles: 6,
    current_stage: "DEV-C5", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 8, ticket_key: "TKT-0108", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 9, ticket_key: "TKT-0109", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: true,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T02:05:00+01:00",
  },
  {
    ticket_id: 10, ticket_key: "TKT-0110", project: "nostromo-hq",
    status: "running", source: "ui", current_cycle: 2, max_cycles: 3,
    current_stage: "BOSS-SHIP", active_roles: ["boss"], skip_ui: false,
    friction_summary: "Fix loop 2/3: QA failed Cycle 1 → Dev fixing",
    failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 11, ticket_key: "TKT-0111", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "QA-C2", active_roles: [], skip_ui: false,
    friction_summary: null, failure_reason: null,
    stage_history: [
      { stage: "QA-C2", role: "qa", step: "verify", cycle: 2, status: "passed", verdict: "pass" },
      {
        stage: "UI-GRADER-C2", role: "ui-grader", step: "verify",
        cycle: 2, status: "passed", verdict: "pass",
      },
    ],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 12, ticket_key: "TKT-0112", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 13, ticket_key: "TKT-0113", project: "nostromo-hq",
    status: "failed", source: "autopilot", current_cycle: 2, max_cycles: 3,
    exit_code: 2, current_stage: "MERGE-CONFLICT", active_roles: [], skip_ui: false,
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: "Non-tiny merge conflict on src/nostromo_hq/static/app.js",
    stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 14, ticket_key: "TKT-0114", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "QA-C2", active_roles: ["qa"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 15, ticket_key: "TKT-0115", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 16, ticket_key: "TKT-0116", project: "nostromo-hq",
    status: "running", source: "ui",
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: "Fix loop 2/3: QA failed Cycle 1 → Dev fixing",
    failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 17, ticket_key: "TKT-0117", project: "nostromo-hq",
    status: "succeeded", source: "ui", current_cycle: 2, max_cycles: 3,
    current_stage: "DONE", active_roles: [], skip_ui: false,
    friction_summary: "Resolved on Cycle 2 (after Cycle 1 QA failure)",
    failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 18, ticket_key: "TKT-0118", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "QA-C2", active_roles: ["qa"], skip_ui: true,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
];

function buildDashboardPayload() {
  return {
    generated_at: "2026-12-10T03:15:00+01:00",
    git_commit: "9c7a34a",
    metrics: { status: "ok", source: "test" },
    workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
    telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok",
      source: "test",
      total: Object.keys(ticketsById).length,
      by_status: { in_progress: 13, in_review: 1, blocked: 1, done: 1 },
      projects: ["nostromo-hq"],
      tickets: Object.values(ticketsById).map(({ context, ...summary }) => summary),
    },
    crew: {
      status: "ok",
      active_projects: ["nostromo-hq"],
      max_concurrent_crews: 2,
      runs: crewRuns,
    },
  };
}


module.exports = { ticketsById, crewRuns, buildDashboardPayload };
