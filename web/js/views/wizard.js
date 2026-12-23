/* Lorewick — wizard view: free chat (auto lorebook extraction) and the
   six-step questionnaire with a model-normalized "finish". */

import { post } from "../api.js";
import { t } from "../i18n.js";
import { state, setState, langEpoch, storyLanguage } from "../store.js";
import { renderMarkdown, renderPlain } from "../markdown.js";
import { toast, toastError, confirmModal, formModal, copyText, el } from "../ui.js";
import { charEditorForm, applyAvatarChange } from "./characters.js";
import { createQueue } from "../queue.js";
import { isSpeechSupported, speechLang, speechText, speakText, stopSpeech } from "../speech.js";
import { isDictationSupported, createDictation } from "../dictation.js";
import { hasIcon, iconEl, setIcon } from "../icons.js";

let ctx = {};
let mode = "chat"; // "chat" | "form"
let displayStep = 0; // questionnaire navigation (client-side)
let chatSig = "";
let busy = false;
let wqueue = null; // Ctrl+Enter message queue (drains when idle)
let wizSpeechBtn = null;
let wizMicBtn = null;
let wizDictation = null;
let wizDictating = false;
let openWizTools = null;
let wizAutoScroll = true; // follow the bottom while wizard chat grows
let wizLastTop = 0; // previous wizard scroll position (detect user scrolling up)

let chatMsgsEl, chatInputEl, chatSendBtn, chatStopBtn;
let formPanelEls = {};

/* ---------------------------------------------------------------- chat */

function fmtWizTime(ts) {
  if (!ts) return "";
  try {
    return new Date(ts * 1000).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch (_) {
    return "";
  }
}

function isTouchUi() {
  try {
    return window.matchMedia("(hover: none), (pointer: coarse), (any-pointer: coarse)").matches;
  } catch (_) {
    return false;
  }
}

function closeWizTools() {
  if (!openWizTools) return;
  openWizTools.classList.remove("tools-open");
  openWizTools = null;
}

/* Same in-bubble, tap-to-toggle toolbar behaviour as the main chat. */
function bindWizMessageTap(wrap) {
  wrap.addEventListener("click", (e) => {
    if (!isTouchUi()) return;
    if (e.target.closest("button, a, input, textarea, select, label")) return;
    if (openWizTools === wrap) {
      closeWizTools();
      return;
    }
    closeWizTools();
    wrap.classList.add("tools-open");
    openWizTools = wrap;
  });
}

function wizMsgEl(m) {
  const isUser = m.role === "user";
  const wrap = el("div", "msg " + (isUser ? "user" : "assistant"));
  if (m.id) wrap.dataset.id = m.id;
  const meta = el("div", "msg-meta");
  meta.appendChild(el("span", "who", isUser ? t("chat.you") : t("nav.wizard")));
  const row = el("div", "msg-row");
  const bubble = el("div", "bubble");
  const content = el("div", isUser ? "plain" : "md");
  // renderPlain/renderMarkdown are escape-first: only fixed tags are emitted.
  // eslint-disable-next-line no-unsanitized/property
  content.innerHTML = isUser ? renderPlain(m.content) : renderMarkdown(m.content);
  bubble.appendChild(content);

  // message tools (same in-bubble overlay style as the chat view's): user
  // lines can be edited and re-sent, wizard lines regenerated; delete cuts
  // the dialogue tail; time lives inside the disappearing strip
  const tools = el("div", "msg-tools");
  const info = el("div", "msg-tools-info");
  const ts = fmtWizTime(m.ts);
  if (ts) info.appendChild(el("span", "msg-tools-time", ts));
  if (info.childNodes.length) tools.appendChild(info);
  tools.appendChild(toolBtn("copy", t("common.copy"), () => copyWizMsg(m), false, "copy"));
  if (isUser) {
    tools.appendChild(
      toolBtn("pencil", t("wizard.edit_resend"), () => editWizMsg(m), false, "edit"),
    );
  } else {
    if (isSpeechSupported()) {
      let speakBtn = null;
      speakBtn = toolBtn(
        "volume",
        t("speech.read"),
        () => toggleWizSpeech(m, speakBtn),
        false,
        "speak",
      );
      tools.appendChild(speakBtn);
    }
    tools.appendChild(toolBtn("refresh", t("wizard.regen"), () => regenWiz(), false, "regen"));
  }
  tools.appendChild(toolBtn("trash", t("common.delete"), () => deleteWizMsg(m), true, "delete"));
  bubble.appendChild(tools);
  row.appendChild(bubble);
  wrap.append(meta, row);
  bindWizMessageTap(wrap);
  return wrap;
}

function toggleWizSpeech(m, btn) {
  if (wizSpeechBtn === btn) {
    stopSpeech();
    wizSpeechBtn = null;
    return;
  }
  const cfg = state.config || {};
  const ok = speakText(speechText(m.content), speechLang(cfg), {
    preferredVoice: cfg.tts_voice || "",
    onEnd: () => {
      btn.classList.remove("speaking");
      setIcon(btn, "volume");
      btn.title = t("speech.read");
      btn.setAttribute("aria-label", t("speech.read"));
      if (wizSpeechBtn === btn) wizSpeechBtn = null;
    },
  });
  if (!ok) return;
  wizSpeechBtn = btn;
  btn.classList.add("speaking");
  btn.textContent = "⏹";
  btn.title = t("speech.stop");
  btn.setAttribute("aria-label", t("speech.stop"));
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
    if (typeof fn === "function") fn();
    if (isTouchUi()) closeWizTools();
  });
  return b;
}

