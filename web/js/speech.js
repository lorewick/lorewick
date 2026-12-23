/* Browser read-aloud (speechSynthesis) helpers — pure functions plus a tiny
   state machine. Safe to import in Node: nothing touches window at top level. */

let _generation = 0;
let _activeOnEnd = null;

const SPEECH_LANGS = {
  en: "en-US",
  ru: "ru-RU",
  es: "es-ES",
  "pt-br": "pt-BR",
  de: "de-DE",
  fr: "fr-FR",
  it: "it-IT",
  pl: "pl-PL",
  uk: "uk-UA",
  tr: "tr-TR",
  "zh-hans": "zh-CN",
  "zh-cn": "zh-CN",
  ja: "ja-JP",
  ko: "ko-KR",
  id: "id-ID",
};

function _storyCode(cfg) {
  const sl = String((cfg || {}).story_lang || "")
    .trim()
    .replace("_", "-")
    .toLowerCase();
  if (sl) return sl === "pt" ? "pt-br" : sl;
  const lang = String((cfg || {}).lang || "en")
    .trim()
    .replace("_", "-")
    .toLowerCase();
  if (lang === "pt" || lang === "pt-br") return "pt-br";
  if (lang === "zh" || lang === "zh-cn" || lang === "zh-hans") return "zh-hans";
  return lang.split("-")[0] || "en";
}

export function speechLang(cfg) {
  return SPEECH_LANGS[_storyCode(cfg)] || "en-US";
}

export function speechText(markdown) {
  if (typeof markdown !== "string") return "";
  let t = markdown;
  t = t.replace(/```[\s\S]*?```/g, " ");
  t = t.replace(/`([^`]*)`/g, "$1");
  t = t.replace(/^\s{0,3}#{1,6}\s+/gm, "");
  t = t.replace(/^\s*>\s?/gm, "");
  t = t.replace(/^\s*(?:[-*+]|\d+\.)\s+/gm, "");
  t = t.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1");
  t = t.replace(/[*_~]+/g, "");
  t = t.replace(/[ \t]+\n/g, "\n");
  t = t.replace(/\n[ \t]+/g, "\n");
  t = t.replace(/\n{3,}/g, "\n\n");
  return t.trim();
}

export function pickVoice(voices, lang, preferred = "") {
  if (!Array.isArray(voices) || !voices.length) return null;
  const pref = String(preferred || "").trim();
  if (pref) {
    const hit = voices.find((v) => v && (v.voiceURI === pref || v.name === pref));
    if (hit) return hit;
  }
  const prefix = String(lang || "")
    .trim()
    .toLowerCase()
    .slice(0, 2);
  const matches = voices.filter(
    (v) =>
      v &&
      prefix &&
      String(v.lang || "")
        .toLowerCase()
        .startsWith(prefix),
  );
  if (!matches.length) return null;
  return matches.find((v) => v.localService === true) || matches[0];
}

export function availableVoices() {
  if (
    typeof window === "undefined" ||
    !window.speechSynthesis ||
    typeof window.speechSynthesis.getVoices !== "function"
  )
    return [];
  const list = window.speechSynthesis.getVoices();
  return Array.isArray(list) ? list.slice() : [];
}

export function isSpeechSupported() {
  return (
    typeof window !== "undefined" &&
    "speechSynthesis" in window &&
    typeof SpeechSynthesisUtterance !== "undefined"
  );
}

export function stopSpeech() {
  _generation++;
  const cb = _activeOnEnd;
  _activeOnEnd = null;
  if (isSpeechSupported()) {
    try {
      window.speechSynthesis.cancel();
    } catch (_) {
      /* ignore */
    }
  }
  if (cb) {
    try {
      cb();
    } catch (_) {
      /* ignore */
    }
  }
}

export function speakText(text, lang, { onEnd, preferredVoice = "" } = {}) {
  if (!isSpeechSupported()) return false;
  const clean = String(text ?? "").trim();
  if (!clean) return false;
  stopSpeech();
  const gen = ++_generation;
  const utt = new SpeechSynthesisUtterance(clean);
  utt.lang = lang || "en-US";
  const voice = pickVoice(availableVoices(), utt.lang, preferredVoice);
  if (voice) utt.voice = voice;
  utt.rate = 1;
  utt.pitch = 1;
  _activeOnEnd = typeof onEnd === "function" ? onEnd : null;
  const finish = () => {
    if (gen !== _generation) return;
    const cb = _activeOnEnd;
    _activeOnEnd = null;
    if (cb) {
      try {
        cb();
      } catch (_) {
        /* ignore */
      }
    }
  };
  utt.onend = finish;
  utt.onerror = finish;
  try {
    window.speechSynthesis.speak(utt);
  } catch (_) {
    finish();
    return false;
  }
  return true;
}
