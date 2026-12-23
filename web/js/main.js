/* Lorewick — entry point: theme, i18n, navigation, profiles, status
   polling, and the wiring that ties the views to the store. */

import { get, post } from "./api.js";
import { applyFontScale, applyTextWidth } from "./display.js";
import { t, setLang, applyI18n } from "./i18n.js";
import { state, setState, subscribe, refresh, applyState, bumpLang } from "./store.js";
import { toast, toastError, formModal, confirmModal } from "./ui.js";
import { initChat, renderChat } from "./views/chat.js";
import { initLorebook, renderLorebook } from "./views/lorebook.js";
import { initWizard, renderWizard } from "./views/wizard.js";
import { initSettings, renderSettings } from "./views/settings.js";
import { initWallpaper } from "./wallpaper.js";
import { initTooltips } from "./tooltip.js";
import { initTypeToFocus } from "./typefocus.js";
import { initPwa } from "./pwa.js";
import { hydrateIcons, iconEl, setIcon } from "./icons.js";

const RENDER = {
  chat: renderChat,
  lorebook: renderLorebook,
  wizard: renderWizard,
  settings: renderSettings,
};

/* Mobile: track the visual viewport so the composer never hides under the
   on-screen keyboard (--app-height is used by .app in CSS). */
function syncViewportHeight() {
  const h = (window.visualViewport && window.visualViewport.height) || window.innerHeight;
  document.documentElement.style.setProperty("--app-height", h + "px");
}
syncViewportHeight();
window.addEventListener("resize", syncViewportHeight);
window.addEventListener("orientationchange", syncViewportHeight);
if (window.visualViewport) {
  window.visualViewport.addEventListener("resize", syncViewportHeight);
  window.visualViewport.addEventListener("scroll", syncViewportHeight);
}

/* ---------------------------------------------------------------- views */

const VIEW_ORDER = ["chat", "lorebook", "wizard", "settings"];

function setView(name) {
  if (!RENDER[name]) return;
  setState({ view: name });
  document
    .querySelectorAll(".nav-btn")
    .forEach((b) => b.classList.toggle("active", b.dataset.view === name));
  document
    .querySelectorAll(".view")
    .forEach((v) => v.classList.toggle("active", v.id === "view-" + name));
  RENDER[name]();
  scheduleViewHeadFit();
  if (name === "chat") document.getElementById("input")?.focus();
}

/* ------------------------------------------------- view-head title fitting
   On narrow screens a view title ("Roleplay", "Settings", "World & characters"…)
   next to its right-hand action frame has no room. Instead of squeezing or
   wrapping the controls, hide the title completely when title + actions do not
   fit in the header row. Runs for every view and mode; updated on resize,
   language/state text changes, toggled action buttons and view switches. */
let viewHeadFitRaf = 0;
let viewHeadFitReady = false;
const titleMeasureCanvas = document.createElement("canvas");

function titleNaturalWidth(h1) {
  if (!h1.classList.contains("title-hidden")) {
    return h1.getBoundingClientRect().width;
  }
  const cs = getComputedStyle(h1);
  const ctx = titleMeasureCanvas.getContext("2d");
  if (!ctx) return 0;
  ctx.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  const text = h1.textContent || "";
  const spacing = parseFloat(cs.letterSpacing) || 0;
  return ctx.measureText(text).width + Math.max(0, text.length - 1) * spacing;
}

function actionsNaturalWidth(actions) {
  if (!actions) return 0;
  const cs = getComputedStyle(actions);
  if (cs.display === "none") return 0;
  const gap = parseFloat(cs.columnGap) || parseFloat(cs.gap) || 0;
  let width =
    (parseFloat(cs.paddingLeft) || 0) +
    (parseFloat(cs.paddingRight) || 0) +
    (parseFloat(cs.borderLeftWidth) || 0) +
    (parseFloat(cs.borderRightWidth) || 0);
  let count = 0;
  for (const child of actions.children) {
    if (child.classList.contains("sr-only") || child.hidden || child.classList.contains("hidden"))
      continue;
    const ccs = getComputedStyle(child);
    if (ccs.display === "none" || ccs.visibility === "hidden" || ccs.position === "absolute")
      continue;
    const r = child.getBoundingClientRect();
    if (r.width <= 0 && r.height <= 0) continue;
    width += r.width + (count ? gap : 0);
    count += 1;
  }
  return width;
}

