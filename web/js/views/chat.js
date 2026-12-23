/* Lorewick — chat view: transcript, composer, streaming generation and
   every history operation (edit / delete / regenerate / rewrite / commit /
   export / update lorebook / clear). */

import { post, stream } from "../api.js";
import { t } from "../i18n.js";
import {
  state,
  setState,
  applyState,
  refresh,
  historySignature,
  langEpoch,
  storyLanguage,
  playerName,
} from "../store.js";
import { renderMarkdown, renderPlain } from "../markdown.js";
import {
  toast,
  toastError,
  formModal,
  confirmModal,
  imageLightbox,
  download,
  copyText,
  el,
} from "../ui.js";
import { createQueue } from "../queue.js";
import { searchHistory } from "../search.js";
import { buildWhitelist, markSuspicious } from "../langcheck.js";
import { isSpeechSupported, speechLang, speechText, speakText, stopSpeech } from "../speech.js";
import { isDictationSupported, createDictation } from "../dictation.js";
import { pickPlayerCharacter } from "./characters.js";
import { avatarUrl, avatarBox, avatarInitials } from "../avatars.js";
import { attachmentUrl, MAX_ATTACHMENTS, prepareImageFile } from "../attachments.js";
import { hasIcon, iconEl, setIcon } from "../icons.js";

let ctx = {}; // {goView} — wired by main.js
let messagesEl, inputEl, sendBtn, stopBtn, emptyEl, btnBottom;
let attachBtn = null;
let attachInput = null;
let attachmentsEl = null;
let pendingImages = [];
let nextImageId = 1;
let queue = null; // Ctrl+Enter message queue (drains when idle)
let lastSig = "";
let streamCtrl = null; // AbortController while a stream is running
let activeSpeechBtn = null; // 🔊 button of the reply currently being read
let activeSpeechId = ""; // message id being read aloud (works without a visible button)
let openToolsMsg = null; // roleplay message whose touch toolbar is open
let chatHeadSpace = 82; // floating header height + gap (px)
let micBtn = null; // 🎤 dictation toggle in the composer
let dictation = null;
let dictationActive = false;

let tempNodes = []; // optimistic bubbles (user + streaming reply)
let flushTimer = null;
let elapsedTimer = 0; // interval ticking the generation-time chip
let transcriptLang = "en"; // story language used by the suspicious-word highlighter
let transcriptWhitelist = new Set();
let stopping = false; // Stop pressed: waiting for the server's stopped frame
let stopFallbackTimer = 0; // local safety net if the stream never settles
let stopRetryTimer = 0; // retry /api/stop when it arrived before the token
let lorebookUpdating = false; // "Update lorebook" request is waiting for the model
let checkSeq = 0; // race token: only the newest /api/history/check owns the busy flag
let autoScroll = true; // follow the bottom while replies/messages grow
let lastScrollTop = 0; // previous scroll position (detect user scrolling up)
const CHAT_HEAD_HIDE_DELAY = 500;
let chatHeadEl = null;
let chatHeadActions = null;
let chatHeadToggle = null;
let chatHeadHideTimer = 0;
let actionMenu = null; // open message-toolbar popover (check/auto mode)
let actionMenuCleanup = null;

/* ---------------------------------------------------------------- helpers */

const nearBottom = () =>
  messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 90;

function stickToBottom() {
  if (!messagesEl) return;
  // Instant (not CSS smooth) follow: the viewport must never lag behind or
  // fight a user who is scrolling away during a stream.
  messagesEl.scrollTo({ top: messagesEl.scrollHeight, behavior: "instant" });
  lastScrollTop = messagesEl.scrollTop;
}

/* Pin a node to the TOP edge of the transcript viewport. After a generation
   the newest turn is pinned here instead of auto-scrolling down, so the user
   always sees their own request and the beginning of the reply — even for
   very long answers. */
function fitSideNames(root) {
  if (!root) return;
  for (const node of root.querySelectorAll(".msg-side .who")) {
    node.style.fontSize = "";
    node.classList.remove("who-tight");
    const max = node.clientWidth;
    if (!max) continue;
    const base = parseFloat(getComputedStyle(node).fontSize) || 12;
    let size = base;
    let guard = 0;
    while (node.scrollWidth > max + 0.5 && size > 5.5 && guard < 30) {
      size -= 0.5;
      node.style.fontSize = size + "px";
      guard += 1;
    }
    if (node.scrollWidth > max + 0.5) node.classList.add("who-tight");
  }
}

function syncComposerSpace() {
  const dock = document.getElementById("composer-dock");
  if (!dock) return;
  const h = Math.ceil(dock.getBoundingClientRect().height);
  if (h > 0) {
    document.documentElement.style.setProperty(
      "--chat-composer-space",
      Math.max(152, h + 24) + "px",
    );
    document.documentElement.style.setProperty("--chat-dock-h", h + "px");
    if (autoScroll && messagesEl) stickToBottom();
  }
}

function syncChatHeadSpace() {
  const view = document.getElementById("view-chat");
  const head = view?.querySelector(".view-head");
  if (!view || !head || !view.classList.contains("active")) return;
  const h = Math.round(head.getBoundingClientRect().height);
  if (h > 0) {
    chatHeadSpace = h + 14;
    document.documentElement.style.setProperty("--chat-head-space", chatHeadSpace + "px");
  }
}

/* The floating chat action field folds to its toggle; hover (desktop, with a
   500ms leave delay), tap/focus, or the toggle itself opens it, while chat
   scrolling folds it away so it never sits over the prose. */
function setChatHeadCollapsed(collapsed) {
  if (!chatHeadEl) return;
  clearTimeout(chatHeadHideTimer);
  chatHeadHideTimer = 0;
  chatHeadEl.classList.toggle("head-collapsed", collapsed);
  if (chatHeadToggle) chatHeadToggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
}

function revealChatHead() {
  if (!chatHeadEl) return;
  setChatHeadCollapsed(false);
}

function collapseChatHead() {
  if (!chatHeadEl || chatHeadEl.classList.contains("head-collapsed")) return;
  setChatHeadCollapsed(true);
}

function scheduleChatHeadCollapse(force = false) {
  if (!chatHeadEl) return;
  clearTimeout(chatHeadHideTimer);
  chatHeadHideTimer = setTimeout(() => {
    chatHeadHideTimer = 0;
    if (!chatHeadEl) return;
    if (
      !force &&
      chatHeadActions &&
      (chatHeadActions.contains(document.activeElement) || chatHeadActions.matches(":hover"))
    ) {
      return;
    }
    setChatHeadCollapsed(true);
  }, CHAT_HEAD_HIDE_DELAY);
}

function initChatHead() {
  chatHeadEl = document.querySelector("#view-chat .view-head");
  chatHeadActions = document.getElementById("chat-head-actions");
  chatHeadToggle = document.getElementById("btn-chat-head");
  if (!chatHeadEl || !chatHeadActions || !chatHeadToggle) return;
  setChatHeadCollapsed(true);
  chatHeadToggle.addEventListener("click", (e) => {
    e.stopPropagation();
    if (chatHeadEl.classList.contains("head-collapsed")) revealChatHead();
    else collapseChatHead();
  });
  const hoverPointer = (e) =>
    e.pointerType === "mouse" && window.matchMedia("(hover: hover) and (pointer: fine)").matches;
  chatHeadActions.addEventListener("pointerenter", (e) => {
    if (hoverPointer(e)) revealChatHead();
  });
  chatHeadActions.addEventListener("pointerleave", (e) => {
    if (hoverPointer(e)) scheduleChatHeadCollapse();
  });
  chatHeadActions.addEventListener("focusout", (e) => {
    if (!chatHeadActions.contains(e.relatedTarget)) scheduleChatHeadCollapse();
  });
  chatHeadActions.addEventListener("click", (e) => {
    if (e.target.closest("button, input, a, select")) return;
    if (chatHeadEl.classList.contains("head-collapsed")) revealChatHead();
    else scheduleChatHeadCollapse(true);
  });
  document.addEventListener(
    "pointerdown",
    (e) => {
      if (!chatHeadEl || chatHeadEl.classList.contains("head-collapsed")) return;
      if (e.pointerType === "mouse") return;
      if (!chatHeadEl.contains(e.target)) scheduleChatHeadCollapse(true);
    },
    true,
  );
}

function pinTop(node) {
  if (!node || !node.isConnected) return;
  const y =
    node.getBoundingClientRect().top -
    messagesEl.getBoundingClientRect().top +
    messagesEl.scrollTop;
  messagesEl.scrollTo({
    top: Math.max(0, y - chatHeadSpace),
    behavior: "instant",
  });
}

/* ---------------------------------------------------------------- search */

function focusMessage(id, index) {
  let node = null;
  for (const n of messagesEl.querySelectorAll("[data-id]")) {
    if (n.dataset.id === String(id)) {
      node = n;
      break;
    }
  }
  if (!node && Number.isInteger(index)) {
    const msgs = state.history;
    const target = msgs[index];
    if (target && target.id) {
      for (const n of messagesEl.querySelectorAll("[data-id]")) {
        if (n.dataset.id === target.id) {
          node = n;
          break;
        }
      }
    }
  }
  if (!node) {
    toast(t("search.not_found"));
    return;
  }
  node.scrollIntoView({ block: "center", behavior: "smooth" });
  node.classList.add("search-hit");
  setTimeout(() => node.classList.remove("search-hit"), 1800);
}

