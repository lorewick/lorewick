/* Lorewick — settings view: model connection, language/theme, advanced
   tuning. The interface "lang" drives the UI; the story language follows it
   unless an explicit "story_lang" override is set (server mirrors both). */

import { post, get } from "../api.js";
import { t, setLang, applyI18n, normalizeLang, SUPPORTED_LANGS } from "../i18n.js";
import { state, setState, applyState } from "../store.js";
import { toast, toastError, confirmModal, formModal, download, el } from "../ui.js";
import { isSpeechSupported, availableVoices } from "../speech.js";
import { currentFontScale, currentTextWidth, setFontScale, setTextWidth } from "../display.js";
import { iconEl } from "../icons.js";

/* Neutral naming on purpose: "model connection / model server" everywhere. */
export const PROVIDERS = [
  { id: "local", label: "provider.local", url: "http://localhost:1234/v1" },
  { id: "ollama", label: "provider.ollama", url: "http://localhost:11434/v1" },
  /* Popular local servers, added 2026-12: unsloth (requested) and five
     widely used ones. llama.cpp and Strata share port 8080 — one entry
     covers both (the address field shows the truth either way). */
  { id: "llamacpp", label: "provider.llamacpp", url: "http://localhost:8080/v1" },
  { id: "unsloth", label: "provider.unsloth", url: "http://127.0.0.1:8888/v1" },
  { id: "jan", label: "provider.jan", url: "http://localhost:1337/v1" },
  { id: "vllm", label: "provider.vllm", url: "http://localhost:8000/v1" },
  { id: "ooba", label: "provider.ooba", url: "http://localhost:5000/v1" },
  { id: "kobold", label: "provider.kobold", url: "http://localhost:5001/v1" },
  { id: "openai", label: "provider.openai", url: "https://api.openai.com/v1", key: true },
  {
    id: "openrouter",
    label: "provider.openrouter",
    url: "https://openrouter.ai/api/v1",
    key: true,
  },
  { id: "anthropic", label: "provider.anthropic", url: "https://api.anthropic.com/v1", key: true },
  { id: "deepseek", label: "provider.deepseek", url: "https://api.deepseek.com/v1", key: true },
  { id: "groq", label: "provider.groq", url: "https://api.groq.com/openai/v1", key: true },
  { id: "xai", label: "provider.xai", url: "https://api.x.ai/v1", key: true },
];
/* Pseudo-provider shown when the saved address matches no preset — otherwise
   the dropdown claims "localhost:1234" while the URL field holds something
   else, which reads as a broken connection. */
const CUSTOM = { id: "custom", label: "provider.custom", url: null };

let ctx = {};
let F = {}; // field elements
let filledSig = "";
let reasoningCap = null; // descriptor of the model currently in the form
let reasoningSeq = 0; // race token: only the newest refresh wins

function $(id) {
  return document.getElementById(id);
}

/* ---------------------------------------------------------------- API key
   P1-12: the key never round-trips through server state (only the
   api_key_set flag does). The field is always empty; the placeholder says
   whether a key is stored, and the Clear button — visible only when one
   is — wipes it. keyEdited guards the payload: an untouched empty field
   must not send api_key and wipe the stored key. */
let keyEdited = false;

function syncKeyField() {
  const set = !!(state.config || {}).api_key_set;
  F.apikey.value = "";
  F.apikey.placeholder = t(set ? "settings.apikey_saved" : "settings.apikey_none");
  $("btn-clearkey").hidden = !set;
}

/* ---------------------------------------------------------------- fill */

