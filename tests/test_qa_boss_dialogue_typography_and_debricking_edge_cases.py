"""Adversarial QA / GÖDEL Check regression tests for TKT-0018.

Probes unstated invariants and boundary paradoxes beyond the Developer test suite:
1. Non-ASCII / Unicode clause preservation in mixed-language legacy single-paragraph bricks
   (guards against silent clause deletion in cleanLegacyClause).
2. Inline-formatted non-pass outcome ratios (`**169/169** failed`, `*(12/12)* skipped`,
   `**8/8** - failing`, `*(10/10)*: errors`) across sibling DOM nodes.
3. Scoped `#boss-dialogue-thread` CSS specificity vs `.md-prose li.md-task-item` indentation.
4. Boundary & resilience probes: null/undefined/padded 220-char boundary, CRLF blank-line
   paragraphs, unbalanced delimiters (`(`, `[`, `` ` ``) with zero data loss, URL schemes
   (`https://`, `http://`, `ftp://`, `mailto:`), and non-`replaceChild` DOM fallback path.
5. Token boundary exclusions: leading-zero ratios (`00/00`, `01/1`), sentence-separated
   outcomes (`169/169. Failed later.`), URL/remote-branch path lookbehinds, and CSS variable
   edge tokens (`--bg` vs `--a`, `--a-`, `---`, `-->`).
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _load_dev_helpers() -> Any:
    helper_path = Path(__file__).with_name("test_boss_dialogue_typography_and_debricking.py")
    spec = importlib.util.spec_from_file_location("_tkt0018_dev_helpers", helper_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_DEV_HELPERS = _load_dev_helpers()
_build_node_dialogue_harness = _DEV_HELPERS._build_node_dialogue_harness
_extract_css_rule_block = _DEV_HELPERS._extract_css_rule_block
_find_node_binary = _DEV_HELPERS._find_node_binary


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            allow_insecure_bind=True,
        )
    )
    return TestClient(app)


def _run_dialogue_node_probe(tmp_path: Path, script: str) -> None:
    client = _make_client(tmp_path)
    app_js_file = tmp_path / "app.js"
    app_js_file.write_text(client.get("/static/app.js").text, encoding="utf-8")
    node_bin = _find_node_binary()
    harness = _build_node_dialogue_harness(app_js_file, script)
    result = subprocess.run(
        [node_bin, "-e", harness],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, (
        f"Node GÖDEL harness failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert result.stdout.strip() == "OK"


def test_qa_legacy_debricking_preserves_non_ascii_unicode_clauses(tmp_path: Path) -> None:
    """GÖDEL Probe 1 (AC-2.2): Non-ASCII / Unicode clauses MUST NOT be silently dropped."""
    script = r"""
const assert = require("assert");

const mixedUnicodeBrick =
  "Release review for TKT-0018 on branch task/TKT-0018-improve-boss-dialogue-typography-legacy: " +
  "verified desktop typography and 68ch measure; " +
  "日本語テスト確認済み; " +
  "проверка мобильной вёрстки; " +
  "confirmed 448/448 pytest pass cleanly on 611fa85.";

assert.strictEqual(api.isLegacyDialogueBrick(mixedUnicodeBrick), true);
const wrap = api.createClampableMarkdown({ text: mixedUnicodeBrick });
const body = wrap.children[0];
const renderedText = body.textContent;
const bullets = findElements(body, (el) => el.tagName === "LI").map((el) => el.textContent);

assert.ok(
  renderedText.includes("日本語テスト確認済み"),
  `Dropped Japanese clause during legacy de-bricking! Bullets: ${JSON.stringify(bullets)}`
);
assert.ok(
  renderedText.includes("проверка мобильной вёрстки"),
  `Dropped Cyrillic clause during legacy de-bricking! Bullets: ${JSON.stringify(bullets)}`
);
assert.strictEqual(
  bullets.length,
  4,
  `Expected all 4 semicolon clauses preserved, got ${JSON.stringify(bullets)}`
);

