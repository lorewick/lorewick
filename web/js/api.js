/* Lorewick — API client.
   Two transports, same backend pipeline:
   - request(): JSON POST/GET, throws Error(message) on any failure;
   - stream():  Server-Sent Events for live token streaming.

   LAN access: a phone that scanned the Settings QR code lands on
   http://<ip>:<port>/?k=<token>. The token is kept in sessionStorage and
   attached to every /api/* call (the server ignores it from loopback, so
   desktop use is unaffected). */

import { t } from "./i18n.js";

const TOKEN_KEY = "cm3_k";

/* SSE idle watchdog: the server sends ": ping" every 15 s, so 45 s without a
   single byte means the connection died silently (LAN/Wi-Fi drop) — abort
   and resync through onClose. JSON request() deliberately has no timeout:
   long model operations are legitimate there. */
const SSE_IDLE_MS = 45000;

(function captureToken() {
  try {
    const k = new URLSearchParams(location.search).get("k");
    if (k) {
      sessionStorage.setItem(TOKEN_KEY, k);
      // strip the token from the address bar — it has done its job
      const url = new URL(location.href);
      url.searchParams.delete("k");
      history.replaceState(null, "", url.toString());
    }
  } catch (_) {
    /* no sessionStorage (private mode) — token simply absent */
  }
})();

export function lanToken() {
  try {
    return sessionStorage.getItem(TOKEN_KEY) || "";
  } catch (_) {
    return "";
  }
}

export function clearLanToken() {
  try {
    sessionStorage.removeItem(TOKEN_KEY);
  } catch (_) {
    /* ignore */
  }
}

function withToken(path) {
  const k = lanToken();
  if (!k) return path;
  return path + (path.includes("?") ? "&" : "?") + "k=" + encodeURIComponent(k);
}

export async function request(method, path, body) {
  const opt = { method, headers: {} };
  if (body !== undefined) {
    opt.headers["Content-Type"] = "application/json";
    opt.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(withToken(path), opt);
  } catch (_) {
    throw new Error(t("err.network"));
  }
  let data = null;
  try {
    data = await res.json();
  } catch (_) {
    /* not JSON */
  }
  if (res.status === 423) {
    // the interface is locked — main.js listens and raises the lock screen
    window.dispatchEvent(new CustomEvent("cm3-locked"));
  }
  if (res.status === 401) {
    throw new Error(t("err.lan_token"));
  }
  if (!res.ok || !data || data.ok === false) {
    const err = new Error((data && data.error) || t("err.http", [res.status]));
    if (data && data.error_key) err.key = data.error_key; // i18n id for toastError
    throw err;
  }
  return data;
}

export const get = (path) => request("GET", path);
export const post = (path, body) => request("POST", path, body ?? {});

/**
 * Streams one generation. handlers: {onDelta, onDone, onError, onMeta, onClose}
 * (onError receives (message, i18nKeyOrNull) — the key lets the toast show a
 * localized text when the server sent one).
 * Returns an AbortController; call .abort() to drop the connection. A user
 * stop goes through POST /api/stop: the server keeps the user's message and
 * any partial reply in history, and emits a terminal "stopped" frame.
 */
export function stream(op, params, handlers) {
  const ctrl = new AbortController();
  (async () => {
    let res;
    try {
      res = await fetch(withToken("/api/generate/stream"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ op, ...(params || {}) }),
        signal: ctrl.signal,
      });
    } catch (e) {
      if (e.name !== "AbortError") handlers.onError?.(t("err.network"));
      return;
    }
    if (res.status === 423) window.dispatchEvent(new CustomEvent("cm3-locked"));
    if (!res.ok) {
      let msg = res.status === 401 ? t("err.lan_token") : t("err.http", [res.status]);
      let errKey = null;
      try {
        const d = await res.json();
        if (d && d.error && res.status !== 401) {
          msg = d.error;
          errKey = d.error_key || null;
        }
      } catch (_) {
        /* keep default */
      }
      handlers.onError?.(msg, errKey);
      return;
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    let idleTimer = 0;
    let watchdogFired = false;
    const armWatchdog = () => {
      clearTimeout(idleTimer);
      idleTimer = setTimeout(() => {
        watchdogFired = true;
        ctrl.abort(); // reader.read() rejects — the catch below resyncs
      }, SSE_IDLE_MS);
    };
    armWatchdog();
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        armWatchdog(); // any bytes count as life, ": ping" comments included
        buf += dec.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const frame = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          handleFrame(frame, handlers);
        }
      }
    } catch (e) {
      clearTimeout(idleTimer);
      if (watchdogFired) {
        handlers.onClose?.(); // silent drop — same resync path as a closed stream
        return;
      }
      if (e.name !== "AbortError") handlers.onError?.(t("err.network"));
      return;
    }
    clearTimeout(idleTimer);
    handlers.onClose?.();
  })();
  return ctrl;
}

/* Pure SSE frame parsing — exported so the Node tests (P1-04) can exercise
   it without a network; handleFrame is only the dispatch layer. */
export function parseSSEFrame(frame) {
  let event = "message";
  let data = "";
  for (const line of frame.split("\n")) {
    if (line.startsWith(":")) continue; // P2-05: comment line (ping) — ignore
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }
  if (!data) return null;
  let payload;
  try {
    payload = JSON.parse(data);
  } catch (_) {
    return null;
  }
  return { event, payload };
}

function handleFrame(frame, handlers) {
  const f = parseSSEFrame(frame);
  if (!f) return;
  const { event, payload } = f;
  if (event === "meta") handlers.onMeta?.(payload);
  else if (event === "stage") handlers.onStage?.(payload);
  else if (event === "delta") handlers.onDelta?.(payload.text || "");
  else if (event === "done") handlers.onDone?.(payload);
  else if (event === "stopped") handlers.onStopped?.(payload);
  else if (event === "error")
    handlers.onError?.(payload.error || "stream error", payload.error_key || null);
}