function fitViewHeadTitle(head) {
  const h1 = head.querySelector(":scope > h1");
  if (!h1) return;
  if (head.offsetParent === null) {
    h1.classList.remove("title-hidden");
    return;
  }
  const actions = head.querySelector(":scope > .head-actions");
  if (!actions) {
    h1.classList.remove("title-hidden");
    return;
  }
  const cs = getComputedStyle(head);
  const available =
    head.clientWidth - (parseFloat(cs.paddingLeft) || 0) - (parseFloat(cs.paddingRight) || 0);
  const gap = parseFloat(cs.columnGap) || parseFloat(cs.gap) || 0;
  const needed = titleNaturalWidth(h1) + gap + actionsNaturalWidth(actions);
  const hide = needed > available + 0.5;
  if (hide !== h1.classList.contains("title-hidden")) {
    h1.classList.toggle("title-hidden", hide);
  }
}

function syncViewHeadTitles() {
  document.querySelectorAll(".view-head").forEach(fitViewHeadTitle);
}

function scheduleViewHeadFit() {
  if (viewHeadFitRaf) return;
  viewHeadFitRaf = requestAnimationFrame(() => {
    viewHeadFitRaf = 0;
    syncViewHeadTitles();
  });
}

function initViewHeadFit() {
  if (viewHeadFitReady) return;
  viewHeadFitReady = true;
  const heads = [...document.querySelectorAll(".view-head")];
  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(scheduleViewHeadFit);
    for (const head of heads) {
      ro.observe(head);
      const actions = head.querySelector(":scope > .head-actions");
      if (actions) ro.observe(actions);
    }
  }
  if (typeof MutationObserver !== "undefined") {
    const mo = new MutationObserver(scheduleViewHeadFit);
    for (const head of heads) {
      mo.observe(head, {
        subtree: true,
        childList: true,
        characterData: true,
        attributes: true,
        attributeFilter: ["class", "style", "hidden"],
      });
    }
  }
  window.addEventListener("resize", scheduleViewHeadFit);
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", scheduleViewHeadFit);
  }
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(scheduleViewHeadFit).catch(() => {});
  }
  syncViewHeadTitles();
}

function isEditingTarget(el) {
  if (!el) return false;
  const tag = el.tagName ? el.tagName.toLowerCase() : "";
  return tag === "input" || tag === "textarea" || tag === "select" || el.isContentEditable === true;
}

function activeScrollEl() {
  const view = state.view;
  if (view === "chat") return document.getElementById("messages");
  if (view === "lorebook") {
    return document.querySelector("#view-lorebook .view-scroll");
  }
  if (view === "wizard") {
    const chatPanel = document.getElementById("wiz-chat-panel");
    if (chatPanel && chatPanel.classList.contains("active")) {
      return document.getElementById("wiz-chat-msgs");
    }
    return document.querySelector("#wiz-form-panel .view-scroll");
  }
  if (view === "settings") {
    return document.querySelector("#view-settings .view-scroll");
  }
  return null;
}

/* Global keyboard navigation:
   - Ctrl/Cmd + ↑/↓ switches views (chat → world → wizard → settings);
   - plain ↑/↓ (and Shift+↑/↓) scroll the active view unless editing a field. */
document.addEventListener("keydown", (e) => {
  const lock = document.getElementById("lockscreen");
  if (lock && !lock.classList.contains("hidden")) return;
  if (document.querySelector(".modal-backdrop")) return;
  const ctrl = e.ctrlKey || e.metaKey;
  if (ctrl && !e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
    e.preventDefault();
    const active = document.activeElement;
    if (!isEditingTarget(active) && active && typeof active.blur === "function") {
      active.blur();
    }
    const idx = VIEW_ORDER.indexOf(state.view);
    const delta = e.key === "ArrowDown" ? 1 : -1;
    const next = VIEW_ORDER[(idx + delta + VIEW_ORDER.length) % VIEW_ORDER.length];
    setView(next);
    return;
  }
  if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
  if (isEditingTarget(document.activeElement)) return;
  // A previously clicked button keeps keyboard focus; blur it so arrow
  // scrolling never paints a focus frame around it.
  const active = document.activeElement;
  if (active && active !== document.body && typeof active.blur === "function") {
    active.blur();
  }
  const scroller = activeScrollEl();
  if (!scroller) return;
  e.preventDefault();
  const delta = Math.max(20, Math.round((scroller.clientHeight || 400) * 0.2));
  scroller.scrollBy({
    top: e.key === "ArrowDown" ? delta : -delta,
    behavior: "smooth",
  });
});

