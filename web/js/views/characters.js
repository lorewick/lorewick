/* Lorewick — character card helpers for the merged world view.

Cards are the persona layer (SillyTavern V2 spec: name, description,
personality, scenario, first message, examples) and may carry their own lore
in the spec's `character_book`; the profile lorebook stays the world book —
the two never duplicate the same lore. This module owns the card building
blocks (list card, editor modal, create/import/export/delete); the merged
"world & characters" view (lorebook.js) renders them next to lorebook
entries and applies the shared search/tag/kind filters. */

import { get, post } from "../api.js";
import { t } from "../i18n.js";
import { state, setState, applyState } from "../store.js";
import {
  toast,
  toastError,
  formModal,
  confirmModal,
  el,
  download,
  compactActionBtn,
  bindTouchReveal,
} from "../ui.js";
import {
  avatarUrl,
  avatarBox,
  avatarInitials,
  pickAvatarFile,
  cropAvatarFile,
} from "../avatars.js";
import { iconEl } from "../icons.js";

const splitList = (s) =>
  String(s || "")
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);

/* ---------------------------------------------------------------- editor import */

function badCardFile() {
  const err = new Error("bad character card file");
  err.key = "err.import_bad_file";
  return err;
}

function pickCharacterFile() {
  return new Promise((resolve) => {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.accept = ".json,.png,application/json,image/png";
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

function readLocalFile(file, mode) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(badCardFile());
    if (mode === "dataurl") reader.readAsDataURL(file);
    else reader.readAsText(file);
  });
}

async function parseCharacterFile(file) {
  const png = /\.png$/i.test(String(file.name || "")) || file.type === "image/png";
  let payload;
  if (png) {
    const dataUrl = await readLocalFile(file, "dataurl");
    payload = { png: dataUrl.split(",")[1] || "" };
  } else {
    let raw;
    try {
      raw = JSON.parse((await readLocalFile(file, "text")).replace(/^\uFEFF/, ""));
    } catch (_) {
      throw badCardFile();
    }
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw badCardFile();
    payload = { card: raw };
  }
  const res = await post("/api/characters/parse", payload);
  if (!res || !res.card) throw badCardFile();
  return res.card;
}

function formFieldsFromCardData(data) {
  const d = data || {};
  return {
    name: d.name || "",
    tags: Array.isArray(d.tags) ? d.tags.join(", ") : String(d.tags || ""),
    description: d.description || "",
    personality: d.personality || "",
    scenario: d.scenario || "",
    first_mes: d.first_mes || "",
    mes_example: d.mes_example || "",
    creator_notes: d.creator_notes || "",
    system_prompt: d.system_prompt || "",
    creator: d.creator || "",
    version: d.character_version || "",
  };
}

/* ---------------------------------------------------------------- list card */

export function charCardEl(c, opts = {}) {
  const isPlayer = !!(opts && opts.isPlayer);
  const card = el("div", "card" + (isPlayer ? " is-player" : ""));

  const head = el("div", "card-head");
  head.appendChild(
    avatarBox(
      "card-avatar",
      avatarInitials(c.name, "?"),
      c.avatar ? avatarUrl(c) : null,
      c.name || "",
    ),
  );
  head.appendChild(el("h3", "card-title", c.name || "—"));
  head.appendChild(
    el(
      "span",
      "card-kind" + (isPlayer ? " player-badge" : ""),
      t(isPlayer ? "lb.role_player" : "ch.kind_badge"),
    ),
  );
  const keys = el("div", "card-keys");
  for (const tg of c.tags || []) keys.appendChild(el("span", "key", tg));
  head.appendChild(keys);

  const body = el("div", "card-body", c.description || "");
  const bits = [];
  if (c.updated) bits.push(new Date(c.updated * 1000).toLocaleString());
  if (c.book_entries) bits.push(c.book_entries + " lore");
  if (c.greetings) bits.push(c.greetings + " greetings");
  const meta = el("div", "card-meta", bits.join(" · "));

  const actions = el("div", "msg-tools card-actions");
  const edit = compactActionBtn("pencil", t("common.edit"), () => openCharEditor(c), false, "edit");
  const exp = compactActionBtn(
    "download",
    t("ch.export"),
    () => exportCharCard(c),
    false,
    "export",
  );
  const del = compactActionBtn(
    "trash",
    t("common.delete"),
    () => deleteCharCard(c),
    true,
    "delete",
  );
  actions.append(edit, exp, del);

  card.append(head, body, meta, actions);
  bindTouchReveal(card);
  return card;
}