function fill() {
  const cfg = state.config || {};
  const aboutVer = $("about-version");
  if (aboutVer) aboutVer.textContent = state.app_version ? "v" + state.app_version : "—";
  F.lang.value = normalizeLang(cfg.lang);
  F.theme.value = localStorage.getItem("cm3-theme") || "auto";
  F.fontScale.value = currentFontScale();
  F.textWidth.value = currentTextWidth();
  F.storylang.value = SUPPORTED_LANGS.includes(cfg.story_lang) ? cfg.story_lang : "";
  F.url.value = cfg.api_url || "";
  F.provider.innerHTML = "";
  for (const p of PROVIDERS) {
    const o = el("option", "", t(p.label));
    o.value = p.id;
    F.provider.appendChild(o);
  }
  // the dropdown follows the real address: a preset match selects the
  // preset, a custom one adds and selects "custom" (no more "localhost:1234"
  // label lying above a :8888 URL)
  F.provider.value = syncProviderSelect();
  syncKeyField();
  fillModels();
  refreshReasoning();
  F.hist.value = cfg.max_history_msgs ?? 40;
  F.story.value = cfg.max_story_chars ?? 4000;
  F.temp.value = cfg.temperature ?? 0.9;
  F.topp.value = cfg.top_p ?? 0.95;
  F.freq.value = cfg.frequency_penalty ?? 0.2;
  F.maxtok.value = cfg.max_tokens ?? 2000;
  F.stream.checked = cfg.stream !== false;
  F.mock.checked = !!cfg.mock;
  F.sceneDirector.checked = cfg.scene_director !== false;
  F.autoCheck.checked = !!cfg.auto_lang_check;
  F.directorFreq.value = ["off", "rare", "sometimes", "often"].includes(cfg.director_freq)
    ? cfg.director_freq
    : "sometimes";
  F.sys.value = cfg.system_prompt || "";
  // LAN: reflect the persisted flag; the QR loads lazily when the box shows
  F.lan.checked = !!cfg.lan;
  if (cfg.lan) loadLanQr();
  else hideLanQr();
  renderAutoBackupNote();
  updateOutputs();
  renderPalGrid();
  fillVoices();
}

function fillVoices() {
  if (!F.speechGroup || !F.ttsVoice) return;
  const ok = isSpeechSupported();
  F.speechGroup.classList.toggle("hidden", !ok);
  if (!ok) return;
  const wanted = (state.config && state.config.tts_voice) || "";
  F.ttsVoice.innerHTML = "";
  const auto = el("option", "", t("settings.tts_voice_auto"));
  auto.value = "";
  F.ttsVoice.appendChild(auto);
  for (const v of availableVoices()) {
    if (!v || !v.name) continue;
    const o = el("option", "", v.name + (v.lang ? " (" + v.lang + ")" : ""));
    o.value = v.voiceURI || v.name;
    F.ttsVoice.appendChild(o);
  }
  const has = Array.from(F.ttsVoice.options).some((o) => o.value === wanted);
  F.ttsVoice.value = has ? wanted : "";
}

function renderAutoBackupNote() {
  const el = document.getElementById("backup-auto-note");
  if (!el) return;
  const info = state.autobackup || { count: 0, latest: 0 };
  if (info.count > 0) {
    const when = info.latest ? new Date(info.latest * 1000).toLocaleString() : "—";
    el.textContent = t("settings.backup_auto_latest", [info.count, when]);
  } else {
    el.textContent = t("settings.backup_auto_none");
  }
}

/* ---------------------------------------------------------------- palette */

const PALETTES = [
  "everyday",
  "mono",
  "romantic",
  "anime",
  "neon",
  "book",
  "gothic",
  "yarobot",
  "ocean",
];
const palProbes = {};

/* Swatch colours come from the CSS itself: a hidden probe element carrying
   the palette+theme attributes resolves the same custom properties the real
   UI would, so no hex value is duplicated in JS. */
function palSwatches(p) {
  const mode = document.documentElement.dataset.theme === "light" ? "light" : "dark";
  const key = p + ":" + mode;
  if (!palProbes[key]) {
    const d = el("div");
    d.dataset.palette = p;
    d.dataset.theme = mode;
    d.style.display = "none";
    document.body.appendChild(d);
    const cs = getComputedStyle(d);
    palProbes[key] = ["--bg", "--panel", "--accent", "--text"].map(
      (v) => cs.getPropertyValue(v).trim() || "#000000",
    );
  }
  return palProbes[key];
}

/* The palette belongs to the story (a field of the profile registry), not to
   the browser — the active profile decides what the UI wears. */
function currentPalette() {
  const prof = (state.profiles || []).find((p) => p.id === state.active_profile);
  return (prof && prof.palette) || "everyday";
}

