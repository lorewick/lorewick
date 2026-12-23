/* User image attachments for chat messages: browser-side resizing/re-encoding
   to compact JPEG data (so several photos fit the 2 MiB request limit), plus
   pure helpers shared with tests and the renderer. */

export const MAX_ATTACHMENTS = 4;
export const MAX_IMAGE_SIDE = 1280;
const MAX_ENCODED_CHARS = 380_000; // per image base64 budget (~285 KB binary)
const ALLOWED_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);

function attachmentError(key) {
  const err = new Error("image attachment");
  err.key = key;
  return err;
}

/* Fit width/height into a maxSide box without upscaling. */
export function fitImageSize(width, height, maxSide = MAX_IMAGE_SIDE) {
  const w = Math.max(1, Math.round(Number(width) || 1));
  const h = Math.max(1, Math.round(Number(height) || 1));
  const limit = Math.max(1, Number(maxSide) || MAX_IMAGE_SIDE);
  const scale = Math.min(1, limit / Math.max(w, h));
  return {
    width: Math.max(1, Math.round(w * scale)),
    height: Math.max(1, Math.round(h * scale)),
  };
}

export function attachmentUrl(image) {
  if (!image || typeof image !== "object") return "";
  const mime = String(image.mime || "");
  const data = String(image.data || "");
  if (!mime.startsWith("image/") || !data) return "";
  return `data:${mime};base64,${data}`;
}

function loadAttachmentImage(file) {
  return new Promise((resolve, reject) => {
    if (!file || !ALLOWED_TYPES.has(String(file.type || "").toLowerCase())) {
      reject(attachmentError("err.avatar_bad_file"));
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
      reject(attachmentError("err.avatar_bad_file"));
    };
    img.src = url;
  });
}

function encodeJpeg(img, side, quality) {
  const sw = img.naturalWidth || img.width || 1;
  const sh = img.naturalHeight || img.height || 1;
  const { width, height } = fitImageSize(sw, sh, side);
  const cv = document.createElement("canvas");
  cv.width = width;
  cv.height = height;
  const ctx = cv.getContext("2d");
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, width, height);
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(img, 0, 0, width, height);
  return cv.toDataURL("image/jpeg", quality).split(",")[1] || "";
}

/* Reads a picked file, scales it down and re-encodes it as JPEG base64. */
export async function prepareImageFile(file) {
  const img = await loadAttachmentImage(file);
  let side = MAX_IMAGE_SIDE;
  let quality = 0.84;
  let data = "";
  for (let i = 0; i < 6; i += 1) {
    data = encodeJpeg(img, side, quality);
    if (data && data.length <= MAX_ENCODED_CHARS) break;
    quality = Math.max(0.55, quality - 0.1);
    if (i >= 1) side = Math.max(640, Math.round(side * 0.8));
  }
  if (!data || data.length > MAX_ENCODED_CHARS * 1.4) {
    throw attachmentError("err.image_too_large");
  }
  return { mime: "image/jpeg", data };
}