/* ---------------------------------------------------------------- editor */

/* Builds the V2 field form for draft data `d`; resolves with the edited
   field map (merge-friendly for /api/characters/update) or null on cancel.
   opts.autoConfirmMs: the Save button counts down and saves itself when the
   user goes silent (the wizard's drafted-card confirmation uses this). */
export async function charEditorForm(title, d, opts) {
  let importedCard = null;
  const card = (opts && opts.card) || null;
  const hadAvatar = !!(card && card.avatar);
  let existingAvatarUrl = "";
  if (hadAvatar) {
    try {
      existingAvatarUrl = await avatarUrl(card);
    } catch (_) {
      existingAvatarUrl = "";
    }
  }
  let avatarMode = "keep"; // "keep" | "set" | "clear"
  let avatarData = "";

  const avatarField = document.createElement("div");
  avatarField.className = "char-avatar-editor";
  const avatarLabel = document.createElement("span");
  avatarLabel.className = "field-label";
  avatarLabel.textContent = t("ch.field_avatar");
  const avatarRow = document.createElement("div");
  avatarRow.className = "char-avatar-row";
  const pickAvatar = document.createElement("button");
  pickAvatar.type = "button";
  pickAvatar.className = "char-avatar-pick";
  const avatarPreview = document.createElement("span");
  avatarPreview.className = "avatar-box char-avatar-preview";
  pickAvatar.appendChild(avatarPreview);
  const avatarSide = document.createElement("div");
  avatarSide.className = "char-avatar-side";
  const removeAvatar = document.createElement("button");
  removeAvatar.type = "button";
  removeAvatar.className = "ghost danger char-avatar-remove";
  removeAvatar.replaceChildren(iconEl("x"), document.createTextNode(" " + t("ch.avatar_remove")));
  const avatarHint = document.createElement("div");
  avatarHint.className = "note char-avatar-hint";
  avatarHint.textContent = t("ch.avatar_editor_hint");
  avatarSide.append(removeAvatar, avatarHint);
  avatarRow.append(pickAvatar, avatarSide);
  avatarField.append(avatarLabel, avatarRow);

  const paintAvatar = () => {
    const hasImage =
      avatarMode === "set" ? !!avatarData : avatarMode === "keep" && !!existingAvatarUrl;
    const hasAvatar = avatarMode === "set" ? !!avatarData : avatarMode === "keep" && hadAvatar;
    if (hasImage) {
      const img = document.createElement("img");
      img.alt = "";
      img.src = avatarMode === "set" ? `data:image/png;base64,${avatarData}` : existingAvatarUrl;
      avatarPreview.replaceChildren(img);
    } else {
      avatarPreview.textContent = avatarInitials(d.name, "?");
    }
    removeAvatar.hidden = !hasAvatar;
    const label = t(hasAvatar ? "ch.avatar_change" : "ch.avatar_add");
    pickAvatar.title = label;
    pickAvatar.setAttribute("aria-label", label);
  };
  pickAvatar.addEventListener("click", async () => {
    const file = await pickAvatarFile();
    if (!file) return;
    try {
      const data = await cropAvatarFile(file);
      if (!data) return;
      avatarMode = "set";
      avatarData = data;
      paintAvatar();
    } catch (err) {
      toastError(err);
    }
  });
  removeAvatar.addEventListener("click", () => {
    avatarMode = "clear";
    avatarData = "";
    paintAvatar();
  });
  paintAvatar();

  const r = await formModal({
    title,
    wide: true,
    autoConfirmMs: (opts && opts.autoConfirmMs) || 0,
    // the server rejects a nameless card (400) — an invalid draft must never
    // auto-save itself away; the countdown restarts until the name is typed
    autoConfirmOk: (v) => String(v.name || "").trim() !== "",
    extraActions: [
      {
        id: "import-card",
        label: "⤓ " + t("ch.import_card"),
        onClick: async ({ setValues }) => {
          const file = await pickCharacterFile();
          if (!file) return;
          const cardData = await parseCharacterFile(file);
          importedCard = cardData;
          setValues(formFieldsFromCardData(cardData.data || {}));
          toast(t("ch.import_card_filled"), "ok");
        },
      },
    ],
    fields: [
      { name: "avatar", type: "custom", className: "char-avatar-field", node: avatarField },
      { name: "name", label: t("ch.field_name"), value: d.name || "" },
      {
        name: "tags",
        label: t("ch.field_tags"),
        value: (d.tags || []).join(", "),
        placeholder: t("ch.tags_ph"),
      },
      {
        name: "description",
        label: t("ch.field_description"),
        type: "textarea",
        rows: 6,
        value: d.description || "",
      },
      {
        name: "personality",
        label: t("ch.field_personality"),
        type: "textarea",
        rows: 3,
        value: d.personality || "",
      },
      {
        name: "scenario",
        label: t("ch.field_scenario"),
        type: "textarea",
        rows: 3,
        value: d.scenario || "",
      },
      {
        name: "first_mes",
        label: t("ch.field_first_mes"),
        type: "textarea",
        rows: 4,
        value: d.first_mes || "",
      },
      {
        name: "mes_example",
        label: t("ch.field_mes_example"),
        type: "textarea",
        rows: 4,
        value: d.mes_example || "",
      },
      {
        name: "creator_notes",
        label: t("ch.field_creator_notes"),
        type: "textarea",
        rows: 2,
        value: d.creator_notes || "",
      },
      {
        name: "system_prompt",
        label: t("ch.field_system_prompt"),
        type: "textarea",
        rows: 2,
        value: d.system_prompt || "",
      },
      { name: "creator", label: t("ch.field_creator"), value: d.creator || "" },
      { name: "version", label: t("ch.field_version"), value: d.character_version || "" },
    ],
  });
  if (!r) return null;
  const fields = {
    name: r.name,
    tags: splitList(r.tags),
    description: r.description,
    personality: r.personality,
    scenario: r.scenario,
    first_mes: r.first_mes,
    mes_example: r.mes_example,
    creator_notes: r.creator_notes,
    system_prompt: r.system_prompt,
    creator: r.creator,
    character_version: r.version,
  };
  let avatar = { action: "keep" };
  if (avatarMode === "set" && avatarData) avatar = { action: "set", data: avatarData };
  else if (avatarMode === "clear") avatar = { action: "clear" };
  const base = importedCard
    ? { ...importedCard, data: { ...(importedCard.data || {}), ...fields } }
    : null;
  return { fields, base, avatar };
}

