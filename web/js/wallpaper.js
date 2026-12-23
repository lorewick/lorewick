/* Lorewick — per-story wallpaper.
   The picture lives on the server with the profile (data/profiles/<id>/
   wallpaper.img, served as base64 by /api/wallpaper). Rendering is three
   stacked surfaces: a blurred cover fill (it covers every edge and gap with
   the picture's own colours), the sharp image (cover-fit, moved by the pan
   offset) and a palette-tinted scrim for readability. Uploads are processed
   in the browser first: resized to <=1920px and re-encoded as JPEG.

   Controls (settings view): the arrow pad, the centre button, and dragging
   the preview tile — pointer events cover mouse AND touch alike. */

import { get, post } from "./api.js";
import { state, applyState, subscribe } from "./store.js";
import { t } from "./i18n.js";
import { toast, toastError, confirmModal } from "./ui.js";

const MAX_SIDE = 1920; // longest side after the resize (before upload)
const JPEG_Q = 0.88;
const PAN_STEP = 40; // px moved by one arrow press
const PAN_SYNC_MS = 220; // debounce before the pan offset is saved

/* Client cache of the server wallpaper. `loadedPid` is the profile whose
   picture is in `url` — a different active profile means a re-fetch. */
const cache = { loadedPid: "", has: false, url: "", x: 0, y: 0, scale: 1, iw: 0, ih: 0 };

function $(id) {
  return document.getElementById(id);
}
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

function loadImage(url) {
  return new Promise((resolve) => {
    const im = new Image();
    im.onload = () => resolve(im);
    im.onerror = () => resolve(null);
    im.src = url;
  });
}

/* ---------------------------------------------------------------- render */

/* Paint one surface pair into a box. The blur covers the whole box (the
   "filled edges" layer); the sharp surface is a full-viewport layer whose
   picture is moved inside it by background-size/position (cover fit × the
   user's zoom + the pan offset) — its radial CSS mask keeps the centre sharp
   and melts the edges into the blur. The pan is in viewport pixels and
   clamped so the picture centre stays well inside. */
function paintInto(blurEl, sharpEl, w, h, px, py) {
  if (!blurEl || !sharpEl) return;
  if (!cache.has || !cache.iw) {
    blurEl.style.backgroundImage = "none";
    sharpEl.style.display = "none";
    return;
  }
  const url = `url("${cache.url}")`;
  blurEl.style.backgroundImage = url;
  const scale = Math.max(w / cache.iw, h / cache.ih) * cache.scale;
  const dw = cache.iw * scale,
    dh = cache.ih * scale;
  const cx = clamp(w / 2 + px, w * 0.25, w * 0.75);
  const cy = clamp(h / 2 + py, h * 0.25, h * 0.75);
  sharpEl.style.display = "block";
  sharpEl.style.backgroundImage = url;
  sharpEl.style.backgroundSize = Math.round(dw) + "px " + Math.round(dh) + "px";
  sharpEl.style.backgroundPosition =
    Math.round(cx - dw / 2) + "px " + Math.round(cy - dh / 2) + "px";
}

/* Repaint the full-screen layers and the settings preview tile (the tile
   mirrors the main view at its own scale). */
function paintAll() {
  const w = window.innerWidth || 1,
    h = window.innerHeight || 1;
  paintInto($("wp-blur"), $("wp-sharp"), w, h, cache.x, cache.y);
  const pv = $("wp-preview");
  if (pv && pv.offsetWidth) {
    const s = pv.offsetWidth / w; // preview → viewport scale
    paintInto(
      pv.querySelector(".wp-p-blur"),
      pv.querySelector(".wp-p-sharp"),
      pv.offsetWidth,
      pv.offsetHeight,
      cache.x * s,
      cache.y * s,
    );
  }
  const empty = $("wp-preview-empty");
  if (empty) empty.style.display = cache.has ? "none" : "flex";
}

/* The wallpaper belongs to the story, so it shows in chat / world / wizard
   and hides in settings (settings are chrome, not part of the scene). */
function syncVisibility() {
  document.body.classList.toggle("wp-on", cache.has && state.view !== "settings");
}

