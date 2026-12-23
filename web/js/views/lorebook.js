/* Lorewick — world view: lorebook entry cards + character cards side by
   side, one search, tag filter and kind filter (all / entries / characters),
   one import button (auto-detects card vs world book) and world export. */

import { get, post } from "../api.js";
import { t } from "../i18n.js";
import { state, setState, applyState, langEpoch } from "../store.js";
import {
  toast,
  toastError,
  formModal,
  confirmModal,
  el,
  compactActionBtn,
  bindTouchReveal,
} from "../ui.js";
import {
  charCardEl,
  newCharCard,
  pickPlayerCharacter,
  importRaw,
  importPng,
  exportWorld,
} from "./characters.js";

let ctx = {};
let listEl, filterEl, tagsEl, kindsEl, emptyEl, fileEl;
let hintsFoldEl = null;
let tagsFoldEl = null;
let tagsMetaEl = null;
let worldFoldMq = null;
let filterText = "";
let activeTag = "";
let kindFilter = "all"; // "all" | "entries" | "chars"
let lastSig = "";

/* ---------------------------------------------------------------- cards */

function cardEl(e) {
  const card = el("div", "card");
  const tags = e.tags || [];
  const isStory = tags.includes("story");

  const head = el("div", "card-head");
  head.appendChild(el("h3", "card-title", e.title || "—"));
  head.appendChild(el("span", "card-kind", isStory ? t("lb.kind_story") : t("lb.kind_entry")));
  if (e.constant) {
    const c = el("span", "card-kind", t("lb.constant_badge"));
    c.style.opacity = "0.75";
    head.appendChild(c);
  }
  const keys = el("div", "card-keys");
  for (const k of e.keys || []) keys.appendChild(el("span", "key", k));
  head.appendChild(keys);

  const body = el("div", "card-body", e.content || "");
  const meta = el("div", "card-meta", e.updated ? new Date(e.updated * 1000).toLocaleString() : "");

  const actions = el("div", "msg-tools card-actions");
  const edit = compactActionBtn("pencil", t("common.edit"), () => openEntryModal(e), false, "edit");
  const del = compactActionBtn("trash", t("common.delete"), () => deleteEntry(e), true, "delete");
  actions.append(edit, del);

  card.append(head, body, meta, actions);
  bindTouchReveal(card);
  return card;
}

function entryFields(e) {
  return [
    { name: "title", label: t("lb.field_title"), value: e?.title || "" },
    {
      name: "keys",
      label: t("lb.field_keys"),
      value: (e?.keys || []).join(", "),
      placeholder: t("lb.keys_ph"),
    },
    {
      name: "content",
      label: t("lb.field_content"),
      type: "textarea",
      rows: 6,
      value: e?.content || "",
    },
    {
      name: "constant",
      label: t("lb.field_constant"),
      type: "checkbox",
      value: !!e?.constant,
      note: t("lb.constant_note"),
    },
    {
      name: "tags",
      label: t("lb.field_tags"),
      value: (e?.tags || []).join(", "),
      placeholder: t("lb.tags_ph"),
    },
  ];
}

const splitList = (s) =>
  String(s || "")
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);

async function openEntryModal(e) {
  const r = await formModal({
    title: e ? t("lb.edit_title") : t("lb.add_title"),
    fields: entryFields(e),
    wide: true,
  });
  if (!r) return;
  const payload = {
    title: r.title,
    keys: splitList(r.keys),
    content: r.content,
    constant: !!r.constant,
    tags: splitList(r.tags),
  };
  try {
    const res = e
      ? await post("/api/lorebook/update", { id: e.id, ...payload })
      : await post("/api/lorebook/add", payload);
    setState({ lorebook: res.lorebook || [] });
    toast(t("lb.saved"), "ok");
  } catch (err) {
    toastError(err);
  }
}

async function deleteEntry(e) {
  if (!(await confirmModal(t("lb.confirm_delete")))) return;
  try {
    const res = await post("/api/lorebook/delete", { id: e.id });
    setState({ lorebook: res.lorebook || [] });
    toast(t("lb.deleted"), "ok");
  } catch (err) {
    toastError(err);
  }
}

/* ---------------------------------------------------------------- render */

function matches(e) {
  if (activeTag && !(e.tags || []).includes(activeTag)) return false;
  if (!filterText) return true;
  const q = filterText.toLowerCase();
  return (
    (e.title || "").toLowerCase().includes(q) ||
    (e.content || "").toLowerCase().includes(q) ||
    (e.keys || []).some((k) => String(k).toLowerCase().includes(q))
  );
}

function playerId() {
  if (state.mode !== "roleplay") return "";
  return (state.player_character && state.player_character.id) || "";
}