export async function applyAvatarChange(cid, avatar) {
  if (!avatar || !cid) return null;
  if (avatar.action === "set" && avatar.data) {
    return await post("/api/characters/avatar/set", { id: cid, data: avatar.data });
  }
  if (avatar.action === "clear") {
    return await post("/api/characters/avatar/clear", { id: cid });
  }
  return null;
}

export async function openCharEditor(c) {
  let d = {};
  try {
    const full = await get(`/api/characters/export/${c.id}`);
    d = (full.card && full.card.data) || {};
  } catch (err) {
    toastError(err);
    return false;
  }
  const edit = await charEditorForm(t("ch.edit_title"), d, { card: c });
  if (!edit) return false;
  const fields = edit.base
    ? { ...edit.base.data, character_book: edit.base.data.character_book ?? null }
    : edit.fields;
  try {
    const res = await post("/api/characters/update", { id: c.id, fields });
    const avRes = await applyAvatarChange(c.id, edit.avatar);
    const latest = avRes && avRes.characters ? avRes : res;
    setState({
      characters: latest.characters || [],
      player_character:
        "player_character" in latest ? latest.player_character : state.player_character,
    });
    toast(t("ch.saved"), "ok");
    return true;
  } catch (err) {
    toastError(err);
    return false;
  }
}

async function createNewCharCard() {
  // the same full V2 form the editor uses — no "fill two fields now, the
  // rest later" trap: every field is available right at creation time
  const edit = await charEditorForm(t("ch.new_title"), {});
  if (!edit) return;
  try {
    const res = await post(
      "/api/characters/import",
      edit.base ? { card: edit.base } : { data: edit.fields },
    );
    const avRes = await applyAvatarChange(res.id, edit.avatar);
    const latest = avRes && avRes.characters ? avRes : res;
    setState({
      characters: latest.characters || [],
      player_character:
        "player_character" in latest ? latest.player_character : state.player_character,
      active_character: res.active_character || state.active_character,
      active_characters: res.active_characters || state.active_characters,
    });
    toast(t("ch.created"), "ok");
  } catch (err) {
    toastError(err);
  }
}

async function fetchLibrary() {
  try {
    const res = await get("/api/characters/library");
    return res.characters || [];
  } catch (_) {
    return [];
  }
}

/* Library cards offered by the "Characters" button. Each card carries
   hover actions (edit / duplicate / export / delete) that operate on the
   library card itself; actions return a fresh option list so the open modal
   repaints without closing. */