function openSearch() {
  if (document.querySelector(".search-modal")) return;
  const backdrop = el("div", "modal-backdrop");
  const modal = el("div", "modal search-modal");
  modal.setAttribute("role", "dialog");
  modal.setAttribute("aria-modal", "true");
  modal.setAttribute("aria-labelledby", "search-modal-title");
  const head = el("div", "modal-head");
  const title = el("span", "", t("search.title"));
  title.id = "search-modal-title";
  const closeBtn = el("button", "icon-btn");
  closeBtn.appendChild(iconEl("x"));
  closeBtn.type = "button";
  closeBtn.title = t("common.close");
  closeBtn.setAttribute("aria-label", t("common.close"));
  head.append(title, closeBtn);
  const body = el("div", "modal-body search-body");
  const input = el("input", "search-input");
  input.type = "search";
  input.placeholder = t("search.ph");
  input.setAttribute("aria-label", t("search.ph"));
  input.autocomplete = "off";
  const hint = el("div", "note search-hint", t("search.hint"));
  const meta = el("div", "search-meta");
  const list = el("div", "search-results");
  list.setAttribute("role", "list");
  body.append(input, hint, meta, list);
  modal.append(head, body);
  backdrop.appendChild(modal);

  const close = () => {
    backdrop.remove();
    document.removeEventListener("keydown", onKey, true);
    if (!document.querySelector(".modal-backdrop")) {
      document.body.classList.remove("modal-open");
    }
  };
  const render = () => {
    const q = input.value;
    list.textContent = "";
    if (!q.trim()) {
      meta.textContent = "";
      return;
    }
    const results = searchHistory(state.history, q, 50);
    meta.textContent = results.length ? t("search.results", [results.length]) : "";
    if (!results.length) {
      list.appendChild(el("div", "empty-hint", t("search.empty")));
      return;
    }
    for (const r of results) {
      const item = el("button", "search-result");
      item.type = "button";
      item.setAttribute("role", "listitem");
      const rp = state.mode === "roleplay";
      const roleLabel = r.role === "user" ? t("chat.you") : rp ? t("chat.gm") : t("chat.model");
      item.append(el("span", "search-role", roleLabel), el("span", "search-snippet", r.snippet));
      item.addEventListener("click", () => {
        close();
        focusMessage(r.id, r.index);
      });
      list.appendChild(item);
    }
  };
  const onKey = (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      close();
    }
  };
  input.addEventListener("input", render);
  closeBtn.addEventListener("click", close);
  backdrop.addEventListener("mousedown", (e) => {
    if (e.target === backdrop) close();
  });
  document.addEventListener("keydown", onKey, true);
  document.getElementById("modal-root").appendChild(backdrop);
  document.body.classList.add("modal-open");
  input.focus();
  render();
}

/* Floating "to the last message" button — visible while scrolled up. */
function updateBottomBtn() {
  if (btnBottom) btnBottom.classList.toggle("hidden", nearBottom());
}

/* The bottom button is also the auto-scroll control: scrolling up pauses
   following, clicking it jumps to the newest message and resumes following
   live reply growth. */
function onMessagesScroll() {
  scheduleChatHeadCollapse(true);
  const top = messagesEl.scrollTop;
  if (top < lastScrollTop - 1) {
    // Upward movement is always the user leaving the live edge — keep their
    // reading position until they return to the bottom or press ↓.
    autoScroll = false;
  } else if (nearBottom() && top > lastScrollTop + 1) {
    autoScroll = true;
  }
  lastScrollTop = top;
  updateBottomBtn();
}

function fmtTime(ts) {
  if (!ts) return "";
  try {
    return new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch (_) {
    return "";
  }
}

function currentHeroSnapshot() {
  const hero = state.mode === "roleplay" ? state.player_character : null;
  return {
    id: String((hero && hero.id) || ""),
    name: String((hero && hero.name) || ""),
    avatar: !!(hero && hero.avatar),
    avatar_ver: String((hero && hero.avatar_ver) || ""),
  };
}

/* The hero snapshot stored on a message wins over the currently selected
   hero; legacy messages without one fall back to the active player card. */
function heroForMessage(m) {
  if (m && typeof m === "object" && Object.prototype.hasOwnProperty.call(m, "hero")) {
    const h = m.hero && typeof m.hero === "object" ? m.hero : {};
    return {
      id: String(h.id || ""),
      name: String(h.name || "").trim(),
      avatar: !!h.avatar,
      avatar_ver: String(h.avatar_ver || ""),
    };
  }
  return state.mode === "roleplay" ? state.player_character || null : null;
}

function messageHeroName(m, fallback = "") {
  if (m && typeof m === "object" && Object.prototype.hasOwnProperty.call(m, "hero")) {
    const h = m.hero && typeof m.hero === "object" ? m.hero : {};
    return String(h.name || "").trim() || fallback;
  }
  if (state.mode === "roleplay") return playerName() || fallback;
  return fallback;
}

function userDisplayName(m) {
  if (state.mode !== "roleplay") return t("chat.you");
  if (m && typeof m === "object" && Object.prototype.hasOwnProperty.call(m, "hero")) {
    return messageHeroName(m) || t("chat.you");
  }
  return playerName() || t("chat.you");
}

function charactersForMessage(m) {
  const ids =
    m && Array.isArray(m.character_ids) && m.character_ids.length
      ? m.character_ids
      : m && m.character_id
        ? [m.character_id]
        : activeCastIds();
  const out = [];
  for (const id of ids) {
    const c = (state.characters || []).find((x) => x.id === id);
    if (c) out.push(c);
  }
  return out;
}

function avatarButton(className, fallback, urlPromise, name) {
  const label = name || t("chat.you");
  const btn = el("button", "msg-avatar-btn");
  btn.type = "button";
  btn.title = t("chat.avatar_open", [label]);
  btn.setAttribute("aria-label", t("chat.avatar_open", [label]));
  btn.appendChild(avatarBox(className, fallback, urlPromise, label));
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    Promise.resolve(urlPromise || "")
      .then((url) => {
        imageLightbox({
          title: label,
          fallback,
          src: url || "",
          anchor: btn,
        });
      })
      .catch(() => {
        imageLightbox({ title: label, fallback, src: "", anchor: btn });
      });
  });
  return btn;
}

function charAvatarButton(c) {
  return avatarButton(
    "msg-avatar",
    avatarInitials(c.name, "?"),
    c.avatar ? avatarUrl(c) : null,
    c.name || "",
  );
}

/* Roleplay side rail: one full-size clickable avatar per speaker, with the
   speaker's name below it. Multi-character legacy replies list every speaker
   at the same size as the user's avatar (never a tiny unnamed stack). The
   user's rail sits on the right via .msg.user .msg-row row-reverse. */
function roleplaySideEl(people) {
  const side = el("div", "msg-side");
  for (const person of people) {
    const holder = el("div", "msg-side-person");
    holder.appendChild(person.avatar);
    holder.appendChild(el("div", "who", person.name));
    side.appendChild(holder);
  }
  // kept as the streaming elapsed-time slot; hidden when empty
  side.appendChild(el("div", "msg-meta"));
  return side;
}

function storyRolePerson(isUser) {
  const name = isUser ? t("chat.you") : t("chat.model");
  return {
    name,
    avatar: avatarBox("msg-avatar", avatarInitials(name, isUser ? "?" : "L"), null, name),
  };
}

function messageAvatarEntries(isUser, m) {
  if (state.mode !== "roleplay") return [storyRolePerson(isUser)];
  if (isUser) {
    const hero = heroForMessage(m);
    const name = (hero && hero.name) || t("chat.you");
    return [
      {
        name: userDisplayName(m),
        avatar: avatarButton(
          "msg-avatar",
          avatarInitials(hero && hero.name ? hero.name : "", "?"),
          hero && hero.id && hero.avatar ? avatarUrl(hero) : null,
          name,
        ),
      },
    ];
  }
  const chars = charactersForMessage(m);
  if (!chars.length) {
    return [
      {
        name: t("chat.gm"),
        avatar: avatarButton("msg-avatar", "GM", null, t("chat.gm")),
      },
    ];
  }
  return chars.map((c) => ({
    name: c.name || t("chat.gm"),
    avatar: charAvatarButton(c),
  }));
}

function editAttribution(m) {
  if (m.edited) {
    const by = m.edited_by || (m.robot ? "model" : "user");
    if (by === "model") return t("chat.edited_by_model");
    const name = m.edited_name || messageHeroName(m) || t("chat.you");
    return t("chat.edited_by_user", [name]);
  }
  if (m.lang_original) return t("chat.fixed_by_model");
  return "";
}
function isTouchUi() {
  try {
    return window.matchMedia("(hover: none), (pointer: coarse), (any-pointer: coarse)").matches;
  } catch (_) {
    return false;
  }
}

function closeTouchTools() {
  if (!openToolsMsg) return;
  openToolsMsg.classList.remove("tools-open");
  openToolsMsg = null;
}

/* Touch: a tap anywhere on the message toggles the in-bubble toolbar; a
   second tap (or a tap elsewhere) hides it. Buttons stop propagation. */
function bindMessageTap(wrap) {
  wrap.addEventListener("click", (e) => {
    if (!isTouchUi()) return;
    if (e.target.closest("button, a, input, textarea, select, label")) return;
    if (openToolsMsg === wrap) {
      closeTouchTools();
      return;
    }
    closeTouchTools();
    wrap.classList.add("tools-open");
    openToolsMsg = wrap;
  });
}

function speechActive(m) {
  return !!(m && m.id && activeSpeechId === String(m.id));
}

/* One list of actions feeds the in-bubble toolbar on desktop and the same
   toolbar revealed by a tap on touch screens. */
