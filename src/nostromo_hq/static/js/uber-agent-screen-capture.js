  /* ========================================================================
     Uber Agent 1-Tap Viewport Screen Capture (TKT-0305)
     Self-hosted, CSP-safe SVG foreignObject + canvas rasterizer (plain HTTP)
     ======================================================================== */

  const UBER_CAPTURE_XHTML_NS = "http" + "://www.w3.org/1999/xhtml";
  const UBER_CAPTURE_EXCLUDED_IDS = new Set([
    "uber-agent-drawer",
    "uber-agent-backdrop",
    "uber-agent-fab",
    "uber-agent-lightbox",
    "nostromo-tooltip",
  ]);
  const UBER_CAPTURE_EXCLUDED_TAGS = new Set([
    "SCRIPT",
    "NOSCRIPT",
    "IFRAME",
    "OBJECT",
    "EMBED",
    "LINK",
  ]);
  const UBER_CAPTURE_MAX_DPR = 2;
  const UBER_CAPTURE_IMAGE_TIMEOUT_MS = 10000;
  // XML 1.0 forbids C0 control chars (e.g. ANSI ESC \x1b in logs/tooltips) and FFFE/FFFF.
  // eslint-disable-next-line no-control-regex
  const UBER_CAPTURE_XML_ILLEGAL_RE = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\uFFFE\uFFFF]/g;

  function sanitizeXmlForSvgDataUrl(rawXml) {
    const cleaned = String(rawXml || "").replace(UBER_CAPTURE_XML_ILLEGAL_RE, "");
    if (typeof cleaned.toWellFormed === "function") {
      return cleaned.toWellFormed();
    }
    return cleaned;
  }

  function formatUberCaptureFilename(now = new Date()) {
    const rawTab =
      typeof state !== "undefined" && typeof state.activeTab === "string"
        ? state.activeTab.toLowerCase()
        : "overview";
    const safeTab = rawTab.replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "") || "overview";
    const pad2 = (n) => String(Math.max(0, Math.floor(n))).padStart(2, "0");
    const hh = pad2(now.getHours());
    const mm = pad2(now.getMinutes());
    const ss = pad2(now.getSeconds());
    return `screen-${safeTab}-${hh}${mm}${ss}.png`;
  }

  function isExcludedCaptureElement(node) {
    if (!node || node.nodeType !== 1) {
      return false;
    }
    const tag = typeof node.tagName === "string" ? node.tagName.toUpperCase() : "";
    if (UBER_CAPTURE_EXCLUDED_TAGS.has(tag)) {
      return true;
    }
    if (node.id && UBER_CAPTURE_EXCLUDED_IDS.has(node.id)) {
      return true;
    }
    if (node.classList && node.classList.contains("nostromo-tooltip")) {
      return true;
    }
    if (
      typeof node.getAttribute === "function" &&
      node.getAttribute("data-capture-exclude") === "true"
    ) {
      return true;
    }
    return false;
  }

  function collectDocumentStylesForCapture() {
    const chunks = [];
    if (typeof document === "undefined" || !document.styleSheets) {
      return "";
    }
    for (const sheet of Array.from(document.styleSheets)) {
      let rules = null;
      try {
        rules = sheet.cssRules;
      } catch (_err) {
        rules = null;
      }
      if (!rules) {
        continue;
      }
      for (const rule of Array.from(rules)) {
        if (rule && typeof rule.cssText === "string") {
          chunks.push(rule.cssText);
        }
      }
    }
    return chunks.join("\n");
  }

  function rasterizeCanvasElementToImg(origCanvas) {
    const img = document.createElement("img");
    if (origCanvas.className && typeof origCanvas.className === "string") {
      img.className = origCanvas.className;
    }
    if (origCanvas.style && origCanvas.style.cssText) {
      img.style.cssText = origCanvas.style.cssText;
    }
    img.alt = "";
    const rect =
      typeof origCanvas.getBoundingClientRect === "function"
        ? origCanvas.getBoundingClientRect()
        : null;
    const widthPx =
      rect && rect.width > 0
        ? rect.width
        : typeof origCanvas.clientWidth === "number" && origCanvas.clientWidth > 0
          ? origCanvas.clientWidth
          : origCanvas.width || 0;
    const heightPx =
      rect && rect.height > 0
        ? rect.height
        : typeof origCanvas.clientHeight === "number" && origCanvas.clientHeight > 0
          ? origCanvas.clientHeight
          : origCanvas.height || 0;
    if (widthPx > 0) {
      img.style.width = `${widthPx}px`;
    }
    if (heightPx > 0) {
      img.style.height = `${heightPx}px`;
    }
    img.style.display =
      typeof window !== "undefined" && typeof window.getComputedStyle === "function"
        ? window.getComputedStyle(origCanvas).display || "block"
        : "block";

    if (origCanvas.width > 0 && origCanvas.height > 0) {
      try {
        img.src = origCanvas.toDataURL("image/png");
      } catch (_canvasErr) {
        // Ignore tainted canvas; keep empty sized placeholder
      }
    }
    return img;
  }

  function inlineSameOriginImageForCapture(origImg, cloneImg) {
    const src = typeof origImg.getAttribute === "function" ? origImg.getAttribute("src") : "";
    if (!src || src.startsWith("data:")) {
      return;
    }
    if (!origImg.complete || !(origImg.naturalWidth > 0) || !(origImg.naturalHeight > 0)) {
      cloneImg.removeAttribute("src");
      return;
    }
    try {
      const offscreen = document.createElement("canvas");
      offscreen.width = origImg.naturalWidth;
      offscreen.height = origImg.naturalHeight;
      const ctx = offscreen.getContext("2d");
      if (ctx) {
        ctx.drawImage(origImg, 0, 0);
        cloneImg.src = offscreen.toDataURL("image/png");
      } else {
        cloneImg.removeAttribute("src");
      }
    } catch (_imgErr) {
      cloneImg.removeAttribute("src");
    }
  }

  function syncFormElementForCapture(origEl, cloneEl) {
    const tag = typeof origEl.tagName === "string" ? origEl.tagName.toUpperCase() : "";
    if (tag === "INPUT") {
      const type = String(origEl.type || "").toLowerCase();
      if (type === "checkbox" || type === "radio") {
        if (origEl.checked) {
          cloneEl.setAttribute("checked", "checked");
        } else {
          cloneEl.removeAttribute("checked");
        }
      } else if (type !== "password" && type !== "file") {
        cloneEl.setAttribute("value", origEl.value || "");
      }
    } else if (tag === "TEXTAREA") {
      cloneEl.textContent = origEl.value || "";
    } else if (tag === "SELECT") {
      const origOptions = origEl.options ? Array.from(origEl.options) : [];
      const cloneOptions = cloneEl.options ? Array.from(cloneEl.options) : [];
      for (let idx = 0; idx < origOptions.length && idx < cloneOptions.length; idx += 1) {
        if (origOptions[idx].selected) {
          cloneOptions[idx].setAttribute("selected", "selected");
        } else {
          cloneOptions[idx].removeAttribute("selected");
        }
      }
    }
  }

  function cloneSubtreeForCapture(origNode) {
    if (!origNode) {
      return null;
    }
    if (origNode.nodeType === 3) {
      return document.createTextNode(origNode.nodeValue || "");
    }
    if (origNode.nodeType !== 1) {
      return null;
    }
    if (isExcludedCaptureElement(origNode)) {
      return null;
    }

    const tag = typeof origNode.tagName === "string" ? origNode.tagName.toUpperCase() : "";
    if (tag === "CANVAS") {
      return rasterizeCanvasElementToImg(origNode);
    }

    if (origNode.namespaceURI === SVG_NS) {
      return origNode.cloneNode(true);
    }

    const cloneEl = origNode.cloneNode(false);
    if (tag === "IMG") {
      inlineSameOriginImageForCapture(origNode, cloneEl);
      return cloneEl;
    }
    syncFormElementForCapture(origNode, cloneEl);

    for (const child of Array.from(origNode.childNodes)) {
      const clonedChild = cloneSubtreeForCapture(child);
      if (clonedChild) {
        cloneEl.appendChild(clonedChild);
      }
    }
    return cloneEl;
  }

  function resolveCaptureBackgroundColor() {
    if (typeof window === "undefined" || typeof window.getComputedStyle !== "function") {
      return "#0b1017";
    }
    const candidates = [document.body, document.documentElement];
    for (const target of candidates) {
      if (!target) {
        continue;
      }
      const bg = window.getComputedStyle(target).backgroundColor;
      if (bg && bg !== "transparent" && bg !== "rgba(0, 0, 0, 0)") {
        return bg;
      }
    }
    const theme =
      document.documentElement && document.documentElement.getAttribute("data-theme") === "light"
        ? "light"
        : "dark";
    return theme === "light" ? "#f5f7fb" : "#0b1017";
  }

  function buildViewportCaptureSvgDataUrl(vw, vh, scrollX, scrollY) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("xmlns", SVG_NS);
    svg.setAttribute("width", String(vw));
    svg.setAttribute("height", String(vh));
    svg.setAttribute("viewBox", `0 0 ${vw} ${vh}`);

    const cssText = collectDocumentStylesForCapture();
    if (cssText) {
      const styleEl = document.createElementNS(SVG_NS, "style");
      styleEl.textContent = cssText;
      svg.appendChild(styleEl);
    }

    const foreignObject = document.createElementNS(SVG_NS, "foreignObject");
    foreignObject.setAttribute("x", "0");
    foreignObject.setAttribute("y", "0");
    foreignObject.setAttribute("width", String(vw));
    foreignObject.setAttribute("height", String(vh));

    const htmlClone = document.createElementNS(UBER_CAPTURE_XHTML_NS, "html");
    htmlClone.setAttribute("xmlns", UBER_CAPTURE_XHTML_NS);
    if (document.documentElement) {
      for (const attr of Array.from(document.documentElement.attributes)) {
        if (attr.name === "style") {
          continue;
        }
        htmlClone.setAttribute(attr.name, attr.value);
      }
    }
    htmlClone.setAttribute(
      "style",
      `margin:0;padding:0;width:${vw}px;height:${vh}px;overflow:hidden;`
    );

    const bodyClone = document.createElementNS(UBER_CAPTURE_XHTML_NS, "body");
    if (document.body) {
      for (const attr of Array.from(document.body.attributes)) {
        if (attr.name === "style") {
          continue;
        }
        bodyClone.setAttribute(attr.name, attr.value);
      }
    }
    bodyClone.setAttribute(
      "style",
      `margin:0;padding:0;width:${vw}px;height:${vh}px;overflow:hidden;position:relative;`
    );

    const bodyComputed =
      document.body && typeof window.getComputedStyle === "function"
        ? window.getComputedStyle(document.body)
        : null;
    const bodyPadTop = bodyComputed ? bodyComputed.paddingTop : "0px";
    const bodyPadRight = bodyComputed ? bodyComputed.paddingRight : "0px";
    const bodyPadBottom = bodyComputed ? bodyComputed.paddingBottom : "0px";
    const bodyPadLeft = bodyComputed ? bodyComputed.paddingLeft : "0px";

    const scrollWrap = document.createElementNS(UBER_CAPTURE_XHTML_NS, "div");
    scrollWrap.setAttribute(
      "style",
      [
        "position:relative",
        `width:${vw}px`,
        "box-sizing:border-box",
        `padding:${bodyPadTop} ${bodyPadRight} ${bodyPadBottom} ${bodyPadLeft}`,
        `transform:translate(${-scrollX}px, ${-scrollY}px)`,
        "transform-origin:0 0",
      ].join(";") + ";"
    );

    const fixedLayer = document.createElementNS(UBER_CAPTURE_XHTML_NS, "div");
    fixedLayer.setAttribute(
      "style",
      `position:absolute;inset:0;width:${vw}px;height:${vh}px;pointer-events:none;`
    );

    if (document.body) {
      for (const child of Array.from(document.body.childNodes)) {
        if (child.nodeType === 1 && isExcludedCaptureElement(child)) {
          continue;
        }
        const cloned = cloneSubtreeForCapture(child);
        if (!cloned) {
          continue;
        }
        let isFixed = false;
        if (child.nodeType === 1 && typeof window.getComputedStyle === "function") {
          const pos = window.getComputedStyle(child).position;
          isFixed = pos === "fixed";
        }
        if (isFixed) {
          fixedLayer.appendChild(cloned);
        } else {
          scrollWrap.appendChild(cloned);
        }
      }
    }

    bodyClone.appendChild(scrollWrap);
    if (fixedLayer.childNodes.length > 0) {
      bodyClone.appendChild(fixedLayer);
    }
    htmlClone.appendChild(bodyClone);
    foreignObject.appendChild(htmlClone);
    svg.appendChild(foreignObject);

    const serialized = sanitizeXmlForSvgDataUrl(new XMLSerializer().serializeToString(svg));
    return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(serialized)}`;
  }

  function loadImageFromDataUrl(dataUrl) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      let settled = false;
      const timerId = setTimeout(() => {
        if (settled) {
          return;
        }
        settled = true;
        reject(new Error("Screen capture timed out while rendering."));
      }, UBER_CAPTURE_IMAGE_TIMEOUT_MS);

      img.onload = () => {
        if (settled) {
          return;
        }
        settled = true;
        clearTimeout(timerId);
        resolve(img);
      };
      img.onerror = () => {
        if (settled) {
          return;
        }
        settled = true;
        clearTimeout(timerId);
        reject(new Error("Failed to rasterize viewport snapshot."));
      };
      img.decoding = "async";
      img.src = dataUrl;
    });
  }

  function hasNonTrivialCanvasPixels(ctx, width, height) {
    if (!ctx || width <= 0 || height <= 0) {
      return false;
    }
    let data;
    try {
      data = ctx.getImageData(0, 0, width, height).data;
    } catch (_err) {
      return false;
    }
    if (!data || data.length < 4) {
      return false;
    }

    const totalPixels = width * height;
    const stride = Math.max(1, Math.floor(totalPixels / 2000));
    let firstR = -1;
    let firstG = -1;
    let firstB = -1;
    let opaqueCount = 0;
    let distinctCount = 0;

    for (let p = 0; p < totalPixels; p += stride) {
      const idx = p * 4;
      const a = data[idx + 3];
      if (a > 0) {
        opaqueCount += 1;
        const r = data[idx];
        const g = data[idx + 1];
        const b = data[idx + 2];
        if (firstR === -1) {
          firstR = r;
          firstG = g;
          firstB = b;
        } else if (
          Math.abs(r - firstR) + Math.abs(g - firstG) + Math.abs(b - firstB) >= 12
        ) {
          distinctCount += 1;
          if (distinctCount >= 8) {
            return true;
          }
        }
      }
    }
    return opaqueCount > 0 && distinctCount > 0;
  }

  function canvasToPngBlob(canvas) {
    return new Promise((resolve, reject) => {
      if (typeof canvas.toBlob !== "function") {
        reject(new Error("Browser does not support PNG export."));
        return;
      }
      canvas.toBlob((blob) => {
        if (!blob || blob.size === 0) {
          reject(new Error("Captured screenshot was empty."));
          return;
        }
        resolve(blob);
      }, "image/png");
    });
  }

  async function renderImageToPngBlob(img, vw, vh, dpr, bgColor) {
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(vw * dpr));
    canvas.height = Math.max(1, Math.round(vh * dpr));
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      throw new Error("Unable to initialize 2D canvas for screen capture.");
    }
    ctx.fillStyle = bgColor;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.drawImage(img, 0, 0, vw, vh);
    ctx.restore();

    if (!hasNonTrivialCanvasPixels(ctx, canvas.width, canvas.height)) {
      throw new Error("Captured screen appeared blank.");
    }
    return canvasToPngBlob(canvas);
  }

  async function captureCurrentViewportPngFile() {
    if (typeof window === "undefined" || typeof document === "undefined" || !document.body) {
      throw new Error("Screen capture is unavailable in this environment.");
    }

    const vw = Math.max(1, Math.round(window.innerWidth || 0));
    const vh = Math.max(1, Math.round(window.innerHeight || 0));
    const scrollX = Math.max(0, Math.round(window.scrollX || 0));
    const scrollY = Math.max(0, Math.round(window.scrollY || 0));
    const dpr = Math.min(UBER_CAPTURE_MAX_DPR, Math.max(1, Number(window.devicePixelRatio) || 1));
    const bgColor = resolveCaptureBackgroundColor();

    const svgDataUrl = buildViewportCaptureSvgDataUrl(vw, vh, scrollX, scrollY);
    const img = await loadImageFromDataUrl(svgDataUrl);

    let blob = await renderImageToPngBlob(img, vw, vh, dpr, bgColor);
    if (blob.size > UBER_AGENT_MAX_UPLOAD_BYTES && dpr > 1) {
      blob = await renderImageToPngBlob(img, vw, vh, 1, bgColor);
    }

    const filename = formatUberCaptureFilename();
    if (typeof File === "function") {
      return new File([blob], filename, { type: "image/png" });
    }
    blob.name = filename;
    return blob;
  }

  async function handleUberScreenCapture() {
    if (state.uberAgent.capturing || state.uberAgent.sending) {
      return;
    }

    hideDarkTooltip();
    state.uberAgent.capturing = true;
    setUberAgentError(null);
    updateUberComposerControls();

    try {
      const file = await captureCurrentViewportPngFile();
      await uploadUberAttachment(file);
    } catch (err) {
      const msg =
        err instanceof Error && err.message
          ? `Screen capture failed: ${err.message}`
          : "Screen capture failed. Please try again.";
      setUberAgentError(msg);
    } finally {
      state.uberAgent.capturing = false;
      updateUberComposerControls();
    }
  }
