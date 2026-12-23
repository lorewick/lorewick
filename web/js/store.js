/* Lorewick — app state store: one object + subscribe/notify.
   Views read from it and re-render on change; main.js keeps it in sync with
   the server (full refresh on demand, light polling of /api/status). */

import { get } from "./api.js";
import { normalizeLang, SUPPORTED_LANGS } from "./i18n.js";

export const state = {
  view: "chat",
  app_version: "",
  config: {},
  models: [],
  provider_online: false,
  profiles: [],
  active_profile: "",
  mode: "story", // chat mode of the active profile: "story" | "roleplay"
  history: [],
  recap: { text: "", updated: 0 }, // earlier-events summary from the server
  lorebook: [],
  characters: [], // character card summaries (SillyTavern V2 cards)
  active_character: "", // id of the primary card injected into the chat prompt
  active_characters: [], // selected NPC group in story mode; active is first
  player_character: null, // roleplay player's chosen character card summary
  scene: { present: [], location: "" }, // roleplay scene roster + place
  memory: { scenes: [], chapters: [], characters: {}, threads: [], source_msg_ids: {} },
  wizard: { active: false, step: 0, answers: {}, finished: false },
  wizard_chat: [],
  steps: [],
  busy: false, // a generation (stream or JSON) is in flight
  lock: { configured: false, locked: false }, // interface lock state
  autobackup: { count: 0, latest: 0 }, // daily automatic backups status
};

const listeners = new Set();

/* Bumped on a language switch so views with signature guards re-render
   their dynamic labels (You/Model, timestamps, …). */
export let langEpoch = 0;
export function bumpLang() {
  langEpoch++;
}

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function setState(patch) {
  Object.assign(state, patch);
  for (const fn of listeners) {
    try {
      fn(state);
    } catch (e) {
      console.error("view render error:", e);
    }
  }
}

/* Map a full /api/state payload into the store. */
export function applyState(s) {
  setState({
    app_version: s.app_version || "",
    config: s.config || {},
    models: s.models || [],
    provider_online: !!s.provider_online,
    profiles: s.profiles || [],
    active_profile: s.active_profile || "",
    mode: s.mode || "story",
    history: s.history || [],
    recap: s.recap || state.recap || { text: "", updated: 0 },
    lorebook: s.lorebook || [],
    characters: s.characters || [],
    player_character: s.player_character || null,
    active_character: s.active_character || "",
    active_characters: s.active_characters || (s.active_character ? [s.active_character] : []),
    scene: s.scene || state.scene || { present: [], location: "" },
    memory: s.memory ||
      state.memory || {
        scenes: [],
        chapters: [],
        characters: {},
        threads: [],
        source_msg_ids: {},
      },
    wizard: s.wizard || state.wizard,
    wizard_chat: s.wizard_chat || [],
    steps: s.steps || [],
    lock: s.lock || state.lock || { configured: false, locked: false },
    autobackup: s.autobackup || state.autobackup || { count: 0, latest: 0 },
  });
}

export async function refresh() {
  applyState(await get("/api/state"));
}

/* The language the story is written in: explicit story_lang override or the
   interface language (mirrors storage.story_lang on the server). */
export function storyLanguage() {
  const cfg = state.config || {};
  if (SUPPORTED_LANGS.includes(cfg.story_lang)) return cfg.story_lang;
  return normalizeLang(cfg.lang);
}

/* Name of the player's chosen roleplay character ("" when none is chosen). */
export function playerName() {
  return String((state.player_character && state.player_character.name) || "").trim();
}

/* Signature of the chat transcript — used to skip pointless re-renders. */
export function historySignature() {
  return state.history
    .map((m) => {
      const segs = Array.isArray(m.segments)
        ? m.segments
            .map(
              (s) =>
                `${s.kind || ""}:${s.speaker_id || ""}:${s.name || ""}:${String(s.text || "").length}`,
            )
            .join(",")
        : "";
      const imgs = Array.isArray(m.images)
        ? m.images.map((i) => `${i.mime || ""}:${String(i.data || "").length}`).join(",")
        : "";
      const hero =
        m.hero && typeof m.hero === "object"
          ? `${m.hero.id || ""}:${m.hero.name || ""}:${m.hero.avatar_ver || ""}`
          : "";
      return `${m.id || m.ts}:${m.content.length}:${m.edited ? 1 : 0}:${m.variant_index || 0}:${segs}:${imgs}:${hero}`;
    })
    .join("|");
}
