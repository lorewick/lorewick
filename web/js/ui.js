/* Lorewick — UI toolkit: toasts, modals (incl. a small form builder),
   confirms and file download. No framework: DOM is built with textContent,
   and any HTML path goes through the escape-first markdown renderer. */

import { t } from "./i18n.js";
import { toggleCast } from "./cast.js";
import { storyLanguage } from "./store.js";
import { hasIcon, iconEl } from "./icons.js";

/* ---------------------------------------------------------------- toasts */

export function toast(msg, kind = "info", ms = 4200, action = null) {
  const box = document.getElementById("toasts");
  const el = document.createElement("div");
  el.className = "toast " + (kind === "error" ? "error" : kind === "ok" ? "ok" : "");
  if (action) {
    el.classList.add("with-action");
    const text = document.createElement("span");
    text.className = "toast-msg";
    text.textContent = msg;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "toast-action";
    btn.textContent = action.label || "";
    btn.addEventListener("click", () => {
      try {
        action.onClick && action.onClick();
      } finally {
        el.remove();
      }
    });
    el.append(text, btn);
  } else {
    el.textContent = msg;
  }
  box.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.3s";
    setTimeout(() => el.remove(), 320);
  }, ms);
}

export function toastError(e, key) {
  let msg = e && e.message ? e.message : String(e);
  // The server may attach a machine-readable error id (JSON field
  // "error_key" / ApiError.key, or a stream onError second argument):
  // when a translation exists, show it instead of the raw English message.
  const k = key || (e && e.key);
  if (k) {
    const tr = t(k);
    if (tr !== k) msg = tr; // no translation → keep the raw fallback
  }
  toast(msg, "error", 6000);
}

/* ---------------------------------------------------------------- clipboard */

/* Copy text with a fallback for insecure contexts: LAN access over http://
   has no navigator.clipboard, so try the async API first, then a hidden
   textarea + execCommand("copy"). Resolves true on success. */
export async function copyText(text) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (_) {
    /* permission denied / insecure context — fall through to the legacy path */
  }
  const prev = document.activeElement;
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.top = "-1000px";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  ta.setSelectionRange(0, ta.value.length);
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch (_) {
    /* execCommand unsupported — report failure */
  }
  ta.remove();
  if (prev && typeof prev.focus === "function") prev.focus();
  return ok;
}

/* ---------------------------------------------------------------- modal */

const root = () => document.getElementById("modal-root");
const modalStack = []; // backdrops of open modals, bottom → top

/* P1-16: dialog focus management, shared by formModal and confirmModal.
   Keeps Tab/Shift+Tab inside the open modal, locks background scrolling and
   restores focus to whatever had it when the modal opened (if that element
   is still in the DOM). Returns the release function done() must call. */
const FOCUSABLE = 'a[href], button, input, textarea, select, [tabindex]:not([tabindex="-1"])';

function trapFocus(modal) {
  const prev = document.activeElement;
  document.body.classList.add("modal-open");
  const onKey = (e) => {
    if (e.key !== "Tab") return;
    if (modalStack[modalStack.length - 1] !== modal.parentElement) return;
    const items = Array.from(modal.querySelectorAll(FOCUSABLE)).filter(
      (n) => !n.disabled && n.offsetParent !== null,
    );
    if (!items.length) {
      e.preventDefault();
      return;
    }
    const first = items[0];
    const last = items[items.length - 1];
    const cur = document.activeElement;
    if (!modal.contains(cur)) {
      // focus somehow sits outside (browser chrome quirks) — pull it back
      e.preventDefault();
      (e.shiftKey ? last : first).focus();
    } else if (e.shiftKey && cur === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && cur === last) {
      e.preventDefault();
      first.focus();
    }
  };
  document.addEventListener("keydown", onKey);
  return () => {
    document.removeEventListener("keydown", onKey);
    // stacked modals (rare): only free the scroll lock when the last one goes
    if (!document.querySelector(".modal-backdrop")) {
      document.body.classList.remove("modal-open");
    }
    if (prev && prev.isConnected && typeof prev.focus === "function") prev.focus();
  };
}

let modalSeq = 0; // unique title ids for aria-labelledby

/**
 * Generic modal. spec: {
 *   title, fields: [{name,label,type,value,options,placeholder,note}],
 *   submitLabel, cancelLabel, wide
 * }
 * Resolves with {name: value, …} on submit, or null on cancel/close/Esc.
 */