function renderPalGrid() {
  const grid = document.getElementById("pal-grid");
  if (!grid) return;
  const cur = currentPalette();
  grid.innerHTML = "";
  const cards = [];
  for (const p of PALETTES) {
    const b = el("button", "pal-card");
    b.type = "button";
    b.setAttribute("role", "radio");
    b.setAttribute("aria-checked", String(p === cur));
    b.tabIndex = p === cur ? 0 : -1;
    b.appendChild(el("span", "pal-name", t("settings.pal." + p)));
    const dots = el("span", "pal-dots");
    for (const c of palSwatches(p)) {
      const i = el("i");
      i.style.background = c;
      dots.appendChild(i);
    }
    b.appendChild(dots);
    b.addEventListener("click", () => {
      if (p === cur) return;
      post("/api/profile/appearance", { palette: p })
        .then((s) => {
          applyState(s); // full state back: the profile list re-renders too
          document.documentElement.dataset.palette = p;
          renderPalGrid();
        })
        .catch((e) => toastError(e));
    });
    // WAI-ARIA radio group: arrows move + select, Home/End jump.
    b.addEventListener("keydown", (e) => {
      const i = cards.indexOf(b);
      let next = i;
      if (e.key === "ArrowRight" || e.key === "ArrowDown") {
        next = (i + 1) % cards.length;
      } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
        next = (i - 1 + cards.length) % cards.length;
      } else if (e.key === "Home") {
        next = 0;
      } else if (e.key === "End") {
        next = cards.length - 1;
      } else {
        return;
      }
      e.preventDefault();
      cards[next].focus();
      cards[next].click();
    });
    cards.push(b);
    grid.appendChild(b);
  }
}

function fillModels() {
  const cfg = state.config || {};
  const models = state.models || [];
  F.model.innerHTML = "";
  const load = el("option", "", models.length ? "—" : t("settings.models_load"));
  load.value = "";
  F.model.appendChild(load);
  // a saved model that is not in the server's current list: keep it selected
  // (it may come back) but explain the "·" marker — without the note the
  // marker reads as noise and the user cannot tell whether the model is live
  const offList = !!(cfg.model && !models.includes(cfg.model));
  if (offList) {
    const o = el("option", "", cfg.model + " ·");
    o.value = cfg.model;
    o.selected = true;
    F.model.appendChild(o);
  }
  for (const m of models) {
    const o = el("option", "", m);
    o.value = m;
    if (m === cfg.model) o.selected = true;
    F.model.appendChild(o);
  }
  const note = $("model-offlist-note");
  if (note) note.classList.toggle("hidden", !offList);
}

/* Reasoning control: ask the server what the currently selected model
   supports (it may not be saved yet) and show the matching control — an
   effort level for effort models, a thinking switch for hybrid template
   models. Unknown model → the whole block stays hidden. The sequence token
   makes sure a slow answer never overwrites a newer model selection. */
async function refreshReasoning() {
  const seq = ++reasoningSeq;
  const mid = F.model.value || (state.config || {}).model || "";
  let cap = null;
  try {
    const res = await post("/api/reasoning", { model: mid });
    cap = res.reasoning || null;
  } catch (_) {
    /* server unreachable — hide the control */
  }
  if (seq !== reasoningSeq) return;
  reasoningCap = cap;
  F.reasoning.classList.toggle("hidden", !cap);
  F.effortWrap.classList.toggle("hidden", !cap || cap.kind !== "effort");
  F.thinkingWrap.classList.toggle("hidden", !cap || cap.kind !== "toggle");
  if (!cap) return;
  if (cap.kind === "effort") {
    F.effort.innerHTML = "";
    const off = el("option", "", t("settings.reasoning_off"));
    off.value = "";
    F.effort.appendChild(off);
    for (const lvl of cap.levels || []) {
      const o = el("option", "", t("settings.reasoning_" + lvl));
      o.value = lvl;
      F.effort.appendChild(o);
    }
    F.effort.value = cap.value || "";
  } else {
    // three states, like the effort select: unset → server default
    F.thinking.value = cap.value === true ? "1" : cap.value === false ? "0" : "";
  }
}

/* Keep the provider dropdown consistent with the URL field: a preset match
   selects that preset, a non-preset address adds and selects "custom".
   Returns the value to select. */
function syncProviderSelect() {
  const url = F.url.value.trim();
  const match = PROVIDERS.find((p) => p.url === url);
  if (match) {
    const co = F.provider.querySelector('option[value="custom"]');
    if (co) co.remove();
    return match.id;
  }
  if (url) {
    if (!F.provider.querySelector('option[value="custom"]')) {
      const o = el("option", "", t(CUSTOM.label));
      o.value = "custom";
      F.provider.appendChild(o);
    }
    return "custom";
  }
  // empty address (ejected state): keep whatever is selected
  return PROVIDERS.some((p) => p.id === F.provider.value) ? F.provider.value : PROVIDERS[0].id;
}

