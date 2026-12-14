"""QA GÖDEL Check adversarial regression tests for TKT-0023.

Probes unstated invariants and boundary paradoxes outside the Developer's own suite:
1. Full real-world note pattern replay & zero green partial/fail/zero/overflow chip safety.
2. Sentinel (`\\uE000`) collision, punctuation-only non-blank fallback, prototype-pollution/XSS
   safety, Unicode/emoji preservation, and 15k-18k char linear-time ReDoS torture matrix.
3. Long (> 140 char) meta-only row clamp/expand/refresh/collapse lifecycle and duplicate-note
   `dupIdx` expansion key isolation.
4. CSS cascade specificity (`.hidden !important` vs `.note-activity-row`, desktop vs `<= 640px`
   mobile rules, `.data-table` scoping, `78ch` prose boundary, and 4-surface WCAG AA contrast).
5. Static content-hash cache revalidation, byte parity, zero external URLs, zero unsafe sinks, and
   zero native `title` attributes across HTML and JS.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
    materialized_styles_css_path,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "src" / "nostromo_hq" / "static"


def _make_client(tmp_path: Path) -> TestClient:
    runs_file = tmp_path / "runs.jsonl"
    runs_file.write_text("", encoding="utf-8")
    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=runs_file,
        crew_log_dir=tmp_path / "logs",
        crew_state_dir=tmp_path / "state",
        tickets_api_url="http://127.0.0.1:1",
    )
    return TestClient(create_app(settings))


def _find_node_binary() -> str:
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
    raise AssertionError("Node.js runtime not found for V8 runtime verification")


def _extract_js_block(js: str, start_marker: str, end_marker: str) -> str:
    start = js.index(start_marker)
    end = js.index(end_marker, start)
    return js[start:end]


def _extract_js_function(js: str, fn_name: str) -> str:
    marker = f"function {fn_name}("
    start = js.index(marker)
    brace_start = js.index("{", start)
    depth = 0
    for idx in range(brace_start, len(js)):
        ch = js[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return js[start : idx + 1]
    raise AssertionError(f"Could not find closing brace for {fn_name}")


def _run_node_json(script: str) -> dict[str, object]:
    node_bin = _find_node_binary()
    result = subprocess.run(
        [node_bin, "-e", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, (
        f"Node script failed (rc={result.returncode}):\n"
        f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _blend_rgba(
    fg_rgb: tuple[float, float, float], alpha: float, bg_rgb: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        fg_rgb[0] * alpha + bg_rgb[0] * (1.0 - alpha),
        fg_rgb[1] * alpha + bg_rgb[1] * (1.0 - alpha),
        fg_rgb[2] * alpha + bg_rgb[2] * (1.0 - alpha),
    )


def _rel_luminance(rgb: tuple[float, float, float]) -> float:
    def _ch(val: float) -> float:
        s = val / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _ch(rgb[0]) + 0.7152 * _ch(rgb[1]) + 0.0722 * _ch(rgb[2])


def _contrast_ratio(
    fg_rgb: tuple[float, float, float], bg_rgb: tuple[float, float, float]
) -> float:
    l1 = _rel_luminance(fg_rgb)
    l2 = _rel_luminance(bg_rgb)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def test_godel_probe1_corpus_replay_nonpass_safety_and_branch_slug_protection() -> None:
    """GÖDEL Probe 1: Corpus patterns yield zero debris, zero green non-pass chips, intact slugs."""
    js = (materialized_app_js_path()).read_text(encoding="utf-8")
    parser_slice = _extract_js_block(
        js, "const RUN_NOTE_TOKEN_RE =", "function buildActivityNoteRow("
    )

    corpus_cases = [
        "[TKT-0014] [cce59e8] : full-width agent reports ; 185/185 pytest + ruff pass.",
        "TKT-0028 C1 (d9732f4): PATCH proxy, ?v=17; 309 tests pass.",
        "TKT-0031 C2 PASS (afc82e7+63b95b2): 66/66 pytest, ruff clean; 4 probes pass.",
        "TKT-0008 QA FAIL (Cycle 1): ruff ok, 52/54 pytest; 4 probes found desync.",
        "TKT-0031 C1 FAIL (a1e7e82): 63/65 pass; 5 GODEL probes found 2 flaws.",
        (
            "Cycle 1 for TKT-0001 on feat/TKT-0001-add-ticket-status-summary-bar (75a5114): "
            "implemented TicketDatabase.get_stats() and GET /api/stats."
        ),
        (
            "Dev Cycle 1 for TKT-0005 on feat/TKT-0005-show-live-active-crew-role "
            "(commit ac38c4f): added parse_crew_log() and 5-step stepper."
        ),
        "Planned TKT-0028 (base f929bfc): one-click Reopen Ticket button.",
        (
            "QA review of TKT-0008 (dfa4995 vs main 12acdbc): 0/0 tests, "
            "54/52 pytest, 5/5 tests failed, 3 tests failed, 0 tests passed."
        ),
        "TKT-0023 (afc82e7+63b95b2) -> 0/0 tests",
        "[TKT-0014] [cce59e8] : ; 52/54 pytest + ",
        (
            "TKT-0023: false-positive guards #1a2b3c4 feat/1a2b3c4-slug foo_1a2b3c4 "
            "defaced 1234567 1440x900 5.95:1 1/3 MYTKT-0023 tkt-0023."
        ),
        (
            "TKT-0023: secondary ticket TKT-0024 kept while duplicate TKT-0023 "
            "deduplicated (cce59e8, cce59e8, 185/185 pytest, 185/185 pytest)."
        ),
    ]

    payload = _run_node_json(
        f"""
        {parser_slice}
        const cases = {json.dumps(corpus_cases)};
        const results = cases.map((raw) => ({{ raw, parsed: parseActivityNoteParts(raw) }}));
        process.stdout.write(JSON.stringify({{ results }}));
        """
    )

    results = payload["results"]
    assert isinstance(results, list) and len(results) == len(corpus_cases)

    for entry in results:
        raw = entry["raw"]
        parsed = entry["parsed"]
        summary = parsed["summary"]
        tests = parsed["tests"]

        # Zero orphan leading/trailing/adjacent punctuation debris.
        assert not re.match(r"^\s*[:;,+&|·—–]", summary), f"Leading debris in {summary!r}"
        assert not re.search(r"[:;,+&|·—–]\s*$", summary), f"Trailing debris in {summary!r}"
        assert not re.search(r"[:;]\s*[,;]|,\s*,|;\s*;", summary), f"Double sep in {summary!r}"
        assert "  " not in summary, f"Double space in {summary!r}"
        assert "[]" not in summary and "(+)" not in summary, f"Empty wrapper in {summary!r}"
        # Only legitimate method calls (get_stats(), parse_crew_log()) may contain "()".
        summary_without_calls = re.sub(r"[A-Za-z_]\w*\(\)", "", summary)
        assert "()" not in summary_without_calls, f"Orphan () in {summary!r}"

        # Zero partial/zero/overflow/failing test chips styled green.
        for chip in tests:
            text = chip["text"]
            cls = chip["cls"]
            ratio_m = re.match(r"^(\d+)/(\d+)\b", text)
            count_m = re.match(r"^(\d+)\s+", text)
            is_nonpass = bool(re.search(r"\b(?:fail|error|skip)", text, re.I))
            if ratio_m:
                passed, total = int(ratio_m.group(1)), int(ratio_m.group(2))
                if total == 0 or passed != total or is_nonpass:
                    assert cls == "note-token note-token-tests-partial", (
                        f"Unsafe green chip for {text!r}: {cls}"
                    )
            elif count_m and (int(count_m.group(1)) == 0 or is_nonpass):
                assert cls == "note-token note-token-tests-partial", (
                    f"Unsafe green chip for {text!r}: {cls}"
                )

        # Branch slugs with TKT-XXXX must stay intact in summary.
        for slug in (
            "feat/TKT-0001-add-ticket-status-summary-bar",
            "feat/TKT-0005-show-live-active-crew-role",
        ):
            if slug in raw:
                assert slug in summary, f"Branch slug corrupted: {slug!r} not in {summary!r}"

    # Verify false-positive trap row extracted ONLY TKT-0023 and zero SHAs/tests.
    trap_res = results[11]["parsed"]
    assert trap_res["leadTicket"] == "TKT-0023"
    assert trap_res["shas"] == []
    assert trap_res["tests"] == []
    for token in (
        "#1a2b3c4",
        "feat/1a2b3c4-slug",
        "foo_1a2b3c4",
        "defaced",
        "1234567",
        "1440x900",
        "5.95:1",
        "1/3",
        "MYTKT-0023",
        "tkt-0023",
    ):
        assert token in trap_res["summary"]

    # Verify deduplication & secondary ticket retention.
    dedup_res = results[12]["parsed"]
    assert dedup_res["leadTicket"] == "TKT-0023"
    assert dedup_res["shas"] == ["cce59e8"]
    assert [t["text"] for t in dedup_res["tests"]] == ["185/185 pytest"]
    assert "TKT-0024" in dedup_res["summary"]


def test_godel_probe2_sentinel_collision_punctuation_fallback_xss_unicode_and_redos() -> None:
    """GÖDEL Probe 2: Sentinel collision, punctuation-only non-blank fallback, XSS, & ReDoS."""
    js = (materialized_app_js_path()).read_text(encoding="utf-8")
    parser_and_row = _extract_js_block(
        js, "const RUN_NOTE_TOKEN_RE =", "function createClampableNote("
    )

    payload = _run_node_json(
        f"""
        function createMockEl(tag, className, text) {{
          const node = {{
            tagName: tag.toUpperCase(),
            className: className || "",
            textContent: text === undefined || text === null ? "" : String(text),
            children: [],
            classList: {{
              add(...cls) {{
                const set = new Set(node.className.split(/\\s+/).filter(Boolean));
                cls.forEach((c) => set.add(c));
                node.className = Array.from(set).join(" ");
              }},
            }},
            appendChild(child) {{
              node.children.push(child);
              return child;
            }},
          }};
          return node;
        }}
        function el(tag, className, text) {{
          return createMockEl(tag, className, text);
        }}

        {parser_and_row}

        // 1. Private-use sentinel collision (literal \\uE000 / \\uE0000 / \\uE00000 in note)
        const sentinelInput = "\\uE000\\uE0000\\uE00000 TKT-0023 (cce59e8): kept \\uE000 intact";
        const sentinelRes = parseActivityNoteParts(sentinelInput);

        // 2. Punctuation-only inputs must NOT render empty/blank in buildActivityNoteRow
        const punctOnlyRows = ["---", "...", "()", ":::"]
          .map((raw) => {{
            const built = buildActivityNoteRow(raw, {{}});
            return {{
              raw,
              hasProse: Boolean(built.proseEl),
              renderedText: built.proseEl
                ? built.proseEl.children.map((c) => c.textContent).join("")
                : "",
            }};
          }});

        // 3. Prototype pollution keys, XSS payloads, and Unicode/emoji
        const xssInput =
          "TKT-0023 __proto__ constructor toString <script>alert(1)</script> " +
          "<svg onload=alert(1)> GÖDEL 🚀 (cce59e8): 52/54 pytest";
        const xssBuilt = buildActivityNoteRow(xssInput, {{}});
        const xssSummaryNode = xssBuilt.proseEl.children.find(
          (c) => c.className === "note-summary-text"
        );
        const xssTags = [];
        (function walk(n) {{
          xssTags.push(n.tagName);
          (n.children || []).forEach(walk);
        }})(xssBuilt.rowEl);

        // 4. 15k-18k char ReDoS torture timings
        const tortures = [
          ["unclosed-parens-15k", "(".repeat(15000) + "TKT-0023 cce59e8 10/10 pytest"],
          ["nested-filler-18k", "(base main ".repeat(1500) + "cce59e8" + ")".repeat(1500)],
          ["unclosed-backticks-15k", "`".repeat(15000) + " cce59e8"],
          ["alternating-backticks-15k", "`cce59e8` ".repeat(1500)],
          ["sep-flood-16k", " : ; , + & ".repeat(1500) + "TKT-0023 cce59e8"],
          ["dangling-prep-14k", "of for on at from ".repeat(800) + "TKT-0023: ok"],
        ].map(([name, input]) => {{
          const cpuStart = process.cpuUsage();
          const res = parseActivityNoteParts(input);
          const cpuDelta = process.cpuUsage(cpuStart);
          const ms = (cpuDelta.user + cpuDelta.system) / 1000;
          return {{ name, ms, leadTicket: res.leadTicket, shas: res.shas.length }};
        }});

        process.stdout.write(JSON.stringify({{
          sentinelRes,
          punctOnlyRows,
          xssSummaryText: xssSummaryNode ? xssSummaryNode.textContent : "",
          xssTags,
          tortures,
        }}));
        """
    )

    sentinel_res = payload["sentinelRes"]
    assert sentinel_res["leadTicket"] == "TKT-0023"
    assert sentinel_res["shas"] == ["cce59e8"]
    assert "\ue000\ue0000\ue00000" in sentinel_res["summary"]
    assert "kept \ue000 intact" in sentinel_res["summary"]

    for row in payload["punctOnlyRows"]:
        assert row["hasProse"] is True, f"Blank row rendered for {row['raw']!r}"
        assert row["renderedText"] == row["raw"]

    assert "<script>alert(1)</script>" in payload["xssSummaryText"]
    assert "<svg onload=alert(1)>" in payload["xssSummaryText"]
    assert "GÖDEL 🚀" in payload["xssSummaryText"]
    assert "__proto__" in payload["xssSummaryText"]
    assert "SCRIPT" not in payload["xssTags"]
    assert "SVG" not in payload["xssTags"]

    for item in payload["tortures"]:
        assert item["ms"] < 250.0, (
            f"ReDoS threshold exceeded for {item['name']}: {item['ms']:.2f}ms CPU"
        )


def test_godel_probe3_long_meta_only_clamp_lifecycle_and_duplicate_key_isolation() -> None:
    """GÖDEL Probe 3: Long meta-only row clamp/expand/refresh + duplicate-note key isolation."""
    js = (materialized_app_js_path()).read_text(encoding="utf-8")
    clamp_helpers = "\n".join(
        [
            "const NOTE_CLAMP_2_LINES = 2;",
            "const NOTE_CLAMP_2_CHARS = 140;",
            "const MAX_EXPANDED_NOTES = 40;",
            "let clampDomSeq = 0;",
            "const state = { expandedNotes: new Set() };",
            _extract_js_function(js, "setNoteExpanded"),
            _extract_js_function(js, "normalizeClampText"),
            _extract_js_function(js, "shouldClampText"),
            _extract_js_function(js, "shortHash"),
            _extract_js_function(js, "buildRunSignature"),
            _extract_js_function(js, "buildRunNoteKey"),
            _extract_js_block(js, "const RUN_NOTE_TOKEN_RE =", "function appendRunNoteTokens("),
            _extract_js_block(
                js, "const ACTIVITY_WRAPPER_FILLER_WORDS =", "function shouldClampMarkdown("
            ),
        ]
    )

    payload = _run_node_json(
        f"""
        function createNode(tag, className, text) {{
          const attrs = Object.create(null);
          const listeners = Object.create(null);
          const node = {{
            tagName: tag.toUpperCase(),
            id: "",
            type: "",
            className: className || "",
            textContent: text === undefined || text === null ? "" : String(text),
            children: [],
            setAttribute(k, v) {{ attrs[k] = String(v); }},
            getAttribute(k) {{ return k in attrs ? attrs[k] : null; }},
            addEventListener(ev, fn) {{ listeners[ev] = fn; }},
            click() {{ if (listeners.click) listeners.click(); }},
            appendChild(child) {{ node.children.push(child); return child; }},
            classList: {{
              _set() {{ return new Set(node.className.split(/\\s+/).filter(Boolean)); }},
              contains(c) {{ return this._set().has(c); }},
              add(...cls) {{
                const s = this._set();
                cls.forEach((c) => s.add(c));
                node.className = Array.from(s).join(" ");
              }},
              remove(...cls) {{
                const s = this._set();
                cls.forEach((c) => s.delete(c));
                node.className = Array.from(s).join(" ");
              }},
              toggle(c, force) {{
                const s = this._set();
                const on = force === undefined ? !s.has(c) : Boolean(force);
                if (on) s.add(c); else s.delete(c);
                node.className = Array.from(s).join(" ");
                return on;
              }},
            }},
          }};
          return node;
        }}
        const document = {{
          createDocumentFragment() {{ return createNode("#fragment", "", ""); }},
          createTextNode(t) {{ return createNode("#text", "", t); }},
        }};
        function el(tag, className, text) {{ return createNode(tag, className, text); }}
        function clearNode(node) {{ node.children = []; }}
        function renderRunNoteTokens(txt) {{ return createNode("span", "", txt); }}
        function populateStructuredTelemetryNote(container, txt) {{
          clearNode(container);
          container.appendChild(createNode("p", "note-structured-lead", txt));
        }}

        {clamp_helpers}

        // 1. Long (> 140 chars) meta-only note (15 SHAs + 3 partial/zero/overflow test chips)
        const longMetaNote = [
          "1a2b3c4 2b3c4d5 3c4d5e6 4d5e6f7 5e6f7a8 6f7a8b9 7a8b9c0 8b9c0d1",
          "9c0d1e2 a0b1c2d b1c2d3e c2d3e4f d3e4f5a e4f5a6b f5a6b7c",
          "10/12 pytest 0/0 tests 54/52 pytest",
        ].join(" ");
        const metaKey = buildRunNoteKey(
          "overview",
          {{
            timestamp: "2026-12-10T04:09:00Z",
            project: "nostromo-hq",
            role: "qa",
            status: "fail",
            notes: longMetaNote,
          }},
          0
        );
        const w1 = createClampableNote({{ text: longMetaNote, key: metaKey, activityRow: true }});
        const region1 = w1.children[0];
        const row1 = region1.children[0];
        const struct1 = region1.children[1];
        const btn1 = w1.children[1];

        const initial = {{
          rowCls: row1.className,
          structHidden: struct1.classList.contains("hidden"),
          btnText: btn1.textContent,
          ariaExpanded: btn1.getAttribute("aria-expanded"),
          ariaControlsMatch: btn1.getAttribute("aria-controls") === region1.id,
        }};

        btn1.click();
        const expanded = {{
          rowHidden: row1.classList.contains("hidden"),
          structHidden: struct1.classList.contains("hidden"),
          btnText: btn1.textContent,
          ariaExpanded: btn1.getAttribute("aria-expanded"),
          inStateSet: state.expandedNotes.has(metaKey),
        }};

        // Re-render after auto-refresh
        const w2 = createClampableNote({{ text: longMetaNote, key: metaKey, activityRow: true }});
        const row2 = w2.children[0].children[0];
        const struct2 = w2.children[0].children[1];
        const btn2 = w2.children[1];
        const persisted = {{
          rowHidden: row2.classList.contains("hidden"),
          structHidden: struct2.classList.contains("hidden"),
          btnText: btn2.textContent,
          ariaExpanded: btn2.getAttribute("aria-expanded"),
        }};

        btn2.click();
        const collapsed = {{
          rowHidden: row2.classList.contains("hidden"),
          rowClamped: row2.classList.contains("is-clamped-2"),
          structHidden: struct2.classList.contains("hidden"),
          btnText: btn2.textContent,
          ariaExpanded: btn2.getAttribute("aria-expanded"),
          inStateSet: state.expandedNotes.has(metaKey),
        }};

        // 2. Duplicate identical long notes get isolated dupIdx keys
        const dupNote =
          "TKT-0023 " +
          "detailed verification summary clause ".repeat(6) +
          "cce59e8 185/185 pytest";
        const dupRun = {{
          timestamp: "2026-12-10T04:10:00Z",
          project: "nostromo-hq",
          role: "dev",
          status: "ok",
          notes: dupNote,
        }};
        const dupKey0 = buildRunNoteKey("overview", dupRun, 0);
        const dupKey1 = buildRunNoteKey("overview", dupRun, 1);
        const d0 = createClampableNote({{ text: dupNote, key: dupKey0, activityRow: true }});
        d0.children[1].click();
        const d1 = createClampableNote({{ text: dupNote, key: dupKey1, activityRow: true }});

        process.stdout.write(JSON.stringify({{
          initial,
          expanded,
          persisted,
          collapsed,
          dupKeysDistinct: dupKey0 !== dupKey1,
          dup0Expanded: d0.children[1].getAttribute("aria-expanded"),
          dup1Expanded: d1.children[1].getAttribute("aria-expanded"),
        }}));
        """
    )

    assert "is-meta-only" in payload["initial"]["rowCls"]
    assert "is-clamped-2" in payload["initial"]["rowCls"]
    assert payload["initial"]["structHidden"] is True
    assert payload["initial"]["btnText"] == "Show more"
    assert payload["initial"]["ariaExpanded"] == "false"
    assert payload["initial"]["ariaControlsMatch"] is True

    assert payload["expanded"]["rowHidden"] is True
    assert payload["expanded"]["structHidden"] is False
    assert payload["expanded"]["btnText"] == "Show less"
    assert payload["expanded"]["ariaExpanded"] == "true"
    assert payload["expanded"]["inStateSet"] is True

    assert payload["persisted"]["rowHidden"] is True
    assert payload["persisted"]["structHidden"] is False
    assert payload["persisted"]["btnText"] == "Show less"
    assert payload["persisted"]["ariaExpanded"] == "true"

    assert payload["collapsed"]["rowHidden"] is False
    assert payload["collapsed"]["rowClamped"] is True
    assert payload["collapsed"]["structHidden"] is True
    assert payload["collapsed"]["btnText"] == "Show more"
    assert payload["collapsed"]["ariaExpanded"] == "false"
    assert payload["collapsed"]["inStateSet"] is False

    assert payload["dupKeysDistinct"] is True
    assert payload["dup0Expanded"] == "true"
    assert payload["dup1Expanded"] == "false"


def test_godel_probe4_css_cascade_hidden_override_table_scope_and_4surface_wcag_aa() -> None:
    """GÖDEL Probe 4: CSS cascade, .hidden !important override, 78ch boundary & 4-surface AA."""
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    html = (materialized_index_html_path()).read_text(encoding="utf-8")
    js = (materialized_app_js_path()).read_text(encoding="utf-8")

    # .hidden MUST use display: none !important so it always overrides .note-activity-row flex.
    assert re.search(r"\.hidden\s*\{\s*display:\s*none\s*!important;", css)

    # .data-table must only be used by Overview Agent Telemetry & Agent Run History so width: 1% on
    # non-.cell-notes cells cannot leak onto unrelated tables.
    assert html.count('class="data-table"') == 1
    assert js.count('el("table", "data-table")') == 1

    # Desktop full-width 14px table notes cascade rules.
    assert re.search(
        r"\.data-table\s+td\.cell-notes\s+\.note-text,\s*\.data-table\s+td\.cell-notes\s+\.note-activity-prose\s*\{[^}]*max-width:\s*none;[^}]*font-size:\s*1rem;[^}]*line-height:\s*1\.55;[^}]*letter-spacing:\s*0\.01em;",
        css,
        re.S,
    )
    # Preserved 78ch prose measure on long-form Markdown and agent latest box.
    for sel in (
        r"\.md-prose\s+p\s*\{[^}]*max-width:\s*78ch;",
        r"\.md-prose\s+li\s*\{[^}]*max-width:\s*78ch;",
        r"\.md-prose\s+\.md-blockquote\s*\{[^}]*max-width:\s*78ch;",
        r"\.md-preview\s+p\s*\{[^}]*max-width:\s*78ch;",
        r"\.agent-latest-notes\s*\{[^}]*max-width:\s*78ch;",
    ):
        assert re.search(sel, css, re.S), f"Missing preserved 78ch rule matching {sel}"

    # Mobile <= 640px responsive stack + 240px cell-notes min-width + >=34px touch target.
    mobile_match = re.search(r"@media\s*\(max-width:\s*640px\)\s*\{(.*)$", css, re.S)
    assert mobile_match is not None
    mobile_css = mobile_match.group(1)
    assert re.search(r"\.data-table\s+td\.cell-notes\s*\{[^}]*min-width:\s*240px;", mobile_css)
    assert re.search(r"\.note-activity-row\s*\{[^}]*flex-direction:\s*column;", mobile_css)
    assert re.search(
        r"\.data-table\s+td\.cell-notes\s+\.btn-text-toggle\s*\{[^}]*min-height:\s*34px;",
        mobile_css,
    )

    # Programmatic WCAG AA (>= 4.5:1) across all 4 table surface backgrounds.
    surfaces = {
        "bg-input": _hex_to_rgb("#0e151f"),
        "bg-hover": _hex_to_rgb("#1d293b"),
        "bg-card": _hex_to_rgb("#182231"),
        "run-row-latest": _blend_rgba(_hex_to_rgb("#5cb8ff"), 0.07, _hex_to_rgb("#0e151f")),
    }
    solid_fgs = {
        "text-primary": _hex_to_rgb("#eef3f9"),
        "text-secondary": _hex_to_rgb("#aec0d6"),
        "text-muted": _hex_to_rgb("#93a7bf"),
        "accent": _hex_to_rgb("#5cb8ff"),
    }
    chip_variants = {
        "note-token-ticket": (_hex_to_rgb("#7dd3fc"), (56.0, 189.0, 248.0), 0.10),
        "note-token-sha": (_hex_to_rgb("#d6e2f0"), (148.0, 163.0, 184.0), 0.12),
        "note-token-tests": (_hex_to_rgb("#86efac"), (34.0, 197.0, 94.0), 0.10),
        "note-token-tests-partial": (_hex_to_rgb("#fde047"), (234.0, 179.0, 8.0), 0.12),
    }

    for surf_name, surf_rgb in surfaces.items():
        for fg_name, fg_rgb in solid_fgs.items():
            ratio = _contrast_ratio(fg_rgb, surf_rgb)
            assert ratio >= 4.5, f"WCAG AA fail for {fg_name} on {surf_name}: {ratio:.2f}:1"
        for chip_name, (fg_rgb, tint_rgb, alpha) in chip_variants.items():
            blended_bg = _blend_rgba(tint_rgb, alpha, surf_rgb)
            ratio = _contrast_ratio(fg_rgb, blended_bg)
            assert ratio >= 4.5, f"WCAG AA fail for {chip_name} on {surf_name}: {ratio:.2f}:1"


def test_godel_probe5_static_v18_cache_security_and_zero_native_titles(tmp_path: Path) -> None:
    """GÖDEL Probe 5: hash parity, no-cache headers, zero unsafe sinks, zero native titles."""
    client = _make_client(tmp_path)
    root = client.get("/")
    assert root.status_code == 200
    assert root.headers.get("cache-control") == "no-cache"
    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", root.text)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", root.text)
    assert css_match is not None
    assert js_match is not None

    for versioned, bare, disk_name in (
        (css_match.group(0), "/static/styles.css", "styles.css"),
        (js_match.group(0), "/static/app.js", "app.js"),
    ):
        r_v = client.get(versioned)
        r_b = client.get(bare)
        assert r_v.status_code == 200 and r_b.status_code == 200
        assert r_v.headers.get("cache-control") == "no-cache"
        assert r_b.headers.get("cache-control") == "no-cache"
        assert versioned == f"{bare}?v={hashlib.sha256(r_b.content).hexdigest()[:8]}"
        disk_path = (
            materialized_styles_css_path()
            if disk_name == "styles.css"
            else materialized_app_js_path()
        )
        assert r_v.content == r_b.content == disk_path.read_bytes()

    html = (materialized_index_html_path()).read_text(encoding="utf-8")
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    js = (materialized_app_js_path()).read_text(encoding="utf-8")

    # Zero native HTML title="..." attributes in HTML or JS DOM builders.
    assert re.search(r"\btitle\s*=", html) is None
    assert 'setAttribute("title"' not in js and "setAttribute('title'" not in js
    assert re.search(r"\.\s*title\s*=", js) is None

    # Zero external URLs (ignoring the standard SVG XML namespace) or unsafe DOM/eval sinks.
    for bundle_name, content in (("index.html", html), ("styles.css", css), ("app.js", js)):
        scrubbed = content.replace("http://www.w3.org/2000/svg", "")
        assert re.search(r"https?://", scrubbed) is None, f"External URL found in {bundle_name}"
    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
        "srcdoc",
    ):
        assert sink not in js, f"Forbidden DOM/script sink {sink!r} in app.js"


def test_godel_probe6_cycle2_open_filler_mixed_wrappers_and_redos() -> None:
    """GÖDEL Probe 6 (C2): openFillerSepRe mixed-wrapper boundaries, non-mutation & ReDoS."""
    js = (materialized_app_js_path()).read_text(encoding="utf-8")
    parser_slice = _extract_js_block(
        js, "const RUN_NOTE_TOKEN_RE =", "function buildActivityNoteRow("
    )
    mixed_cases = [
        ("TKT-0023 (commit d9732f4, ruff clean): shipped.", "(ruff clean): shipped.", ["d9732f4"]),
        ("TKT-0023 (BASE f929bfc; Cycle 1): shipped.", "(Cycle 1): shipped.", ["f929bfc"]),
        ("TKT-0023 [SHA a1b2c3d - QA ok]: verified.", "[QA ok]: verified.", ["a1b2c3d"]),
        (
            "TKT-0023 (Ref d9732f4 / sha a1b2c3d, Cycle 2): done.",
            "(Cycle 2): done.",
            ["d9732f4", "a1b2c3d"],
        ),
        (
            "TKT-0023 (base main, ruff clean): untouched.",
            "(base main, ruff clean): untouched.",
            [],
        ),
        (
            "TKT-0023 [commit message, ref docs]: untouched.",
            "[commit message, ref docs]: untouched.",
            [],
        ),
        (
            "TKT-0023 (sha256 checksum, ok): untouched.",
            "(sha256 checksum, ok): untouched.",
            [],
        ),
    ]

    payload = _run_node_json(
        f"""
        {parser_slice}
        const mixedCases = {json.dumps(mixed_cases)}.map(
          ([raw, expectedSummary, expectedShas]) => ({{
            raw,
            expectedSummary,
            expectedShas,
            parsed: parseActivityNoteParts(raw),
          }})
        );

        const fillerTortures = [
          ["open-filler-repeat-16k", "(" + "commit ".repeat(2300) + "d9732f4, ok)"],
          ["bracket-base-repeat-16k", "[base ".repeat(2600) + "d9732f4, ok]"],
        ].map(([name, input]) => {{
          const cpuStart = process.cpuUsage();
          const res = parseActivityNoteParts(input);
          const cpuDelta = process.cpuUsage(cpuStart);
          const ms = (cpuDelta.user + cpuDelta.system) / 1000;
          return {{ name, ms, shas: res.shas }};
        }});

        process.stdout.write(JSON.stringify({{ mixedCases, fillerTortures }}));
        """
    )

    for item in payload["mixedCases"]:
        parsed = item["parsed"]
        assert parsed["leadTicket"] == "TKT-0023"
        assert parsed["summary"] == item["expectedSummary"], (
            f"For {item['raw']!r}: expected {item['expectedSummary']!r}, got {parsed['summary']!r}"
        )
        assert parsed["shas"] == item["expectedShas"]

    for item in payload["fillerTortures"]:
        assert item["shas"] == ["d9732f4"]
        assert item["ms"] < 250.0, (
            f"ReDoS threshold exceeded for {item['name']}: {item['ms']:.2f}ms CPU"
        )


def test_godel_probe7_leading_zero_ratios_multiline_and_token_only_punctuation_stubs() -> None:
    """GÖDEL Probe 7 (C2): Leading-zero ratios, multiline collapse, slug/path & stub immunity."""
    js = (materialized_app_js_path()).read_text(encoding="utf-8")
    parser_slice = _extract_js_block(
        js, "const RUN_NOTE_TOKEN_RE =", "function buildActivityNoteRow("
    )
    zero_ratio_note = (
        "TKT-0023: 000/000 tests, 005/005 pytest, 005/006 pytest, "
        "000 tests pass, 5/5 tests FAIL, 3 tests skipped"
    )
    embedded_paths_note = (
        "TKT-0023: see docs/TKT-0023/spec.md and feat/TKT-0023-branch "
        "and TKT-0023_backup and TKT-0023-slug"
    )

    payload = _run_node_json(
        f"""
        {parser_slice}
        const zeroRatioRes = parseActivityNoteParts({json.dumps(zero_ratio_note)});
        const multilineRes = parseActivityNoteParts(
          "TKT-0023: multi-line\\n\\nd9732f4\\n100/100 pytest\\nfinal line"
        );
        const embeddedPathsRes = parseActivityNoteParts({json.dumps(embedded_paths_note)});
        const tokenOnlyStubs = [
          "TKT-0023 (d9732f4):",
          "TKT-0023: 100/100 pytest.",
          "TKT-0023 — (d9732f4)",
          "TKT-0023 (d9732f4) - ",
          "TKT-0023 `d9732f4` `100/100 pytest`",
        ].map((raw) => ({{ raw, parsed: parseActivityNoteParts(raw) }}));

        process.stdout.write(JSON.stringify({{
          zeroRatioRes,
          multilineRes,
          embeddedPathsRes,
          tokenOnlyStubs,
        }}));
        """
    )

    # Leading-zero ratio/count safety: 000/000, 005/006, 000, FAIL, and skipped stay amber.
    by_text = {t["text"]: t["cls"] for t in payload["zeroRatioRes"]["tests"]}
    assert by_text["000/000 tests"] == "note-token note-token-tests-partial"
    assert by_text["005/005 pytest"] == "note-token note-token-tests"
    assert by_text["005/006 pytest"] == "note-token note-token-tests-partial"
    assert by_text["000 tests pass"] == "note-token note-token-tests-partial"
    assert by_text["5/5 tests FAIL"] == "note-token note-token-tests-partial"
    assert by_text["3 tests skipped"] == "note-token note-token-tests-partial"

    # Multiline token-only intermediate lines collapse cleanly.
    assert payload["multilineRes"]["leadTicket"] == "TKT-0023"
    assert payload["multilineRes"]["shas"] == ["d9732f4"]
    assert [t["text"] for t in payload["multilineRes"]["tests"]] == ["100/100 pytest"]
    assert payload["multilineRes"]["summary"] == "multi-line\nfinal line"

    # Embedded TKT-XXXX inside paths, branch slugs, and underscore identifiers stay untouched.
    emb_summary = payload["embeddedPathsRes"]["summary"]
    for preserved in (
        "docs/TKT-0023/spec.md",
        "feat/TKT-0023-branch",
        "TKT-0023_backup",
        "TKT-0023-slug",
    ):
        assert preserved in emb_summary, (
            f"Embedded path corrupted: {preserved!r} in {emb_summary!r}"
        )

    # Token-only notes with trailing punctuation or backticks leave zero punctuation stub.
    for entry in payload["tokenOnlyStubs"]:
        assert entry["parsed"]["leadTicket"] == "TKT-0023"
        assert entry["parsed"]["summary"] == "", (
            f"Leftover stub for {entry['raw']!r}: {entry['parsed']['summary']!r}"
        )
