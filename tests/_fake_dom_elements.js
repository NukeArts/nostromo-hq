/**
 * Shared lightweight DOM element and document stubs for nostromo-hq Node.js VM tests.
 *
 * Re-exported by ``tests/_fake_dom.js`` so tests can require either module:
 *   - matchesSimpleSelector / matchesSelectorList
 *   - setDataAttr / deleteDataAttr
 *   - createClassList(node, onChange)
 *   - createEl(tagName, id, options): ergonomic element stub with classList,
 *       dataset, attributes, children/childNodes sync, events, querySelector*,
 *       closest, and getBoundingClientRect().
 *   - createSimpleNode(tag, id, options): viewport/scroll-aware stub for
 *       focused timeline/widget VM tests.
 *   - createSimpleDoc(options): lightweight document + byId registry built on createEl.
 */
"use strict";

function matchesSimpleSelector(node, selector) {
  if (!node || node.nodeType !== 1) return false;
  const s = String(selector || "").trim();
  if (!s) return false;
  if (s === "[id]") return Boolean(node.id);
  if (s.startsWith("#")) return node.id === s.slice(1);
  if (s.startsWith(".")) {
    const m = s.match(/^\.([a-zA-Z0-9_-]+)(?:\[([a-zA-Z0-9_-]+)(?:=["']?([^"'\]]+)["']?)?\])?$/);
    if (m) {
      if (!node.classList || !node.classList.contains(m[1])) return false;
      if (!m[2]) return true;
      const val = node.getAttribute(m[2]);
      return m[3] !== undefined ? val === m[3] : val !== null;
    }
    return Boolean(node.classList && node.classList.contains(s.slice(1)));
  }
  const attrOnly = s.match(/^\[([a-zA-Z0-9_-]+)(?:=["']?([^"'\]]+)["']?)?\]$/);
  if (attrOnly) {
    const val = node.getAttribute(attrOnly[1]);
    return attrOnly[2] !== undefined ? val === attrOnly[2] : val !== null;
  }
  const tagAndClass = s.match(/^([a-zA-Z0-9]+)\.([a-zA-Z0-9_-]+)$/);
  if (tagAndClass) {
    return (
      node.tagName === tagAndClass[1].toUpperCase() &&
      Boolean(node.classList && node.classList.contains(tagAndClass[2]))
    );
  }
  const tagAndAttr = s.match(/^([a-zA-Z0-9]+)\[([a-zA-Z0-9_-]+)(?:=["']?([^"'\]]+)["']?)?\]$/);
  if (tagAndAttr) {
    if (node.tagName !== tagAndAttr[1].toUpperCase()) return false;
    const val = node.getAttribute(tagAndAttr[2]);
    return tagAndAttr[3] !== undefined ? val === tagAndAttr[3] : val !== null;
  }
  return node.tagName === s.toUpperCase();
}

function matchesSelectorList(node, selectorList) {
  return String(selectorList || "")
    .split(",")
    .some((part) => matchesSimpleSelector(node, part));
}

function setDataAttr(dataset, key, val) {
  if (String(key).startsWith("data-")) {
    const camel = String(key)
      .slice(5)
      .replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
    dataset[camel] = String(val);
  }
}

function deleteDataAttr(dataset, key) {
  if (String(key).startsWith("data-")) {
    const camel = String(key)
      .slice(5)
      .replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
    delete dataset[camel];
  }
}

function createClassList(node, onChange = null) {
  const getTokens = () =>
    String(node._className || "")
      .split(/\s+/)
      .filter(Boolean);
  const setTokens = (tokens) => {
    node._className = Array.from(new Set(tokens)).join(" ");
    if (typeof onChange === "function") onChange(node);
  };
  return {
    add(...cls) {
      setTokens([...getTokens(), ...cls.filter(Boolean)]);
    },
    remove(...cls) {
      const drop = new Set(cls);
      setTokens(getTokens().filter((t) => !drop.has(t)));
    },
    contains(cls) {
      return getTokens().includes(cls);
    },
    toggle(cls, force) {
      const has = getTokens().includes(cls);
      const next = force !== undefined ? Boolean(force) : !has;
      if (next) this.add(cls);
      else this.remove(cls);
      return next;
    },
    toString() {
      return node._className || "";
    },
    [Symbol.iterator]() {
      return getTokens()[Symbol.iterator]();
    },
  };
}

