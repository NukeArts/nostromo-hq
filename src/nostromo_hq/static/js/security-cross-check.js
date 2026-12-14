/* Security Audit "3-Model" cross-check toggle (Gemini + Claude + Codex + Adjudicator). */
const secCrossCheck = (() => {
  let pressed = false;
  let boundProject = null;
  let bound = false;

  function button() {
    return typeof els !== "undefined" ? els.projectModalSecCrossCheckToggle : null;
  }

  function paint() {
    const btn = button();
    if (!btn) return;
    btn.classList.toggle("is-active", pressed);
    btn.setAttribute("aria-pressed", pressed ? "true" : "false");
  }

  function currentProject() {
    return typeof state !== "undefined" ? state.projectModalProject || null : null;
  }

  /** Never carry the toggle to another project or across a modal reopen. */
  function reset() {
    pressed = false;
    boundProject = currentProject();
    const btn = button();
    if (btn) btn.disabled = false;
    paint();
  }

  function ensureProject() {
    if (boundProject !== currentProject()) reset();
  }

  function toggle() {
    const btn = button();
    if (!btn || btn.disabled) return;
    ensureProject();
    pressed = !pressed;
    paint();
  }

  function bind() {
    const btn = button();
    if (!btn || bound) return;
    bound = true;
    btn.addEventListener("click", toggle);
  }

  function syncStatus(data) {
    bind();
    ensureProject();
    const running = Boolean(data && data.running);
    const cross = button();
    const tickets = typeof els !== "undefined" ? els.projectModalSecTicketsToggle : null;
    if (cross) cross.disabled = running;
    if (tickets) tickets.disabled = running;
    paint();
  }

  function startBody() {
    ensureProject();
    return { cross_check: Boolean(pressed) };
  }

  return { reset, syncStatus, startBody, toggle, bind, isPressed: () => pressed };
})();