function messageActions(m, isUser) {
  const actions = [
    { id: "edit", icon: "pencil", label: t("common.edit"), run: () => editMessage(m) },
    { id: "copy", icon: "copy", label: t("common.copy"), run: () => copyMessage(m) },
    {
      id: "check",
      icon: "Aa",
      label: t("chat.check_lang"),
      run: (btn) => openCheckMenu(btn, m),
    },
  ];
  if (m.lang_original) {
    actions.push({
      id: "undo",
      icon: "undo",
      label: t("chat.undo_fix"),
      run: () => undoLanguageFix(m.id),
    });
  }
  if (!isUser) {
    if (isSpeechSupported()) {
      const speaking = speechActive(m);
      actions.push({
        id: "speak",
        icon: speaking ? "stop" : "volume",
        label: speaking ? t("speech.stop") : t("speech.read"),
        run: (btn) => toggleSpeech(m, btn || null),
      });
    }
    actions.push({
      id: "regen",
      icon: "refresh",
      label: t("chat.regen_at"),
      run: () => startStream("regenerate_at", { id: m.id }),
    });
    actions.push({
      id: "rewrite",
      icon: "feather",
      label: t("chat.rewrite"),
      run: () => rewriteMessage(m),
    });
  }
  actions.push({
    id: "delete",
    icon: "trash",
    label: t("common.delete"),
    run: () => deleteMessage(m),
    danger: true,
  });
  return actions;
}

function messageToolsEl(m, isUser, withInfo = false) {
  const tools = el("div", "msg-tools");
  if (withInfo) {
    const info = el("div", "msg-tools-info");
    const ts = fmtTime(m.ts);
    if (ts) info.appendChild(el("span", "msg-tools-time", ts));
    const changedBy = editAttribution(m);
    if (changedBy) info.appendChild(el("span", "msg-tools-edit", changedBy));
    if (info.childNodes.length) tools.appendChild(info);
  }
  for (const act of messageActions(m, isUser)) {
    let btn = null;
    btn = toolBtn(act.icon, act.label, () => act.run(btn), act.danger, act.id);
    if (act.id === "check") {
      btn.setAttribute("aria-haspopup", "menu");
      if (state.config && state.config.auto_lang_check) {
        btn.classList.add("auto-on");
        btn.title = act.label + " · " + t("chat.auto_check_on");
      }
    }
    tools.appendChild(btn);
  }
  return tools;
}

function continueRowEl(m) {
  const row = el("div", "continue-row");
  row.appendChild(el("span", "continue-note", t("chat.truncated")));
  const btn = el("button", "continue-btn", t("chat.continue"));
  btn.type = "button";
  btn.disabled = state.busy;
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    startStream("continue", { id: m.id });
  });
  row.appendChild(btn);
  return row;
}

/* Segments are authoritative only while the current variant is the newest
   one; after switching to an older variant (which stored plain text), fall
   back to rendering message.content. Edits/continuations clear segments. */
function messageSegments(m) {
  if (!m || !Array.isArray(m.segments) || !m.segments.length) return null;
  if (Array.isArray(m.variants) && m.variants.length > 1) {
    const vi = Number.isInteger(m.variant_index) ? m.variant_index : 0;
    if (vi !== m.variants.length - 1) return null;
  }
  const segs = m.segments.filter((s) => s && typeof s === "object" && String(s.text || "").trim());
  return segs.length ? segs : null;
}

function speakerCard(seg) {
  const list = state.characters || [];
  if (seg.speaker_id) {
    const byId = list.find((c) => c.id === seg.speaker_id);
    if (byId) return byId;
  }
  const name = String(seg.name || "").trim();
  return name ? list.find((c) => c.name === name) || null : null;
}

/* Visual-only: dialogue paragraphs that start with an em/en dash get a
   hanging indent in the roleplay «Scenario» layout, so wrapped lines align
   under the spoken text rather than under the dash. */
function markDialogueLines(root) {
  if (!root) return;
  for (const p of root.querySelectorAll("p")) {
    const first = p.firstChild;
    if (first && first.nodeType === 3 && /^\s*[—–]/.test(first.textContent || "")) {
      p.classList.add("speech");
    }
  }
}

/* Part 3: segmented actor reply — one row per speaker/narration with its own
   avatar and name; message tools and variants sit on the last segment. */
function segmentedMsgEl(m, segments) {
  const wrap = el("div", "msg assistant segmented");
  if (m.id) wrap.dataset.id = m.id;
  const history = state.history || [];
  const isLast = history.length && history[history.length - 1].id === m.id;
  const tools = messageToolsEl(m, false, true);
  const nav = variantNav(m);
  segments.forEach((seg, idx) => {
    const isSpeaker = seg.kind === "speaker";
    const isDirector = seg.kind === "director";
    if (isDirector) {
      const row = el("div", "msg-row segment-row director");
      const bubble = el("div", "bubble");
      bubble.appendChild(el("div", "director-label", t("chat.director")));
      const content = el("div", "md");
      // renderMarkdown is escape-first: only fixed tags are emitted.
      // eslint-disable-next-line no-unsanitized/property
      content.innerHTML = renderMarkdown(String(seg.text || ""));
      markDialogueLines(content);
      markSuspicious(content, transcriptLang, transcriptWhitelist);
      bubble.appendChild(content);
      if (idx === segments.length - 1) bubble.appendChild(tools);
      row.appendChild(bubble);
      wrap.appendChild(row);
      return;
    }
    const card = isSpeaker ? speakerCard(seg) : null;
    const who = isSpeaker
      ? card && card.name
        ? card.name
        : String(seg.name || "").trim() || "—"
      : t("chat.gm");
    const avatar = isSpeaker
      ? card
        ? charAvatarButton(card)
        : avatarButton("msg-avatar", avatarInitials(seg.name || who, "?"), null, who)
      : avatarButton("msg-avatar", "GM", null, t("chat.gm"));
    const row = el("div", "msg-row segment-row" + (isSpeaker ? "" : " narration"));
    const bubble = el("div", "bubble");
    const content = el("div", "md");
    // renderMarkdown is escape-first: only fixed tags are emitted.
    // eslint-disable-next-line no-unsanitized/property
    content.innerHTML = renderMarkdown(String(seg.text || ""));
    markDialogueLines(content);
    markSuspicious(content, transcriptLang, transcriptWhitelist);
    bubble.append(roleplaySideEl([{ name: who, avatar }]), content);
    if (idx === segments.length - 1) bubble.appendChild(tools);
    row.appendChild(bubble);
    wrap.appendChild(row);
  });
  // Turn-level extras stay below all speaker rows; the action toolbar itself
  // overlays the last bubble at its bottom-right corner.
  const footer = el("div", "msg-footer");
  if (m.truncated && isLast) footer.appendChild(continueRowEl(m));
  if (nav) {
    const footerRow = el("div", "msg-footer-row");
    footerRow.appendChild(nav);
    footer.appendChild(footerRow);
  }
  if (footer.childNodes.length) wrap.appendChild(footer);
  bindMessageTap(wrap);
  return wrap;
}
/* Story mode: the user's direction is a dim, collapsed single-line header
   attached to the reply below it. Clicking the line expands the full text;
   the tool buttons stay available without triggering the toggle. There is
   deliberately no role name, medallion or vertical rail in this mode. */
function storyUserLine(m, expanded = false) {
  const line = el("div", "story-line" + (expanded ? " expanded" : ""));
  if (m.id) line.dataset.id = m.id;
  const toggle = el("button", "story-toggle");
  toggle.type = "button";
  toggle.setAttribute("aria-expanded", expanded ? "true" : "false");
  const mark = el("span", "story-mark", expanded ? "▾" : "▸");
  const raw = String(m.content || "");
  const label = raw || (Array.isArray(m.images) && m.images.length ? t("chat.image_attached") : "");
  const text = el("span", "story-text", label);
  markSuspicious(text, transcriptLang, transcriptWhitelist);
  toggle.append(mark, text);
  toggle.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = !line.classList.contains("expanded");
    line.classList.toggle("expanded", open);
    mark.textContent = open ? "▾" : "▸";
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  });
  line.appendChild(toggle);
  const tools = messageToolsEl(m, true, true);
  if (m.lang_original) {
    const badge = el("span", "lang-fix-badge", t("chat.fixed_badge"));
    badge.title = t("chat.fixed_badge_hint");
    tools.querySelector(".msg-tools-info")?.appendChild(badge);
  }
  line.appendChild(tools);
  const imagesEl = msgImagesEl(m.images);
  if (imagesEl) {
    if (!raw.trim()) imagesEl.classList.add("only");
    line.appendChild(imagesEl);
  }
  return line;
}

/* One transcript bubble for the roleplay «Scenario» layout and story replies.
   Roleplay adds the floating avatar rail and the right-side user card; story
   replies are borderless prose under the collapsed user header, with no role
   labels or vertical rail. */