/* A pointer click on a button should not leave it focused: otherwise the
   next Shift press makes Chrome match :focus-visible and paints a ring in
   the sidebar / other tabs. Keyboard activation (detail === 0) keeps focus
   and its ring for accessibility. */
document.addEventListener("click", (e) => {
  if (!e.detail) return;
  const target = e.target;
  const btn = target && typeof target.closest === "function" ? target.closest("button") : null;
  if (btn) btn.blur();
});

function renderAll() {
  for (const fn of Object.values(RENDER)) {
    try {
      fn();
    } catch (e) {
      console.error(e);
    }
  }
}

/* ---------------------------------------------------------------- theme */

/* The OS preference comes from the server on Linux (XDG portal / gsettings,
   same source OpenCode uses) because some browsers on Cinnamon/Mint do not
   propagate GTK dark-theme changes into prefers-color-scheme. Elsewhere —
   or if the probe has no answer — the browser media query is the fallback. */
let serverTheme = null; // "dark" | "light" | null

async function refreshServerTheme() {
  if (lockVisible()) return false;
  try {
    const r = await get("/api/system-theme");
    const next = r && (r.theme === "dark" || r.theme === "light") ? r.theme : null;
    const changed = next !== serverTheme;
    serverTheme = next;
    return changed;
  } catch (_) {
    serverTheme = null; // offline / old server — keep browser fallback
    return false;
  }
}

function browserPrefersDark() {
  try {
    return window.matchMedia("(prefers-color-scheme: dark)").matches;
  } catch (_) {
    return false;
  }
}

function systemPrefersDark() {
  if (serverTheme === "dark") return true;
  if (serverTheme === "light") return false;
  return browserPrefersDark();
}

function applyTheme(pref) {
  pref = pref || localStorage.getItem("cm3-theme") || "auto";
  if (pref !== "dark" && pref !== "light") pref = "auto";
  const dark = pref === "dark" || (pref === "auto" && systemPrefersDark());
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  const sel = document.getElementById("cfg-theme");
  if (sel) sel.value = pref;
  syncThemeBtn();
}

/* Sun/moon quick toggle in the sidebar: one click flips to the other theme
   and stores it explicitly (leaves "auto"); the icon shows the theme you
   would switch TO (sun while dark, moon while light). */
function syncThemeBtn() {
  const b = document.getElementById("btn-theme");
  if (!b) return;
  const dark = document.documentElement.dataset.theme === "dark";
  setIcon(b, dark ? "sun" : "moon");
  b.title = t(dark ? "theme.to_light" : "theme.to_dark");
  b.setAttribute("aria-label", b.title); // P1-15: emoji is not a name
}

let themeProbe = false;
async function resyncTheme() {
  if (lockVisible()) return;
  if ((localStorage.getItem("cm3-theme") || "auto") !== "auto") return;
  if (!themeProbe) {
    themeProbe = true;
    try {
      await refreshServerTheme();
    } finally {
      themeProbe = false;
    }
  }
  const want = systemPrefersDark() ? "dark" : "light";
  if (document.documentElement.dataset.theme !== want) applyTheme("auto");
}

/* Follow the OS light/dark setting while the preference is "auto".
   Server probe covers desktops where the browser media query lags; the
   MediaQueryList listener is the cross-platform fallback and reacts at once
   where it works. Re-check on focus/visibility and every few seconds because
   browsers/desktops do not always deliver the change event. */
try {
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  if (typeof mq.addEventListener === "function") {
    mq.addEventListener("change", resyncTheme);
  } else if (typeof mq.addListener === "function") {
    mq.addListener(resyncTheme);
  }
} catch (_) {
  /* matchMedia unavailable — manual theme still works */
}
setInterval(resyncTheme, 3000);
/* safety net: if the tab was hidden while the OS flipped (or the event was
   missed after sleep), re-check on focus / becoming visible instead of
   staying stale until the next manual toggle */
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) resyncTheme();
});
window.addEventListener("focus", resyncTheme);