/* ---------------------------------------------------------------- load */

export async function loadWallpaper(force) {
  const pid = state.active_profile || "";
  if (!force && pid === cache.loadedPid) {
    syncVisibility();
    return;
  }
  let r;
  try {
    r = await get("/api/wallpaper");
  } catch (e) {
    console.error("wallpaper load failed:", e);
    return; // keep whatever is painted; the next state change retries
  }
  cache.loadedPid = pid;
  cache.x = r.x || 0;
  cache.y = r.y || 0;
  cache.scale = r.scale || 1;
  if (r.has && r.data) {
    const url = `data:${r.mime};base64,${r.data}`;
    const im = await loadImage(url);
    if (im) {
      cache.has = true;
      cache.url = url;
      cache.iw = im.naturalWidth || 0;
      cache.ih = im.naturalHeight || 0;
    } else {
      cache.has = false;
      cache.url = "";
      cache.iw = cache.ih = 0;
    }
  } else {
    cache.has = false;
    cache.url = "";
    cache.iw = cache.ih = 0;
    cache.scale = 1;
  }
  paintAll();
  fillScaleUI();
  syncVisibility();
}

/* Pan presses are optimistic: repaint at once, save the clamped offset to
   the server a moment later (one request per burst, not per click). */
let panTimer = 0;
function syncPan() {
  clearTimeout(panTimer);
  panTimer = setTimeout(() => {
    post("/api/wallpaper/pan", { x: Math.round(cache.x), y: Math.round(cache.y) })
      .then((r) => {
        cache.x = r.x;
        cache.y = r.y;
        paintAll();
      })
      .catch(() => {
        /* offline: the next press retries; locally it still moves */
      });
  }, PAN_SYNC_MS);
}

/* The zoom slider is optimistic too: repaint at once, save a moment later
   (one request per drag burst, same debounce as the pan presses). */
let scaleTimer = 0;
function syncScale() {
  clearTimeout(scaleTimer);
  scaleTimer = setTimeout(() => {
    post("/api/wallpaper/scale", { scale: cache.scale }).catch(() => {});
  }, PAN_SYNC_MS);
}

/* Mirror the cached zoom into the settings slider (on load / profile switch). */
function fillScaleUI() {
  const sc = $("cfg-wp-scale"),
    out = $("cfg-wp-scale-out");
  if (!sc) return;
  const pct = Math.round(cache.scale * 100);
  sc.value = String(pct);
  if (out) out.textContent = pct + "%";
}

function nudgePan(dx, dy) {
  if (!cache.has) return;
  cache.x += dx;
  cache.y += dy;
  paintAll();
  syncPan();
}

/* ---------------------------------------------------------------- upload */

/* Resize + re-encode in the browser so uploads stay small (the server caps
   the picture at WALLPAPER_MAX_BYTES anyway). Transparency is flattened onto
   the palette background colour — JPEG has no alpha. Resolves to base64. */
function processFile(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const im = new Image();
    im.onload = () => {
      URL.revokeObjectURL(url);
      const k = Math.min(1, MAX_SIDE / Math.max(im.naturalWidth, im.naturalHeight));
      const cv = document.createElement("canvas");
      cv.width = Math.max(1, Math.round(im.naturalWidth * k));
      cv.height = Math.max(1, Math.round(im.naturalHeight * k));
      const ctx = cv.getContext("2d");
      ctx.fillStyle =
        getComputedStyle(document.documentElement).getPropertyValue("--bg").trim() || "#101014";
      ctx.fillRect(0, 0, cv.width, cv.height);
      ctx.drawImage(im, 0, 0, cv.width, cv.height);
      resolve(cv.toDataURL("image/jpeg", JPEG_Q).split(",")[1]);
    };
    im.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("decode failed"));
    };
    im.src = url;
  });
}