function copyWizMsg(m) {
  copyText(m.content).then((ok) =>
    ok ? toast(t("chat.copied")) : toast(t("err.clipboard"), "error"),
  );
}

/* runs an operation that re-asks the wizard: pending bubble, state update */
function wizSetBusy(value) {
  busy = value;
  chatSendBtn.disabled = value;
  chatSendBtn.classList.toggle("hidden", value);
  if (chatStopBtn) {
    chatStopBtn.disabled = !value;
    chatStopBtn.classList.toggle("hidden", !value);
  }
  if (wizMicBtn) {
    wizMicBtn.disabled = value;
    if (value && wizDictating && wizDictation) wizDictation.stop();
  }
}

function wizNearBottom() {
  return chatMsgsEl.scrollHeight - chatMsgsEl.scrollTop - chatMsgsEl.clientHeight < 90;
}

function wizStickBottom() {
  if (!chatMsgsEl) return;
  chatMsgsEl.scrollTo({ top: chatMsgsEl.scrollHeight, behavior: "instant" });
  wizLastTop = chatMsgsEl.scrollTop;
}

function wizOnScroll() {
  if (!chatMsgsEl) return;
  const top = chatMsgsEl.scrollTop;
  if (top < wizLastTop - 1) wizAutoScroll = false;
  else if (wizNearBottom() && top > wizLastTop + 1) wizAutoScroll = true;
  wizLastTop = top;
}

function applyWizardResult(res) {
  chatSig = ""; // an edit can keep the length — force the transcript rebuild
  const patch = { wizard_chat: res.wizard_chat || [] };
  for (const key of ["lorebook", "characters", "active_character", "active_characters"]) {
    if (key in res) patch[key] = res[key];
  }
  setState(patch);
}

async function runWizOp(url, payload) {
  if (busy) return;
  wizSetBusy(true);
  const pend = el("div", "msg assistant pending");
  const pb = el("div", "bubble");
  pb.appendChild(el("div", "md"));
  const prow = el("div", "msg-row");
  prow.appendChild(pb);
  pend.appendChild(prow);
  chatMsgsEl.appendChild(pend);
  if (wizAutoScroll) wizStickBottom();
  try {
    const res = await post(url, payload);
    pend.remove();
    if (res && res.stopped) {
      toast(t("chat.stopped"));
      return;
    }
    applyWizardResult(res);
    const created = res.created_cards || [],
      editedCards = res.edited_cards || [];
    const added = res.added || [],
      updated = res.updated || [];
    if (created.length || editedCards.length) {
      toast(
        t(created.length ? "wizard.card_created" : "wizard.card_edited", [
          (created.length ? created : editedCards).join(", "),
        ]),
        "ok",
      );
    } else if (added.length || updated.length) {
      toast(t("wizard.facts", [added.length, updated.length]), "ok");
    }
  } catch (e) {
    pend.remove();
    toastError(e);
  } finally {
    wizSetBusy(false);
    if (wizAutoScroll) wizStickBottom();
    wizDrain();
  }
}