function updateOutputs() {
  $("cfg-hist-out").textContent = F.hist.value;
  $("cfg-temp-out").textContent = Number(F.temp.value).toFixed(2);
  $("cfg-topp-out").textContent = Number(F.topp.value).toFixed(2);
  $("cfg-freq-out").textContent = Number(F.freq.value).toFixed(2);
}

/* ---------------------------------------------------------------- LAN */

/* QR + link for phone access. The server regenerates the SVG per call, so a
   rotated token always shows a fresh code. One retry covers the short socket
   window right after a LAN-toggle rebind (server restarts its listener). */
async function loadLanQr(retry) {
  const box = $("lan-qr-box");
  const status = $("lan-qr-status");
  try {
    const res = await get("/api/lan_qr");
    $("lan-qr-img").src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(res.svg);
    $("lan-qr-url").textContent = res.url;
    box.classList.remove("hidden");
    status.textContent = "";
  } catch (e) {
    if (retry !== false) {
      status.textContent = t("settings.lan_restarting");
      setTimeout(() => loadLanQr(false), 700);
      return;
    }
    box.classList.add("hidden");
    status.textContent = String(e.message || e);
  }
}

function hideLanQr() {
  $("lan-qr-box").classList.add("hidden");
  $("lan-qr-status").textContent = "";
}

/* ---------------------------------------------------------------- backup */

/* Full-data backup: every chat and lorebook in ONE file (server/backup.py).
   Both actions live outside the save flow — they talk to their own API routes
   and need no form state. Big files travel as base64; the conversions are
   chunked because String.fromCharCode over a huge array overflows the stack. */

const BACKUP_TAG = "CHMBKUP\x01"; // encrypted-container magic (must match the server)

/* P1-21: the import endpoint takes a 64 MiB body, but the archive travels
   as base64 (×4/3), so only ~48 MiB of file actually fits — exports can be
   larger. Refuse early with a clear instruction instead of an opaque 413. */
const BACKUP_IMPORT_MAX_BYTES = 45 * 1024 * 1024;

function b64FromBytes(bytes) {
  let bin = "";
  const CH = 0x8000;
  for (let i = 0; i < bytes.length; i += CH) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CH));
  }
  return btoa(bin);
}