function msgEl(m) {
  const rp = state.mode === "roleplay";
  const isUser = m.role === "user";
  if (!rp && isUser) return storyUserLine(m, false);
  if (rp && !isUser) {
    const segments = messageSegments(m);
    if (segments) return segmentedMsgEl(m, segments);
  }

  const wrap = el("div", "msg " + (isUser ? "user" : "assistant"));
  if (m.id) wrap.dataset.id = m.id;

  const bubble = el("div", "bubble");
  const content = el("div", isUser ? "plain" : "md");
  // renderPlain/renderMarkdown are escape-first: only fixed tags are emitted.
  // eslint-disable-next-line no-unsanitized/property
  content.innerHTML = isUser ? renderPlain(m.content) : renderMarkdown(m.content);
  const imagesEl = isUser ? msgImagesEl(m.images) : null;
  if (imagesEl && !String(m.content || "").trim()) imagesEl.classList.add("only");
  if (rp && !isUser) markDialogueLines(content);
  markSuspicious(content, transcriptLang, transcriptWhitelist);
  const history = state.history || [];
  const isLast = history.length && history[history.length - 1].id === m.id;
  const nav = !isUser ? variantNav(m) : null;
  const row = el("div", "msg-row");

  if (rp) {
    // Roleplay «Scenario»: a header medallion + name inside the turn,
    // borderless NPC prose and a compact right-side player card.
    const side = roleplaySideEl(messageAvatarEntries(isUser, m));
    if (m.lang_original) {
      const badge = el("span", "lang-fix-badge", t("chat.fixed_badge"));
      badge.title = t("chat.fixed_badge_hint");
      side.querySelector(".msg-meta")?.appendChild(badge);
    }
    bubble.appendChild(side);
    if (imagesEl) bubble.appendChild(imagesEl);
    bubble.appendChild(content);
    bubble.appendChild(messageToolsEl(m, isUser, true));
    row.appendChild(bubble);
    wrap.appendChild(row);
  } else {
    // Story reply: just prose under the collapsed user header; no role
    // label, no medallion and no vertical rail.
    bubble.appendChild(content);
    bubble.appendChild(messageToolsEl(m, isUser, true));
    row.appendChild(bubble);
    wrap.appendChild(row);
  }
  const footer = el("div", "msg-footer");
  if (!isUser && m.truncated && isLast) footer.appendChild(continueRowEl(m));
  if (nav) footer.appendChild(nav);
  if (footer.childNodes.length) wrap.appendChild(footer);
  bindMessageTap(wrap);
  return wrap;
}
/* Compact ‹ 2 / 3 › switcher for assistant answer variants. */
function variantNav(m) {
  const variants = Array.isArray(m.variants) ? m.variants : [];
  if (variants.length < 2) return null;
  let idx = Number.isInteger(m.variant_index) ? m.variant_index : 0;
  idx = Math.max(0, Math.min(idx, variants.length - 1));
  const nav = el("div", "variant-nav");
  const prev = el("button", "variant-btn", "‹");
  prev.type = "button";
  prev.title = t("chat.variant_prev");
  prev.setAttribute("aria-label", t("chat.variant_prev"));
  prev.disabled = state.busy || idx <= 0;
  if (idx <= 0) prev.dataset.edge = "1";
  prev.addEventListener("click", (e) => {
    e.stopPropagation();
    switchVariant(m, idx - 1);
  });
  const pos = el("span", "variant-pos", t("chat.variant_pos", [idx + 1, variants.length]));
  const next = el("button", "variant-btn", "›");
  next.type = "button";
  next.title = t("chat.variant_next");
  next.setAttribute("aria-label", t("chat.variant_next"));
  next.disabled = state.busy || idx >= variants.length - 1;
  if (idx >= variants.length - 1) next.dataset.edge = "1";
  next.addEventListener("click", (e) => {
    e.stopPropagation();
    switchVariant(m, idx + 1);
  });
  nav.append(prev, pos, next);
  return nav;
}

async function switchVariant(m, index) {
  if (state.busy) return;
  try {
    await post("/api/history/variant", { id: m.id, index });
    lastSig = "";
    await refresh();
  } catch (e) {
    toastError(e);
  }
}

/* Collapsible "Earlier in the story" card: the automatic recap of old events.
   No editing or settings — just a calm note before the transcript. */
function recapEl(recap) {
  const card = el("details", "recap-card");
  const summary = el("summary", "recap-summary");
  summary.title = t("chat.recap_hint");
  summary.append(
    el("span", "recap-title", t("chat.recap_title")),
    el("span", "recap-preview", recap.text),
  );
  const body = el("div", "recap-body", recap.text);
  card.append(summary, body);
  return card;
}

function resetSpeechUi() {
  if (activeSpeechBtn) {
    activeSpeechBtn.classList.remove("speaking");
    setIcon(activeSpeechBtn, "volume");
    activeSpeechBtn.title = t("speech.read");
    activeSpeechBtn.setAttribute("aria-label", t("speech.read"));
  }
  activeSpeechBtn = null;
  activeSpeechId = "";
}

function toggleSpeech(m, btn) {
  const id = String((m && m.id) || "");
  const isActive = (btn && activeSpeechBtn === btn) || (id && activeSpeechId === id);
  if (isActive) {
    stopSpeech();
    resetSpeechUi();
    return;
  }
  const cfg = state.config || {};
  const ok = speakText(speechText(m.content), speechLang(cfg), {
    preferredVoice: cfg.tts_voice || "",
    onEnd: () => {
      if (!id || activeSpeechId === id) resetSpeechUi();
    },
  });
  if (!ok) return;
  activeSpeechBtn = btn || null;
  activeSpeechId = id;
  if (btn) {
    btn.classList.add("speaking");
    setIcon(btn, "stop");
    btn.title = t("speech.stop");
    btn.setAttribute("aria-label", t("speech.stop"));
  }
}

function toolBtn(icon, title, fn, danger, action) {
  const b = el("button", danger ? "danger" : "");
  if (hasIcon(icon)) b.appendChild(iconEl(icon));
  else b.textContent = icon;
  b.type = "button";
  if (action) b.dataset.action = action;
  b.title = title;
  b.setAttribute("aria-label", title); // P1-15: emoji content is not a name
  b.addEventListener("click", (e) => {
    e.stopPropagation();
    // run first so a popover/menu can measure the still-visible button rect
    if (typeof fn === "function") fn();
    if (isTouchUi()) closeTouchTools();
  });
  return b;
}

function closeActionMenu() {
  if (actionMenu) {
    actionMenu.remove();
    actionMenu = null;
  }
  if (actionMenuCleanup) {
    actionMenuCleanup();
    actionMenuCleanup = null;
  }
}

/* A touch-friendly popover for the spelling button: manual check of this
   message or toggle auto mode for all new replies. */
function openCheckMenu(anchor, m) {
  if (!anchor || !anchor.isConnected) return;
  closeActionMenu();
  const auto = !!(state.config && state.config.auto_lang_check);
  const menu = el("div", "action-menu");
  menu.setAttribute("role", "menu");
  menu.setAttribute("aria-label", t("chat.check_lang"));
  const addItem = (id, label, fn, checked = false) => {
    const b = el(
      "button",
      "action-menu-item" + (checked ? " checked" : ""),
      (checked ? "✓ " : "") + label,
    );
    b.type = "button";
    b.dataset.action = id;
    b.setAttribute("role", "menuitem");
    b.addEventListener("click", async (e) => {
      e.stopPropagation();
      closeActionMenu();
      await fn();
    });
    menu.appendChild(b);
  };
  addItem("check-now", t("chat.check_now"), () => checkMessage(m));
  addItem(
    "auto-toggle",
    auto ? t("chat.auto_check_on") : t("chat.auto_check_off"),
    async () => {
      try {
        const res = await post("/api/config", { auto_lang_check: !auto });
        applyState(res);
        toast(t(!auto ? "chat.auto_check_enabled" : "chat.auto_check_disabled"), "ok");
        renderChat();
      } catch (e) {
        toastError(e);
      }
    },
    auto,
  );
  document.body.appendChild(menu);
  actionMenu = menu;
  const ar = anchor.getBoundingClientRect();
  const mr = menu.getBoundingClientRect();
  const left = Math.max(8, Math.min(window.innerWidth - mr.width - 8, ar.left));
  let top = ar.bottom + 6;
  if (top + mr.height > window.innerHeight - 8) {
    top = Math.max(8, ar.top - mr.height - 6);
  }
  menu.style.left = Math.round(left) + "px";
  menu.style.top = Math.round(top) + "px";
  const first = menu.querySelector("button");
  if (first) first.focus({ preventScroll: true });
  const onDown = (e) => {
    if (menu.isConnected && !menu.contains(e.target)) closeActionMenu();
  };
  const onKey = (e) => {
    if (e.key === "Escape") {
      closeActionMenu();
      if (anchor.isConnected) anchor.focus({ preventScroll: true });
    }
  };
  const onDismiss = () => closeActionMenu();
  setTimeout(() => {
    if (actionMenu !== menu) return;
    document.addEventListener("pointerdown", onDown, true);
    document.addEventListener("keydown", onKey, true);
    window.addEventListener("resize", onDismiss);
    messagesEl.addEventListener("scroll", onDismiss);
  }, 0);
  actionMenuCleanup = () => {
    document.removeEventListener("pointerdown", onDown, true);
    document.removeEventListener("keydown", onKey, true);
    window.removeEventListener("resize", onDismiss);
    messagesEl.removeEventListener("scroll", onDismiss);
  };
}

/* A user message's attached pictures: compact thumbnails inside/under the
   card; a click opens the shared lightbox in photo mode. */
function msgImagesEl(images) {
  if (!Array.isArray(images) || !images.length) return null;
  const box = el("div", "msg-images");
  for (const image of images) {
    const src = attachmentUrl(image);
    if (!src) continue;
    const btn = el("button", "msg-image-btn");
    btn.type = "button";
    btn.title = t("chat.image_attached");
    btn.setAttribute("aria-label", t("chat.image_attached"));
    const img = document.createElement("img");
    img.src = src;
    img.alt = t("chat.image_attached");
    img.decoding = "async";
    img.loading = "lazy";
    btn.appendChild(img);
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      imageLightbox({
        title: t("chat.image_attached"),
        fallback: "",
        src,
        anchor: btn,
        photo: true,
      });
    });
    box.appendChild(btn);
  }
  return box.childNodes.length ? box : null;
}

function renderPendingImages() {
  if (!attachmentsEl) return;
  attachmentsEl.replaceChildren();
  attachmentsEl.classList.toggle("hidden", !pendingImages.length);
  for (const image of pendingImages) {
    const item = el("div", "pending-image");
    const img = document.createElement("img");
    img.src = attachmentUrl(image);
    img.alt = "";
    const rm = el("button", "pending-image-remove");
    rm.appendChild(iconEl("x"));
    rm.type = "button";
    rm.title = t("chat.remove_image");
    rm.setAttribute("aria-label", t("chat.remove_image"));
    rm.addEventListener("click", () => {
      pendingImages = pendingImages.filter((x) => x.id !== image.id);
      renderPendingImages();
      if (inputEl) inputEl.focus();
    });
    item.append(img, rm);
    attachmentsEl.appendChild(item);
  }
  syncComposerSpace();
}

