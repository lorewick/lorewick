/* Browser dictation (Web Speech API) — no server, no settings.
   Text goes into the composer only; it is never sent automatically. */

export function recognitionCtor(win = globalThis) {
  if (!win) return null;
  return win.SpeechRecognition || win.webkitSpeechRecognition || null;
}

export function isDictationSupported(win = globalThis) {
  if (!win) return false;
  return !!recognitionCtor(win) && win.isSecureContext === true;
}

export function createDictation({ onText, onState, onError } = {}) {
  let recognition = null;
  let active = false;
  let baseText = "";
  let finalText = "";
  let interimText = "";
  let userStopped = false;

  const emitText = (text) => {
    if (typeof onText === "function") onText(text);
  };
  const emitState = (value) => {
    if (typeof onState === "function") onState(value);
  };
  const emitError = (code) => {
    if (typeof onError === "function") onError(code);
  };

  const finish = () => {
    if (!active) return;
    active = false;
    recognition = null;
    interimText = "";
    emitText(baseText + finalText);
    emitState(false);
  };

  const start = (lang, base = "") => {
    const Ctor = recognitionCtor();
    if (!Ctor) return false;
    if (active) finish();
    const rec = new Ctor();
    recognition = rec;
    active = true;
    baseText = String(base || "");
    finalText = "";
    interimText = "";
    userStopped = false;
    try {
      rec.lang = lang || "en-US";
      rec.continuous = true;
      rec.interimResults = true;
    } catch (_) {
      /* ignore */
    }
    rec.onresult = (event) => {
      if (!active) return;
      const results = (event && event.results) || [];
      const from = event && Number.isInteger(event.resultIndex) ? event.resultIndex : 0;
      let fin = "";
      let interim = "";
      for (let i = from; i < results.length; i++) {
        const r = results[i];
        const alt = r && r[0];
        const piece = alt && typeof alt.transcript === "string" ? alt.transcript : "";
        if (r && r.isFinal) fin += piece;
        else interim += piece;
      }
      finalText += fin;
      interimText = interim;
      emitText(baseText + finalText + interimText);
    };
    rec.onerror = (event) => {
      if (!active) return;
      const code = event && event.error;
      if (code === "not-allowed" || code === "service-not-allowed") {
        emitError("denied");
      } else if (code !== "aborted" || !userStopped) {
        emitError("error");
      }
      finish();
    };
    rec.onend = () => {
      if (active) finish();
    };
    emitState(true);
    try {
      rec.start();
    } catch (_) {
      emitError("error");
      finish();
      return false;
    }
    return true;
  };

  const stop = () => {
    if (!active || !recognition) return;
    userStopped = true;
    const rec = recognition;
    try {
      rec.stop();
    } catch (_) {
      /* ignore */
    }
    finish();
  };

  return { start, stop, isActive: () => active };
}