/* ---------------------------------------------------------------- config
   Called by the settings view after a save: language may change the whole
   UI, so re-localize static markup and bump the view signatures. */

function applyConfig(cfg) {
  const before = document.documentElement.lang;
  setLang(cfg.lang);
  applyI18n();
  syncThemeBtn();
  setState({ config: cfg });
  if (before !== document.documentElement.lang) bumpLang();
  updateStatus();
  pollStatus(); // the chip shows the model + reasoning level — refresh both
}

/* ---------------------------------------------------------------- profiles */

let profileMenuOpen = false;
let pendingProfileId = "";

function profileModeIcon(p) {
  return p && p.mode === "roleplay" ? "dice" : "book-open";
}

function profileMenuOptions() {
  const menu = document.getElementById("profile-menu");
  return menu ? Array.from(menu.querySelectorAll(".profile-option")) : [];
}

function focusProfileOption(step) {
  const opts = profileMenuOptions();
  if (!opts.length) return;
  const idx = opts.indexOf(document.activeElement);
  const next =
    idx === -1 ? (step >= 0 ? 0 : opts.length - 1) : (idx + step + opts.length) % opts.length;
  opts[next].focus();
}

function openProfileMenu(focusMode) {
  if (state.busy) return;
  const trigger = document.getElementById("profile-trigger");
  const menu = document.getElementById("profile-menu");
  if (!trigger || !menu) return;
  profileMenuOpen = true;
  menu.hidden = false;
  trigger.setAttribute("aria-expanded", "true");
  if (focusMode) {
    const opts = profileMenuOptions();
    const target =
      focusMode === "active"
        ? opts.find((o) => o.dataset.id === state.active_profile) || opts[0]
        : opts[0];
    if (target) target.focus();
  }
}

function closeProfileMenu(focusTrigger) {
  const trigger = document.getElementById("profile-trigger");
  const menu = document.getElementById("profile-menu");
  profileMenuOpen = false;
  if (menu) menu.hidden = true;
  if (trigger) trigger.setAttribute("aria-expanded", "false");
  if (focusTrigger && trigger) trigger.focus();
}

async function chooseProfile(id, keyboard) {
  const trigger = document.getElementById("profile-trigger");
  closeProfileMenu(false);
  if (keyboard && trigger) trigger.focus();
  if (!id || id === state.active_profile) return;
  pendingProfileId = id;
  try {
    applyState(await post("/api/profile/switch", { id }));
  } catch (e) {
    // The server refuses a switch while a generation is running (409):
    // keep the current story active and close the picker.
    pendingProfileId = "";
    toastError(e);
    return;
  }
  pendingProfileId = "";
}