async function addImageFiles(fileList) {
  const files = Array.from(fileList || []);
  for (const file of files) {
    if (pendingImages.length >= MAX_ATTACHMENTS) {
      toast(t("err.image_too_many", [MAX_ATTACHMENTS]), "error");
      break;
    }
    try {
      const prepared = await prepareImageFile(file);
      pendingImages.push({ id: nextImageId++, mime: prepared.mime, data: prepared.data });
      renderPendingImages();
    } catch (e) {
      toastError(e);
    }
  }
  if (inputEl) inputEl.focus();
}

function tempMsgEl(role, text, images = [], hero = null) {
  const isUser = role === "user";
  const rp = state.mode === "roleplay";
  if (!rp && isUser) {
    return storyUserLine({ role: "user", content: text, images }, true);
  }
  const msgLike = isUser ? { role: "user", ...(hero ? { hero } : {}) } : { role };
  const who = isUser ? userDisplayName(msgLike) : rp ? t("chat.gm") : t("chat.model");
  const wrap = el("div", "msg " + (isUser ? "user" : "assistant"));
  const bubble = el("div", "bubble");
  const content = el("div", isUser ? "plain" : "md");
  // eslint-disable-next-line no-unsanitized/property
  content.innerHTML = isUser ? renderPlain(text) : "";
  const imagesEl = isUser ? msgImagesEl(images) : null;
  if (imagesEl && !String(text || "").trim()) imagesEl.classList.add("only");
  const row = el("div", "msg-row");
  if (!rp) {
    // Story streaming reply: no role header/rail; the elapsed chip is added
    // inside the bubble by startStream.
    bubble.appendChild(content);
    row.appendChild(bubble);
    wrap.appendChild(row);
    return wrap;
  }
  const people = isUser
    ? messageAvatarEntries(true, msgLike)
    : [{ name: who, avatar: avatarButton("msg-avatar", "GM", null, who) }];
  bubble.append(roleplaySideEl(people));
  if (imagesEl) bubble.appendChild(imagesEl);
  bubble.appendChild(content);
  row.appendChild(bubble);
  wrap.appendChild(row);
  return wrap;
}
function cleanupTemp() {
  if (flushTimer) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
  if (elapsedTimer) {
    clearInterval(elapsedTimer);
    elapsedTimer = 0;
  }
  if (stopFallbackTimer) {
    clearTimeout(stopFallbackTimer);
    stopFallbackTimer = 0;
  }
  if (stopRetryTimer) {
    clearTimeout(stopRetryTimer);
    stopRetryTimer = 0;
  }
  stopping = false;
  if (stopBtn) stopBtn.disabled = false;
  for (const n of tempNodes) n.remove();
  tempNodes = [];
  streamCtrl = null;
}

/* Elapsed-time chip: a slow model can take minutes per reply, and without a
   visible sign of life "generating" is indistinguishable from "frozen". The
   chip ticks next to the streaming cursor until the turn ends. */
function startElapsed(target) {
  const t0 = Date.now();
  const tick = () => {
    const s = Math.round((Date.now() - t0) / 1000);
    target.textContent =
      s < 60 ? t("chat.elapsed_sec", [s]) : t("chat.elapsed_min", [Math.floor(s / 60), s % 60]);
  };
  tick();
  if (elapsedTimer) clearInterval(elapsedTimer);
  elapsedTimer = setInterval(tick, 1000);
}

/* ---------------------------------------------------------------- streaming */

/* P1-17: the polite live region carries the generation state (start/ready/
   stopped/error). The message list itself is aria-live="off", so tokens are
   never announced one by one; errors go here because toasts are not
   announced to assistive tech by default. */
function setStatus(text) {
  const s = document.getElementById("chat-status");
  if (s) s.textContent = text || "";
}

/* Resync after a terminal frame: a failed /api/state must never surface as an
   unhandled rejection — warn, tell the user, and let the next poll heal the
   transcript (the turn itself is already committed on the server). */
function refreshAfterTurn() {
  refresh().catch((e) => {
    console.warn("refresh after turn failed:", e);
    toastError(e);
  });
}

function startStream(op, params) {
  if (state.busy) return;
  stopping = false;
  setState({ busy: true });
  setStatus(t("chat.status_generating"));
  renderChat();

  // Story mode: pair the optimistic user line (expanded while streaming)
  // with the reply, matching the final collapsed presentation.
  const pairIt = op === "chat" && state.mode !== "roleplay";
  let host = messagesEl;
  if (pairIt) {
    host = el("div", "story-pair");
    messagesEl.appendChild(host);
    tempNodes.push(host);
  }
  let uEl = null;
  if (op === "chat") {
    if (pairIt) {
      uEl = storyUserLine(
        { role: "user", content: params.message, images: params.images || [] },
        true,
      );
    } else {
      uEl = tempMsgEl(
        "user",
        params.message,
        params.images || [],
        state.mode === "roleplay" ? currentHeroSnapshot() : null,
      );
    }
    host.appendChild(uEl);
    tempNodes.push(uEl);
  }
  const a = tempMsgEl("assistant", "");
  a.classList.add("pending");
  const md = a.querySelector(".md");
  const cursor = el("span", "stream-cursor");
  md.parentNode.appendChild(cursor);
  // the elapsed-time chip rides in the meta row ("Model · 12s") — a slow
  // reply needs a visible sign of life, not an ambiguous spinner
  const elapsedEl = el("span", "stream-elapsed");
  (a.querySelector(".msg-meta") || a.querySelector(".bubble")).appendChild(elapsedEl);
  host.appendChild(a);
  tempNodes.push(a);
  startElapsed(elapsedEl);
  // Only move the view for a user who was already following the live edge;
  // a user reading earlier history keeps full control of the scrollbar.
  if (autoScroll || nearBottom()) {
    pinTop(pairIt ? host : uEl || a);
    autoScroll = nearBottom();
  }
  lastScrollTop = messagesEl.scrollTop;
  updateBottomBtn();

  let raw = "";
  const flush = () => {
    flushTimer = null;
    a.classList.remove("pending");
    // eslint-disable-next-line no-unsanitized/property
    md.innerHTML = renderMarkdown(raw);
    if (state.mode === "roleplay") markDialogueLines(md);
    if (autoScroll) stickToBottom();
    updateBottomBtn();
  };

  // a terminal frame (done/stopped/error) settles the turn; onClose then fires
  // too, so it must know whether to recover or stand down
  let terminal = false;

  streamCtrl = stream(op, params, {
    onMeta(payload) {
      if (!payload || !payload.scene) return;
      const ids = Array.isArray(payload.scene.speaker_ids) ? payload.scene.speaker_ids : [];
      const names = ids
        .map((id) => (state.characters || []).find((c) => c.id === id)?.name || "")
        .filter(Boolean);
      if (!names.length) return;
      const text = t("chat.scene_thinking", [names.join(", ")]);
      const whoEl = a.querySelector(".msg-side .who, .msg-meta .who");
      if (whoEl) whoEl.textContent = text;
      setStatus(t("chat.status_scene", [names.join(", ")]));
    },
    onStage(payload) {
      if (!payload) return;
      const whoEl = a.querySelector(".msg-side .who, .msg-meta .who");
      if (payload.stage === "speaker") {
        const text = t("chat.stage_speaker", [payload.name || ""]);
        if (whoEl) whoEl.textContent = text;
        setStatus(text);
      } else if (payload.stage === "narrator") {
        const text = t("chat.stage_narrator");
        if (whoEl) whoEl.textContent = text;
        setStatus(text);
      }
    },
    onDelta(txt) {
      raw += txt;
      if (!flushTimer) flushTimer = setTimeout(flush, 70);
    },
    onDone(payload) {
      terminal = true;
      cleanupTemp();
      lastSig = ""; // rewrite/regenerate may keep the length — force a rebuild
      setState({ busy: false });
      setStatus(t("chat.status_done"));
      refreshAfterTurn();
      if (payload && payload.language_auto_fixed) {
        toast(t("chat.lang_auto_fixed_toast"), "ok", 8000, {
          label: t("common.undo"),
          onClick: () => undoLanguageFix(payload.id),
        });
      } else if (payload && payload.language_fixed) {
        toast(t("chat.lang_fixed_toast", [payload.language_fixed]), "ok", 8000, {
          label: t("common.undo"),
          onClick: () => undoLanguageFix(payload.id),
        });
      }
      maybeDrain(); // the queue's turn — send the next message
    },
    onStopped() {
      terminal = true;
      // The server settled the turn: history already holds the user's
      // message (and any partial reply), even when stop happened before the
      // first token. Just drop the optimistic bubbles and show the truth.
      cleanupTemp();
      lastSig = "";
      setState({ busy: false });
      toast(t("chat.stopped"));
      setStatus(t("chat.stopped"));
      refreshAfterTurn();
      maybeDrain();
    },
    onError(msg, key) {
      terminal = true;
      cleanupTemp();
      lastSig = ""; // force a rebuild — the temp bubbles are gone
      setState({ busy: false });
      toastError(new Error(msg), key);
      setStatus(msg); // P1-17: toasts are not announced
      if (op === "chat") {
        // the turn was rolled back — put the text and pictures back
        inputEl.value = params.message;
        autosize();
        if (Array.isArray(params.images) && params.images.length) {
          for (const image of params.images) {
            pendingImages.push({
              id: nextImageId++,
              mime: image.mime,
              data: image.data,
            });
          }
          renderPendingImages();
        }
        inputEl.focus();
      }
      maybeDrain();
    },
    onClose() {
      // the stream ended with no terminal frame — a server restart, a proxy
      // timeout or a dropped connection. Without this the busy flag would stay
      // set forever (nothing else resets it): recover the UI and resync. The
      // user's message was persisted before the generation, so refresh() shows
      // the true state — no input restore needed here.
      if (terminal) return; // done/stopped/error already settled it
      const wasStopping = stopping;
      cleanupTemp();
      lastSig = "";
      setState({ busy: false });
      const msgKey = wasStopping ? "chat.stopped" : "chat.stream_closed";
      toast(t(msgKey), wasStopping ? "info" : "error");
      setStatus(t(msgKey));
      refreshAfterTurn();
      maybeDrain();
    },
  });
}