function bytesFromB64(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function isEncryptedBackup(bytes) {
  const tag = Array.from(BACKUP_TAG, (c) => c.charCodeAt(0));
  return bytes.length >= tag.length && tag.every((b, i) => bytes[i] === b);
}

async function backupExport() {
  const spec = await formModal({
    title: t("settings.backup_export_title"),
    fields: [
      {
        name: "password",
        type: "password",
        label: t("settings.backup_password"),
        placeholder: t("settings.backup_password_ph"),
        note: t("settings.backup_password_note"),
      },
    ],
    submitLabel: t("common.confirm"),
  });
  if (!spec) return;
  try {
    const res = await post("/api/backup/export", { password: spec.password || "" });
    download(
      res.filename,
      res.encrypted ? "application/octet-stream" : "application/zip",
      bytesFromB64(res.archive),
    );
    toast(t("settings.backup_exported", [res.filename]), "ok");
  } catch (e) {
    toastError(e);
  }
}

async function backupImportPicked(file) {
  if (file.size > BACKUP_IMPORT_MAX_BYTES) {
    toast(t("settings.backup_too_big"), "error", 12000); // long command — give it time
    return;
  }
  let bytes;
  try {
    bytes = new Uint8Array(await file.arrayBuffer());
  } catch (e) {
    toastError(e);
    return;
  }
  let password = "";
  if (isEncryptedBackup(bytes)) {
    // the container tag tells us it is encrypted — ask for the key up front
    const spec = await formModal({
      title: t("settings.backup_import_title", [file.name]),
      fields: [
        {
          name: "password",
          type: "password",
          label: t("settings.backup_password"),
          note: t("settings.backup_import_note"),
        },
      ],
      submitLabel: t("common.confirm"),
    });
    if (!spec) return;
    password = spec.password || "";
  }
  try {
    const res = await post("/api/backup/import", { data: b64FromBytes(bytes), password });
    applyState(res); // full state: the profile list re-renders right away
    const s = res.backup || {};
    toast(
      t("settings.backup_imported", [s.profiles ?? 0, s.messages ?? 0, s.characters ?? 0]),
      "ok",
      6000,
    );
  } catch (e) {
    toastError(e);
  }
}

/* ---------------------------------------------------------------- scan */

async function scanLocal() {
  const box = $("scan-results");
  box.innerHTML = "";
  box.appendChild(el("div", "note", "…"));
  try {
    const res = await post("/api/scan_local");
    box.innerHTML = "";
    const found = res.found || [];
    if (!found.length) {
      box.appendChild(el("div", "note", t("settings.scan_none")));
      return;
    }
    for (const f of found) {
      const row = el("div", "scan-item");
      // remembered addresses have no service name from the backend —
      // the label is localized here (settings.scan_saved)
      const scanName = el("span", "scan-name");
      scanName.append(
        iconEl("monitor"),
        document.createTextNode(f.service || t("settings.scan_saved")),
      );
      row.appendChild(scanName);
      row.appendChild(
        el("span", "scan-url", f.url + (f.models ? ` · ${f.models.length} models` : "")),
      );
      const use = el("button", "ghost", t("settings.scan_use"));
      use.addEventListener("click", async () => {
        // select = fill the form with the found server, then connect to it
        F.url.value = f.url;
        if (f.models && f.models.length) {
          setState({ models: f.models });
          fillModels();
          F.model.value = f.models[0];
        }
        await connect();
      });
      row.appendChild(use);
      box.appendChild(row);
    }
  } catch (e) {
    box.innerHTML = "";
    box.appendChild(el("div", "note", String(e.message || e)));
  }
}

/* ---------------------------------------------------------------- save / connect */

/* The whole form as a config payload — used by Save and by Connect. */
function configPayload() {
  const payload = {
    lang: F.lang.value,
    story_lang: F.storylang.value,
    provider: F.provider.value,
    api_url: F.url.value.trim(),
    model: F.model.value,
    max_history_msgs: parseInt(F.hist.value, 10) || 40,
    max_story_chars: parseInt(F.story.value, 10) || 0,
    temperature: parseFloat(F.temp.value),
    top_p: parseFloat(F.topp.value),
    frequency_penalty: parseFloat(F.freq.value),
    max_tokens: parseInt(F.maxtok.value, 10) || 2000,
    stream: F.stream.checked,
    mock: F.mock.checked,
    scene_director: F.sceneDirector.checked,
    auto_lang_check: F.autoCheck.checked,
    director_freq: F.directorFreq.value,
    system_prompt: F.sys.value,
  };
  // P1-12: only when the user actually typed a key — otherwise the empty
  // field would wipe the stored one (it never arrives from the server)
  if (keyEdited) payload.api_key = F.apikey.value;
  return payload;
}

/* Reasoning fields go only when they match the detected family — sending
   "thinking" for an effort model (or vice versa) would clobber a setting
   that belongs to another model. "" → null: don't touch the wire, let the
   server default apply. */
function reasoningFields(payload) {
  if (!reasoningCap) return;
  if (reasoningCap.kind === "effort") {
    payload.reasoning_effort = F.effort.value || null;
  } else {
    payload.thinking = F.thinking.value === "" ? null : F.thinking.value === "1";
  }
}

/* A saved-but-unselected model ("—") would store an empty model name while
   the connection claims to work — refuse it when the server offers models.
   With an empty list (provider offline) there is nothing to choose from. */
function modelGuard() {
  if (!F.model.value && (state.models || []).length) {
    toast(t("settings.model_required"), "error");
    return false;
  }
  return true;
}

/* ---------------------------------------------------------------- autosave
   There is no Save button: every field persists the moment it changes.
   Text-ish input is debounced so typing one address does not fire a burst
   of requests; the server merges only the fields it receives. The note
   under the form gives a quiet "saved" confirmation, errors toast once. */
let saveTimer = 0;
let pendingPatch = {}; // fields edited within the debounce window merge
function autoSave(patch) {
  Object.assign(pendingPatch, patch);
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    const p = pendingPatch;
    pendingPatch = {};
    try {
      const res = await post("/api/config", p);
      applyState(res);
      ctx.applyConfig(res.config);
      // P1-12: the field (if it held a typed key) now matches the server;
      // the placeholder/flag follow the fresh state, the field itself stays
      // as the user left it (clearing it mid-typing would be hostile)
      keyEdited = false;
      $("btn-clearkey").hidden = !(state.config || {}).api_key_set;
      const note = $("cfg-note");
      if (note) note.textContent = t("settings.saved");
    } catch (e) {
      toastError(e);
    }
  }, 450);
}

