/* Global type-to-focus rule.

   One document-level listener serves every tab, panel, sidebar widget and
   modal: when the user starts typing a printable character while no text
   field is focused, the character is inserted into the best visible text
   field. The first field with the highest `data-type-focus` priority wins;
   ties are resolved by DOM order. Fields scrolled out of the viewport or
   clipped by a scroll container are ignored ("the field the user sees").

   Scopes (in order): the topmost open modal, the lock screen, or the whole
   page. Non-text controls (checkbox, range, file, number, select) never
   capture type-to-focus, but a focused number/select keeps its native keys. */

const TEXT_INPUT_TYPES = new Set(["text", "search", "email", "url", "tel", "password"]);
const INTERACTIVE_SPACE = "button, a[href], summary, input, select, textarea, [role='button']";

let initialized = false;

function inputType(el) {
  const raw = el && el.getAttribute ? el.getAttribute("type") : el && el.type;
  return (
    String(raw || "text")
      .trim()
      .toLowerCase() || "text"
  );
}

function tagName(el) {
  return String((el && el.tagName) || "").toUpperCase();
}

export function isTextEntryField(el) {
  if (!el) return false;
  if (el.disabled || el.readOnly) return false;
  const tag = tagName(el);
  if (tag === "TEXTAREA") return true;
  if (tag !== "INPUT") return false;
  return TEXT_INPUT_TYPES.has(inputType(el));
}

/* Broad "this is a form control that should keep keyboard input" check.
   Used for the focused element: text fields are also caught by
   isTextEntryField; number/select/contenteditable must keep their native
   keys too (typing digits into a focused number field must not redirect). */
export function isEditableElement(target) {
  if (!target) return false;
  if (target.isContentEditable === true) return true;
  const tag = tagName(target);
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
}

function blocksTypeToFocus(target) {
  if (!target) return false;
  if (target.isContentEditable === true) return true;
  const tag = tagName(target);
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag !== "INPUT") return false;
  return isTextEntryField(target) || inputType(target) === "number";
}

export function pickTypeTarget(candidates) {
  let best = null;
  for (const item of candidates || []) {
    if (!item || !item.el) continue;
    if (!best) {
      best = item;
      continue;
    }
    const priority = Number(item.priority) || 0;
    const bestPriority = Number(best.priority) || 0;
    if (priority > bestPriority || (priority === bestPriority && item.order < best.order)) {
      best = item;
    }
  }
  return best ? best.el : null;
}

function isClipOverflow(value) {
  return value === "auto" || value === "scroll" || value === "hidden" || value === "clip";
}

/* True when the field is rendered in the viewport and not clipped away by
   a scrolling/overflow ancestor (e.g. a settings card above the fold). */
export function isVisibleInViewport(el) {
  if (!el || !el.isConnected || el.hidden) return false;
  if (el.closest && el.closest(".hidden, [hidden]")) return false;
  if (
    typeof el.checkVisibility === "function" &&
    !el.checkVisibility({
      checkVisibilityCSS: true,
      contentVisibilityAuto: true,
    })
  ) {
    return false;
  }
  const cs = window.getComputedStyle(el);
  if (cs.display === "none" || cs.visibility === "hidden") return false;
  const r = el.getBoundingClientRect();
  if (r.width <= 0 || r.height <= 0) return false;
  const vw = window.innerWidth || document.documentElement.clientWidth;
  const vh = window.innerHeight || document.documentElement.clientHeight;
  if (r.bottom <= 0 || r.right <= 0 || r.top >= vh || r.left >= vw) return false;
  for (
    let a = el.parentElement;
    a && a !== document.body && a !== document.documentElement;
    a = a.parentElement
  ) {
    if (a.tagName === "DETAILS" && !a.open) return false;
    const st = window.getComputedStyle(a);
    const clipX = isClipOverflow(st.overflowX);
    const clipY = isClipOverflow(st.overflowY);
    if (!clipX && !clipY) continue;
    const ar = a.getBoundingClientRect();
    if (r.bottom <= ar.top || r.top >= ar.bottom || r.right <= ar.left || r.left >= ar.right) {
      return false;
    }
  }
  return true;
}

export function chooseTypeTarget(root) {
  if (!root || typeof root.querySelectorAll !== "function") return null;
  const candidates = [];
  let order = 0;
  for (const el of root.querySelectorAll("input, textarea")) {
    if (!isTextEntryField(el)) continue;
    if (!isVisibleInViewport(el)) continue;
    const raw = el.getAttribute ? el.getAttribute("data-type-focus") : null;
    const priority = Number(raw || 0);
    candidates.push({
      el,
      priority: Number.isFinite(priority) ? priority : 0,
      order: order++,
    });
  }
  return pickTypeTarget(candidates);
}

function typeFocusScope() {
  const modals = document.querySelectorAll(".modal-backdrop");
  if (modals.length) return modals[modals.length - 1];
  const lock = document.getElementById("lockscreen");
  if (lock && !lock.classList.contains("hidden")) return lock;
  return document;
}

/* Insert a typed character at the caret of the target field (or append at
   the end when the field was not focused yet), then fire `input` so every
   view's existing autosize/filter/autosave listener reacts as if the user
   had typed there directly. */
export function typeKeyIntoField(field, key) {
  const focused = document.activeElement === field;
  const value = String(field.value ?? "");
  const start = focused && field.selectionStart != null ? field.selectionStart : value.length;
  const end = focused && field.selectionEnd != null ? field.selectionEnd : value.length;
  const next = value.slice(0, start) + key + value.slice(end);
  if (field.maxLength >= 0 && next.length > field.maxLength) {
    field.focus();
    return;
  }
  field.value = next;
  const pos = Math.min(start + key.length, field.value.length);
  field.focus();
  try {
    field.setSelectionRange(pos, pos);
  } catch (_) {
    /* unsupported type */
  }
  field.dispatchEvent(new Event("input", { bubbles: true }));
}

export function handleTypeToFocus(e) {
  if (!e || e.defaultPrevented || e.isComposing) return false;
  if (!e.key || e.key.length !== 1) return false;
  if (e.metaKey || e.ctrlKey || e.altKey) {
    const altGraph = e.getModifierState && e.getModifierState("AltGraph");
    if (!(altGraph && e.ctrlKey && e.altKey && !e.metaKey)) return false;
  }
  const active = document.activeElement;
  if (blocksTypeToFocus(active)) return false;
  if (e.key === " " && active && active.matches && active.matches(INTERACTIVE_SPACE)) return false;
  const target = chooseTypeTarget(typeFocusScope());
  if (!target) return false;
  e.preventDefault();
  typeKeyIntoField(target, e.key);
  return true;
}

export function initTypeToFocus() {
  if (initialized) return;
  initialized = true;
  document.addEventListener("keydown", handleTypeToFocus);
}