function stopStream() {
  if (!state.busy) return;
  if (!streamCtrl) {
    // busy state owned elsewhere (e.g. a check in flight) — cancel server-side
    // and invalidate that operation: its late finally must not touch the UI
    checkSeq++;
    post("/api/stop", {}).catch(() => {});
    cleanupTemp();
    lastSig = "";
    setState({ busy: false });
    refreshAfterTurn();
    toast(t("chat.stopped"));
    setStatus(t("chat.stopped"));
    maybeDrain();
    return;
  }
  if (stopping) return;
  stopping = true;
  if (stopBtn) stopBtn.disabled = true;
  const ctrl = streamCtrl;
  /* Ask the server to stop but keep the SSE open: its "stopped" frame is the
     signal that history has been committed, so the UI never refreshes on a
     half-cancelled turn (or lets an edit/resend race the old rollback). */
  const requestStop = () => {
    if (!stopping || streamCtrl !== ctrl) return;
    post("/api/stop", {})
      .then((res) => {
        if (!stopping || streamCtrl !== ctrl) return;
        if (res && res.stopped === 0) {
          // the stop arrived before the generation registered its token
          stopRetryTimer = setTimeout(requestStop, 120);
        }
      })
      .catch(() => {
        if (stopping && streamCtrl === ctrl) {
          stopRetryTimer = setTimeout(requestStop, 250);
        }
      });
  };
  requestStop();
  setStatus(t("chat.stopping"));
  // Safety net: if the terminal frame never arrives (lost connection/proxy),
  // abort locally after a few seconds and resync from the server.
  if (stopFallbackTimer) clearTimeout(stopFallbackTimer);
  stopFallbackTimer = setTimeout(() => {
    stopFallbackTimer = 0;
    if (streamCtrl !== ctrl) return;
    ctrl.abort();
    cleanupTemp();
    lastSig = "";
    setState({ busy: false });
    refreshAfterTurn();
    toast(t("chat.stopped"));
    setStatus(t("chat.stopped"));
    maybeDrain();
  }, 5000);
}

/* ---------------------------------------------------------------- actions */

function send() {
  if (state.busy) return;
  if (dictationActive && dictation) dictation.stop();
  const text = inputEl.value.trim();
  const images = pendingImages.map(({ mime, data }) => ({ mime, data }));
  if (!text && !images.length) return;
  inputEl.value = "";
  autosize();
  if (!images.length) {
    sendText(text);
    return;
  }
  pendingImages = [];
  renderPendingImages();
  startStream("chat", { message: text, images });
}

/* send a prepared text (the composer's own message or one from the queue) */
function sendText(text) {
  if (state.busy) return;
  startStream("chat", { message: text });
}

/* the queue drains as soon as the view goes idle — a parked message waits
   exactly as long as the previous generation needs, not a second longer */
function maybeDrain() {
  if (queue && !state.busy && queue.count) queue.drain();
}

function autosize() {
  if (!inputEl || !inputEl.offsetParent) return;
  inputEl.style.height = "auto";
  inputEl.style.height = Math.min(inputEl.scrollHeight, 180) + "px";
  syncComposerSpace();
}

/* P1-20: Russian plural for the tail-deleted warning — 1 сообщение /
   2-4 сообщения / 5+ сообщений (11-14 always the "many" form). English
   only splits 1 vs many, so its _2_4 and _n strings are identical. */
function tailKey(n) {
  if (n === 1) return "chat.edit_tail_1";
  const m10 = n % 10;
  const m100 = n % 100;
  if (m10 >= 2 && m10 <= 4 && !(m100 >= 11 && m100 <= 14)) {
    return "chat.edit_tail_2_4";
  }
  return "chat.edit_tail_n";
}