export function formModal(spec) {
  return new Promise((resolve) => {
    const backdrop = document.createElement("div");
    backdrop.className = "modal-backdrop";
    const modal = document.createElement("div");
    modal.className = "modal";
    if (spec.wide) modal.style.maxWidth = "680px";

    const head = document.createElement("div");
    head.className = "modal-head";
    const title = document.createElement("span");
    title.textContent = spec.title || "";
    const x = document.createElement("button");
    x.className = "icon-btn";
    x.appendChild(iconEl("x"));
    x.title = t("common.close");
    x.setAttribute("aria-label", x.title); // P1-15: emoji is not a name
    head.append(title, x);

    // P1-16: dialog semantics — screen readers announce the title, not "div"
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    title.id = "modal-title-" + ++modalSeq;
    modal.setAttribute("aria-labelledby", title.id);

    const body = document.createElement("div");
    body.className = "modal-body";
    const inputs = {};
    for (const f of spec.fields || []) {
      // "cards": a row of clickable choice cards (radio semantics) — used by
      // the new-chat dialog to pick the chat mode.
      if (f.type === "cards") {
        const wrap = document.createElement("div");
        wrap.className = "field-cards";
        if (f.label) {
          const lab = document.createElement("div");
          lab.className = "field-label";
          lab.textContent = f.label;
          wrap.appendChild(lab);
        }
        const multiple = !!f.multiple;
        const max = f.max ?? 4;
        const exclusive = new Set(
          (f.options || []).filter((o) => o && o.exclusive).map((o) => String(o.value ?? "")),
        );
        let searchEl = null;
        if (f.searchable) {
          searchEl = document.createElement("input");
          searchEl.type = "search";
          searchEl.className = "card-search";
          const label = f.searchPlaceholder || f.label || "";
          searchEl.placeholder = label;
          if (label) searchEl.setAttribute("aria-label", label);
          wrap.appendChild(searchEl);
        }
        const box = document.createElement("div");
        box.className = "card-opts" + (multiple ? " multi" : "");
        const statusEl = multiple && f.selectionLabel ? document.createElement("div") : null;
        if (statusEl) statusEl.className = "cards-status";
        const emptyEl = f.searchable && f.emptyText ? document.createElement("div") : null;
        if (emptyEl) {
          emptyEl.className = "cards-empty hidden";
          emptyEl.textContent = f.emptyText;
        }
        let chosen = multiple
          ? Array.isArray(f.value)
            ? f.value.filter(Boolean).slice()
            : []
          : (f.value ?? "");
        const visibleCards = () =>
          Array.from(box.querySelectorAll(".card-opt")).filter(
            (c) => !c.classList.contains("hidden"),
          );
        const paint = () => {
          box.querySelectorAll(".card-opt").forEach((c) => {
            const v = c.dataset.value || "";
            let on = false;
            if (multiple) {
              on = v === "" ? chosen.length === 0 : chosen.includes(v);
            } else {
              on = String(v) === String(chosen);
            }
            c.classList.toggle("selected", on);
            if (multiple) c.setAttribute("aria-pressed", on ? "true" : "false");
          });
          if (statusEl) statusEl.textContent = f.selectionLabel(chosen.length);
          if (emptyEl) emptyEl.classList.toggle("hidden", visibleCards().length > 0);
        };
        const applyFilter = () => {
          if (!searchEl) return;
          const q = searchEl.value.trim().toLowerCase();
          box.querySelectorAll(".card-opt").forEach((c) => {
            const hide = !!q && !(c.dataset.search || "").includes(q);
            c.classList.toggle("hidden", hide);
            const optWrap = c.closest(".card-opt-wrap");
            if (optWrap) optWrap.classList.toggle("hidden", hide);
          });
          if (emptyEl) emptyEl.classList.toggle("hidden", visibleCards().length > 0);
        };
        if (searchEl) searchEl.addEventListener("input", applyFilter);
        const buildCard = (o) => {
          const card = document.createElement("button");
          card.type = "button";
          card.className = "card-opt";
          card.dataset.value = String(o.value ?? "");
          card.dataset.search = [o.label, o.desc].filter(Boolean).join(" ").toLowerCase();
          if (o.icon) {
            const ico = el("span", "card-ico");
            if (hasIcon(o.icon)) ico.appendChild(iconEl(o.icon));
            else ico.textContent = o.icon;
            card.appendChild(ico);
          }
          card.appendChild(el("span", "card-label", o.label));
          if (o.desc) card.appendChild(el("span", "card-desc", o.desc));
          if (multiple) card.setAttribute("aria-pressed", "false");
          card.addEventListener("click", () => {
            if (multiple) {
              const val = String(o.value ?? "");
              if (val === "") {
                chosen = [];
              } else if (o.exclusive) {
                chosen = [val];
              } else {
                chosen = chosen.filter((x) => x !== "" && !exclusive.has(x));
                const next = toggleCast(chosen, val, max);
                if (next.length === chosen.length && !chosen.includes(val)) {
                  toast(t(f.limitKey || "chat.char_limit"));
                  return;
                }
                chosen = next;
              }
              paint();
            } else {
              chosen = o.value;
              box.querySelectorAll(".card-opt").forEach((c) => c.classList.remove("selected"));
              card.classList.add("selected");
            }
          });
          if (!Array.isArray(o.actions) || !o.actions.length) return card;
          const optWrap = document.createElement("div");
          optWrap.className = "card-opt-wrap";
          const actionsEl = document.createElement("div");
          actionsEl.className = "card-opt-actions";
          for (const a of o.actions) {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "card-act" + (a.danger ? " danger" : "");
            btn.dataset.action = a.id || "";
            if (a.icon && hasIcon(a.icon)) btn.appendChild(iconEl(a.icon));
            else btn.textContent = a.icon || "…";
            btn.title = a.title || "";
            btn.setAttribute("aria-label", a.title || a.icon || "");
            btn.addEventListener("click", async (e) => {
              e.stopPropagation();
              if (btn.disabled) return;
              btn.disabled = true;
              try {
                const next = await a.onClick();
                if (Array.isArray(next)) {
                  f.options = next;
                  rebuild();
                  (searchEl || box.querySelector(".card-opt"))?.focus();
                }
              } catch (err) {
                toastError(err);
              } finally {
                btn.disabled = false;
              }
            });
            actionsEl.appendChild(btn);
          }
          optWrap.append(card, actionsEl);
          return optWrap;
        };
        const rebuild = () => {
          const valid = new Set((f.options || []).map((o) => String(o.value ?? "")));
          if (multiple) chosen = chosen.filter((v) => valid.has(String(v)));
          else if (!valid.has(String(chosen))) chosen = "";
          box.textContent = "";
          for (const o of f.options || []) box.appendChild(buildCard(o));
          paint();
          applyFilter();
        };
        rebuild();
        if (statusEl) wrap.appendChild(statusEl);
        wrap.appendChild(box);
        if (emptyEl) wrap.appendChild(emptyEl);
        body.appendChild(wrap);
        inputs[f.name] = multiple
          ? {
              type: "cards_multi",
              get value() {
                return chosen.slice();
              },
            }
          : {
              type: "cards",
              get value() {
                return chosen;
              },
            };
        continue;
      }
      if (f.type === "custom") {
        if (f.node) {
          const holder = document.createElement("div");
          holder.className = f.className || "field-custom";
          holder.appendChild(f.node);
          body.appendChild(holder);
        }
        inputs[f.name] = {
          type: "custom",
          get value() {
            return f.getValue ? f.getValue() : "";
          },
        };
        continue;
      }
      const label = document.createElement("label");
      const span = document.createElement("span");
      span.textContent = f.label || "";
      label.appendChild(span);
      let input;
      if (f.type === "textarea") {
        input = document.createElement("textarea");
        input.rows = f.rows || 4;
        input.value = f.value ?? "";
        if (f.placeholder) input.placeholder = f.placeholder;
        input.spellcheck = true;
        input.lang = storyLanguage();
      } else if (f.type === "select") {
        input = document.createElement("select");
        for (const o of f.options || []) {
          const opt = document.createElement("option");
          opt.value = o.value;
          opt.textContent = o.label;
          if (String(o.value) === String(f.value ?? "")) opt.selected = true;
          input.appendChild(opt);
        }
      } else if (f.type === "checkbox") {
        input = document.createElement("input");
        input.type = "checkbox";
        input.checked = !!f.value;
        label.classList.add("row-check");
        label.style.flexDirection = "row";
        label.style.alignItems = "center";
        label.style.gap = "8px";
        label.insertBefore(input, span);
      } else {
        input = document.createElement("input");
        input.type = f.type || "text";
        input.value = f.value ?? "";
        if (f.placeholder) input.placeholder = f.placeholder;
        if (input.type === "text") {
          input.spellcheck = true;
          input.lang = storyLanguage();
        }
      }
      input.dataset.field = f.name;
      inputs[f.name] = input;
      if (f.type !== "checkbox") label.appendChild(input);
      if (f.note) {
        const note = document.createElement("span");
        note.className = "note";
        note.textContent = f.note;
        label.appendChild(note);
      }
      body.appendChild(label);
    }

    const applyValues = (patch) => {
      for (const [name, value] of Object.entries(patch || {})) {
        const input = inputs[name];
        if (
          !input ||
          input.type === "cards" ||
          input.type === "cards_multi" ||
          input.type === "custom"
        )
          continue;
        if (input.type === "checkbox") {
          input.checked = !!value;
        } else {
          input.value = value ?? "";
          input.dispatchEvent(new Event("input", { bubbles: true }));
          input.dispatchEvent(new Event("change", { bubbles: true }));
        }
      }
    };
    const collect = () => {
      const out = {};
      for (const [name, input] of Object.entries(inputs)) {
        out[name] = input.type === "checkbox" ? input.checked : input.value;
      }
      return out;
    };

    const actions = document.createElement("div");
    actions.className = "modal-actions";
    for (const extra of spec.extraActions || []) {
      const extraBtn = document.createElement("button");
      extraBtn.type = "button";
      extraBtn.className = extra.className || "ghost";
      extraBtn.textContent = extra.label || "";
      if (extra.id) extraBtn.dataset.extraAction = extra.id;
      extraBtn.addEventListener("click", async () => {
        if (extraBtn.disabled) return;
        extraBtn.disabled = true;
        try {
          await extra.onClick({ setValues: applyValues, getValues: collect });
        } catch (err) {
          toastError(err);
        } finally {
          extraBtn.disabled = false;
        }
      });
      actions.appendChild(extraBtn);
    }
    const cancel = document.createElement("button");
    cancel.className = "ghost";
    cancel.textContent = spec.cancelLabel || t("common.cancel");
    const submit = document.createElement("button");
    submit.className = "primary";
    submit.textContent = spec.submitLabel || t("common.save");
    actions.append(cancel, submit);

    /* Optional auto-confirm: the submit button carries a countdown and saves
       by itself when it runs out — a drafted character card saves itself if
       the user steps away mid-read. Any interaction inside the modal (click,
       key, edit) restarts the countdown: an active reader is never
       interrupted. A stray click can never dismiss the draft either — the
       button and the backdrop only re-arm the countdown, and an invalid
       draft (spec.autoConfirmOk) restarts instead of saving itself away. */
    let autoTimer = 0;
    let arm = null; // set only for auto-confirm modals
    if (spec.autoConfirmMs) {
      const base = spec.submitLabel || t("common.save");
      const total = Math.round(spec.autoConfirmMs / 1000);
      let left = total;
      const paint = () => {
        submit.textContent = t("common.auto_confirm", [base, left]);
      };
      /* (re)start a FULL countdown — every interaction re-arms the interval
         itself, so the button never fires less than autoConfirmMs after the
         last touch (a shared phase would cut up to a second off) */
      arm = () => {
        if (autoTimer) clearInterval(autoTimer);
        left = total;
        paint();
        autoTimer = setInterval(() => {
          left -= 1;
          if (left > 0) {
            paint();
            return;
          }
          clearInterval(autoTimer);
          autoTimer = 0;
          const vals = collect();
          // an invalid draft must never save itself away (400) nor vanish —
          // the countdown simply starts over until the draft is valid
          if (spec.autoConfirmOk && !spec.autoConfirmOk(vals)) {
            arm();
            return;
          }
          done(vals);
        }, 1000);
      };
      arm();
      const restart = () => arm();
      backdrop.addEventListener("pointerdown", restart);
      backdrop.addEventListener("keydown", restart);
      backdrop.addEventListener("input", restart);
    }

    modal.append(head, body, actions);
    backdrop.appendChild(modal);
    root().appendChild(backdrop);
    modalStack.push(backdrop);
    const releaseTrap = trapFocus(modal); // P1-16: Tab stays inside

    const done = (result) => {
      if (autoTimer) clearInterval(autoTimer);
      document.removeEventListener("keydown", onKey);
      const stackIdx = modalStack.lastIndexOf(backdrop);
      if (stackIdx >= 0) modalStack.splice(stackIdx, 1);
      backdrop.remove();
      releaseTrap(); // P1-16: unlock scroll, restore focus
      resolve(result);
    };
    const onKey = (e) => {
      if (e.key !== "Escape") return;
      if (modalStack[modalStack.length - 1] !== backdrop) return;
      done(null);
    };

    x.onclick = () => done(null);
    cancel.onclick = () => done(null);
    /* In an auto-confirm modal the button is the countdown's face: a click
       re-arms it instead of closing, so no stray click can dismiss the draft
       (the countdown itself does the saving, and only with a valid draft).
       Plain modals keep the classic save-on-click; optional spec.validate
       returns an error string to keep the dialog open. */
    const submitPlain = () => {
      const vals = collect();
      if (spec.validate) {
        const err = spec.validate(vals);
        if (err) {
          toast(String(err), "error");
          return;
        }
      }
      done(vals);
    };
    submit.onclick = () => {
      if (arm) arm();
      else submitPlain();
    };
    backdrop.addEventListener("mousedown", (e) => {
      if (e.target === backdrop && !arm) done(null);
    });
    document.addEventListener("keydown", onKey);
    // P1-16: focus the first real control; card pickers have no inputs
    // (their cards are buttons), and a header-less form still lands somewhere
    const first =
      body.querySelector("input, textarea, select") || body.querySelector("button") || x;
    setTimeout(() => first.focus(), 30);
  });
}

