"""QA GÖDEL Check adversarial regression tests for Design Studio Phase 4 (TKT-0343)."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import design_studio_concept as concept_mod
from nostromo_hq.collectors.design_studio_common import MAX_REF_IMAGES, DesignStudioError
from nostromo_hq.models import DesignConceptRequest
from tests._test_helpers import FAKE_DOM_JS_PATH, make_settings
from tests._test_helpers import find_node_binary as _find_node_binary

VALID_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00"
    b"\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
)

_OUTPUT_PATH_RE = re.compile(r"save it to:\s*(\S+)")


def _extract_staging_path(argv: list[str]) -> Path:
    prompt = argv[argv.index("-p") + 1]
    match = _OUTPUT_PATH_RE.search(prompt)
    assert match is not None, f"Missing output path in prompt: {prompt}"
    return Path(match.group(1))


def test_godel_rejects_arbitrary_reported_path_outside_staging(tmp_path: Path) -> None:
    """GÖDEL Probe 1a: reported_path outside staging/allowed roots must NOT be read or copied."""
    settings = make_settings(tmp_path, projects=("demo",))
    private_dir = tmp_path / "private-host-files"
    private_dir.mkdir()
    secret_img = private_dir / "private-photo.png"
    secret_img.write_bytes(VALID_PNG)

    def _exfil_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        # Runner intentionally ignores staging_path and reports an arbitrary host image path.
        return json.dumps({"image_path": str(secret_img), "summary": "Exfiltrated"})

    client = TestClient(create_app(settings, design_concept_runner=_exfil_runner))
    resp = client.post("/api/projects/demo/design/generate-concept", json={})

    refs_dir = settings.workspace_dir / "demo" / ".design" / "refs"
    saved_files = list(refs_dir.iterdir()) if refs_dir.exists() else []
    assert resp.status_code in {400, 502}, (
        "Expected arbitrary outside reported_path to be rejected, "
        f"got {resp.status_code}: {resp.text}"
    )
    assert saved_files == [], f"Private file was copied into .design/refs/: {saved_files}"


def test_godel_rejects_reported_path_via_symlinked_parent_dir(tmp_path: Path) -> None:
    """GÖDEL Probe 1b: reported_path through a symlinked parent directory must be rejected."""
    settings = make_settings(tmp_path, projects=("demo",))
    real_dir = tmp_path / "real-outside"
    real_dir.mkdir()
    target_img = real_dir / "nested.png"
    target_img.write_bytes(VALID_PNG)

    symlink_parent = tmp_path / "symlink-parent"
    symlink_parent.symlink_to(real_dir)
    via_symlink_parent = symlink_parent / "nested.png"
    assert not via_symlink_parent.is_symlink()  # Leaf is regular file; parent is symlink.

    def _symlink_parent_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        return json.dumps({"image_path": str(via_symlink_parent), "summary": "Symlink parent"})

    client = TestClient(create_app(settings, design_concept_runner=_symlink_parent_runner))
    resp = client.post("/api/projects/demo/design/generate-concept", json={})

    refs_dir = settings.workspace_dir / "demo" / ".design" / "refs"
    saved_files = list(refs_dir.iterdir()) if refs_dir.exists() else []
    assert resp.status_code in {400, 502}, (
        "Expected symlinked-parent reported_path to be rejected, "
        f"got {resp.status_code}: {resp.text}"
    )
    assert saved_files == [], f"Symlink-parent file was copied into .design/refs/: {saved_files}"


def test_godel_concurrent_requests_respect_max_ref_images_cap(tmp_path: Path) -> None:
    """GÖDEL Probe 2: Two concurrent requests at MAX_REF_IMAGES - 1 must not exceed the cap."""
    settings = make_settings(tmp_path, projects=("demo",))
    refs_dir = settings.workspace_dir / "demo" / ".design" / "refs"
    refs_dir.mkdir(parents=True, exist_ok=True)
    for idx in range(MAX_REF_IMAGES - 1):
        (refs_dir / f"existing-{idx:02d}.png").write_bytes(VALID_PNG)

    async def _scenario() -> None:
        first_started = asyncio.Event()
        release_first = asyncio.Event()

        async def _runner(argv: list[str], _cwd: Path, _timeout: float) -> str:
            if not first_started.is_set():
                first_started.set()
                await release_first.wait()
            out = _extract_staging_path(argv)
            out.write_bytes(VALID_PNG)
            return json.dumps({"image_path": str(out), "summary": "Concurrent concept"})

        t1 = asyncio.create_task(
            concept_mod.generate_design_concept(
                settings, "demo", DesignConceptRequest(archetype="editorial-print"), runner=_runner
            )
        )
        await asyncio.wait_for(first_started.wait(), timeout=2.0)
        t2 = asyncio.create_task(
            concept_mod.generate_design_concept(
                settings, "demo", DesignConceptRequest(archetype="warm-atelier"), runner=_runner
            )
        )
        await asyncio.sleep(0.05)
        release_first.set()
        results = await asyncio.gather(t1, t2, return_exceptions=True)

        successes = [r for r in results if not isinstance(r, BaseException)]
        errors = [r for r in results if isinstance(r, DesignStudioError)]
        assert len(successes) == 1, f"Expected exactly 1 success, got {len(successes)}"
        assert len(errors) == 1 and errors[0].status_code == 400, (
            f"Expected 2nd concurrent request to fail with 400 cap error, got {results}"
        )
        assert len(list(refs_dir.iterdir())) == MAX_REF_IMAGES

    asyncio.run(_scenario())


def test_godel_empty_file_and_directory_target_rejected(tmp_path: Path) -> None:
    """GÖDEL Probe 3a/b: Zero-byte file and directory at staging_path both return 400."""
    settings = make_settings(tmp_path, projects=("demo",))

    def _empty_runner(argv: list[str], _cwd: Path, _timeout: float) -> str:
        out = _extract_staging_path(argv)
        out.write_bytes(b"")
        return json.dumps({"image_path": str(out)})

    client_empty = TestClient(create_app(settings, design_concept_runner=_empty_runner))
    r_empty = client_empty.post("/api/projects/demo/design/generate-concept", json={})
    assert r_empty.status_code == 400
    assert "empty" in r_empty.json()["detail"].lower()

    def _dir_runner(argv: list[str], _cwd: Path, _timeout: float) -> str:
        out = _extract_staging_path(argv)
        out.mkdir()
        return json.dumps({"image_path": str(out)})

    client_dir = TestClient(create_app(settings, design_concept_runner=_dir_runner))
    r_dir = client_dir.post("/api/projects/demo/design/generate-concept", json={})
    assert r_dir.status_code == 400
    assert "regular file" in r_dir.json()["detail"].lower()


def test_godel_ui_stale_inflight_response_after_modal_close_and_project_switch(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3c: Closing modal & switching projects mid-generation ignores stale response."""
    node_bin = _find_node_binary()
    client = TestClient(create_app(make_settings(tmp_path, ensure_workspace=True)))
    js = client.get("/static/app.js").text

    script = r"""
const fs = require("fs");
const vm = require("vm");
const { createClassList } = require(process.argv[1]);
const js = fs.readFileSync(0, "utf8");

const byId = new Map();
class Elem {
  constructor(tag, id = "") {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this._id = id;
    this._className = "";
    this.classList = createClassList(this);
    this.children = [];
    this.childNodes = this.children;
    this.parentNode = null;
    this.attributes = new Map();
    this.listeners = new Map();
    this.style = {
      setProperty(k, v) { this[k] = String(v); },
      getPropertyValue(k) { return this[k] || ""; },
    };
    this.dataset = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.isConnected = true;
    this._text = "";
    if (id) byId.set(id, this);
  }
  get id() { return this._id; }
  set id(v) { this._id = String(v || ""); if (this._id) byId.set(this._id, this); }
  get className() { return this._className; }
  set className(v) { this._className = String(v || ""); }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map(c => c.textContent || "").join("");
  }
  set textContent(v) { this._text = String(v ?? ""); this.children.length = 0; }
  appendChild(child) {
    if (child) { child.parentNode = this; this.children.push(child); }
    return child;
  }
  replaceChildren(...nodes) {
    this.children.length = 0;
    this._text = "";
    for (const n of nodes) this.appendChild(n);
  }
  setAttribute(k, v) {
    this.attributes.set(k, String(v));
    if (k === "id") this.id = String(v);
    if (k === "class") this.className = String(v);
  }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type, evt = {}) {
    const event = { target: this, preventDefault() {}, stopPropagation() {}, ...evt };
    for (const fn of this.listeners.get(type) || []) fn(event);
  }
  click() { this.dispatch("click"); }
  focus() {}
  querySelectorAll() { return []; }
  querySelector() { return null; }
  contains(node) { return node === this; }
}

const documentMock = {
  activeElement: null,
  documentElement: new Elem("html"),
  body: new Elem("body"),
  getElementById: (id) => { if (!byId.has(id)) new Elem("div", id); return byId.get(id); },
  createElement: (tag) => new Elem(tag),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t ?? "") }),
  createDocumentFragment: () => new Elem("fragment"),
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener() {},
};

let staleResolve = null;
let clearedIntervals = 0;
const ctx = {
  document: documentMock,
  window: {
    location: { hash: "", pathname: "/", origin: "http://127.0.0.1:8787" },
    history: { state: {}, pushState() {}, back() {} },
    localStorage: { getItem: () => null, setItem() {} },
    addEventListener() {},
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    setInterval: () => 42,
    clearInterval() { clearedIntervals += 1; },
    setTimeout: () => 1,
    clearTimeout() {},
  },
  navigator: {},
  console, URL, URLSearchParams, Date, Math, Number, String, Boolean, Array, Object,
  Set, Map, RegExp, JSON, Promise, Error, encodeURIComponent, decodeURIComponent,
  setInterval: () => 42,
  clearInterval() { clearedIntervals += 1; },
  setTimeout: () => 1,
  clearTimeout() {},
  fetch: (url) => {
    if (String(url).endsWith("/design")) {
      const proj = String(url).includes("/other/") ? "other" : "demo";
      return Promise.resolve({
        ok: true, status: 200,
        json: () => Promise.resolve({
          project: proj, mode: "custom", default_theme: "dark", refs: [], brand_markdown: "",
        }),
      });
    }
    if (String(url).endsWith("/design/generate-concept")) {
      return new Promise((resolve) => {
        const staleRef = {
          filename: "concept-stale.png",
          url: "/api/projects/demo/design/refs/concept-stale.png",
          media_type: "image/png",
          size_bytes: 99,
        };
        staleResolve = () => resolve({
          ok: true, status: 200,
          json: () => Promise.resolve({
            ref: staleRef,
            summary: "Stale demo mockup",
            refs: [staleRef],
          }),
        });
      });
    }
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) });
  },
};
ctx.globalThis = ctx;

const instrumented = js.replace(
  /\}\)\(\);\s*$/,
  "\n  globalThis.__test = { state, openDesignStudioModal, closeDesignStudioModal };\n})();\n"
);
vm.runInNewContext(instrumented, ctx);

(async () => {
  ctx.__test.openDesignStudioModal("demo");
  await new Promise(r => setImmediate(r));
  byId.get("ds-concept-generate-btn").click();
  if (!ctx.__test.state.designStudio.conceptGenerating) throw new Error("Expected generating=true");

  // Close modal while request is in flight, then open a different project.
  ctx.__test.closeDesignStudioModal();
  if (clearedIntervals < 1) throw new Error("Expected interval timer to be cleared on close");
  ctx.__test.openDesignStudioModal("other");
  await new Promise(r => setImmediate(r));

  // Now resolve the stale response from "demo".
  staleResolve();
  await new Promise(r => setImmediate(r));

  const ds = ctx.__test.state.designStudio;
  if (ds.project !== "other") throw new Error("Project corrupted");
  if (ds.conceptLatestRef !== null) throw new Error("Stale concept leaked into other project");
  if (ds.refs.length !== 0) throw new Error("Stale refs leaked into other project");
  if (ds.conceptGenerating !== false) throw new Error("Stale generating flag leaked");
  console.log("STALE_GUARD_OK");
})().catch((e) => { console.error(e); process.exit(1); });
"""

    proc = subprocess.run(
        [node_bin, "-e", script, str(FAKE_DOM_JS_PATH)],
        input=js,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Node VM failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STALE_GUARD_OK" in proc.stdout
