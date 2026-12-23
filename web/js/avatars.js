/* Character avatar helpers: library portraits are fetched as data URLs,
   cached by id + version, cropped to a square in an interactive editor
   (drag to pan, wheel/slider to zoom) and re-encoded in the browser to a
   compact 256×256 PNG before being sent base64-in-JSON. */

import { get } from "./api.js";
import { t } from "./i18n.js";
import { formModal } from "./ui.js";

const cache = new Map();
const AVATAR_SIDE = 256;
const CROP_VIEW = 512; // internal square canvas size of the crop editor
const MAX_ZOOM = 4;

export async function avatarUrl(card) {
  if (!card || !card.avatar) return "";
  const key = card.id + ":" + (card.avatar_ver || card.updated || "");
  if (cache.has(key)) return cache.get(key);
  const res = await get("/api/characters/avatar/" + card.id);
  if (!res.has || !res.data) return "";
  const url = `data:${res.mime || "image/png"};base64,${res.data}`;
  cache.set(key, url);
  return url;
}

export function avatarInitials(name, fallback = "👤") {
  const words = String(name || "")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (!words.length) return fallback;
  return words
    .slice(0, 2)
    .map((w) => Array.from(w)[0] || "")
    .join("")
    .toUpperCase();
}

/* Small colored circle with initials/emoji fallback; swaps in the image once
   its data URL resolves. `alt` is empty because the name sits next to it. */
export function avatarBox(className, fallback, urlPromise, title = "") {
  const box = document.createElement("div");
  box.className = "avatar-box" + (className ? " " + className : "");
  box.textContent = fallback;
  if (title) box.title = title;
  if (urlPromise) {
    Promise.resolve(urlPromise)
      .then((url) => {
        if (!url) return;
        const img = document.createElement("img");
        img.alt = "";
        img.src = url;
        box.replaceChildren(img);
      })
      .catch(() => {
        /* keep the fallback */
      });
  }
  return box;
}

export function pickAvatarFile() {
  return new Promise((resolve) => {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.accept = "image/png,image/jpeg,image/webp";
    inp.style.display = "none";
    document.body.appendChild(inp);
    let settled = false;
    const finish = (file) => {
      if (settled) return;
      settled = true;
      inp.remove();
      resolve(file || null);
    };
    inp.addEventListener("change", () => finish(inp.files && inp.files[0]));
    inp.addEventListener("cancel", () => finish(null));
    inp.click();
  });
}

/* ---------------------------------------------------------------- crop math */

function clampZoom(value) {
  const n = Number(value);
  return Math.max(1, Math.min(MAX_ZOOM, Number.isFinite(n) ? n : 1));
}

export function avatarMetrics(imgW, imgH, view, zoom) {
  const iw = Math.max(1, Number(imgW) || 1);
  const ih = Math.max(1, Number(imgH) || 1);
  const z = clampZoom(zoom);
  const base = Math.max(view / iw, view / ih);
  return { iw, ih, z, base, w: iw * base * z, h: ih * base * z };
}

export function clampAvatarPan(imgW, imgH, view, zoom, panX, panY) {
  const m = avatarMetrics(imgW, imgH, view, zoom);
  const mx = Math.max(0, (m.w - view) / 2);
  const my = Math.max(0, (m.h - view) / 2);
  const x = Number.isFinite(Number(panX)) ? Number(panX) : 0;
  const y = Number.isFinite(Number(panY)) ? Number(panY) : 0;
  const cx = Math.max(-mx, Math.min(mx, x));
  const cy = Math.max(-my, Math.min(my, y));
  return {
    panX: cx === 0 ? 0 : cx,
    panY: cy === 0 ? 0 : cy,
  };
}

/* Visible square region of the source image for the current pan/zoom. */
export function avatarCropRect(imgW, imgH, view, zoom, panX, panY) {
  const m = avatarMetrics(imgW, imgH, view, zoom);
  const p = clampAvatarPan(imgW, imgH, view, zoom, panX, panY);
  const left = (view - m.w) / 2 + p.panX;
  const top = (view - m.h) / 2 + p.panY;
  const scale = m.base * m.z;
  const size = view / scale;
  const maxX = Math.max(0, m.iw - size);
  const maxY = Math.max(0, m.ih - size);
  return {
    sx: Math.max(0, Math.min(maxX, -left / scale)),
    sy: Math.max(0, Math.min(maxY, -top / scale)),
    sw: size,
    sh: size,
  };
}

function avatarFileError() {
  const err = new Error("not an image");
  err.key = "err.avatar_bad_file";
  return err;
}

function loadAvatarImage(file) {
  return new Promise((resolve, reject) => {
    if (!file || !file.type || !String(file.type).startsWith("image/")) {
      reject(avatarFileError());
      return;
    }
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(avatarFileError());
    };
    img.src = url;
  });
}

function encodeAvatarCrop(img, side, view, zoom, panX, panY) {
  const rect = avatarCropRect(
    img.naturalWidth || 1,
    img.naturalHeight || 1,
    view,
    zoom,
    panX,
    panY,
  );
  const cv = document.createElement("canvas");
  cv.width = side;
  cv.height = side;
  const ctx = cv.getContext("2d");
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(img, rect.sx, rect.sy, rect.sw, rect.sh, 0, 0, side, side);
  return cv.toDataURL("image/png").split(",")[1] || "";
}

/* Interactive square crop/zoom editor. Resolves with a PNG base64 payload
   (without the data: prefix), or null when the user cancels. */
