/* Lorewick — message queue (Ctrl+Enter).
   A message parked with Ctrl+Enter waits above the composer instead of being
   sent; the queue drains in order whenever the view goes idle (a generation
   finished or was stopped). Every entry can be moved up or down, edited in
   place, deleted, or handed back to the input box. The queue is per-chat and
   lives only until the page reloads; it stays interactive while a generation
   runs so the next messages can be prepared in advance. */

import { t } from "./i18n.js";
import { iconEl } from "./icons.js";

/* opts: { container, onSend(text), onRestore(text) } */
export function createQueue(opts) {
  let items = [];
  let seq = 0;
  let editingId = null;
  let editText = "";

  function fitEdit(field) {
    if (!field) return;
    field.style.height = "auto";
    field.style.height = Math.min(field.scrollHeight, 120) + "px";
  }

  function render() {
    const c = opts.container;
    c.innerHTML = "";
    c.classList.toggle("hidden", items.length === 0);
    items.forEach((it, i) => {
      const row = document.createElement("div");
      row.className = "q-row" + (editingId === it.id ? " editing" : "");
      const mk = (ico, key, fn, dis, action) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "q-btn";
        b.replaceChildren(iconEl(ico));
        b.title = t(key);
        b.setAttribute("aria-label", b.title); // P1-15: emoji is not a name
        if (action) b.dataset.action = action;
        b.disabled = !!dis;
        b.addEventListener("click", fn);
        row.appendChild(b);
      };
      if (editingId === it.id) {
        const field = document.createElement("textarea");
        field.className = "q-input";
        field.rows = 1;
        field.value = editText;
        field.title = t("chat.queue_edit");
        field.setAttribute("aria-label", t("chat.queue_edit"));
        field.addEventListener("input", () => {
          editText = field.value;
          fitEdit(field);
        });
        field.addEventListener("keydown", (e) => {
          if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            cancelEdit();
          } else if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            e.stopPropagation();
            saveEdit(it.id);
          }
        });
        row.appendChild(field);
        mk("check", "common.save", () => saveEdit(it.id), false, "save");
        mk("x", "common.cancel", () => cancelEdit(), false, "cancel-edit");
      } else {
        const txt = document.createElement("span");
        txt.className = "q-text";
        txt.textContent = it.text;
        txt.title = it.text; // full text on hover (tooltip.js lifts it)
        row.appendChild(txt);
        mk("arrow-up", "chat.queue_up", () => move(i, -1), i === 0, "up");
        mk("arrow-down", "chat.queue_down", () => move(i, 1), i === items.length - 1, "down");
        mk("pencil", "common.edit", () => startEdit(it.id), false, "edit");
        mk("corner-up-left", "chat.queue_cancel", () => cancel(it.id), false, "restore");
        mk("trash", "chat.queue_delete", () => remove(it.id), false, "delete");
      }
      c.appendChild(row);
    });
    if (editingId !== null) {
      const field = c.querySelector(".q-input");
      if (field) {
        field.focus();
        const end = field.value.length;
        field.setSelectionRange(end, end);
        fitEdit(field);
      }
    }
  }

  function startEdit(id) {
    const it = items.find((x) => x.id === id);
    if (!it) return;
    editingId = id;
    editText = it.text;
    render();
  }

  function saveEdit(id) {
    const it = items.find((x) => x.id === id);
    const text = editText.trim();
    if (it && text) it.text = text;
    editingId = null;
    editText = "";
    render();
  }

  function cancelEdit() {
    editingId = null;
    editText = "";
    render();
  }

  function move(i, d) {
    const j = i + d;
    if (j < 0 || j >= items.length) return;
    const tmp = items[i];
    items[i] = items[j];
    items[j] = tmp;
    render();
  }

  function remove(id) {
    if (editingId === id) {
      editingId = null;
      editText = "";
    }
    items = items.filter((x) => x.id !== id);
    render();
  }

  /* cancel = take the message out of the queue AND hand it back to the
     composer for re-editing (delete only drops it) */
  function cancel(id) {
    const it = items.find((x) => x.id === id);
    if (!it) return;
    remove(id);
    opts.onRestore(it.text);
  }

  return {
    enqueue(text) {
      items.push({ id: ++seq, text });
      render();
    },
    /* send the next queued message (called by the view when it goes idle) */
    drain() {
      if (!items.length) {
        render();
        return;
      }
      const it = items.shift();
      let text = it.text;
      if (editingId === it.id) {
        const edited = editText.trim();
        if (edited) text = edited;
        editingId = null;
        editText = "";
      }
      render();
      if (it) opts.onSend(text);
    },
    get count() {
      return items.length;
    },
    render,
  };
}