function cssEscapeId(id) {
  try {
    return typeof CSS !== "undefined" && CSS.escape
      ? CSS.escape(String(id))
      : String(id).replace(/["\\]/g, "\\$&");
  } catch (_) {
    return String(id);
  }
}

/* Second-stage manual check: the configured local model fixes spelling and
   foreign insertions in one message. It may take a while (the model is
   thinking), so the message shows a visible "Checking…" note, the composer
   locks, and the Stop button can cancel the request. */
async function checkMessage(m) {
  if (state.busy || !m.id) return;
  const id = m.id;
  const seq = ++checkSeq; // Stop invalidates the token — a late finally stands down
  setState({ busy: true });
  setStatus(t("chat.checking"));
  let wrap = null;
  let note = null;
  try {
    wrap = messagesEl.querySelector(`[data-id="${cssEscapeId(id)}"]`);
  } catch (_) {
    wrap = null;
  }
  if (wrap) {
    wrap.classList.add("checking");
    const bubbles = wrap.querySelectorAll(".bubble");
    const host = bubbles[bubbles.length - 1] || wrap.querySelector(".msg-tools");
    if (host) {
      note = el("span", "checking-note", t("chat.checking"));
      host.appendChild(note);
    }
  }
  try {
    const res = await post("/api/history/check", { id });
    if (seq !== checkSeq) return; // stopped — a newer operation owns the UI now
    lastSig = "";
    if (res && res.changed) {
      await refresh();
      toast(t("chat.check_fixed"), "ok", 8000, {
        label: t("common.undo"),
        onClick: () => undoLanguageFix(id),
      });
    } else if (res && res.stopped) {
      // cancelled with Stop — stopStream already announced it
    } else {
      await refresh();
      toast(t("chat.check_done"));
    }
    setStatus("");
  } catch (e) {
    if (seq === checkSeq) {
      toastError(e);
      setStatus("");
    }
  } finally {
    if (note) note.remove();
    if (wrap) wrap.classList.remove("checking");
    // Stop may have cleared busy and a new generation may already be running:
    // only the still-current check may reset busy, rebuild or drain the queue.
    if (seq === checkSeq) {
      if (state.busy) setState({ busy: false });
      lastSig = "";
      renderChat();
      maybeDrain();
    }
  }
}

async function undoLanguageFix(id) {
  if (state.busy || !id) return;
  try {
    await post("/api/history/undo_language", { id });
    lastSig = "";
    await refresh();
    toast(t("chat.undo_fix_done"), "ok");
  } catch (e) {
    toastError(e);
  }
}

async function editMessage(m) {
  if (state.busy) return; // server refuses anyway (409) — don't open a dead-end modal
  const r = await formModal({
    title: t("chat.edit_title"),
    fields: [
      {
        name: "text",
        label:
          m.role === "user"
            ? userDisplayName(m)
            : state.mode === "roleplay"
              ? t("chat.gm")
              : t("chat.model"),
        type: "textarea",
        rows: 7,
        value: m.content,
        note: t("chat.edit_note"),
      },
    ],
    wide: true,
  });
  if (!r) return;
  // P1-20: editing mid-history silently drops the whole tail — the count
  // must be confirmed explicitly (this once cost 31 real messages)
  const idx = state.history.findIndex((x) => x.id === m.id);
  const tail = idx >= 0 ? state.history.length - idx - 1 : 0;
  if (tail > 0) {
    const msg = t(tailKey(tail)).replace("{n}", String(tail)) + " " + t("chat.edit_tail_go");
    if (!(await confirmModal(msg, t("chat.edit_title")))) return;
  }
  try {
    await post("/api/history/edit", { id: m.id, text: r.text });
    lastSig = ""; // an edit can keep the length — the signature alone misses it
    await refresh();
  } catch (e) {
    toastError(e);
  }
}

async function deleteMessage(m) {
  if (state.busy) return; // server refuses anyway (409) — skip the confirm
  if (!(await confirmModal(t("chat.confirm_delete")))) return;
  try {
    await post("/api/history/delete", { id: m.id });
    lastSig = "";
    await refresh();
  } catch (e) {
    toastError(e);
  }
}

function copyMessage(m) {
  copyText(m.content).then((ok) =>
    ok ? toast(t("chat.copied")) : toast(t("err.clipboard"), "error"),
  );
}

async function rewriteMessage(m) {
  const r = await formModal({
    title: t("chat.rewrite_title"),
    fields: [
      {
        name: "instruction",
        label: t("chat.rewrite"),
        type: "textarea",
        rows: 3,
        placeholder: t("chat.rewrite_ph"),
      },
    ],
    submitLabel: t("chat.rewrite"),
  });
  if (!r) return;
  startStream("rewrite", { id: m.id, instruction: r.instruction || "" });
}

async function commitStory() {
  const r = await formModal({
    title: t("chat.commit_title"),
    fields: [
      {
        name: "mode",
        label: t("chat.commit_mode"),
        type: "select",
        value: "auto",
        options: [
          { value: "auto", label: t("chat.commit_auto") },
          { value: "manual", label: t("chat.commit_manual") },
        ],
      },
      { name: "title", label: t("chat.commit_chapter") },
      { name: "text", label: t("chat.commit_text"), type: "textarea", rows: 6 },
      { name: "clear_after", label: t("chat.commit_clear"), type: "checkbox" },
    ],
    submitLabel: t("chat.commit"),
    wide: true,
  });
  if (!r) return;
  try {
    const res = await post("/api/story/commit", {
      mode: r.mode,
      title: r.title,
      text: r.text,
      clear_after: r.clear_after,
    });
    toast(t("chat.commit_done", [res.entry?.title || "—"]), "ok");
    await refresh();
  } catch (e) {
    toastError(e);
  }
}

function syncUpdateLorebookButton() {
  const btn = document.getElementById("btn-update-lb");
  if (!btn) return;
  btn.disabled = state.busy || !(state.history || []).length || lorebookUpdating;
  btn.classList.toggle("is-busy", lorebookUpdating);
  btn.setAttribute("aria-busy", lorebookUpdating ? "true" : "false");
}

async function updateLorebook() {
  if (lorebookUpdating || state.busy) return;
  lorebookUpdating = true;
  syncUpdateLorebookButton();
  try {
    const res = await post("/api/lorebook/update_from_chat");
    const added = res.added || [],
      updated = res.updated || [];
    if (!added.length && !updated.length) toast(t("chat.update_lb_none"));
    else
      toast(t("chat.update_lb_done", [added.join(", ") || "—", updated.join(", ") || "—"]), "ok");
    await refresh();
  } catch (e) {
    toastError(e);
  } finally {
    lorebookUpdating = false;
    syncUpdateLorebookButton();
  }
}

async function exportChat() {
  const r = await formModal({
    title: t("export.title"),
    fields: [
      {
        name: "scope",
        label: t("export.scope"),
        type: "select",
        value: "full",
        options: [
          { value: "full", label: t("export.scope_full") },
          { value: "ai", label: t("export.scope_ai") },
          { value: "user", label: t("export.scope_user") },
        ],
      },
      {
        name: "format",
        label: t("export.format"),
        type: "select",
        value: "txt",
        options: [
          { value: "txt", label: "TXT" },
          { value: "md", label: "Markdown" },
          { value: "json", label: "JSON" },
          { value: "html", label: "HTML" },
          { value: "epub", label: "EPUB" },
          { value: "st", label: "SillyTavern JSONL" },
        ],
      },
      { name: "include_lorebook", label: t("export.include_lb"), type: "checkbox" },
    ],
    submitLabel: t("chat.export"),
  });
  if (!r) return;
  try {
    const res = await post("/api/export", {
      scope: r.scope,
      format: r.format,
      include_lorebook: !!r.include_lorebook,
    });
    download(res.filename, res.mime, res.content, res.encoding);
    toast(t("export.done", [res.count]), "ok");
  } catch (e) {
    toastError(e);
  }
}

async function clearHistory() {
  if (!(await confirmModal(t("chat.confirm_clear"), t("chat.clear")))) return;
  try {
    await post("/api/history/clear");
    lastSig = "";
    await refresh();
    toast(t("chat.cleared"), "ok");
  } catch (e) {
    toastError(e);
  }
}

/* --- active character chip (SillyTavern V2 card injected into the prompt) */

function activeCastIds() {
  // Roleplay uses the scene roster (director picks speakers per turn from it);
  // story mode keeps the classic active-cast selection.
  if (state.mode === "roleplay" && state.scene && Array.isArray(state.scene.present)) {
    return state.scene.present.slice();
  }
  if (state.active_characters && state.active_characters.length) {
    return state.active_characters;
  }
  return state.active_character ? [state.active_character] : [];
}

function castAvatarEl(card, fallback) {
  const fallbackText = card && card.name ? avatarInitials(card.name, fallback) : fallback;
  const node = el("span", "cast-avatar", fallbackText);
  if (card && card.avatar) {
    avatarUrl(card)
      .then((url) => {
        if (!url || !node.isConnected) return;
        const img = document.createElement("img");
        img.alt = "";
        img.src = url;
        node.replaceChildren(img);
      })
      .catch(() => {
        /* keep initials/icon fallback */
      });
  }
  return node;
}

function renderCastStack(container, cards, max = 3) {
  if (!container) return;
  container.textContent = "";
  if (!cards.length) {
    container.appendChild(el("span", "cast-avatar cast-placeholder", "?"));
    return;
  }
  for (const card of cards.slice(0, max)) {
    container.appendChild(castAvatarEl(card, "?"));
  }
  if (cards.length > max) {
    container.appendChild(el("span", "cast-more", "+" + (cards.length - max)));
  }
}

function updateCharChip() {
  const rp = state.mode === "roleplay";
  const userBtn = document.getElementById("btn-user-character");
  const userSlot = document.getElementById("cast-user-slot");
  const npcBtn = document.getElementById("btn-char-active");
  const npcSlot = document.getElementById("cast-npc-slot");
  if (userBtn) {
    userBtn.classList.toggle("hidden", !rp);
    if (rp && userSlot) {
      const hero = state.player_character;
      userSlot.textContent = "";
      if (hero) userSlot.appendChild(castAvatarEl(hero, "?"));
      else userSlot.appendChild(el("span", "cast-avatar cast-placeholder", "?"));
      const title = t("chat.hero_change") + (hero && hero.name ? " · " + hero.name : "");
      userBtn.title = title;
      userBtn.setAttribute("aria-label", title);
      userBtn.classList.toggle("has-character", !!hero);
    }
  }
  if (!npcBtn || !npcSlot) return;
  const ids = activeCastIds();
  const cards = ids.map((id) => (state.characters || []).find((c) => c.id === id)).filter(Boolean);
  renderCastStack(npcSlot, cards, 3);
  const baseTitle = t("chat.scene_change");
  const names = cards.map((c) => c.name || "—").join(", ");
  let title = baseTitle;
  if (names) title += " · " + names;
  if (state.scene) {
    const place = String(state.scene.location || "").trim();
    const when = String(state.scene.time || "").trim();
    if (place) title += " · " + place;
    if (when) title += " · " + when;
  }
  npcBtn.title = title;
  npcBtn.setAttribute("aria-label", title);
  npcBtn.classList.toggle("active-char", ids.length > 0);
}
async function pickCharacter() {
  const options = [
    { value: "", icon: "ban", label: t("chat.char_none"), desc: t("chat.char_none_desc") },
    ...state.characters.map((c) => ({
      value: c.id,
      icon: "mask",
      label: c.name || "—",
      desc: c.description || "",
    })),
  ];
  const fields = [
    {
      name: "char",
      type: "cards",
      multiple: true,
      max: state.mode === "roleplay" ? 8 : 4,
      limitKey: state.mode === "roleplay" ? "chat.scene_limit" : "chat.char_limit",
      value: activeCastIds(),
      options,
    },
    {
      name: "location",
      label: t("chat.scene_location"),
      value: (state.scene && state.scene.location) || "",
      placeholder: t("chat.scene_location_ph"),
    },
    {
      name: "time",
      label: t("chat.scene_time"),
      value: (state.scene && state.scene.time) || "",
      placeholder: t("chat.scene_time_ph"),
    },
  ];
  const r = await formModal({
    title: t("chat.scene_change"),
    fields,
    wide: true,
  });
  if (!r) return;
  const ids = Array.isArray(r.char) ? r.char.filter(Boolean) : [];
  const location = String(r.location || "").trim();
  const time = String(r.time || "").trim();
  try {
    if (state.mode === "roleplay") {
      applyState(await post("/api/scene", { present: ids, location, time }));
    } else {
      // Story cast stays in active_characters; scene location/time live in
      // the per-story scene store and feed the narrator prompt too.
      await post("/api/characters/active", { ids });
      applyState(await post("/api/scene", { present: ids, location, time }));
    }
  } catch (e) {
    toastError(e);
  }
}

/* ---------------------------------------------------------------- wiring */

export function initChat(context) {
  ctx = context || {};
  messagesEl = document.getElementById("messages");
  inputEl = document.getElementById("input");
  sendBtn = document.getElementById("btn-send");
  stopBtn = document.getElementById("btn-stop");
  emptyEl = document.getElementById("empty-chat");
  btnBottom = document.getElementById("btn-bottom");
  attachBtn = document.getElementById("btn-attach");
  attachInput = document.getElementById("chat-file");
  attachmentsEl = document.getElementById("chat-attachments");

  queue = createQueue({
    container: document.getElementById("chat-queue"),
    onSend: sendText,
    onRestore: (text) => {
      inputEl.value = text;
      autosize();
      inputEl.focus();
    },
  });

  sendBtn.addEventListener("click", send);
  stopBtn.addEventListener("click", stopStream);
  if (attachBtn && attachInput) {
    attachBtn.addEventListener("click", () => {
      if (state.busy) return;
      attachInput.value = "";
      attachInput.click();
    });
    attachInput.addEventListener("change", () => {
      addImageFiles(attachInput.files);
      attachInput.value = "";
    });
  }
  inputEl.addEventListener("input", autosize);
  inputEl.addEventListener("keydown", (e) => {
    // Escape is the one key that may interrupt a running generation; Enter
    // never does — the send lock stays until the model finishes
    if (e.key === "Escape") {
      if (state.busy) {
        e.preventDefault();
        stopStream();
      }
      return;
    }
    // Ctrl/Meta+Enter parks the message in the queue instead of sending it —
    // it goes out as soon as the current generation ends (or right away)
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      if (pendingImages.length) {
        if (!state.busy) send();
        return;
      }
      const text = inputEl.value.trim();
      if (!text) return;
      inputEl.value = "";
      autosize();
      queue.enqueue(text);
      maybeDrain();
      return;
    }
    if (e.key === "Enter" && !e.shiftKey && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      if (!state.busy) send();
    }
  });

  btnBottom.addEventListener("click", () => {
    autoScroll = true;
    messagesEl.scrollTo({ top: messagesEl.scrollHeight, behavior: "smooth" });
  });
  document.getElementById("btn-commit").addEventListener("click", commitStory);
  document.getElementById("btn-update-lb").addEventListener("click", updateLorebook);
  document.getElementById("btn-search").addEventListener("click", openSearch);
  document.getElementById("btn-export").addEventListener("click", exportChat);
  document.getElementById("btn-clear").addEventListener("click", clearHistory);
  document.getElementById("btn-char-active").addEventListener("click", pickCharacter);
  document
    .getElementById("btn-user-character")
    .addEventListener("click", () => pickPlayerCharacter(ctx.goView));
  document
    .getElementById("btn-scene-next")
    .addEventListener("click", () => startStream("scene_next", {}));
  document
    .getElementById("btn-empty-wizard")
    .addEventListener("click", () => (ctx.goView ? ctx.goView("wizard") : 0));

  micBtn = document.getElementById("btn-mic");
  if (isDictationSupported()) {
    micBtn.classList.remove("hidden");
    const syncMic = (active) => {
      dictationActive = active;
      micBtn.classList.toggle("recording", active);
      const title = t(active ? "dictation.stop" : "dictation.start");
      micBtn.title = title;
      micBtn.setAttribute("aria-label", title);
    };
    syncMic(false);
    dictation = createDictation({
      onText: (text) => {
        inputEl.value = text;
        autosize();
      },
      onState: syncMic,
      onError: (code) => {
        toast(t(code === "denied" ? "dictation.denied" : "dictation.error"), "error");
      },
    });
    micBtn.addEventListener("click", () => {
      if (state.busy || !dictation) return;
      if (dictationActive) {
        dictation.stop();
      } else {
        stopSpeech();
        dictation.start(speechLang(state.config), inputEl.value);
      }
    });
  } else {
    micBtn.classList.add("hidden");
  }

  messagesEl.addEventListener("scroll", onMessagesScroll);
  messagesEl.addEventListener(
    "wheel",
    (e) => {
      if (e.deltaY < 0) autoScroll = false;
    },
    { passive: true },
  );
  messagesEl.addEventListener("pointerdown", (e) => {
    if (e.target !== messagesEl) return;
    const r = messagesEl.getBoundingClientRect();
    // the vertical scrollbar is outside clientWidth: a drag there is direct
    // user control, so live output must stop following the bottom at once
    if (e.clientX >= r.left + messagesEl.clientLeft + messagesEl.clientWidth) {
      autoScroll = false;
    }
  });
  let touchY = 0;
  messagesEl.addEventListener(
    "touchstart",
    (e) => {
      touchY = (e.touches && e.touches[0] && e.touches[0].clientY) || 0;
    },
    { passive: true },
  );
  messagesEl.addEventListener(
    "touchmove",
    (e) => {
      const y = (e.touches && e.touches[0] && e.touches[0].clientY) || 0;
      if (y > touchY + 3) autoScroll = false;
    },
    { passive: true },
  );
  document.addEventListener(
    "keydown",
    (e) => {
      if (state.view !== "chat") return;
      const active = document.activeElement;
      const tag = active && active.tagName ? active.tagName.toLowerCase() : "";
      if (
        tag === "input" ||
        tag === "textarea" ||
        tag === "select" ||
        (active && active.isContentEditable)
      ) {
        return;
      }
      if (
        e.key === "ArrowUp" ||
        e.key === "PageUp" ||
        e.key === "Home" ||
        (e.key === " " && e.shiftKey)
      ) {
        autoScroll = false;
      }
    },
    true,
  );
  initChatHead();
  window.addEventListener("resize", () => {
    syncChatHeadSpace();
    fitSideNames(messagesEl);
    autosize();
    syncComposerSpace();
  });
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", () => {
      autosize();
      syncComposerSpace();
    });
  }
  if (chatHeadEl && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(syncChatHeadSpace).observe(chatHeadEl);
  }
  const dock = document.getElementById("composer-dock");
  if (dock && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(syncComposerSpace).observe(dock);
  }
  syncChatHeadSpace();
  autosize();
  syncComposerSpace();
  document.addEventListener("click", (e) => {
    if (openToolsMsg && !openToolsMsg.contains(e.target)) closeTouchTools();
  });
  document.addEventListener("keydown", (e) => {
    if (!(e.ctrlKey || e.metaKey) || String(e.key).toLowerCase() !== "k") return;
    const lock = document.getElementById("lockscreen");
    if (lock && !lock.classList.contains("hidden")) return; // no shortcuts over the lock
    const active = document.activeElement;
    const tag = active && active.tagName ? active.tagName.toLowerCase() : "";
    const editing =
      tag === "input" ||
      tag === "textarea" ||
      tag === "select" ||
      (active && active.isContentEditable);
    if (editing) return;
    e.preventDefault();
    openSearch();
  });
}

