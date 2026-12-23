/* Browser-only display preferences: interface font scale and chat text width.
   Stored in localStorage like the theme, so every device can keep its own
   comfortable reading size. CSS reads the two custom properties, while the
   server never needs to know about device-specific presentation. */

export const FONT_SCALES = ["100", "110", "125", "150"];
export const TEXT_WIDTHS = ["100", "150", "200"];
export const FONT_SCALE_KEY = "cm3-font-scale";
export const TEXT_WIDTH_KEY = "cm3-text-width";

function storageGet(key) {
  try {
    return globalThis.localStorage?.getItem(key) ?? "";
  } catch (_) {
    return "";
  }
}

function storageSet(key, value) {
  try {
    globalThis.localStorage?.setItem(key, value);
  } catch (_) {
    /* storage disabled / private mode: keep the runtime value for this tab */
  }
}

export function normalizeFontScale(value) {
  const v = String(value ?? "").trim();
  return FONT_SCALES.includes(v) ? v : "100";
}

export function normalizeTextWidth(value) {
  const v = String(value ?? "").trim();
  return TEXT_WIDTHS.includes(v) ? v : "100";
}

export function currentFontScale() {
  return normalizeFontScale(storageGet(FONT_SCALE_KEY));
}

export function currentTextWidth() {
  return normalizeTextWidth(storageGet(TEXT_WIDTH_KEY));
}

function applyVar(name, percent, root) {
  const target = root || globalThis.document?.documentElement;
  if (!target?.style) return;
  target.style.setProperty(name, String(Number(percent) / 100));
}

export function applyFontScale(value, root) {
  const v = normalizeFontScale(value ?? storageGet(FONT_SCALE_KEY));
  applyVar("--font-scale", v, root);
  return v;
}

export function applyTextWidth(value, root) {
  const v = normalizeTextWidth(value ?? storageGet(TEXT_WIDTH_KEY));
  applyVar("--text-width-scale", v, root);
  return v;
}

export function setFontScale(value, root) {
  const v = normalizeFontScale(value);
  storageSet(FONT_SCALE_KEY, v);
  return applyFontScale(v, root);
}

export function setTextWidth(value, root) {
  const v = normalizeTextWidth(value);
  storageSet(TEXT_WIDTH_KEY, v);
  return applyTextWidth(v, root);
}