function buildPickerOptions(library) {
  const storyNames = new Set((state.characters || []).map((c) => c.name));
  const storyIds = new Set((state.characters || []).map((c) => c.id));
  const player = state.player_character;
  if (player) {
    if (player.name) storyNames.add(player.name);
    if (player.id) storyIds.add(player.id);
  }
  const existing = library.filter((c) => !storyIds.has(c.id) && !storyNames.has(c.name));
  return [
    {
      value: "__new__",
      icon: "sparkles",
      label: t("ch.new_title"),
      desc: t("ch.new_desc"),
      exclusive: true,
    },
    ...existing.map((c) => ({
      value: c.id,
      icon: "mask",
      label: c.name || "—",
      desc: c.tags && c.tags.length ? c.tags.join(", ") : c.description || "",
      actions: [
        {
          id: "edit",
          icon: "pencil",
          title: t("common.edit"),
          onClick: async () => {
            const saved = await openCharEditor(c);
            if (!saved) return null;
            return buildPickerOptions(await fetchLibrary());
          },
        },
        {
          id: "duplicate",
          icon: "copy",
          title: t("ch.duplicate"),
          onClick: async () => {
            try {
              const res = await post("/api/characters/duplicate", {
                id: c.id,
                name: t("ch.copy_name", [c.name || "—"]),
              });
              toast(t("ch.duplicated"), "ok");
              return buildPickerOptions(res.library || (await fetchLibrary()));
            } catch (err) {
              toastError(err);
              return null;
            }
          },
        },
        {
          id: "export",
          icon: "download",
          title: t("ch.export"),
          onClick: async () => {
            await exportCharCard(c);
            return null;
          },
        },
        {
          id: "delete",
          icon: "trash",
          title: t("common.delete"),
          danger: true,
          onClick: async () => {
            if (!(await confirmModal(t("ch.confirm_delete_library"), t("common.delete"))))
              return null;
            try {
              const res = await post("/api/characters/library/delete", { id: c.id });
              setState({
                characters: res.characters || [],
                player_character:
                  "player_character" in res ? res.player_character : state.player_character,
                active_character: res.active_character || "",
                active_characters: res.active_characters || [],
                scene: res.scene || state.scene,
              });
              toast(t("ch.deleted"), "ok");
              return buildPickerOptions(res.library || (await fetchLibrary()));
            } catch (err) {
              toastError(err);
              return null;
            }
          },
        },
      ],
    })),
  ];
}

async function offerCreateInWizard(goWizard) {
  const hint = el("div", "card-body", t("ch.no_characters_hint"));
  const r = await formModal({
    title: t("ch.no_characters_title"),
    fields: [{ name: "hint", type: "custom", node: hint }],
    submitLabel: t("chat.empty_wizard"),
    cancelLabel: t("common.cancel"),
  });
  if (r && typeof goWizard === "function") goWizard("wizard");
}

/* Single-choice picker for the player's own character in roleplay. Any
   known library card can be selected as the hero of the current story; the
   server removes it from the NPC roster and attaches it separately. */
export async function pickPlayerCharacter(goWizard) {
  const library = await fetchLibrary();
  if (!library.length) {
    await offerCreateInWizard(goWizard);
    return;
  }
  const current = (state.player_character && state.player_character.id) || "";
  const options = [
    {
      value: "__none__",
      icon: "ban",
      label: t("chat.char_none"),
      desc: t("chat.char_none_desc"),
    },
    ...library.map((c) => ({
      value: c.id,
      icon: "mask",
      label: c.name || "—",
      desc: c.tags && c.tags.length ? c.tags.join(", ") : c.description || "",
    })),
  ];
  const r = await formModal({
    title: t("ch.user_title"),
    submitLabel: t("ch.user_select"),
    fields: [
      {
        name: "char",
        type: "cards",
        value: current,
        options,
        searchable: true,
        searchPlaceholder: t("ch.search_ph"),
        emptyText: t("ch.no_matches"),
      },
    ],
    validate: (v) => (v.char ? "" : t("ch.select_required")),
    wide: true,
  });
  if (!r) return;
  try {
    const cid = r.char === "__none__" ? "" : r.char;
    const res = await post("/api/characters/player", { id: cid });
    applyState(res);
    const name = (res.player_character && res.player_character.name) || "";
    if (name) toast(t("ch.user_selected", [name]), "ok");
    else toast(t("chat.char_none"), "ok");
  } catch (err) {
    toastError(err);
  }
}