async function editWizMsg(m) {
  if (busy) return;
  const r = await formModal({
    title: t("wizard.edit_resend"),
    wide: true,
    fields: [
      {
        name: "text",
        label: t("wizard.edit_label"),
        type: "textarea",
        rows: 4,
        value: m.content,
        note: t("wizard.edit_note"),
      },
    ],
    submitLabel: t("wizard.edit_resend"),
  });
  if (!r) return;
  await runWizOp("/api/wizard/edit", { id: m.id, text: r.text });
}

function regenWiz() {
  return runWizOp("/api/wizard/regenerate", {});
}

async function deleteWizMsg(m) {
  if (busy) return;
  if (!(await confirmModal(t("wizard.confirm_delete_msg")))) return;
  try {
    const res = await post("/api/wizard/delete", { id: m.id });
    chatSig = "";
    setState({ wizard_chat: res.wizard_chat || [] });
    renderWizChat(true);
  } catch (e) {
    toastError(e);
  }
}

function renderWizChat(force) {
  const sig =
    state.wizard_chat.map((m) => `${m.id}:${m.content.length}`).join("|") + "#" + langEpoch;
  if (!force && sig === chatSig) return;
  chatSig = sig;
  stopSpeech();
  wizSpeechBtn = null;
  const prevTop = chatMsgsEl.scrollTop;
  openWizTools = null;
  chatMsgsEl.innerHTML = "";
  for (const m of state.wizard_chat) chatMsgsEl.appendChild(wizMsgEl(m));
  if (wizAutoScroll) wizStickBottom();
  else chatMsgsEl.scrollTop = prevTop;
  wizLastTop = chatMsgsEl.scrollTop;
  autosizeWiz();
  syncWizComposerSpace();
}

async function sendWizChat() {
  if (busy) return;
  if (wizDictating && wizDictation) wizDictation.stop();
  const text = chatInputEl.value.trim();
  if (!text) return;
  chatInputEl.value = "";
  autosizeWiz();
  await sendWizText(text);
}

/* send a prepared text (the composer's own message or one from the queue) */
async function sendWizText(text) {
  if (busy) return;
  wizSetBusy(true);
  // optimistic user bubble: your message is on screen the moment you send
  // it, not when the reply lands (the rebuild replaces it on success)
  const uTemp = el("div", "msg user");
  const uMeta = el("div", "msg-meta");
  uMeta.appendChild(el("span", "who", t("chat.you")));
  const uText = el("div", "plain");
  // eslint-disable-next-line no-unsanitized/property
  uText.innerHTML = renderPlain(text);
  const uBubble = el("div", "bubble");
  uBubble.appendChild(uText);
  const uRow = el("div", "msg-row");
  uRow.appendChild(uBubble);
  uTemp.append(uMeta, uRow);
  chatMsgsEl.appendChild(uTemp);
  // pending bubble
  const pend = el("div", "msg assistant pending");
  const pb = el("div", "bubble");
  pb.appendChild(el("div", "md"));
  const prow = el("div", "msg-row");
  prow.appendChild(pb);
  pend.appendChild(prow);
  chatMsgsEl.appendChild(pend);
  if (wizAutoScroll) wizStickBottom();
  try {
    const res = await post("/api/wizard/chat", { message: text });
    pend.remove();
    if (res && res.stopped) {
      toast(t("chat.stopped"));
      chatInputEl.value = text;
      autosizeWiz();
      return;
    }
    applyWizardResult(res);
    const created = res.created_cards || [],
      editedCards = res.edited_cards || [];
    const added = res.added || [],
      updated = res.updated || [];
    if (created.length || editedCards.length) {
      toast(
        t(created.length ? "wizard.card_created" : "wizard.card_edited", [
          (created.length ? created : editedCards).join(", "),
        ]),
        "ok",
      );
    } else if (added.length || updated.length) {
      toast(t("wizard.facts", [added.length, updated.length]), "ok");
    } else if (text.length > 200) {
      // a long message that yielded nothing means the extractor missed it —
      // say so instead of failing silently (small models do that)
      toast(t("wizard.facts_none"), "info", 7000);
    }
  } catch (e) {
    pend.remove();
    toastError(e);
    chatInputEl.value = text; // keep the message — nothing was saved
    autosizeWiz();
  } finally {
    uTemp.remove(); // on success the rebuild already replaced it
    wizSetBusy(false);
    if (wizAutoScroll) wizStickBottom();
    wizDrain(); // the queue's turn — send the next message
  }
}

