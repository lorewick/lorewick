/* Lorewick — i18n: one language switch (config "lang") drives the whole
   UI. The server mirrors it for model-facing text (prompts, summaries).
   Placeholders: t("key", [a, b]) replaces {0}, {1}, …
   English (locales/en.js) is the canonical source for every translation. */

import en from "./locales/en.js";
import ru from "./locales/ru.js";
import es from "./locales/es.js";
import ptBR from "./locales/pt-BR.js";
import de from "./locales/de.js";
import fr from "./locales/fr.js";
import it from "./locales/it.js";
import pl from "./locales/pl.js";
import uk from "./locales/uk.js";
import tr from "./locales/tr.js";
import zhHans from "./locales/zh-Hans.js";
import ja from "./locales/ja.js";
import ko from "./locales/ko.js";
import id from "./locales/id.js";

const DICT = {
  en,
  ru,
  es,
  "pt-BR": ptBR,
  de,
  fr,
  it,
  pl,
  uk,
  tr,
  "zh-Hans": zhHans,
  ja,
  ko,
  id,
};

export const SUPPORTED_LANGS = [
  "en",
  "ru",
  "es",
  "pt-BR",
  "de",
  "fr",
  "it",
  "pl",
  "uk",
  "tr",
  "zh-Hans",
  "ja",
  "ko",
  "id",
];

const LOWER_LANGS = Object.fromEntries(SUPPORTED_LANGS.map((code) => [code.toLowerCase(), code]));
const LANG_ALIASES = {
  pt: "pt-BR",
  "pt-br": "pt-BR",
  pt_br: "pt-BR",
  "en-us": "en",
  "en-gb": "en",
  "ru-ru": "ru",
  "es-es": "es",
  "es-mx": "es",
  "de-de": "de",
  "fr-fr": "fr",
  "it-it": "it",
  "pl-pl": "pl",
  "uk-ua": "uk",
  "tr-tr": "tr",
  zh: "zh-Hans",
  "zh-cn": "zh-Hans",
  "zh-hans": "zh-Hans",
  "zh-sg": "zh-Hans",
  "ja-jp": "ja",
  "ko-kr": "ko",
  "id-id": "id",
};

/* Canonical locale code from config/user input ("pt", "pt_br", "pt-BR" …). */
export function normalizeLang(value) {
  const raw = String(value || "en")
    .trim()
    .replace(/_/g, "-")
    .toLowerCase();
  if (raw === "pt" || raw === "pt-br") return "pt-BR";
  if (LOWER_LANGS[raw]) return LOWER_LANGS[raw];
  if (LANG_ALIASES[raw]) return LANG_ALIASES[raw];
  const base = raw.split("-")[0];
  if (LOWER_LANGS[base]) return LOWER_LANGS[base];
  if (LANG_ALIASES[base]) return LANG_ALIASES[base];
  return "en";
}

let lang = "en";

/* Diagnostics for the i18n parity test (tests/test_i18n.py): the full key
   sets of both dictionaries, read through node so the test sees the real
   frontend data. */
export function i18nDiag() {
  const out = {};
  for (const code of SUPPORTED_LANGS) {
    const d = DICT[code] || DICT.en;
    const copy = {};
    for (const [k, v] of Object.entries(d)) copy[k] = typeof v === "string" ? v : String(v ?? "");
    out[code] = copy;
  }
  return out;
}

export function setLang(l) {
  lang = normalizeLang(l);
  if (typeof document !== "undefined") {
    document.documentElement.lang = lang;
    // dynamic tooltips (the sidebar hide/show handle) follow the language too
    document.dispatchEvent(new CustomEvent("cm3-lang"));
  }
}

export function getLang() {
  return lang;
}

export function t(key, params) {
  let s = (DICT[lang] && DICT[lang][key]) ?? DICT.en[key] ?? key;
  if (params) {
    params.forEach((p, i) => {
      s = s.split("{" + i + "}").join(String(p));
    });
  }
  return s;
}

/* Fill static markup: data-i18n (text), data-i18n-ph (placeholder),
   data-i18n-title (title/tooltip), data-i18n-aria (aria-label). */
export function applyI18n(root) {
  root = root || document;
  root.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.getAttribute("data-i18n"));
  });
  root.querySelectorAll("[data-i18n-ph]").forEach((el) => {
    el.placeholder = t(el.getAttribute("data-i18n-ph"));
  });
  root.querySelectorAll("[data-i18n-aria]").forEach((el) => {
    // P1-15: emoji/SVG-only buttons would otherwise take their accessible
    // name from the glyph itself ("🗑") — the label always wins
    el.setAttribute("aria-label", t(el.getAttribute("data-i18n-aria")));
  });
  root.querySelectorAll("[data-i18n-title]").forEach((el) => {
    const text = t(el.getAttribute("data-i18n-title"));
    el.title = text;
    // Icon-only controls carry their accessible name only in the title
    // attribute, and the tooltip layer blanks it while a bubble is shown.
    // Mirror the name into aria-label so screen readers (and the DOM)
    // never lose it — elements WITH visible text keep their content as
    // the name (aria-label would override it).
    if (!el.textContent.trim()) el.setAttribute("aria-label", text);
  });
}
