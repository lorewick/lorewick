/* Lorewick — themed tooltips.
   The native `title` attribute stays the single source of the text (i18n
   keeps filling it, screen readers keep reading it), but it is never shown
   itself: on hover/focus the text is lifted into a fixed-position layer
   styled with the active palette tokens, so every tooltip matches the
   current day/night theme and palette instead of the OS default bubble.

   The layer is a single element: text set → measured → placed above the
   target (flipped below when there is no room, clamped to the viewport).
   Touch screens get no tooltips — there is no hover to trigger them. */

const SHOW_DELAY_MS = 240; // hover dwell before the bubble appears
const GAP = 9; // breathing room between target and bubble
const EDGE = 8; // keep-away distance from the viewport edges

let layer = null; // the single tooltip element
let cur = null; // element currently described by the layer
let savedText = ""; // title value stashed while it is suppressed
let timer = 0;

function ensureLayer() {
  if (layer) return layer;
  layer = document.createElement("div");
  layer.id = "tooltip";
  layer.setAttribute("role", "tooltip");
  document.body.appendChild(layer);
  return layer;
}

/* Tooltips are a pointer-hover affordance: on touch devices a "hover" is a
   tap that must go straight to the button, never to a bubble. */
function hoverable() {
  return window.matchMedia("(hover: hover) and (pointer: fine)").matches;
}

function targetOf(e) {
  const t = e.target;
  return t && t.closest ? t.closest("[title]") : null;
}

/* Restore the native title once the bubble is gone, unless i18n refilled it
   in the meantime (then the fresh value wins and nothing is restored). */
function release(el) {
  if (el && savedText && !el.title) el.title = savedText;
  savedText = "";
}

/* A target that becomes disabled or hidden while its bubble is open loses
   focus silently: Chromium fires no focusout/blur for a disabled button, so
   release() would never run and the native title (the accessible name) would
   stay blank forever — the send button ended up nameless after every
   generation. Watching the attributes catches that case directly. */
function watchTargetState() {
  const watcher = new MutationObserver(() => {
    if (cur && (cur.disabled || cur.hidden || !cur.isConnected)) close();
  });
  watcher.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["disabled", "hidden"],
    subtree: true,
  });
}

function place(el) {
  const tw = layer.offsetWidth,
    th = layer.offsetHeight;
  const r = el.getBoundingClientRect();
  let x = r.left + r.width / 2 - tw / 2;
  x = Math.max(EDGE, Math.min(window.innerWidth - tw - EDGE, x));
  let y = r.top - th - GAP;
  if (y < EDGE) y = Math.min(window.innerHeight - th - EDGE, r.bottom + GAP);
  layer.style.left = Math.round(x) + "px";
  layer.style.top = Math.round(y) + "px";
}

function open(el, text) {
  ensureLayer();
  layer.textContent = text;
  place(el);
  layer.classList.add("show");
}

function close() {
  clearTimeout(timer);
  if (cur) {
    release(cur);
    cur = null;
  }
  if (layer) layer.classList.remove("show");
}

export function initTooltips() {
  document.addEventListener("pointerover", (e) => {
    if (!hoverable()) return;
    const el = targetOf(e);
    if (!el) return;
    if (el === cur) return; // moved within the same target
    close(); // leave one target → hide at once
    const text = (el.title || "").trim();
    if (!text) return;
    cur = el;
    savedText = text;
    el.title = ""; // suppress the native OS bubble
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (cur === el) open(el, savedText);
    }, SHOW_DELAY_MS);
  });

  document.addEventListener("pointerout", (e) => {
    if (!cur) return;
    // still inside the target? (moved between its children, or into a
    // nested tooltip holder) → keep the bubble
    if (e.relatedTarget && cur.contains(e.relatedTarget)) return;
    const el = targetOf(e);
    if (el && el !== cur && cur.contains(el)) return;
    close();
  });

  // keyboard users get the bubble without the dwell delay
  document.addEventListener("focusin", (e) => {
    if (!hoverable()) return;
    const el = targetOf(e);
    if (!el || el === cur) return;
    close();
    const text = (el.title || "").trim();
    if (!text) return;
    cur = el;
    savedText = text;
    el.title = "";
    open(el, savedText);
  });
  document.addEventListener("focusout", () => {
    if (cur) close();
  });
  // safety net: blur (capture) also fires when a focused element is
  // disabled or removed from the DOM
  document.addEventListener(
    "blur",
    () => {
      if (cur) close();
    },
    true,
  );

  // a bubble must never stick to a target that scrolled or disappeared
  window.addEventListener(
    "scroll",
    () => {
      if (cur) close();
    },
    true,
  );
  window.addEventListener("resize", () => {
    if (cur) close();
  });
  document.addEventListener("pointerdown", () => {
    if (cur) close();
  });
  watchTargetState();
}
