/* Lightweight client-side companion to server/language_check.py.
   It marks words in the "wrong" common script (Latin inside Russian prose,
   Cyrillic inside English) with a subtle dotted underline. Whitelisted story
   names and lorebook terms are skipped; code/URLs are not inside rendered
   prose text nodes. Foreign-script glitches (CJK etc.) are cleaned on the
   server before saving, so they normally never reach this highlighter. */

import { t } from "./i18n.js";

const LATIN_RE = /[A-Za-z\u00C0-\u024F\u1E00-\u1EFF]+/g;
const CYRILLIC_RE = /[\u0400-\u04FF]+/g;

function regexFor(lang) {
  return lang === "ru" ? LATIN_RE : CYRILLIC_RE;
}

function asSet(whitelist) {
  if (whitelist instanceof Set) return whitelist;
  return new Set(Array.isArray(whitelist) ? whitelist : []);
}

export function buildWhitelist(characters, lorebook) {
  const out = new Set();
  const add = (value) => {
    const s = String(value || "")
      .trim()
      .toLowerCase();
    if (!s) return;
    out.add(s);
    for (const word of s.match(/[\p{L}\p{M}]+/gu) || []) {
      if (word.length >= 2) out.add(word);
    }
  };
  for (const c of characters || []) add(c && c.name);
  for (const e of lorebook || []) {
    add(e && e.title);
    for (const k of (e && e.keys) || []) add(k);
  }
  return out;
}

export function findSuspiciousWords(text, lang, whitelist) {
  const wl = asSet(whitelist);
  const re = new RegExp(regexFor(lang).source, "g");
  const src = String(text || "");
  const out = [];
  let m;
  while ((m = re.exec(src))) {
    const word = m[0];
    if (word.length < 2) continue;
    if (wl.has(word.toLowerCase())) continue;
    out.push({ text: word, index: m.index });
  }
  return out;
}

export function markSuspicious(root, lang, whitelist) {
  if (!root || typeof document === "undefined") return;
  const wl = asSet(whitelist);
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const parent = node.parentElement;
    if (!parent) continue;
    if (parent.closest("code, pre, a, .lang-suspect")) continue;
    const text = node.nodeValue || "";
    const rx = new RegExp(regexFor(lang).source, "g");
    const frag = document.createDocumentFragment();
    let last = 0;
    let changed = false;
    let m;
    while ((m = rx.exec(text))) {
      const word = m[0];
      if (word.length < 2 || wl.has(word.toLowerCase())) continue;
      changed = true;
      if (m.index > last) {
        frag.appendChild(document.createTextNode(text.slice(last, m.index)));
      }
      const span = document.createElement("span");
      span.className = "lang-suspect";
      span.textContent = word;
      span.title = t("chat.lang_suspect");
      frag.appendChild(span);
      last = m.index + word.length;
    }
    if (!changed) continue;
    if (last < text.length) {
      frag.appendChild(document.createTextNode(text.slice(last)));
    }
    parent.replaceChild(frag, node);
  }
}