/** Yes/no confirmation. Resolves true/false. */
export function confirmModal(message, title) {
  return new Promise((resolve) => {
    const backdrop = document.createElement("div");
    backdrop.className = "modal-backdrop";
    const modal = document.createElement("div");
    modal.className = "modal";
    modal.style.maxWidth = "420px";
    const head = document.createElement("div");
    head.className = "modal-head";
    const span = document.createElement("span");
    span.textContent = title || "";
    head.appendChild(span);
    // P1-16: dialog semantics; without a title the message names the dialog
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    if (title) {
      span.id = "modal-title-" + ++modalSeq;
      modal.setAttribute("aria-labelledby", span.id);
    } else {
      modal.setAttribute("aria-label", message);
    }
    const body = document.createElement("div");
    body.className = "modal-body";
    const p = document.createElement("div");
    p.textContent = message;
    body.appendChild(p);
    const actions = document.createElement("div");
    actions.className = "modal-actions";
    const cancel = document.createElement("button");
    cancel.className = "ghost";
    cancel.textContent = t("common.cancel");
    const ok = document.createElement("button");
    ok.className = "primary";
    ok.textContent = t("common.confirm");
    ok.style.background = "var(--danger)";
    ok.style.borderColor = "var(--danger)";
    ok.style.color = "var(--btn-danger-text)";
    actions.append(cancel, ok);
    modal.append(head, body, actions);
    backdrop.appendChild(modal);
    root().appendChild(backdrop);
    modalStack.push(backdrop);
    const releaseTrap = trapFocus(modal); // P1-16: Tab stays inside
    const done = (r) => {
      document.removeEventListener("keydown", onKey);
      const stackIdx = modalStack.lastIndexOf(backdrop);
      if (stackIdx >= 0) modalStack.splice(stackIdx, 1);
      backdrop.remove();
      releaseTrap(); // P1-16: unlock scroll, restore focus
      resolve(r);
    };
    const onKey = (e) => {
      if (e.key !== "Escape") return;
      if (modalStack[modalStack.length - 1] !== backdrop) return;
      done(false);
    };
    cancel.onclick = () => done(false);
    ok.onclick = () => done(true);
    backdrop.addEventListener("mousedown", (e) => {
      if (e.target === backdrop) done(false);
    });
    document.addEventListener("keydown", onKey);
    setTimeout(() => ok.focus(), 30);
  });
}