function worldCharacters() {
  const npc = state.characters || [];
  const player = state.mode === "roleplay" ? state.player_character : null;
  if (!player || !player.id) return npc;
  return [player, ...npc.filter((c) => c.id !== player.id)];
}

function matchesChar(c) {
  if (activeTag && !(c.tags || []).includes(activeTag)) return false;
  if (!filterText) return true;
  const q = filterText.toLowerCase();
  return (
    (c.name || "").toLowerCase().includes(q) ||
    (c.description || "").toLowerCase().includes(q) ||
    (c.tags || []).some((tg) => String(tg).toLowerCase().includes(q))
  );
}

function renderKinds() {
  kindsEl.innerHTML = "";
  const kinds = [
    ["all", t("kind.all")],
    ["entries", t("kind.entries")],
    ["chars", t("lb.kind_characters")],
  ];
  for (const [id, label] of kinds) {
    const chip = el("button", "tag" + (kindFilter === id ? " active" : ""), label);
    chip.addEventListener("click", () => {
      kindFilter = id;
      lastSig = "";
      renderChatish();
    });
    kindsEl.appendChild(chip);
  }
}

function compactWorldView() {
  return !!(worldFoldMq && worldFoldMq.matches);
}

function renderTags() {
  const all = new Set();
  for (const e of state.lorebook) for (const tg of e.tags || []) all.add(tg);
  for (const c of worldCharacters()) for (const tg of c.tags || []) all.add(tg);
  tagsEl.innerHTML = "";
  if (!all.size) {
    if (tagsFoldEl) tagsFoldEl.hidden = true;
    if (tagsMetaEl) tagsMetaEl.textContent = "";
    return;
  }
  if (tagsFoldEl) tagsFoldEl.hidden = false;
  if (tagsMetaEl) {
    tagsMetaEl.textContent = `(${all.size})${activeTag ? ` · ${activeTag}` : ""}`;
  }
  for (const tg of [...all].sort()) {
    const chip = el("button", "tag" + (tg === activeTag ? " active" : ""), tg);
    chip.addEventListener("click", () => {
      activeTag = activeTag === tg ? "" : tg;
      lastSig = "";
      if (compactWorldView() && tagsFoldEl) tagsFoldEl.open = false;
      renderChatish();
    });
    tagsEl.appendChild(chip);
  }
}

function worldSignature() {
  const pid = playerId();
  return (
    state.lorebook.map((e) => `${e.id}:${e.updated}:${e.content.length}`).join("|") +
    "#" +
    worldCharacters()
      .map(
        (c) =>
          `${c.id}:${c.updated}:${c.avatar ? 1 : 0}:${c.avatar_ver || ""}:${c.id === pid ? 1 : 0}`,
      )
      .join("|") +
    "#" +
    filterText +
    "#" +
    activeTag +
    "#" +
    kindFilter +
    "#" +
    langEpoch
  );
}

function renderChatish() {
  // renders list + kinds + tags (name kept for symmetry)
  const userBtn = document.getElementById("btn-user-add");
  if (userBtn) userBtn.classList.toggle("hidden", state.mode !== "roleplay");
  renderKinds();
  renderTags();
  const sig = worldSignature();
  if (sig === lastSig) return;
  lastSig = sig;
  listEl.innerHTML = "";
  const chars = worldCharacters();
  const pid = playerId();
  if (kindFilter !== "chars") {
    for (const e of state.lorebook.filter(matches)) listEl.appendChild(cardEl(e));
  }
  if (kindFilter !== "entries") {
    for (const c of chars.filter(matchesChar)) {
      listEl.appendChild(charCardEl(c, { isPlayer: c.id === pid }));
    }
  }
  const nothing = state.lorebook.length === 0 && chars.length === 0;
  emptyEl.classList.toggle("hidden", !nothing);
  if (
    !nothing &&
    kindFilter === "all" &&
    !state.lorebook.some(matches) &&
    !chars.some(matchesChar)
  ) {
    const none = el("div", "empty-hint", t("lb.no_results"));
    none.style.alignSelf = "center";
    listEl.appendChild(none);
  }
}