function createEl(
  tagName,
  id = "",
  {
    className = "",
    clientWidth = 100,
    clientHeight = 20,
    rect = null,
    onFocus = null,
    onInnerHtmlWrite = null,
  } = {}
) {
  const rawTag = String(tagName || "div");
  const isFrag = rawTag === "#fragment" || rawTag.toUpperCase() === "DOCUMENTFRAGMENT";
  const isText = rawTag === "#text";
  const attrs = new Map();
  const listeners = new Map();
  if (id) attrs.set("id", String(id));

  const node = {
    nodeType: isFrag ? 11 : isText ? 3 : 1,
    tagName: isFrag ? "#DOCUMENT-FRAGMENT" : isText ? "#TEXT" : rawTag.toUpperCase(),
    id: String(id || ""),
    _className: String(className || ""),
    _textContent: "",
    _innerHTML: "",
    attrs,
    listeners,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    value: "",
    checked: false,
    disabled: false,
    focused: false,
    isConnected: true,
    hidden: false,
    open: false,
    type: "",
    name: "",
    href: "",
    title: "",
    tabIndex: 0,
    colSpan: 1,
    scope: "",
    scrollTop: 0,
    scrollLeft: 0,
    scrollHeight: 0,
    scrollWidth: clientWidth,
    clientWidth,
    clientHeight,
    get childNodes() {
      return this.children;
    },
    set childNodes(val) {
      this.children = Array.isArray(val) ? val : [];
    },
    get firstChild() {
      return this.children[0] || null;
    },
    get lastChild() {
      return this.children.length > 0 ? this.children[this.children.length - 1] : null;
    },
    get className() {
      return this._className;
    },
    set className(val) {
      const tokens = String(val || "")
        .split(/\s+/)
        .filter(Boolean);
      this._className = Array.from(new Set(tokens)).join(" ");
    },
    get textContent() {
      if (this.children.length === 0) return this._textContent;
      return this.children.map((c) => c.textContent || "").join("");
    },
    set textContent(val) {
      this._textContent = val === null || val === undefined ? "" : String(val);
      for (const old of this.children) {
        old.parentNode = null;
        old.parentElement = null;
      }
      this.children = [];
    },
    get innerHTML() {
      return this._innerHTML;
    },
    set innerHTML(val) {
      this._innerHTML = String(val ?? "");
      if (typeof onInnerHtmlWrite === "function") onInnerHtmlWrite(val, this);
      if (this._innerHTML === "") {
        this.children = [];
        this._textContent = "";
      }
    },
    setAttribute(k, v) {
      const key = String(k);
      const val = String(v);
      attrs.set(key, val);
      if (key === "id") this.id = val;
      if (key === "class") this.className = val;
      if (key === "href") this.href = val;
      if (key === "title") this.title = val;
      setDataAttr(this.dataset, key, val);
    },
    getAttribute(k) {
      const key = String(k);
      if (key === "id") return this.id || (attrs.has("id") ? attrs.get("id") : null);
      if (key === "class") return this._className || (attrs.has("class") ? attrs.get("class") : null);
      return attrs.has(key) ? attrs.get(key) : null;
    },
    removeAttribute(k) {
      const key = String(k);
      attrs.delete(key);
      if (key === "class") this._className = "";
      deleteDataAttr(this.dataset, key);
    },
    hasAttribute(k) {
      return attrs.has(String(k));
    },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const kids = (child.children || []).slice();
        child.children = [];
        for (const kid of kids) this.appendChild(kid);
        return child;
      }
      child.parentNode = this;
      child.parentElement = this.nodeType === 1 ? this : null;
      this.children.push(child);
      return child;
    },
    insertBefore(newChild, refNode) {
      if (!newChild) return newChild;
      if (!refNode) return this.appendChild(newChild);
      const idx = this.children.indexOf(refNode);
      if (idx === -1) return this.appendChild(newChild);
      if (newChild.nodeType === 11) {
        const kids = (newChild.children || []).slice();
        newChild.children = [];
        for (const kid of kids) this.insertBefore(kid, refNode);
        return newChild;
      }
      newChild.parentNode = this;
      newChild.parentElement = this.nodeType === 1 ? this : null;
      this.children.splice(idx, 0, newChild);
      return newChild;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) {
        this.children.splice(idx, 1);
        child.parentNode = null;
        child.parentElement = null;
      }
      return child;
    },
    replaceChildren(...items) {
      for (const old of this.children) {
        old.parentNode = null;
        old.parentElement = null;
      }
      this.children = [];
      for (const item of items) {
        if (item !== null && item !== undefined) this.appendChild(item);
      }
    },
    remove() {
      if (this.parentNode && typeof this.parentNode.removeChild === "function") {
        this.parentNode.removeChild(this);
      }
    },
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    },
    matches(selector) {
      return matchesSelectorList(this, selector);
    },
    closest(selector) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchesSelectorList(cur, selector)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    querySelectorAll(selector) {
      const out = [];
      const walk = (n) => {
        for (const c of n.children || []) {
          if (c.nodeType === 1) {
            if (matchesSelectorList(c, selector)) out.push(c);
            walk(c);
          }
        }
      };
      walk(this);
      return out;
    },
    querySelector(selector) {
      return this.querySelectorAll(selector)[0] || null;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const arr = listeners.get(type);
      if (!arr) return;
      const idx = arr.indexOf(fn);
      if (idx !== -1) arr.splice(idx, 1);
    },
    dispatchEvent(evtOrType, evtObj = {}) {
      const type = typeof evtOrType === "string" ? evtOrType : evtOrType && evtOrType.type;
      const payload =
        typeof evtOrType === "string"
          ? Object.assign(
              {
                type,
                target: this,
                currentTarget: this,
                defaultPrevented: false,
                preventDefault() {
                  this.defaultPrevented = true;
                },
                stopPropagation() {},
              },
              evtObj
            )
          : evtOrType;
      for (const fn of (listeners.get(type) || []).slice()) {
        fn.call(this, payload);
      }
      return !payload.defaultPrevented;
    },
    dispatch(type, evtObj = {}) {
      return this.dispatchEvent(type, evtObj);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent("click");
    },
    focus() {
      this.focused = true;
      if (typeof onFocus === "function") onFocus(this);
    },
    blur() {},
    scrollIntoView() {},
    getBoundingClientRect() {
      if (typeof rect === "function") return rect(this);
      if (rect && typeof rect === "object") return Object.assign({}, rect);
      return {
        top: 0,
        left: 0,
        right: this.clientWidth,
        bottom: this.clientHeight,
        width: this.clientWidth,
        height: this.clientHeight,
      };
    },
  };
  node.classList = createClassList(node);
  return node;
}