/* the queue drains as soon as the wizard goes idle */
function wizDrain() {
  if (wqueue && !busy && wqueue.count) wqueue.drain();
}

function syncWizComposerSpace() {
  const dock = document.querySelector("#wiz-chat-panel .composer-dock");
  if (!dock) return;
  const h = Math.ceil(dock.getBoundingClientRect().height);
  if (h > 0) {
    document.documentElement.style.setProperty(
      "--wiz-composer-space",
      Math.max(152, h + 24) + "px",
    );
  }
}

function autosizeWiz() {
  if (!chatInputEl || !chatInputEl.offsetParent) return;
  chatInputEl.style.height = "auto";
  chatInputEl.style.height = Math.min(chatInputEl.scrollHeight, 180) + "px";
  syncWizComposerSpace();
}

/* ---------------------------------------------------------------- form */

function renderForm() {
  const steps = state.steps || [];
  const wiz = state.wizard || {};
  const answers = wiz.answers || {};
  displayStep = Math.min(Math.max(0, displayStep), steps.length);

  // progress
  const prog = formPanelEls.progress;
  prog.innerHTML = "";
  steps.forEach((s, i) => {
    const p = el(
      "div",
      "p-step" + (i < displayStep ? " done" : i === displayStep ? " current" : ""),
    );
    prog.appendChild(p);
  });

  const qEl = formPanelEls.question;
  const ansEl = formPanelEls.answer;
  const nextBtn = formPanelEls.next;
  const backBtn = formPanelEls.back;

  if (displayStep >= steps.length) {
    qEl.innerHTML = "";
    qEl.appendChild(el("div", "", t("wizard.all_done")));
    ansEl.classList.add("hidden");
    nextBtn.classList.add("hidden");
    backBtn.disabled = false;
    return;
  }
  ansEl.classList.remove("hidden");
  nextBtn.classList.remove("hidden");
  const step = steps[displayStep];
  qEl.innerHTML = "";
  // step keys are namespaced by chat mode: wizard.step.<mode>.<key>.*
  // ("world" exists in both questionnaires with different meanings)
  const title = el("div", "", t(`wizard.step.${state.mode}.${step.key}.title`));
  title.style.fontWeight = "700";
  title.style.marginBottom = "6px";
  qEl.appendChild(title);
  qEl.appendChild(el("div", "", t(`wizard.step.${state.mode}.${step.key}.q`)));
  const hint = el("div", "q-hint", `${displayStep + 1} / ${steps.length}`);
  qEl.appendChild(hint);
  ansEl.value = answers[step.key] || "";
  backBtn.disabled = displayStep === 0;
}

async function nextStep() {
  const steps = state.steps || [];
  if (displayStep >= steps.length) return;
  const step = steps[displayStep];
  const text = formPanelEls.answer.value;
  try {
    const res = await post("/api/wizard/answer", { key: step.key, text });
    setState({ wizard: res.wizard || state.wizard });
    displayStep = Math.max(displayStep + 1, (res.wizard || {}).step || 0);
    renderForm();
  } catch (e) {
    toastError(e);
  }
}

function backStep() {
  if (displayStep > 0) {
    displayStep--;
    renderForm();
  }
}

async function finishWizard() {
  try {
    const res = await post("/api/wizard/finish");
    const added = res.added || [];
    setState({ wizard: res.wizard || {}, lorebook: res.lorebook || state.lorebook });
    toast(
      added.length ? t("wizard.finish_done", [added.length]) : t("wizard.finish_none"),
      added.length ? "ok" : "info",
    );
    if (added.length && ctx.goView) {
      ctx.goView("lorebook");
    } else if (!added.length) {
      displayStep = 0;
      renderForm();
    }
  } catch (e) {
    toastError(e);
  }
}