function initProfiles() {
  const trigger = document.getElementById("profile-trigger");
  const menu = document.getElementById("profile-menu");
  const picker = trigger ? trigger.closest(".profile-picker") : null;

  trigger.addEventListener("click", () => {
    if (state.busy) return;
    if (profileMenuOpen) closeProfileMenu(false);
    else openProfileMenu("active");
  });
  trigger.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      e.stopPropagation();
      if (!profileMenuOpen) openProfileMenu("active");
      else focusProfileOption(e.key === "ArrowDown" ? 1 : -1);
    } else if (e.key === "Escape" && profileMenuOpen) {
      e.preventDefault();
      e.stopPropagation();
      closeProfileMenu(true);
    }
  });
  menu.addEventListener("keydown", (e) => {
    if (!profileMenuOpen) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      e.stopPropagation();
      focusProfileOption(e.key === "ArrowDown" ? 1 : -1);
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      e.stopPropagation();
      const opts = profileMenuOptions();
      const target = e.key === "Home" ? opts[0] : opts[opts.length - 1];
      if (target) target.focus();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeProfileMenu(true);
    } else if (e.key === "Tab") {
      setTimeout(() => {
        if (profileMenuOpen && picker && !picker.contains(document.activeElement)) {
          closeProfileMenu(false);
        }
      }, 0);
    }
  });
  document.addEventListener("pointerdown", (e) => {
    if (profileMenuOpen && picker && !picker.contains(e.target)) {
      closeProfileMenu(false);
    }
  });
  if (picker) {
    picker.addEventListener("focusout", () => {
      setTimeout(() => {
        if (profileMenuOpen && !picker.contains(document.activeElement)) {
          closeProfileMenu(false);
        }
      }, 0);
    });
  }

  document.getElementById("btn-profile-new").addEventListener("click", async () => {
    const r = await formModal({
      title: t("profile.new_chat"),
      fields: [
        {
          name: "mode",
          label: t("profile.mode_label"),
          type: "cards",
          value: "story",
          options: [
            {
              value: "story",
              icon: "book-open",
              label: t("profile.mode_story"),
              desc: t("profile.mode_story_desc"),
            },
            {
              value: "roleplay",
              icon: "dice",
              label: t("profile.mode_roleplay"),
              desc: t("profile.mode_roleplay_desc"),
            },
          ],
        },
        {
          name: "name",
          label: t("profile.name_label"),
          value: "",
          placeholder: t("profile.name_ph"),
        },
      ],
      submitLabel: t("profile.create"),
      wide: true,
    });
    if (!r) return;
    try {
      applyState(await post("/api/profile/create", { name: r.name, mode: r.mode }));
      toast(t("profile.created"), "ok");
    } catch (e) {
      toastError(e);
    }
  });

  /* A just-picked profile can still be switching, and state can lag the
     choice — delete/rename must not act on a stale id (that once deleted the
     wrong profile entirely). */
  const currentProfileId = () => {
    const v = pendingProfileId || state.active_profile;
    return v && state.profiles.some((p) => p.id === v) ? v : state.active_profile;
  };

  document.getElementById("btn-profile-rename").addEventListener("click", async () => {
    const id = currentProfileId();
    const cur = state.profiles.find((p) => p.id === id);
    const r = await formModal({
      title: t("profile.rename"),
      fields: [{ name: "name", label: t("profile.name_label"), value: cur?.name || "" }],
    });
    if (!r) return;
    try {
      applyState(await post("/api/profile/rename", { id, name: r.name }));
      toast(t("profile.renamed"), "ok");
    } catch (e) {
      toastError(e);
    }
  });

  document.getElementById("btn-profile-del").addEventListener("click", async () => {
    const id = currentProfileId();
    const cur = state.profiles.find((p) => p.id === id);
    // name the victim in the confirm so a mismatch is visible before it's too late
    const label = cur?.name ? "«" + cur.name + "»: " : "";
    if (!(await confirmModal(label + t("profile.confirm_delete"), t("profile.delete")))) return;
    try {
      applyState(await post("/api/profile/delete", { id }));
      toast(t("profile.deleted"), "ok");
    } catch (e) {
      toastError(e);
    }
  });
}

function renderProfiles() {
  const trigger = document.getElementById("profile-trigger");
  const menu = document.getElementById("profile-menu");
  if (!trigger || !menu) return;
  const ico = document.getElementById("profile-trigger-ico");
  const nameEl = document.getElementById("profile-trigger-name");
  const sig =
    state.profiles.map((p) => p.id + p.name + (p.mode || "story")).join("|") +
    "#" +
    state.active_profile +
    "#" +
    (state.busy ? "busy" : "idle");
  if (trigger.dataset.sig === sig) return;
  trigger.dataset.sig = sig;
  const busy = !!state.busy;
  trigger.disabled = busy;
  const active = state.profiles.find((p) => p.id === state.active_profile) || state.profiles[0];
  if (ico) setIcon(ico, profileModeIcon(active));
  if (nameEl) nameEl.textContent = active ? active.name || active.id : t("profile.title");
  trigger.title = t("profile.title");
  menu.innerHTML = "";
  for (const p of state.profiles) {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "profile-option" + (p.id === state.active_profile ? " active" : "");
    item.dataset.id = p.id;
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", p.id === state.active_profile ? "true" : "false");
    const icon = document.createElement("span");
    icon.className = "profile-option-ico";
    icon.setAttribute("aria-hidden", "true");
    icon.replaceChildren(iconEl(profileModeIcon(p)));
    const label = document.createElement("span");
    label.className = "profile-option-name";
    label.textContent = p.name || p.id;
    const check = document.createElement("span");
    check.className = "profile-option-check";
    check.setAttribute("aria-hidden", "true");
    check.textContent = "✓";
    item.append(icon, label, check);
    item.addEventListener("click", (e) => chooseProfile(p.id, e.detail === 0));
    menu.appendChild(item);
  }
  if (busy && profileMenuOpen) closeProfileMenu(false);
}