function createSimpleNode(
  tag,
  id = "",
  {
    onInnerHtmlWrite = null,
    clientWidth = 1200,
    clientHeight = 100,
    getClientWidth = null,
    isHidden = null,
    onClassListChange = null,
  } = {}
) {
  const attrs = new Map();
  const listeners = new Map();
  const hiddenNow = (n) => typeof isHidden === "function" && Boolean(isHidden(n));
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    nodeType: 1,
    id,
    hidden: false,
    _className: "",
    dataset: {},
    style: {},
    childNodes: [],
    parentNode: null,
    parentElement: null,
    _textContent: "",
    _scrollLeft: 0,
    _scrollTop: 0,
    clientHeight,
    get clientWidth() {
      if (hiddenNow(this)) return 0;
      return typeof getClientWidth === "function" ? getClientWidth(this) : clientWidth;
    },
    get scrollWidth() {
      if (hiddenNow(this)) return 0;
      const w = parseInt(this.style && this.style.width, 10);
      if (Number.isFinite(w) && w > 0) return w;
      const first = this.childNodes && this.childNodes[0];
      if (first && first.style && first.style.width) {
        const cw = parseInt(first.style.width, 10);
        if (Number.isFinite(cw) && cw > 0) return cw;
      }
      return this.clientWidth;
    },
    get scrollLeft() {
      return hiddenNow(this) ? 0 : this._scrollLeft;
    },
    set scrollLeft(v) {
      if (hiddenNow(this)) {
        this._scrollLeft = 0;
        return;
      }
      this._scrollLeft = Math.max(0, Number(v) || 0);
    },
    get scrollTop() {
      return this._scrollTop;
    },
    set scrollTop(v) {
      this._scrollTop = Math.max(0, Number(v) || 0);
    },
    get textContent() {
      if (this.childNodes.length === 0) return this._textContent;
      return this._textContent + this.childNodes.map((c) => c.textContent || "").join("");
    },
    set textContent(v) {
      this._textContent = String(v == null ? "" : v);
      this.childNodes = [];
    },
    get innerHTML() {
      return "";
    },
    set innerHTML(v) {
      if (typeof onInnerHtmlWrite === "function") onInnerHtmlWrite(v, this);
    },
    get className() {
      return this._className;
    },
    set className(v) {
      this._className = String(v || "");
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "class") this._className = String(v);
      setDataAttr(this.dataset, k, v);
    },
    getAttribute(k) {
      return attrs.has(k) ? attrs.get(k) : null;
    },
    removeAttribute(k) {
      attrs.delete(k);
      deleteDataAttr(this.dataset, k);
    },
    hasAttribute(k) {
      return attrs.has(k);
    },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const kids = child.childNodes.slice();
        child.childNodes = [];
        kids.forEach((k) => this.appendChild(k));
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.childNodes.push(child);
      return child;
    },
    replaceChildren(...items) {
      this.childNodes = [];
      items.forEach((item) => this.appendChild(item));
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, event = {}) {
      for (const fn of listeners.get(type) || []) fn(event);
    },
    getBoundingClientRect() {
      return {
        left: 0,
        top: 0,
        right: this.clientWidth,
        bottom: this.clientHeight,
        width: this.clientWidth,
        height: this.clientHeight,
      };
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const ch of n.childNodes || []) {
          if (matchesSelectorList(ch, sel)) out.push(ch);
          walk(ch);
        }
      };
      walk(this);
      return out;
    },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
    focus() {},
    scrollIntoView() {},
    closest(sel) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchesSelectorList(cur, sel)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
  };
  node.classList = createClassList(node, onClassListChange);
  return node;
}