/* A half-typed address is not saved — the server would reject it (and the
   toast would fire on every keystroke pause); the finished URL goes through. */
const URL_OK = /^https?:\/\/\S+$/i;

/* Connect = apply the form, then verify the model server really answers and
   refresh the model list (and the reasoning control for the new model). */
async function connect() {
  if (!F.url.value.trim()) {
    toast(t("settings.connect_no_url"), "error");
    return;
  }
  if (!modelGuard()) return;
  const payload = configPayload();
  reasoningFields(payload);
  try {
    const res = await post("/api/config", payload);
    applyState(res);
    ctx.applyConfig(res.config);
    $("cfg-note").textContent = t("settings.saved");
    const s = await get("/api/status");
    if (s.provider_online) {
      setState({ models: s.models || [] });
      fillModels();
      filledSig = "";
      refreshReasoning();
      toast(t("settings.connect_ok"), "ok");
    } else {
      toast(t("settings.connect_fail"), "error", 6000);
    }
  } catch (e) {
    toastError(e);
  }
}

/* Eject = clear the connection (address, API key, model) and save that.
   The chat keeps working locally; mock mode is not touched. */
async function eject() {
  if (!(await confirmModal(t("settings.eject_confirm"), t("settings.eject")))) return;
  try {
    const res = await post("/api/config", {
      api_url: "",
      api_key: "",
      model: "",
    });
    applyState(res);
    ctx.applyConfig(res.config);
    F.url.value = "";
    keyEdited = false;
    syncKeyField(); // P1-12: the eject cleared the key — reflect that
    setState({ models: [] });
    fillModels();
    filledSig = "";
    refreshReasoning();
    $("cfg-note").textContent = "";
    toast(t("settings.ejected"), "ok");
  } catch (e) {
    toastError(e);
  }
}

/* ---------------------------------------------------------------- wiring */