export async function newCharCard(goWizard) {
  // A new story starts with no characters. Adding one offers: take an
  // existing card from the global library (added to the story by id) or
  // create/import a new one.
  const library = await fetchLibrary();
  const options = buildPickerOptions(library);
  if (options.length <= 1) {
    await offerCreateInWizard(goWizard);
    return;
  }
  const r = await formModal({
    title: t("ch.add_title"),
    submitLabel: t("ch.add_selected"),
    fields: [
      {
        name: "choice",
        type: "cards",
        multiple: true,
        max: 10000,
        value: [],
        searchable: true,
        searchPlaceholder: t("ch.search_ph"),
        selectionLabel: (n) => t("ch.selected_n", [n]),
        emptyText: t("ch.no_matches"),
        options,
      },
    ],
    validate: (v) => (v.choice && v.choice.length ? "" : t("ch.select_required")),
    wide: true,
  });
  if (!r) return;
  const chosen = (r.choice || []).filter(Boolean);
  if (!chosen.length) return;
  if (chosen.includes("__new__")) {
    await createNewCharCard();
    return;
  }
  try {
    const res = await post("/api/characters/add_to_story", { ids: chosen });
    setState({
      characters: res.characters || [],
      player_character: "player_character" in res ? res.player_character : state.player_character,
      active_character: res.active_character || state.active_character,
      active_characters: res.active_characters || state.active_characters,
    });
    const added = (res.ids && res.ids.length) || chosen.length;
    toast(added === 1 ? t("ch.added") : t("ch.added_many", [added]), "ok");
  } catch (err) {
    toastError(err);
  }
}

export async function deleteCharCard(c) {
  const isPlayer = !!(
    state.mode === "roleplay" &&
    state.player_character &&
    state.player_character.id === c.id
  );
  if (!(await confirmModal(t(isPlayer ? "ch.confirm_clear_player" : "ch.confirm_remove")))) return;
  try {
    if (isPlayer) {
      applyState(await post("/api/characters/player", { id: "" }));
      toast(t("ch.player_cleared"), "ok");
      return;
    }
    const res = await post("/api/characters/delete", { id: c.id });
    setState({
      characters: res.characters || [],
      player_character: "player_character" in res ? res.player_character : state.player_character,
      active_character: res.active_character || "",
      active_characters: res.active_characters || [],
      scene: res.scene || state.scene,
    });
    toast(t("ch.removed"), "ok");
  } catch (err) {
    toastError(err);
  }
}

export async function exportCharCard(c) {
  try {
    const res = await get(`/api/characters/export/${c.id}`);
    const safe =
      String(c.name || "character")
        .replace(/[^\w\- ]+/g, "")
        .trim() || "character";
    download(safe + ".json", "application/json", JSON.stringify(res.card, null, 2));
  } catch (err) {
    toastError(err);
  }
}

/* ------------------------------------------------- world info import/export */

export async function exportWorld() {
  try {
    const res = await post("/api/worldinfo/export", {});
    download("worldinfo.json", "application/json", JSON.stringify(res.book, null, 2));
    toast(t("world.exported"), "ok");
  } catch (err) {
    toastError(err);
  }
}

/* PNG character cards (the format every catalog ships): the server pulls the
   JSON out of the tEXt "chara" chunk, so the client only forwards base64. */
export async function importPng(pngBase64) {
  const res = await post("/api/characters/import_png", { png: pngBase64 });
  setState({ characters: res.characters || [] });
  const name = (res.card && res.card.data && res.card.data.name) || "";
  toast(t("ch.imported_named").replace("{name}", name), "ok");
}

/* Import of a parsed JSON blob: a character card is recognized by spec/data,
   a world book by `entries`. One import button, no questions asked — the
   toast says what landed where. */
export async function importRaw(raw) {
  if (raw && typeof raw === "object" && (raw.spec || raw["spec_version"] || raw.data || raw.name)) {
    const res = await post("/api/characters/import", { card: raw });
    setState({ characters: res.characters || [] });
    const name = (raw.data && raw.data.name) || raw.name || "";
    toast(t("ch.imported_named").replace("{name}", name), "ok");
    return;
  }
  if (raw && typeof raw === "object" && raw.entries) {
    const res = await post("/api/worldinfo/import", { book: raw });
    toast(t("world.imported").replace("{n}", String(res.added || 0)), "ok");
    return;
  }
  throw new Error(t("err.network"));
}