async function resetWizard() {
  if (!(await confirmModal(t("wizard.confirm_reset"), t("wizard.reset")))) return;
  try {
    const res = await post("/api/wizard/reset");
    setState({ wizard: res.wizard || {}, wizard_chat: [] });
    displayStep = 0;
    chatSig = "";
    renderWizChat(true);
    renderForm();
    toast(t("wizard.reset_done"), "ok");
  } catch (e) {
    toastError(e);
  }
}

/* The character skill: the model drafts the SillyTavern V2 card fields from
   everything told to the wizard; the user reviews them in the standard editor
   and saves a card into the library. */
async function makeCharCard() {
  let candidates = [];
  try {
    const res = await post("/api/wizard/characters", {});
    candidates = res.candidates || [];
  } catch (_) {
    candidates = [];
  }
  let name = "";
  if (candidates.length) {
    const pick = await formModal({
      title: t("wizard.char_pick"),
      fields: [
        {
          name: "char",
          label: t("wizard.char_pick"),
          type: "select",
          value: "",
          options: [
            { value: "", label: t("wizard.char_auto") },
            ...candidates.map((c) => ({ value: c, label: c })),
          ],
        },
      ],
    });
    if (!pick) return;
    name = pick.char || "";
  }
  let card = null;
  try {
    const res = await post("/api/wizard/character", { name });
    card = res.card || null;
  } catch (e) {
    toastError(e);
    return;
  }
  if (!card) return;
  const edit = await charEditorForm(t("wizard.char_title"), card.data || {});
  if (!edit) return;
  const baseCard = edit.base || card;
  try {
    const cardName = String((edit.fields && edit.fields.name) || card.data?.name || "").trim();
    const saved = await post("/api/characters/import", {
      card: { ...baseCard, data: { ...(baseCard.data || {}), ...edit.fields } },
      replace_existing: true,
    });
    const avRes = await applyAvatarChange(saved.id, edit.avatar);
    setState({
      characters: (avRes && avRes.characters) || saved.characters || state.characters,
      active_character: saved.active_character || state.active_character,
      active_characters: saved.active_characters || state.active_characters,
    });
    toast(saved.updated ? t("wizard.card_edited", [cardName]) : t("ch.created"), "ok");
  } catch (e) {
    toastError(e);
  }
}

/* ---------------------------------------------------------------- wiring */

function setMode(m) {
  mode = m;
  document
    .querySelectorAll(".wiz-tab")
    .forEach((b) => b.classList.toggle("active", b.dataset.wmode === m));
  document.getElementById("wiz-chat-panel").classList.toggle("active", m === "chat");
  document.getElementById("wiz-form-panel").classList.toggle("active", m === "form");
  if (m === "form") renderForm();
  else {
    renderWizChat(true);
    autosizeWiz();
    syncWizComposerSpace();
  }
}