// Also verify comma-separated non-ASCII clauses after a colon are never silently dropped
const commaUnicodeBrick =
  "Localization QA pass for TKT-0018 across Boss dialogue cards in " +
  "src/nostromo_hq/static/app.js on branch " +
  "task/TKT-0018-improve-boss-dialogue-typography-legacy: " +
  "レイアウト確認, " +
  "контрастность проверена, " +
  "and verified 448/448 pytest pass on commit 611fa85.";
assert.strictEqual(api.isLegacyDialogueBrick(commaUnicodeBrick), true);
const commaBody = api.createClampableMarkdown({ text: commaUnicodeBrick }).children[0];
assert.ok(
  commaBody.textContent.includes("レイアウト確認"),
  "Dropped Japanese comma clause during legacy de-bricking"
);
assert.ok(
  commaBody.textContent.includes("контрастность проверена"),
  "Dropped Cyrillic comma clause during legacy de-bricking"
);

assert.strictEqual(innerHtmlAssignments, 0);
assert.strictEqual(nativeTitleAssignments, 0);
process.stdout.write("OK\n");
"""
    _run_dialogue_node_probe(tmp_path, script)


def test_qa_inline_formatted_non_pass_ratios_render_amber(tmp_path: Path) -> None:
    """GÖDEL Probe 2 (AC-3.1): Emphasized ratios followed by non-pass words MUST NOT go green."""
    script = r"""
const assert = require("assert");

const msg = [
  "Checks:",
  "- **169/169** failed on integration run.",
  "- *(12/12)* skipped in offline mode.",
  "- **8/8** - failing checks detected.",
  "- *(10/10)*: errors reported by harness.",
  "- **5/5** pytest errored during teardown.",
].join("\n");

const body = api.createClampableMarkdown({ text: msg }).children[0];
const ratioCodes = findElements(
  body,
  (el) => el.tagName === "CODE" && /^\d+\/\d+$/.test(el.textContent)
);

assert.strictEqual(
  ratioCodes.length,
  5,
  `Expected 5 highlighted ratio pills, got ${ratioCodes.length}`
);
for (const codeEl of ratioCodes) {
  assert.strictEqual(
    codeEl.className,
    "note-token note-token-tests-partial",
    `Inline-formatted non-pass ratio ${codeEl.textContent} rendered as ` +
      `${codeEl.className} instead of amber partial`
  );
}

// Positive control: emphasized ratio followed by passing text stays green
const passMsg = "Verified **448/448** passed cleanly after fix.";
const passBody = api.createClampableMarkdown({ text: passMsg }).children[0];
const passCodes = findElements(
  passBody,
  (el) => el.tagName === "CODE" && el.textContent === "448/448"
);
assert.strictEqual(passCodes.length, 1);
assert.strictEqual(passCodes[0].className, "note-token note-token-tests");

assert.strictEqual(innerHtmlAssignments, 0);
assert.strictEqual(nativeTitleAssignments, 0);
process.stdout.write("OK\n");
"""
    _run_dialogue_node_probe(tmp_path, script)


def test_qa_scoped_dialogue_list_css_preserves_task_item_indentation(tmp_path: Path) -> None:
    """GÖDEL Probe 3: Scoped `#boss-dialogue-thread` `li` MUST NOT break `.md-task-item`."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    li_block = _extract_css_rule_block(css, "#boss-dialogue-thread .boss-dialogue-msg-body li")
    uses_shorthand_margin = bool(re.search(r"(?:^|[;\s])margin\s*:", li_block))

    if uses_shorthand_margin:
        # Shorthand `margin:` on `#boss-dialogue-thread ... li` (specificity 1,1,1) overrides
        # `.md-prose li.md-task-item { margin-left: -18px; }` (0,2,1) unless explicitly restored.
        task_rule = re.search(
            r"#boss-dialogue-thread\s+\.boss-dialogue-msg-body\s+li\.md-task-item\s*\{([^}]*)\}",
            css,
        )
        assert task_rule is not None and "margin-left: -18px;" in task_rule.group(1), (
            "Shorthand `margin:` in `#boss-dialogue-thread .boss-dialogue-msg-body li` "
            "overrides `.md-prose li.md-task-item { margin-left: -18px; }` without restoring it."
        )