function createSimpleDoc({ autoCreateOnGetById = true, extraNodes = [] } = {}) {
  const byId = new Map();
  const docListeners = new Map();
  const documentMock = {
    activeElement: null,
    documentElement: createEl("html"),
    body: createEl("body"),
    byId,
    register(id, tag = "div", className = "") {
      if (byId.has(id)) return byId.get(id);
      const el = createEl(tag, id, {
        className,
        onFocus: (n) => {
          documentMock.activeElement = n;
        },
      });
      byId.set(id, el);
      return el;
    },
    getElementById(id) {
      if (byId.has(id)) return byId.get(id);
      if (!autoCreateOnGetById) return null;
      return this.register(id, "div");
    },
    createElement(tag) {
      return createEl(tag, "", {
        onFocus: (n) => {
          documentMock.activeElement = n;
        },
      });
    },
    createDocumentFragment() {
      return createEl("#fragment");
    },
    createTextNode(text) {
      const t = createEl("#text");
      t._textContent = String(text ?? "");
      return t;
    },
    querySelectorAll(sel) {
      const out = [];
      const seen = new Set();
      for (const el of byId.values()) {
        if (matchesSelectorList(el, sel) && !seen.has(el)) {
          seen.add(el);
          out.push(el);
        }
        for (const desc of el.querySelectorAll(sel)) {
          if (!seen.has(desc)) {
            seen.add(desc);
            out.push(desc);
          }
        }
      }
      return out;
    },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const arr = docListeners.get(type);
      if (!arr) return;
      const idx = arr.indexOf(fn);
      if (idx !== -1) arr.splice(idx, 1);
    },
    dispatchEvent(evtOrType, evtObj = {}) {
      const type = typeof evtOrType === "string" ? evtOrType : evtOrType && evtOrType.type;
      const payload =
        typeof evtOrType === "string"
          ? Object.assign(
              {
                type,
                target: this.activeElement || this.body,
                defaultPrevented: false,
                preventDefault() {
                  this.defaultPrevented = true;
                },
                stopPropagation() {},
              },
              evtObj
            )
          : evtOrType;
      for (const fn of (docListeners.get(type) || []).slice()) fn(payload);
      return !payload.defaultPrevented;
    },
  };
  for (const spec of extraNodes) {
    const [id, tag = "div", cls = ""] = spec;
    documentMock.register(id, tag, cls);
  }
  return documentMock;
}

module.exports = {
  matchesSimpleSelector,
  matchesSelectorList,
  setDataAttr,
  deleteDataAttr,
  createClassList,
  createEl,
  createSimpleNode,
  createSimpleDoc,
};