/**
 * Image lightbox for message avatars. spec: {title, fallback, src, anchor}
 * Closes on Escape/backdrop/close button, traps focus and restores it to the
 * avatar button that opened it.
 */
export function imageLightbox(spec) {
  return new Promise((resolve) => {
    const backdrop = el("div", "modal-backdrop avatar-lightbox-backdrop");
    const modal = el("div", "avatar-lightbox" + (spec.photo ? " photo" : ""));
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    const title = el("div", "avatar-lightbox-title", spec.title || "");
    title.id = "avatar-lightbox-title-" + ++modalSeq;
    modal.setAttribute("aria-labelledby", title.id);

    const close = document.createElement("button");
    close.type = "button";
    close.className = "icon-btn avatar-lightbox-close";
    close.appendChild(iconEl("x"));
    close.title = t("common.close");
    close.setAttribute("aria-label", close.title);

    const frame = el("div", "avatar-lightbox-frame");
    if (spec.src) {
      const img = document.createElement("img");
      img.className = "avatar-lightbox-img";
      img.src = spec.src;
      img.alt = "";
      frame.appendChild(img);
    } else {
      const fallback = el("div", "avatar-lightbox-fallback", spec.fallback || "");
      fallback.setAttribute("aria-hidden", "true");
      frame.appendChild(fallback);
    }
    modal.append(close, frame, title);
    backdrop.appendChild(modal);
    root().appendChild(backdrop);
    modalStack.push(backdrop);
    const releaseTrap = trapFocus(modal);
    let settled = false;
    const done = () => {
      if (settled) return;
      settled = true;
      document.removeEventListener("keydown", onKey);
      const stackIdx = modalStack.lastIndexOf(backdrop);
      if (stackIdx >= 0) modalStack.splice(stackIdx, 1);
      backdrop.remove();
      releaseTrap();
      if (spec.anchor && spec.anchor.isConnected) {
        try {
          spec.anchor.focus({ preventScroll: true });
        } catch (_) {
          /* ignore */
        }
      }
      resolve();
    };
    const onKey = (e) => {
      if (e.key !== "Escape") return;
      if (modalStack[modalStack.length - 1] !== backdrop) return;
      done();
    };
    close.addEventListener("click", done);
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) done();
    });
    document.addEventListener("keydown", onKey);
    setTimeout(() => close.focus(), 30);
  });
}