def test_qa_debricking_boundaries_unbalanced_delimiters_urls_and_fallback(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: Null/padded boundaries, unbalanced delimiters, URLs, and DOM fallback."""
    script = r"""
const assert = require("assert");

// 1. Null / undefined / empty / whitespace-padded 220-char boundary / CRLF multi-paragraph
assert.strictEqual(api.isLegacyDialogueBrick(null), false);
assert.strictEqual(api.isLegacyDialogueBrick(undefined), false);
assert.strictEqual(api.isLegacyDialogueBrick(""), false);
assert.strictEqual(api.isLegacyDialogueBrick("   \r\n  "), false);

const padded220 =
  "   " +
  (
    "First planning sentence establishes baseline state cleanly. " +
    "Second sentence pads out exact character length " +
    "x".repeat(220)
  ).slice(0, 219) +
  ".   \r\n";
assert.strictEqual(api.isLegacyDialogueBrick(padded220), false);
assert.strictEqual(
  api.isLegacyDialogueBrick("A".repeat(150) + ".\r\n\r\n" + "B".repeat(150) + "."),
  false
);

// 2. Unbalanced opening delimiter in >220-char brick MUST degrade safely with zero dropped text
const unbalancedParen =
  "Boss planning summary (base main b7eaced, 169/169 baseline pytest without closing paren. " +
  "Authored .agent-board/SPEC.md for branch " +
  "task/TKT-0018-improve-boss-dialogue-typography-legacy: " +
  "elevates typography, softens metadata, and keeps all clauses intact.";
assert.strictEqual(api.isLegacyDialogueBrick(unbalancedParen), true);
const unbalBody = api.createClampableMarkdown({ text: unbalancedParen }).children[0];
assert.ok(
  unbalBody.textContent.includes("keeps all clauses intact."),
  "Unbalanced parenthesis caused text loss"
);

const unbalancedBacktick =
  "Review note with stray `backtick in TKT-0018: " +
  "checked desktop typography, verified mobile wrapping, " +
  "audited .agent-board/SPEC.md and src/nostromo_hq/static/app.js, " +
  "and confirmed 448/448 pytest pass cleanly on commit 611fa85.";
const unbalTickBody = api.createClampableMarkdown({ text: unbalancedBacktick }).children[0];
assert.ok(
  unbalTickBody.textContent.includes("611fa85."),
  "Unbalanced backtick caused text loss"
);

// 3. URL schemes (https://, http://, ftp://, mailto:) MUST NOT trigger bogus colon splits
const urlBrick =
  "Checked documentation at https://example.com/docs/v1.2 and mailto: ops@example.com " +
  "for TKT-0018. Also verified http://127.0.0.1:8080/api/tickets and " +
  "ftp://files.example.com/archive/v2.0 for full compatibility across desktop and " +
  "mobile viewports in src/nostromo_hq/static/app.js.";
const urlBody = api.createClampableMarkdown({ text: urlBrick }).children[0];
const urlLead = urlBody.children.find((el) => el.tagName === "P");
assert.ok(urlLead, "Expected lead <p> for URL brick");
assert.ok(
  urlLead.textContent.includes("https://example.com/docs/v1.2") &&
    urlLead.textContent.includes("mailto: ops@example.com"),
  `URL scheme caused bogus colon split in lead: ${urlLead.textContent}`
);

// 4. Fallback DOM path when `replaceChild` is unavailable on a minimal container element
const minimalEl = {
  nodeType: 1,
  tagName: "P",
  childNodes: [documentMock.createTextNode("See TKT-0018 and b7eaced and 169/169.")],
  get firstChild() {
    return this.childNodes[0] || null;
  },
  removeChild(c) {
    const idx = this.childNodes.indexOf(c);
    if (idx >= 0) this.childNodes.splice(idx, 1);
  },
  appendChild(c) {
    if (c && c.nodeType === 11) {
      for (const item of c.childNodes.slice()) this.childNodes.push(item);
    } else if (c) {
      this.childNodes.push(c);
    }
  },
};
api.highlightDialogueTechnicalTokensInElement(minimalEl);
const fallbackCodes = minimalEl.childNodes.filter(
  (n) => n.nodeType === 1 && (n.tagName === "CODE" || n.tagName === "BUTTON")
);
assert.deepStrictEqual(
  fallbackCodes.map((c) => [c.tagName, c.textContent, c.className]),
  [
    ["BUTTON", "TKT-0018", "note-token note-token-ticket note-token-link"],
    ["CODE", "b7eaced", "note-token note-token-sha"],
    ["CODE", "169/169", "note-token note-token-tests"],
  ]
);

assert.strictEqual(innerHtmlAssignments, 0);
assert.strictEqual(nativeTitleAssignments, 0);
process.stdout.write("OK\n");
"""
    _run_dialogue_node_probe(tmp_path, script)


def test_qa_token_and_ratio_boundary_exclusions(tmp_path: Path) -> None:
    """GÖDEL Probe 5: Sentence-separated outcomes, leading-zero ratios, URLs & CSS var edges."""
    script = r"""
const assert = require("assert");

// 1. Sentence-ending full ratio followed by a new sentence starting with "Failed" stays green
const sentenceSep = "Suite passed 169/169. Failed to push remote branch. Also 00/00 and 01/1.";
const sepBody = api.createClampableMarkdown({ text: sentenceSep }).children[0];
const sepCodes = new Map(
  findElements(sepBody, (el) => el.tagName === "CODE").map((c) => [c.textContent, c.className])
);
assert.strictEqual(sepCodes.get("169/169"), "note-token note-token-tests");
assert.strictEqual(sepCodes.get("00/00"), "note-token note-token-tests-partial");
assert.strictEqual(sepCodes.get("01/1"), "note-token note-token-tests");

// 2. Exclusions: remote-prefixed branch, URL path segments, degenerate paths & bad CSS vars
const exclusions =
  "Ignore origin/task/TKT-0018-foo, https://example.com/tickets/TKT-0018, " +
  "https://example.com/src/app.js, fix/., src/.., --a, --a-, ---, -->, a--b, " +
  "1/2/3, -5/5, 5/5-rc1, 169/169_foo.";
const exclBody = api.createClampableMarkdown({ text: exclusions }).children[0];
const exclCodes = findElements(exclBody, (el) => el.tagName === "CODE").map((c) => [
  c.textContent,
  c.className,
]);
assert.deepStrictEqual(exclCodes, [], `Unexpected false positives: ${JSON.stringify(exclCodes)}`);

// 3. Valid 2-char CSS var (`--bg`), path with embedded ticket (`tests/TKT-0018/test_a.py`),
//    and path with trailing ellipsis (`.agent-board/SPEC.md...`)
const positives =
  "Use --bg with tests/TKT-0018/test_a.py and .agent-board/SPEC.md... on feat/a-b.c_1.";
const posBody = api.createClampableMarkdown({ text: positives }).children[0];
const posCodes = new Map(
  findElements(
    posBody,
    (el) =>
      el.tagName === "CODE" || (el.tagName === "BUTTON" && el.classList.contains("note-token"))
  ).map((c) => [c.textContent, c.className])
);
assert.strictEqual(posCodes.get("--bg"), "md-inline-code");
assert.strictEqual(posCodes.get("tests/TKT-0018/test_a.py"), "md-inline-code");
assert.strictEqual(
  posCodes.get(".agent-board/SPEC.md"),
  "note-token note-token-artifact note-token-link"
);
assert.strictEqual(posCodes.get("feat/a-b.c_1"), "md-inline-code");
assert.strictEqual(
  findElements(
    posBody,
    (el) =>
      (el.tagName === "CODE" || el.tagName === "BUTTON") &&
      el.classList.contains("note-token-ticket")
  ).length,
  0,
  "Path-embedded TKT-0018 must not split into a separate ticket pill"
);

assert.strictEqual(innerHtmlAssignments, 0);
assert.strictEqual(nativeTitleAssignments, 0);
process.stdout.write("OK\n");
"""
    _run_dialogue_node_probe(tmp_path, script)


def test_qa_cycle2_unicode_sentences_cjk_colon_and_and_conjunction(tmp_path: Path) -> None:
    """Cycle 2 GÖDEL Probe 6: Cyrillic/accented sentence splitting, CJK colon & 'and <Unicode>'."""
    script = r"""
const assert = require("assert");

// 1. Cyrillic uppercase sentence splitting (`\p{Lu}`)
const cyrillicBrick =
  "Первое предложение для TKT-0018 проверяет макет карточек диалога босса и ширину строки 68ch. " +
  "Второе предложение подтверждает сохранение заголовков, отступов, и токенов " +
  "src/nostromo_hq/static/app.js. " +
  "Третье предложение фиксирует 448/448 на коммите 611fa85 и закрывает цикл проверки.";
assert.strictEqual(api.isLegacyDialogueBrick(cyrillicBrick), true);
const cyrBody = api.createClampableMarkdown({ text: cyrillicBrick }).children[0];
const cyrLead = cyrBody.children.find((el) => el.tagName === "P");
const cyrBullets = findElements(cyrBody, (el) => el.tagName === "LI").map((el) => el.textContent);
assert.ok(cyrLead && cyrLead.textContent.includes("Первое предложение"));
assert.strictEqual(cyrBullets.length, 2);
assert.ok(cyrBullets[0].includes("Второе предложение"));
assert.ok(cyrBullets[1].includes("Третье предложение"));

// 2. Pure CJK prefix before colon (`findTopLevelClauseColon` with `\p{L}`)
const cjkColonBrick =
  "日本語レビュー結果: " +
  "デスクトップとモバイルでのレイアウト幅68chと余白リズムを src/nostromo_hq/static/app.js で" +
  "詳細に確認済みであり全ブレイクポイントで水平オーバーフローが発生しないことを確認しました; " +
  "コントラスト比4.5以上とヘッダー階層の視認性を検証済みであり" +
  "背景色とアクセント色の視認性を確認済み; " +
  "トークン表示と task/TKT-0018-improve-boss-dialogue-typography-legacy および " +
  "448/448 のテスト合格を確認しました。";
assert.strictEqual(api.isLegacyDialogueBrick(cjkColonBrick), true);
const cjkBody = api.createClampableMarkdown({ text: cjkColonBrick }).children[0];
const cjkLead = cjkBody.children.find((el) => el.tagName === "P");
const cjkBullets = findElements(cjkBody, (el) => el.tagName === "LI").map((el) => el.textContent);
assert.ok(cjkLead && cjkLead.textContent.includes("日本語レビュー結果:"));
assert.strictEqual(cjkBullets.length, 3);

// 3. Accented Latin uppercase sentence splitting (`Ä`, `Ö`, `Ü`)
const germanBrick =
  "Überprüfung für TKT-0018 abgeschlossen (base main b7eaced, 169/169 baseline pytest). " +
  "Änderungen in .agent-board/SPEC.md und src/nostromo_hq/static/styles.css " +
  "erfolgreich verifiziert. " +
  "Österreichische Umlaute, 68ch Zeilenlänge und Kontrastwerte über 4.5 bestätigt.";
assert.strictEqual(api.isLegacyDialogueBrick(germanBrick), true);
const deBody = api.createClampableMarkdown({ text: germanBrick }).children[0];
const deBullets = findElements(deBody, (el) => el.tagName === "LI").map((el) => el.textContent);
assert.strictEqual(deBullets.length, 2);
assert.ok(deBullets[0].startsWith("Änderungen"));
assert.ok(deBullets[1].startsWith("Österreichische"));

// 4. Leading `and ` conjunction stripped cleanly before non-ASCII comma clauses
const andUnicodeComma =
  "Localization verification for TKT-0018 in src/nostromo_hq/static/app.js on branch " +
  "task/TKT-0018-improve-boss-dialogue-typography-legacy: " +
  "verified 68ch typography, and 日本語テスト確認済み, " +
  "and проверка мобильной вёрстки, and 448/448 pytest pass.";
const andBody = api.createClampableMarkdown({ text: andUnicodeComma }).children[0];
const andBullets = findElements(andBody, (el) => el.tagName === "LI").map((el) => el.textContent);
assert.strictEqual(andBullets.length, 4);
assert.strictEqual(andBullets[1], "日本語テスト確認済み");
assert.strictEqual(andBullets[2], "проверка мобильной вёрстки");

assert.strictEqual(innerHtmlAssignments, 0);
assert.strictEqual(nativeTitleAssignments, 0);
process.stdout.write("OK\n");
"""
    _run_dialogue_node_probe(tmp_path, script)


def test_qa_cycle2_cross_node_ratio_context_block_isolation_and_perf(tmp_path: Path) -> None:
    """Cycle 2 GÖDEL Probe 7: Nested inline ratios, block boundaries, fallback & perf guard."""
    script = r"""
const assert = require("assert");

const crossNodeMd = [
  "- [ ] **12/12** skipped on CI",
  "- [x] **448/448** passed cleanly",
  "- [ ] 169/169",
  "  - failed sub-check in nested list",
  "- ***9/9*** failed hard",
  "- **(*8/8*)** — *skipped*",
  "- *7/7* - failing",
  "- (**6/6**) errors",
  "- 5/5 `pytest` failed",
  "- 4/4 *errored*",
  "",
  "| Metric | Outcome |",
  "| --- | --- |",
  "| **169/169** | failed |",
  "",
  "> **169/169**",
  ">",
  "> failed in next paragraph",
  "",
  "Mixed paragraph: **169/169** passed, **12/12** failed, and 448/448 passed.",
].join("\n");

const cnBody = api.createClampableMarkdown({ text: crossNodeMd }).children[0];
const cnRatios = findElements(
  cnBody,
  (el) => el.tagName === "CODE" && /^\d+\/\d+$/.test(el.textContent)
).map((el) => [el.textContent, el.className]);

assert.deepStrictEqual(cnRatios, [
  ["12/12", "note-token note-token-tests-partial"],
  ["448/448", "note-token note-token-tests"],
  ["169/169", "note-token note-token-tests"],
  ["9/9", "note-token note-token-tests-partial"],
  ["8/8", "note-token note-token-tests-partial"],
  ["7/7", "note-token note-token-tests-partial"],
  ["6/6", "note-token note-token-tests-partial"],
  ["5/5", "note-token note-token-tests-partial"],
  ["4/4", "note-token note-token-tests-partial"],
  ["169/169", "note-token note-token-tests"],
  ["169/169", "note-token note-token-tests"],
  ["169/169", "note-token note-token-tests"],
  ["12/12", "note-token note-token-tests-partial"],
  ["448/448", "note-token note-token-tests"],
]);

// Non-replaceChild fallback path with inline-formatted non-pass ratio
const strongChild = {
  nodeType: 1,
  tagName: "STRONG",
  childNodes: [documentMock.createTextNode("169/169")],
  get textContent() {
    return this.childNodes.map((n) => n.textContent).join("");
  },
  get firstChild() {
    return this.childNodes[0] || null;
  },
  removeChild(c) {
    const idx = this.childNodes.indexOf(c);
    if (idx >= 0) this.childNodes.splice(idx, 1);
  },
  appendChild(c) {
    if (c && c.nodeType === 11) {
      for (const item of c.childNodes.slice()) this.childNodes.push(item);
    } else if (c) {
      this.childNodes.push(c);
    }
  },
};
const fallbackParent = {
  nodeType: 1,
  tagName: "P",
  childNodes: [strongChild, documentMock.createTextNode(" failed")],
  get firstChild() {
    return this.childNodes[0] || null;
  },
  removeChild(c) {
    const idx = this.childNodes.indexOf(c);
    if (idx >= 0) this.childNodes.splice(idx, 1);
  },
  appendChild(c) {
    if (c && c.nodeType === 11) {
      for (const item of c.childNodes.slice()) this.childNodes.push(item);
    } else if (c) {
      this.childNodes.push(c);
    }
  },
};
api.highlightDialogueTechnicalTokensInElement(fallbackParent);
const fbCode = strongChild.childNodes.find((n) => n.nodeType === 1 && n.tagName === "CODE");
assert.ok(fbCode, "Expected highlighted code in fallback inline element");
assert.strictEqual(fbCode.className, "note-token note-token-tests-partial");

// Opt-out flag (`enhanceDialogue: false`) disables both de-bricking and bare-token highlighting
const plainBrick =
  "Boss planning summary (base main b7eaced, 169/169 baseline pytest). " +
  "Authored .agent-board/SPEC.md for branch " +
  "task/TKT-0018-improve-boss-dialogue-typography-legacy: " +
  "elevates typography, softens metadata, and keeps all clauses intact.";
const optOutBody = api.createClampableMarkdown({
  text: plainBrick,
  enhanceDialogue: false,
}).children[0];
assert.strictEqual(findElements(optOutBody, (el) => el.tagName === "LI").length, 0);
assert.strictEqual(findElements(optOutBody, (el) => el.tagName === "CODE").length, 0);

// Linear-time performance guard on 120 adjacent inline-formatted sibling ratios
const advMd = Array.from(
  { length: 120 },
  (_, i) => `**${i + 1}/${i + 1}** *failed* \`c${i}\``
).join(" ");
const t0 = Date.now();
const advBody = api.createClampableMarkdown({ text: advMd }).children[0];
const elapsed = Date.now() - t0;
assert.ok(elapsed < 350, `Inline sibling context highlighting took ${elapsed}ms (>= 350ms)`);
const advPartialCodes = findElements(
  advBody,
  (el) => el.tagName === "CODE" && el.classList.contains("note-token-tests-partial")
);
assert.strictEqual(advPartialCodes.length, 120);

assert.strictEqual(innerHtmlAssignments, 0);
assert.strictEqual(nativeTitleAssignments, 0);
process.stdout.write("OK\n");
"""
    _run_dialogue_node_probe(tmp_path, script)


def test_qa_cycle2_sha_dot_adjacent_exclusions_and_task_nested_list_css(tmp_path: Path) -> None:
    """Cycle 2 GÖDEL Probe 8: SHA dot-adjacent exclusions and nested task-list CSS restoration."""
    script = r"""
const assert = require("assert");

const shaEdges =
  "Ignore b7eaced.js, foo.b7eaced, v1.611fa85, a1b2c3d.tar.gz. " +
  "Keep b7eaced. And b7eaced... And (611fa85).";
const shaBody = api.createClampableMarkdown({ text: shaEdges }).children[0];
const shaCodes = findElements(shaBody, (el) => el.tagName === "CODE").map((c) => [
  c.textContent,
  c.className,
]);
assert.deepStrictEqual(shaCodes, [
  ["b7eaced", "note-token note-token-sha"],
  ["b7eaced", "note-token note-token-sha"],
  ["611fa85", "note-token note-token-sha"],
]);

assert.strictEqual(innerHtmlAssignments, 0);
assert.strictEqual(nativeTitleAssignments, 0);
process.stdout.write("OK\n");
"""
    _run_dialogue_node_probe(tmp_path, script)

    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text
    nested_task_rule = re.search(
        r"#boss-dialogue-thread\s+\.boss-dialogue-msg-body\s+li\.md-task-item\s*>\s*ul\s*,\s*"
        r"#boss-dialogue-thread\s+\.boss-dialogue-msg-body\s+li\.md-task-item\s*>\s*ol\s*\{([^}]*)\}",
        css,
    )
    assert nested_task_rule is not None and "20px" in nested_task_rule.group(1), (
        "Scoped nested task-list rule must restore 20px left margin inside #boss-dialogue-thread."
    )