function syncSceneNextButton() {
  const btn = document.getElementById("btn-scene-next");
  if (!btn) return;
  const h = state.history || [];
  const rp = state.mode === "roleplay";
  const can = rp && h.length > 0 && h[h.length - 1].role === "assistant";
  btn.classList.toggle("hidden", !rp);
  btn.disabled = !can || state.busy;
}

export function renderChat() {
  const rp = state.mode === "roleplay";
  document.getElementById("view-chat")?.classList.toggle("mode-roleplay", rp);
  document.getElementById("view-chat")?.classList.toggle("mode-story", !rp);
  updateCharChip();
  syncSceneNextButton();
  transcriptLang = storyLanguage();
  transcriptWhitelist = buildWhitelist(state.characters, state.lorebook);
  if (inputEl) inputEl.lang = transcriptLang;
  const recap = state.recap || { text: "", updated: 0 };
  const hero = state.player_character;
  const playerSig = hero
    ? [hero.id || "", hero.name || "", hero.avatar_ver || "", hero.avatar ? 1 : 0].join(":")
    : "";
  const castSig = (state.characters || []).map((c) => c.id + ":" + (c.avatar_ver || "")).join(",");
  const sceneSig =
    (state.scene && Array.isArray(state.scene.present) ? state.scene.present.join(",") : "") +
    ":" +
    ((state.scene && state.scene.location) || "") +
    ":" +
    ((state.scene && state.scene.time) || "");
  const sig =
    historySignature() +
    "#" +
    langEpoch +
    "#" +
    state.mode +
    "#recap:" +
    (recap.text || "") +
    ":" +
    (recap.updated || 0) +
    "#player:" +
    playerSig +
    "#cast:" +
    castSig +
    "#scene:" +
    sceneSig;
  if (sig !== lastSig && !state.busy) {
    lastSig = sig;
    stopSpeech();
    activeSpeechBtn = null;
    activeSpeechId = "";
    const prevTop = messagesEl.scrollTop;
    openToolsMsg = null;
    messagesEl.innerHTML = "";
    const h = state.history;
    if (recap.text) messagesEl.appendChild(recapEl(recap));
    if (rp) {
      for (const m of h) messagesEl.appendChild(msgEl(m));
    } else {
      // Story mode: pair each user direction with the reply that follows it;
      // the direction is a collapsed line inside the same turn card.
      for (let i = 0; i < h.length; i++) {
        const m = h[i];
        if (m.role === "user" && h[i + 1] && h[i + 1].role === "assistant") {
          const pair = el("div", "story-pair");
          pair.appendChild(storyUserLine(m, false));
          pair.appendChild(msgEl(h[i + 1]));
          messagesEl.appendChild(pair);
          i += 1;
        } else if (m.role === "user") {
          const pair = el("div", "story-pair single");
          pair.appendChild(storyUserLine(m, false));
          messagesEl.appendChild(pair);
        } else {
          messagesEl.appendChild(msgEl(m));
        }
      }
    }
    if (autoScroll) stickToBottom();
    else messagesEl.scrollTop = prevTop;
    lastScrollTop = messagesEl.scrollTop;
  }
  const h = state.history;
  emptyEl.classList.toggle("hidden", h.length > 0 || state.busy);

  // mode-aware chrome: title, empty state, composer placeholder
  document.querySelector("#view-chat .view-head h1").textContent = t(
    rp ? "chat.title_rp" : "chat.title",
  );
  emptyEl.querySelector(".empty-ico").replaceChildren(iconEl(rp ? "dice" : "pen-nib"));
  emptyEl.querySelector(".empty-title").textContent = t(
    rp ? "chat.empty_title_rp" : "chat.empty_title",
  );
  emptyEl.querySelector(".empty-hint").textContent = t(
    rp ? "chat.empty_hint_rp" : "chat.empty_hint",
  );
  const touchPh = isTouchUi();
  inputEl.placeholder = t(
    rp
      ? touchPh
        ? "chat.input_ph_rp_short"
        : "chat.input_ph_rp"
      : touchPh
        ? "chat.input_ph_short"
        : "chat.input_ph",
  );

  document.getElementById("btn-commit").disabled = state.busy || !h.length;
  syncUpdateLorebookButton();
  document.getElementById("btn-export").disabled = state.busy || !h.length;
  document.getElementById("btn-clear").disabled = state.busy || !h.length;

  /* no content rewriting here: the .stop class toggled below swaps the
     arrow icon for a stop square via CSS (two SVGs live in the button) */
  // send lock: while a generation runs, the send button is disabled and a
  // separate stop button appears — a stray Enter/click can no longer cut the
  // model off mid-reply. The composer itself stays editable so the next
  // messages can be typed and parked in the queue with Ctrl+Enter.
  sendBtn.disabled = state.busy;
  if (attachBtn) attachBtn.disabled = state.busy;
  // Send and Stop share one slot: exactly one button is ever present.
  sendBtn.classList.toggle("hidden", state.busy);
  if (micBtn) {
    micBtn.disabled = state.busy;
    if (state.busy && dictationActive && dictation) dictation.stop();
  }
  stopBtn.classList.toggle("hidden", !state.busy);
  // per-message edit/delete: the message list itself is not re-rendered
  // while busy, so toggle the existing buttons in place (P1-06, UX only —
  // the server refuses these mutations with 409 regardless)
  for (const b of messagesEl.querySelectorAll(".msg-tools button, .variant-btn, .continue-btn")) {
    b.disabled = state.busy || b.dataset.edge === "1";
  }
  syncChatHeadSpace();
  autosize();
  fitSideNames(messagesEl);
  syncComposerSpace();
  updateBottomBtn();
}