async function uploadFile(file) {
  if (!file) return;
  if (!file.type || file.type.indexOf("image/") !== 0) {
    toast(t("err.wp_bad_file"), "error");
    return;
  }
  try {
    const b64 = await processFile(file);
    const r = await post("/api/wallpaper/set", { data: b64 });
    applyState(r); // full state: profile list + palette included
    await loadWallpaper(true); // a fresh picture starts centred (pan reset)
    toast(t("settings.wp_saved"), "ok");
  } catch (e) {
    toastError(e);
  } finally {
    const fi = $("wp-file");
    if (fi) fi.value = ""; // allow picking the same file again
  }
}

async function removeWallpaper() {
  if (!cache.has) return;
  // destructive on purpose: confirm like every other delete in the app
  const ok = await confirmModal(t("settings.wp_remove_q"), t("settings.wp_remove"));
  if (!ok) return;
  try {
    applyState(await post("/api/wallpaper/clear", {}));
    await loadWallpaper(true);
    toast(t("settings.wp_removed"), "ok");
  } catch (e) {
    toastError(e);
  }
}

/* ---------------------------------------------------------------- wiring */

const DIR_PAN = {
  up: [0, -PAN_STEP],
  down: [0, PAN_STEP],
  left: [-PAN_STEP, 0],
  right: [PAN_STEP, 0],
};

function wireControls() {
  // arrow pad (touch-sized buttons; the preview drag below is the same move)
  document.querySelectorAll("[data-wp-dir]").forEach((b) => {
    b.addEventListener("click", () => {
      const d = DIR_PAN[b.getAttribute("data-wp-dir")];
      if (d) nudgePan(d[0], d[1]);
    });
  });
  const reset = $("wp-reset");
  if (reset)
    reset.addEventListener("click", () => {
      if (!cache.has) return;
      cache.x = 0;
      cache.y = 0;
      paintAll();
      syncPan();
    });

  // drag the preview tile: pointer events cover mouse and touch alike
  const pv = $("wp-preview");
  if (pv) {
    let drag = null;
    pv.addEventListener("pointerdown", (e) => {
      if (!cache.has) return;
      drag = { x: e.clientX, y: e.clientY, px: cache.x, py: cache.y };
      pv.setPointerCapture(e.pointerId);
      e.preventDefault();
    });
    pv.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const s = (window.innerWidth || 1) / Math.max(1, pv.offsetWidth);
      cache.x = drag.px + (e.clientX - drag.x) * s;
      cache.y = drag.py + (e.clientY - drag.y) * s;
      paintAll();
    });
    const endDrag = () => {
      if (drag) {
        drag = null;
        syncPan();
      }
    };
    pv.addEventListener("pointerup", endDrag);
    pv.addEventListener("pointercancel", endDrag);
  }

  // zoom slider: 50–200 % over the cover fit, live repaint while dragging
  const sc = $("cfg-wp-scale"),
    sco = $("cfg-wp-scale-out");
  if (sc)
    sc.addEventListener("input", () => {
      cache.scale = clamp((Number(sc.value) || 100) / 100, 0.5, 2);
      if (sco) sco.textContent = Math.round(cache.scale * 100) + "%";
      paintAll();
      syncScale();
    });

  const pick = $("btn-wp-pick"),
    file = $("wp-file"),
    del = $("btn-wp-remove");
  if (pick && file) {
    pick.addEventListener("click", () => file.click());
    file.addEventListener("change", () => uploadFile(file.files && file.files[0]));
  }
  if (del) del.addEventListener("click", removeWallpaper);
}

export function initWallpaper() {
  wireControls();
  window.addEventListener("resize", paintAll);
  // profile switch swaps the picture; view switch decides visibility; the
  // settings preview repaints whenever the view opens
  subscribe((s) => {
    if (s.active_profile !== cache.loadedPid) {
      // profile switched: fetch its picture and adopt its palette
      const prof = (s.profiles || []).find((p) => p.id === s.active_profile);
      if (prof && prof.palette) {
        document.documentElement.dataset.palette = prof.palette;
      }
      loadWallpaper(false);
    }
    syncVisibility();
    // the preview tile has no layout while its view is still hidden — paint
    // it on the next frame, after the view class has been toggled
    if (s.view === "settings")
      requestAnimationFrame(() => {
        paintAll();
        fillScaleUI();
      });
  });
  loadWallpaper(true);
}