/* ---------------------------------------------------------------- status
   Light polling: connection health + sizes. A full /api/state refresh only
   when the server disagrees with what we hold (another tab, a job, …). */

let lastStatus = null;

/* Short model name for the sidebar chip: the last "/" segment with
   quantization suffixes trimmed and long ids truncated. Conservative on
   purpose — only real quantization tokens (GGUF, UD-…, IQ…, Q4_K_M, FP16,
   AWQ, …), never parts of model names (E4B, MTP, QAT, … stay intact). */
function shortModel(id) {
  let s =
    String(id || "")
      .split("/")
      .pop() || "";
  let prev;
  do {
    prev = s;
    s = s.replace(
      /[-:_ ]?(GGUF|UD[-_][\w.]+|IQ\d[\w.]*|Q\d[\w.]*|FP\d[\w.]*|BF\d[\w.]*|AWQ|GPTQ)$/i,
      "",
    );
  } while (s !== prev && s);
  return s.length > 30 ? s.slice(0, 30) + "…" : s;
}

/* One compact status line at the bottom of the sidebar: dot + short model id
   + thinking level + connection state (the two former lines merged on the
   user's request). The line is a button: click → connection settings. */
function updateStatus() {
  const dot = document.getElementById("status-dot");
  const txt = document.getElementById("model-chip-txt");
  const chip = document.getElementById("model-chip");
  if (!dot || !txt || !chip) return;
  dot.className =
    "dot " + (state.busy ? "busy" : lastStatus && lastStatus.provider_online ? "on" : "off");
  const conn = state.busy
    ? t("status.busy")
    : lastStatus
      ? lastStatus.provider_online
        ? t("status.online")
        : t("status.offline")
      : t("status.connecting");
  const id = (lastStatus && lastStatus.model) || (state.config && state.config.model) || "";
  const r = lastStatus && lastStatus.reasoning;
  // two forms of the thinking mode: a short word for the chip line, and a
  // labelled phrase for the tooltip ("Thinking mode: on", "Reasoning
  // effort: high", …) — the full line below
  let thinkShort = "",
    thinkFull = "";
  if (r) {
    if (r.kind === "effort") {
      thinkShort = r.value ? t("settings.reasoning_" + r.value) : t("status.think_auto");
      thinkFull = t("settings.reasoning_effort") + ": " + thinkShort;
    } else {
      thinkShort =
        r.value === true
          ? t("status.think_on")
          : r.value === false
            ? t("status.think_off")
            : t("status.think_auto");
      thinkFull = t("settings.thinking") + ": " + thinkShort;
    }
  }
  let head = id ? shortModel(id) : "";
  if (head && thinkShort) head += " · " + thinkShort;
  txt.textContent = head ? head + " · " + conn : conn;
  // tooltip: the whole line uncut — the full model id (the part the chip
  // frame clips) plus the thinking mode and the connection state
  const full = [id, thinkFull || "", conn].filter(Boolean).join(" · ");
  chip.title = full || conn;
  chip.setAttribute("aria-label", chip.title);
}

async function pollStatus() {
  if (lockVisible()) return;
  try {
    const s = await get("/api/status");
    lastStatus = s;
    const worldChars =
      (state.characters || []).length +
      (state.mode === "roleplay" && state.player_character ? 1 : 0);
    const wc = (s.lorebook_len || 0) + (s.characters_len || 0);
    document.getElementById("lb-count").textContent = wc || "";
    updateStatus();
    resyncTheme();
    if (
      s.history_len !== state.history.length ||
      s.lorebook_len !== state.lorebook.length ||
      s.characters_len !== worldChars ||
      s.active_profile !== state.active_profile ||
      (s.profiles || 0) !== state.profiles.length
    ) {
      await refresh();
    }
  } catch (_) {
    lastStatus = null;
    updateStatus(); // server unreachable — show offline, keep working locally
  }
}

/* ---------------------------------------------------------------- sidebar */

/* Phones and small tablets (the CSS overlay breakpoint): the sidebar starts
   collapsed so the chat gets the full width, and picking a view closes it
   again automatically. The saved desktop preference is never overwritten by
   the auto-collapse. */
const SMALL_W = 760;
const isSmall = () => window.innerWidth <= SMALL_W;