async function openMemoryModal() {
  let res;
  try {
    res = await get("/api/memory");
  } catch (err) {
    toastError(err);
    return;
  }
  const mem = res.memory || {};
  const summary = t("memory.summary", [
    (mem.scenes || []).length,
    (mem.chapters || []).length,
    Object.keys(mem.characters || {}).length,
    (mem.threads || []).length,
  ]);
  const summaryNode = el("div", "memory-summary", summary);

  const r = await formModal({
    title: t("memory.title"),
    fields: [
      { name: "summary", type: "custom", node: summaryNode },
      {
        name: "json",
        type: "textarea",
        label: t("memory.editor_label"),
        rows: 16,
        value: JSON.stringify(mem, null, 2),
        note: t("memory.editor_note"),
      },
    ],
    wide: true,
    validate: (vals) => {
      try {
        const obj = JSON.parse(String(vals.json || ""));
        if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
          return t("memory.invalid_json");
        }
        return null;
      } catch (_) {
        return t("memory.invalid_json");
      }
    },
    extraActions: [
      {
        id: "clear",
        label: t("memory.clear_btn"),
        className: "ghost danger",
        onClick: async ({ setValues }) => {
          if (!(await confirmModal(t("memory.clear_confirm"), t("memory.clear_btn")))) return;
          try {
            const cleared = await post("/api/memory/clear", {});
            setState({ memory: cleared.memory });
            setValues({ json: JSON.stringify(cleared.memory, null, 2) });
            toast(t("memory.cleared"), "ok");
          } catch (err) {
            toastError(err);
          }
        },
      },
    ],
  });
  if (!r) return;
  let parsed;
  try {
    parsed = JSON.parse(String(r.json || ""));
  } catch (_) {
    toast(t("memory.invalid_json"), "error");
    return;
  }
  try {
    const saved = await post("/api/memory", { memory: parsed });
    setState({ memory: saved.memory || parsed });
    toast(t("memory.saved"), "ok");
  } catch (err) {
    toastError(err);
  }
}

/* ---------------------------------------------------------------- wiring */

export function initLorebook(context) {
  ctx = context || {};
  listEl = document.getElementById("lb-list");
  filterEl = document.getElementById("lb-filter");
  tagsEl = document.getElementById("lb-tags");
  kindsEl = document.getElementById("lb-kinds");
  emptyEl = document.getElementById("empty-lb");
  fileEl = document.getElementById("world-file");
  hintsFoldEl = document.getElementById("lb-hints");
  tagsFoldEl = document.getElementById("lb-tags-fold");
  tagsMetaEl = document.getElementById("lb-tags-meta");
  worldFoldMq = window.matchMedia(
    "(hover: none), (pointer: coarse), (any-pointer: coarse), (max-width: 760px)",
  );
  const syncWorldFolds = (collapsed) => {
    if (hintsFoldEl) hintsFoldEl.open = !collapsed;
    if (tagsFoldEl) tagsFoldEl.open = !collapsed;
  };
  syncWorldFolds(worldFoldMq.matches);
  const onFoldMediaChange = (e) => syncWorldFolds(e.matches);
  if (worldFoldMq.addEventListener) worldFoldMq.addEventListener("change", onFoldMediaChange);
  else if (worldFoldMq.addListener) worldFoldMq.addListener(onFoldMediaChange);

  filterEl.addEventListener("input", () => {
    filterText = filterEl.value.trim();
    lastSig = "";
    renderChatish();
  });
  document.getElementById("btn-memory-inspect").addEventListener("click", openMemoryModal);
  document.getElementById("btn-lb-add").addEventListener("click", () => openEntryModal(null));
  document.getElementById("btn-ch-add").addEventListener("click", () => newCharCard(ctx.goView));
  document
    .getElementById("btn-user-add")
    .addEventListener("click", () => pickPlayerCharacter(ctx.goView));
  document.getElementById("btn-world-import").addEventListener("click", () => fileEl.click());
  document.getElementById("btn-world-export").addEventListener("click", () => exportWorld());
  fileEl.addEventListener("change", () => {
    const f = fileEl.files && fileEl.files[0];
    fileEl.value = "";
    if (!f) return;
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        if (/\.jsonl$/i.test(f.name)) {
          const res = await post("/api/chats/import_st", {
            filename: f.name,
            data: String(reader.result),
          });
          applyState(res);
          const n = (res.st_import && res.st_import.messages) || 0;
          toast(t("lb.st_imported", [n]), "ok");
          if (ctx.goView) ctx.goView("chat");
        } else if (/\.png$/i.test(f.name)) {
          await importPng(String(reader.result).split(",")[1]);
        } else {
          await importRaw(JSON.parse(String(reader.result)));
        }
      } catch (err) {
        toastError(err instanceof SyntaxError ? new Error(t("err.network")) : err);
      }
    };
    reader.onerror = () => toastError(new Error(t("err.network")));
    if (/\.png$/i.test(f.name)) reader.readAsDataURL(f);
    else reader.readAsText(f);
  });
  document
    .getElementById("btn-empty-lb-wizard")
    .addEventListener("click", () => (ctx.goView ? ctx.goView("wizard") : 0));
}

export function renderLorebook() {
  renderChatish();
}