/* ---------------------------------------------------------------- files */

export function download(filename, mime, content, encoding) {
  let part = content;
  if (encoding === "base64") {
    const bin = atob(String(content || ""));
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    part = bytes;
  }
  const blob = new Blob([part], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

/* Compact icon action button (same visual language as chat message tools)
   for editable text cards in the World view. */
export function compactActionBtn(icon, title, fn, danger = false, action = "") {
  const b = document.createElement("button");
  b.type = "button";
  if (danger) b.className = "danger";
  if (hasIcon(icon)) b.appendChild(iconEl(icon));
  else b.textContent = icon;
  if (action) b.dataset.action = action;
  b.title = title;
  b.setAttribute("aria-label", title);
  b.addEventListener("click", (e) => {
    e.stopPropagation();
    if (typeof fn === "function") fn();
  });
  return b;
}

/* Touch: tap a card/message to reveal its in-place toolbar; a second tap or
   a tap elsewhere hides it (desktop uses :hover/:focus-within instead). */
let revealOpen = null;
function revealTouchUi() {
  try {
    return window.matchMedia("(hover: none), (pointer: coarse), (any-pointer: coarse)").matches;
  } catch (_) {
    return false;
  }
}
export function bindTouchReveal(wrap) {
  wrap.addEventListener("click", (e) => {
    if (!revealTouchUi()) return;
    if (e.target.closest("button, a, input, textarea, select, label")) return;
    if (revealOpen === wrap) {
      revealOpen.classList.remove("tools-open");
      revealOpen = null;
      return;
    }
    if (revealOpen) revealOpen.classList.remove("tools-open");
    wrap.classList.add("tools-open");
    revealOpen = wrap;
  });
}
if (typeof document !== "undefined") {
  document.addEventListener("click", (e) => {
    if (revealOpen && !revealOpen.contains(e.target)) {
      revealOpen.classList.remove("tools-open");
      revealOpen = null;
    }
  });
}

/* Small DOM helper: element with class, text and children. */
export function el(tag, className, text) {
  const e = document.createElement(tag);
  if (className) e.className = className;
  if (text !== undefined) e.textContent = text;
  return e;
}