function initSidebar() {
  const saved = localStorage.getItem("cm3-side");
  if (saved === "collapsed" || (!saved && isSmall())) {
    document.body.classList.add("side-collapsed");
  }
  document.getElementById("btn-collapse").addEventListener("click", () => {
    const collapse = !document.body.classList.contains("side-collapsed");
    document.body.classList.toggle("side-collapsed", collapse);
    localStorage.setItem("cm3-side", collapse ? "collapsed" : "open");
    syncSideToggle();
  });
  document.addEventListener("cm3-lang", syncSideToggle);
  syncSideToggle();
}

/* The single hide/show handle keeps its place at the vertical centre of the
   sidebar; only its tooltip follows the panel state (the chevron flip is pure
   CSS on body.side-collapsed, so the button never jumps between positions). */
function syncSideToggle() {
  const btn = document.getElementById("btn-collapse");
  if (!btn) return;
  btn.title = document.body.classList.contains("side-collapsed")
    ? t("sidebar.show")
    : t("sidebar.hide");
  btn.setAttribute("aria-label", btn.title); // P1-15: SVG-only button
}

/* ---------------------------------------------------------------- lock
   The interface lock: a neutral password screen in front of everything.
   While locked the server answers 423 to every /api/* call, so this screen
   is all there is to show — and the tab title + favicon go neutral too, so
   a glance at the window does not reveal which app is behind it. */

const ORIGINAL_TITLE = document.title;
const ORIGINAL_FAV = document.querySelector('link[rel="icon"]')?.getAttribute("href") || "";
const NEUTRAL_FAV =
  "data:image/svg+xml," +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">' +
      '<rect x="3" y="7" width="10" height="7" rx="2" fill="none" stroke="#8a8a92" stroke-width="1.5"/>' +
      '<path d="M5.5 7V5.4a2.5 2.5 0 0 1 5 0V7" fill="none" stroke="#8a8a92" stroke-width="1.5"/></svg>',
  );

let booted = false;

function lockVisible() {
  const s = document.getElementById("lockscreen");
  return !!s && !s.classList.contains("hidden");
}

function showLock() {
  const s = document.getElementById("lockscreen");
  if (!s) return;
  // A background 423 (theme/status probe) can raise this event while the
  // lock screen is already on screen. Re-running the reset would wipe the
  // password the user is typing mid-code — preserve it and leave focus alone.
  if (lockVisible()) return;
  document.title = "Lorewick";
  const fav = document.querySelector('link[rel="icon"]');
  if (fav) fav.href = NEUTRAL_FAV;
  // inert keeps Tab and screen readers out of the app behind the lock
  // (the lock screen, toasts and modals live outside .app and stay usable)
  const app = document.querySelector(".app");
  if (app) app.inert = true;
  s.classList.remove("hidden");
  const inp = document.getElementById("lock-pass");
  inp.value = "";
  setTimeout(() => {
    if (lockVisible()) inp.focus();
  }, 60);
}

function hideLock() {
  const app = document.querySelector(".app");
  if (app) app.inert = false;
  document.getElementById("lockscreen").classList.add("hidden");
  document.title = ORIGINAL_TITLE;
  const fav = document.querySelector('link[rel="icon"]');
  if (fav) fav.href = ORIGINAL_FAV;
}

async function tryUnlock() {
  const inp = document.getElementById("lock-pass");
  const pw = inp.value;
  if (!pw) return;
  try {
    await post("/api/lock/unlock", { password: pw });
  } catch (_) {
    inp.value = "";
    const box = document.querySelector(".lock-box");
    box.classList.remove("shake");
    void box.offsetWidth; // restart the animation
    box.classList.add("shake");
    inp.focus();
    return;
  }
  hideLock();
  if (!booted) await boot();
  else {
    await refresh();
    renderAll();
  } // was locked mid-session: just sync up
}

function initLock() {
  document.getElementById("lock-go").addEventListener("click", tryUnlock);
  document.getElementById("lock-pass").addEventListener("keydown", (e) => {
    if (e.key === "Enter") tryUnlock();
  });
  // any 423 from the API (another tab locked the app, the server restarted
  // into a locked state…) raises the screen wherever we are
  window.addEventListener("cm3-locked", showLock);
  document.getElementById("btn-lock").addEventListener("click", async () => {
    try {
      await post("/api/lock/lock", {});
      showLock();
    } catch (e) {
      toastError(e);
    }
  });
}