export function initSettings(context) {
  ctx = context || {};
  F = {
    lang: $("cfg-lang"),
    storylang: $("cfg-storylang"),
    theme: $("cfg-theme"),
    fontScale: $("cfg-font-scale"),
    textWidth: $("cfg-text-width"),
    provider: $("cfg-provider"),
    url: $("cfg-url"),
    apikey: $("cfg-apikey"),
    model: $("cfg-model"),
    hist: $("cfg-hist"),
    story: $("cfg-story"),
    temp: $("cfg-temp"),
    topp: $("cfg-topp"),
    freq: $("cfg-freq"),
    maxtok: $("cfg-maxtok"),
    stream: $("cfg-stream"),
    mock: $("cfg-mock"),
    sceneDirector: $("cfg-scene-director"),
    autoCheck: $("cfg-auto-check"),
    directorFreq: $("cfg-director-freq"),
    sys: $("cfg-sys"),
    reasoning: $("cfg-reasoning"),
    effort: $("cfg-effort"),
    effortWrap: $("cfg-effort-wrap"),
    thinking: $("cfg-thinking"),
    thinkingWrap: $("cfg-thinking-wrap"),
    lan: $("cfg-lan"),
    speechGroup: $("cfg-speech-group"),
    ttsVoice: $("cfg-tts-voice"),
  };

  if (isSpeechSupported()) {
    const synth = window.speechSynthesis;
    if (synth && typeof synth.addEventListener === "function") {
      synth.addEventListener("voiceschanged", fillVoices);
    }
    F.ttsVoice.addEventListener("change", () => autoSave({ tts_voice: F.ttsVoice.value }));
  }

  // language: apply immediately + persist
  F.lang.addEventListener("change", async () => {
    setLang(F.lang.value);
    applyI18n();
    renderPalGrid(); // card names are localised
    fillVoices();
    setState({ config: { ...state.config, lang: F.lang.value } });
    try {
      await post("/api/config", { lang: F.lang.value });
    } catch (_) {
      /* saved later */
    }
  });

  // story language: server-side only (the model's writing language), the
  // interface language above is untouched
  F.storylang.addEventListener("change", () => {
    autoSave({ story_lang: F.storylang.value });
  });

  // theme: browser-only, no server round-trip
  F.theme.value = localStorage.getItem("cm3-theme") || "auto";
  F.theme.addEventListener("change", () => {
    localStorage.setItem("cm3-theme", F.theme.value);
    ctx.applyTheme(F.theme.value);
    if (F.theme.value === "auto") ctx.resyncTheme?.();
    renderPalGrid(); // swatches follow the resolved day/night mode
  });
  // browser-only reading preferences: applied live, no server round-trip
  F.fontScale.addEventListener("change", () => setFontScale(F.fontScale.value));
  F.textWidth.addEventListener("change", () => setTextWidth(F.textWidth.value));

  F.provider.addEventListener("change", () => {
    if (F.provider.value === "custom") return; // the URL field keeps its value
    const p = PROVIDERS.find((x) => x.id === F.provider.value);
    if (p && p.url) {
      F.url.value = p.url;
      autoSave({ provider: p.id, api_url: p.url });
    }
  });
  // typing a custom address flips the dropdown to "custom" so the two never
  // disagree about what the connection actually is; both persist with it
  F.url.addEventListener("input", () => {
    F.provider.value = syncProviderSelect();
    const url = F.url.value.trim();
    if (!url || URL_OK.test(url)) autoSave({ provider: F.provider.value, api_url: url });
  });

  // the reasoning control follows the selected model — even before saving;
  // an empty pick with a known model list is refused (nothing to save)
  F.model.addEventListener("change", () => {
    if (!F.model.value && (state.models || []).length) {
      toast(t("settings.model_required"), "error");
      F.model.value = (state.config && state.config.model) || "";
      return;
    }
    autoSave({ model: F.model.value });
    refreshReasoning();
  });
  F.apikey.addEventListener("input", () => {
    keyEdited = true; // P1-12: this field now carries a real change
    autoSave({ api_key: F.apikey.value });
  });

  // reasoning controls save on their own — only the field of the detected
  // family (same rule reasoningFields applies on Connect): the other one
  // belongs to a different model and must not be clobbered
  F.effort.addEventListener("change", () => {
    if (reasoningCap && reasoningCap.kind === "effort") {
      autoSave({ reasoning_effort: F.effort.value || null });
    }
  });
  F.thinking.addEventListener("change", () => {
    if (reasoningCap && reasoningCap.kind !== "effort") {
      autoSave({ thinking: F.thinking.value === "" ? null : F.thinking.value === "1" });
    }
  });

  $("btn-connect").addEventListener("click", connect);
  $("btn-eject").addEventListener("click", eject);

  // P1-12: explicit "Clear key" — the field itself never carries the stored
  // key, so wiping it needs its own round trip (an immediate one, not the
  // debounced autosave)
  $("btn-clearkey").addEventListener("click", async () => {
    try {
      const res = await post("/api/config", { api_key: "" });
      applyState(res);
      ctx.applyConfig(res.config);
      keyEdited = false;
      F.apikey.value = "";
      F.apikey.placeholder = t("settings.apikey_none");
      $("btn-clearkey").hidden = true;
      toast(t("settings.apikey_cleared"), "ok");
    } catch (e) {
      toastError(e);
    }
  });

  // sliders, numbers, switches and the system prompt all persist on change
  const SLIDER_CFG = {
    "cfg-hist": "max_history_msgs",
    "cfg-temp": "temperature",
    "cfg-topp": "top_p",
    "cfg-freq": "frequency_penalty",
  };
  for (const id of Object.keys(SLIDER_CFG)) {
    $(id).addEventListener("input", () => {
      updateOutputs();
      autoSave({ [SLIDER_CFG[id]]: parseFloat($(id).value) });
    });
  }
  F.story.addEventListener("input", () =>
    autoSave({ max_story_chars: parseInt(F.story.value, 10) || 0 }),
  );
  F.maxtok.addEventListener("input", () =>
    autoSave({ max_tokens: parseInt(F.maxtok.value, 10) || 2000 }),
  );
  F.stream.addEventListener("change", () => autoSave({ stream: F.stream.checked }));
  F.mock.addEventListener("change", () => autoSave({ mock: F.mock.checked }));
  F.sceneDirector.addEventListener("change", () =>
    autoSave({ scene_director: F.sceneDirector.checked }),
  );
  F.autoCheck.addEventListener("change", () => autoSave({ auto_lang_check: F.autoCheck.checked }));
  F.directorFreq.addEventListener("change", () =>
    autoSave({ director_freq: F.directorFreq.value }),
  );
  F.sys.addEventListener("input", () => autoSave({ system_prompt: F.sys.value }));

  $("btn-scan").addEventListener("click", scanLocal);
  $("btn-model-refresh").addEventListener("click", async () => {
    try {
      applyState(await get("/api/state"));
      fillModels();
      filledSig = "";
      refreshReasoning(); // the stored setting may have changed elsewhere
      toast(t("settings.saved"), "ok", 1500);
    } catch (e) {
      toastError(e);
    }
  });
  // LAN toggle: saves on the spot (outside the Save flow) and the server
  // rebinds itself live — 0.0.0.0 when on, loopback when off. The response
  // carries a "rebind" hint only when the bind address actually changes.
  F.lan.addEventListener("change", async () => {
    const on = F.lan.checked;
    F.lan.disabled = true;
    try {
      const res = await post("/api/config", { lan: on });
      applyState(res);
      if (on) {
        await loadLanQr(true);
      } else {
        hideLanQr();
      }
      if (res.rebind) {
        // the listener is about to move; on a phone this page is next to
        // lose its connection — say what is happening either way
        $("lan-qr-status").textContent = t("settings.lan_restarting");
        setTimeout(() => {
          $("lan-qr-status").textContent = "";
        }, 2500);
      }
    } catch (e) {
      F.lan.checked = !on; // revert the switch — nothing was saved
      toastError(e);
    } finally {
      F.lan.disabled = false;
    }
  });

  // token rotation: new QR + link, old one stops working (no rebind)
  $("btn-lan-regen").addEventListener("click", async () => {
    try {
      await post("/api/config", { lan_token_regen: true });
      await loadLanQr(false);
    } catch (e) {
      toastError(e);
    }
  });

  // full-data backup: export = one file with every chat; import merges an
  // archived file in as NEW chats (never overwrites existing data)
  $("btn-backup-export").addEventListener("click", backupExport);
  const backupFile = $("backup-file");
  $("btn-backup-import").addEventListener("click", () => backupFile.click());
  backupFile.addEventListener("change", () => {
    const f = backupFile.files && backupFile.files[0];
    backupFile.value = ""; // allow re-picking the same file afterwards
    if (f) backupImportPicked(f);
  });

  // Security: the interface lock password lives on its own routes (like LAN
  // and backup — no form state). Setting a password reveals the sidebar
  // lock button via the state.lock flag in the next render.
  $("btn-lock-set").addEventListener("click", async () => {
    const pw = $("cfg-lock-pass").value;
    if (pw.length < 8) {
      toast(t("err.lock_short"), "error");
      return;
    }
    try {
      await post("/api/lock/set", { password: pw });
      $("cfg-lock-pass").value = "";
      setState({ lock: { configured: true, locked: false } });
      toast(t("settings.lock_set_done"), "ok");
    } catch (e) {
      toastError(e);
    }
  });
  $("btn-lock-clear").addEventListener("click", async () => {
    if (!(await confirmModal(t("settings.lock_clear_confirm"), t("settings.lock_clear")))) return;
    try {
      await post("/api/lock/clear", {});
      setState({ lock: { configured: false, locked: false } });
      toast(t("settings.lock_cleared"), "ok");
    } catch (e) {
      toastError(e);
    }
  });

  // Reset every setting to its default: the server returns the full state
  // with the restored config; the browser-only theme goes back to "auto"
  // and the interface style to the profile default (everyday).
  $("btn-cfg-reset").addEventListener("click", async () => {
    if (!(await confirmModal(t("settings.reset_confirm"), t("settings.reset")))) return;
    try {
      const res = await post("/api/settings/reset", {});
      applyState(res);
      localStorage.setItem("cm3-theme", "auto");
      F.theme.value = "auto";
      ctx.applyTheme("auto");
      ctx.resyncTheme?.();
      setFontScale("100");
      setTextWidth("100");
      ctx.applyConfig(res.config);
      document.documentElement.dataset.palette = "everyday";
      filledSig = "";
      fill();
      toast(t("settings.reset_done"), "ok");
    } catch (e) {
      toastError(e);
    }
  });
}

export function renderSettings() {
  // don't stomp on the user while they are typing in the form
  const root = document.querySelector(".settings");
  if (root && root.contains(document.activeElement)) return;
  const sig =
    JSON.stringify(state.config) +
    "#" +
    (state.models || []).join(",") +
    "#" +
    JSON.stringify(state.autobackup || {}) +
    "#" +
    (state.app_version || "") +
    "#" +
    state.active_profile;
  if (sig === filledSig) return;
  filledSig = sig;
  fill();
}