export async function cropAvatarFile(file, side = AVATAR_SIDE) {
  const img = await loadAvatarImage(file);
  let zoom = 1;
  let panX = 0;
  let panY = 0;

  const stage = document.createElement("div");
  stage.className = "avatar-crop-stage";
  stage.tabIndex = 0;
  stage.setAttribute("role", "group");
  stage.setAttribute("aria-label", t("avatar.crop_area"));

  const canvas = document.createElement("canvas");
  canvas.className = "avatar-crop-canvas";
  canvas.width = CROP_VIEW;
  canvas.height = CROP_VIEW;
  canvas.setAttribute("aria-hidden", "true");
  stage.appendChild(canvas);

  const controls = document.createElement("div");
  controls.className = "avatar-crop-controls";
  const zoomWrap = document.createElement("label");
  zoomWrap.className = "avatar-crop-zoom";
  zoomWrap.textContent = t("avatar.crop_zoom");
  const range = document.createElement("input");
  range.type = "range";
  range.className = "avatar-crop-range";
  range.min = "1";
  range.max = String(MAX_ZOOM);
  range.step = "0.01";
  range.value = "1";
  range.setAttribute("aria-label", t("avatar.crop_zoom"));
  zoomWrap.appendChild(range);
  const zoomValue = document.createElement("output");
  zoomValue.className = "avatar-crop-value";
  const reset = document.createElement("button");
  reset.type = "button";
  reset.className = "ghost avatar-crop-reset";
  reset.textContent = t("avatar.crop_reset");
  controls.append(zoomWrap, zoomValue, reset);

  const hint = document.createElement("div");
  hint.className = "note avatar-crop-hint";
  hint.textContent = t("avatar.crop_hint");

  const box = document.createElement("div");
  box.className = "avatar-crop-body";
  box.append(stage, controls, hint);

  const clampPan = () => {
    const p = clampAvatarPan(
      img.naturalWidth || 1,
      img.naturalHeight || 1,
      CROP_VIEW,
      zoom,
      panX,
      panY,
    );
    panX = p.panX;
    panY = p.panY;
  };

  const draw = () => {
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, CROP_VIEW, CROP_VIEW);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    const m = avatarMetrics(img.naturalWidth || 1, img.naturalHeight || 1, CROP_VIEW, zoom);
    const left = (CROP_VIEW - m.w) / 2 + panX;
    const top = (CROP_VIEW - m.h) / 2 + panY;
    ctx.drawImage(img, left, top, m.w, m.h);
  };

  const sync = () => {
    range.value = String(zoom);
    zoomValue.textContent = Math.round(zoom * 100) + "%";
    draw();
  };

  const setZoom = (next, anchorX = CROP_VIEW / 2, anchorY = CROP_VIEW / 2) => {
    const z = clampZoom(next);
    if (z === zoom) return;
    const ratio = z / zoom;
    panX = anchorX - CROP_VIEW / 2 - (anchorX - CROP_VIEW / 2 - panX) * ratio;
    panY = anchorY - CROP_VIEW / 2 - (anchorY - CROP_VIEW / 2 - panY) * ratio;
    zoom = z;
    clampPan();
    sync();
  };

  range.addEventListener("input", () => setZoom(Number(range.value)));
  reset.addEventListener("click", () => {
    zoom = 1;
    panX = 0;
    panY = 0;
    sync();
  });

  let drag = null;
  stage.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, px: panX, py: panY };
    try {
      stage.setPointerCapture(e.pointerId);
    } catch (_) {
      /* ignore */
    }
    stage.classList.add("dragging");
    stage.focus({ preventScroll: true });
    e.preventDefault();
  });
  stage.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const rect = stage.getBoundingClientRect();
    const scale = CROP_VIEW / Math.max(1, rect.width || CROP_VIEW);
    panX = drag.px + (e.clientX - drag.x) * scale;
    panY = drag.py + (e.clientY - drag.y) * scale;
    clampPan();
    draw();
  });
  const endDrag = (e) => {
    if (!drag || (e.pointerId !== undefined && e.pointerId !== drag.id)) return;
    drag = null;
    stage.classList.remove("dragging");
    try {
      stage.releasePointerCapture(e.pointerId);
    } catch (_) {
      /* ignore */
    }
  };
  stage.addEventListener("pointerup", endDrag);
  stage.addEventListener("pointercancel", endDrag);
  stage.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      const rect = stage.getBoundingClientRect();
      const ax = ((e.clientX - rect.left) / Math.max(1, rect.width)) * CROP_VIEW;
      const ay = ((e.clientY - rect.top) / Math.max(1, rect.height)) * CROP_VIEW;
      setZoom(zoom * Math.exp(-e.deltaY * 0.0015), ax, ay);
    },
    { passive: false },
  );
  stage.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? 48 : 16;
    if (
      e.key === "ArrowLeft" ||
      e.key === "ArrowRight" ||
      e.key === "ArrowUp" ||
      e.key === "ArrowDown"
    ) {
      e.preventDefault();
      e.stopPropagation();
      if (e.key === "ArrowLeft") panX -= step;
      else if (e.key === "ArrowRight") panX += step;
      else if (e.key === "ArrowUp") panY -= step;
      else panY += step;
      clampPan();
      draw();
    } else if (e.key === "+" || e.key === "=") {
      e.preventDefault();
      e.stopPropagation();
      setZoom(zoom * 1.15);
    } else if (e.key === "-" || e.key === "_") {
      e.preventDefault();
      e.stopPropagation();
      setZoom(zoom / 1.15);
    }
  });

  sync();
  const result = await formModal({
    title: t("avatar.crop_title"),
    submitLabel: t("avatar.crop_apply"),
    cancelLabel: t("common.cancel"),
    fields: [
      {
        name: "avatar",
        type: "custom",
        className: "avatar-crop-field",
        node: box,
        getValue: () => encodeAvatarCrop(img, side, CROP_VIEW, zoom, panX, panY),
      },
    ],
  });
  return result && result.avatar ? result.avatar : null;
}