export function initWizard(context) {
  ctx = context || {};
  chatMsgsEl = document.getElementById("wiz-chat-msgs");
  chatInputEl = document.getElementById("wiz-chat-input");
  chatSendBtn = document.getElementById("btn-wiz-chat-send");
  chatStopBtn = document.getElementById("btn-wiz-chat-stop");
  wizMicBtn = document.getElementById("btn-wiz-mic");
  if (isDictationSupported()) {
    wizMicBtn.classList.remove("hidden");
    const syncMic = (active) => {
      wizDictating = active;
      wizMicBtn.classList.toggle("recording", active);
      const title = t(active ? "dictation.stop" : "dictation.start");
      wizMicBtn.title = title;
      wizMicBtn.setAttribute("aria-label", title);
    };
    syncMic(false);
    wizDictation = createDictation({
      onText: (text) => {
        chatInputEl.value = text;
        autosizeWiz();
      },
      onState: syncMic,
      onError: (code) => {
        toast(t(code === "denied" ? "dictation.denied" : "dictation.error"), "error");
      },
    });
    wizMicBtn.addEventListener("click", () => {
      if (busy || !wizDictation) return;
      if (wizDictating) {
        wizDictation.stop();
      } else {
        stopSpeech();
        wizDictation.start(speechLang(state.config), chatInputEl.value);
      }
    });
  } else {
    wizMicBtn.classList.add("hidden");
  }
  formPanelEls = {
    progress: document.getElementById("wiz-progress"),
    question: document.getElementById("wiz-question"),
    answer: document.getElementById("wiz-answer"),
    next: document.getElementById("btn-wiz-next"),
    back: document.getElementById("btn-wiz-back"),
  };

  wqueue = createQueue({
    container: document.getElementById("wiz-queue"),
    onSend: sendWizText,
    onRestore: (text) => {
      chatInputEl.value = text;
      autosizeWiz();
      chatInputEl.focus();
    },
  });

  document
    .querySelectorAll(".wiz-tab")
    .forEach((b) => b.addEventListener("click", () => setMode(b.dataset.wmode)));
  chatSendBtn.addEventListener("click", sendWizChat);
  chatStopBtn.addEventListener("click", () => {
    if (!busy) return;
    post("/api/stop", {}).catch(() => {});
  });
  chatInputEl.addEventListener("input", autosizeWiz);
  chatInputEl.addEventListener("keydown", (e) => {
    // Ctrl/Meta+Enter parks the message in the queue instead of sending it
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      const text = chatInputEl.value.trim();
      if (!text) return;
      chatInputEl.value = "";
      autosizeWiz();
      wqueue.enqueue(text);
      wizDrain();
      return;
    }
    if (e.key === "Enter" && !e.shiftKey && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      sendWizChat();
    }
  });
  formPanelEls.next.addEventListener("click", nextStep);
  formPanelEls.back.addEventListener("click", backStep);
  document.getElementById("btn-wiz-finish").addEventListener("click", finishWizard);
  document.getElementById("btn-wiz-reset").addEventListener("click", resetWizard);
  document.getElementById("btn-wiz-char").addEventListener("click", makeCharCard);
  document.addEventListener("click", (e) => {
    if (openWizTools && !openWizTools.contains(e.target)) closeWizTools();
  });

  window.addEventListener("resize", () => {
    autosizeWiz();
    syncWizComposerSpace();
  });
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", () => {
      autosizeWiz();
      syncWizComposerSpace();
    });
  }
  chatMsgsEl.addEventListener("scroll", wizOnScroll);
  chatMsgsEl.addEventListener(
    "wheel",
    (e) => {
      if (e.deltaY < 0) wizAutoScroll = false;
    },
    { passive: true },
  );
  let wizTouchY = 0;
  chatMsgsEl.addEventListener(
    "touchstart",
    (e) => {
      wizTouchY = (e.touches && e.touches[0] && e.touches[0].clientY) || 0;
    },
    { passive: true },
  );
  chatMsgsEl.addEventListener(
    "touchmove",
    (e) => {
      const y = (e.touches && e.touches[0] && e.touches[0].clientY) || 0;
      if (y > wizTouchY + 3) wizAutoScroll = false;
    },
    { passive: true },
  );
  const wizDock = document.querySelector("#wiz-chat-panel .composer-dock");
  if (wizDock && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(syncWizComposerSpace).observe(wizDock);
  }
  syncWizComposerSpace();
  autosizeWiz();
}

export function renderWizard() {
  const spellLang = storyLanguage();
  if (chatInputEl) chatInputEl.lang = spellLang;
  if (formPanelEls.answer) formPanelEls.answer.lang = spellLang;
  // resume position from the server state (only when stepping in fresh)
  const wiz = state.wizard || {};
  if (!wiz.active && displayStep === 0 && wiz.step) displayStep = wiz.step;
  renderWizChat(false);
  if (mode === "form") renderForm();

  // mode-aware hints: a roleplay wizard prepares a hero and a session,
  // a story wizard prepares a world and a plot
  const rp = state.mode === "roleplay";
  const hintEl = document.querySelector("#wiz-chat-panel .wiz-hint");
  if (hintEl) hintEl.textContent = t(rp ? "wizard.chat_hint_rp" : "wizard.chat_hint");
  const touchPh = isTouchUi();
  chatInputEl.placeholder = t(
    rp
      ? touchPh
        ? "wizard.chat_ph_rp_short"
        : "wizard.chat_ph_rp"
      : touchPh
        ? "wizard.chat_ph_short"
        : "wizard.chat_ph",
  );

  const finishBtn = document.getElementById("btn-wiz-finish");
  finishBtn.disabled = false;
  finishBtn.classList.remove("hidden");
  autosizeWiz();
  syncWizComposerSpace();
}