/* The sidebar lock button only makes sense with a password on disk. */
function renderLockBtn() {
  const b = document.getElementById("btn-lock");
  if (b) b.classList.toggle("hidden", !(state.lock && state.lock.configured));
}

/* ---------------------------------------------------------------- boot */

async function init() {
  hydrateIcons();
  applyFontScale();
  applyTextWidth();
  applyTheme();
  // sun/moon quick toggle: one click stores an explicit light/dark choice
  document.getElementById("btn-theme").addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme === "dark";
    const pref = dark ? "light" : "dark";
    localStorage.setItem("cm3-theme", pref);
    applyTheme(pref);
  });
  initLock();
  initTypeToFocus(); // typing anywhere on the lock screen lands in #lock-pass
  // the lock check comes first: /api/lock/status is the one endpoint that
  // answers while locked. When locked, nothing else boots — every other
  // call would answer 423.
  let lk = null;
  try {
    lk = await get("/api/lock/status");
  } catch (_) {
    /* offline */
  }
  if (lk && lk.locked) {
    showLock();
    return;
  }
  await boot();
}

async function boot() {
  await refreshServerTheme();
  applyTheme(); // resolve "auto" with the server-side OS probe before paint
  await refresh();
  // Palette style (day/night comes from the theme attribute above). It
  // belongs to the story now: carry the old browser-only choice onto the
  // active profile once (migration), then the profile's own field decides.
  const legacyPal = localStorage.getItem("cm3-palette");
  localStorage.removeItem("cm3-palette");
  const profOf = () => (state.profiles || []).find((p) => p.id === state.active_profile);
  let pal = (profOf() && profOf().palette) || "everyday";
  if (legacyPal && legacyPal !== pal) {
    try {
      applyState(await post("/api/profile/appearance", { palette: legacyPal }));
      pal = (profOf() && profOf().palette) || legacyPal;
    } catch (_) {
      /* offline: keep the profile's own choice for now */
    }
  }
  document.documentElement.dataset.palette = pal;
  setLang(state.config.lang);
  applyI18n();
  syncThemeBtn(); // title strings follow the language switch

  initChat({ goView: setView });
  initLorebook({ goView: setView });
  initWizard({ goView: setView });
  initSettings({ goView: setView, applyConfig, applyTheme, resyncTheme });
  initViewHeadFit();
  initWallpaper();
  initTooltips();
  initTypeToFocus();
  initProfiles();
  initSidebar();
  // the model chip is the shortcut to the connection settings
  document.getElementById("model-chip").addEventListener("click", () => setView("settings"));

  document.querySelectorAll(".nav-btn").forEach((b) =>
    b.addEventListener("click", () => {
      setView(b.dataset.view);
      // small screens: the sidebar is an overlay — close it after the pick
      // (no localStorage write: the desktop preference stays untouched)
      if (isSmall()) document.body.classList.add("side-collapsed");
    }),
  );

  subscribe(() => {
    renderProfiles();
    renderLockBtn();
    renderAll();
  });
  // the initial refresh() happened before subscribe() was armed — paint the
  // profile picker explicitly, or a fresh page starts with an empty one
  renderProfiles();
  renderLockBtn();
  renderAll();
  updateStatus();

  pollStatus();
  setInterval(pollStatus, 15000);

  document.getElementById("input")?.focus();
  // only now is the app fully initialised: a boot() that threw above leaves
  // booted false, so a later unlock / retry re-runs the whole init instead of
  // taking the "just sync up" path with undefined view elements
  booted = true;
}

let bootRetryTimer = null;
function retryBootLater() {
  if (bootRetryTimer || booted) return;
  // the server may still be starting up: keep retrying the boot until it
  // lands, so a page opened too early recovers on its own instead of staying
  // dead behind a toast (boot() left booted false on failure)
  bootRetryTimer = setTimeout(async () => {
    bootRetryTimer = null;
    try {
      await boot();
    } catch (_) {
      retryBootLater(); // still down — try again
    }
  }, 3000);
}

initPwa();

init().catch((e) => {
  console.error(e);
  toast(t("err.network") + " " + (e?.message || ""), "error", 9000);
  retryBootLater();
});
