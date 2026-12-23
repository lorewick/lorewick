/* P1-04: i18n.js unit tests — key parity EN/RU and placeholder handling.
   Run: node --test web/js/tests/ */

import test from "node:test";
import assert from "node:assert/strict";
import { t, i18nDiag, getLang, setLang, normalizeLang, SUPPORTED_LANGS } from "../i18n.js";

test("default language is en", () => {
  assert.equal(getLang(), "en");
});

test("all locale dictionaries have identical key sets", () => {
  const all = i18nDiag();
  const enKeys = Object.keys(all.en).sort();
  assert.deepEqual(Object.keys(all).sort(), [...SUPPORTED_LANGS].sort());
  for (const code of SUPPORTED_LANGS) {
    const dict = all[code];
    const keys = Object.keys(dict).sort();
    assert.deepEqual(keys, enKeys,
      `${code}/EN key drift: ` +
      JSON.stringify({ onlyEn: enKeys.filter((k) => !(k in dict)),
                       onlyLocale: keys.filter((k) => !(k in all.en)) }));
    assert.ok(enKeys.length > 50, "sanity: dictionary is not empty");
  }
});

test("no empty translations", () => {
  const all = i18nDiag();
  for (const code of SUPPORTED_LANGS) {
    const dict = all[code];
    for (const k of Object.keys(dict)) {
      assert.ok(String(dict[k]).trim().length > 0, `${code}.${k} is empty`);
    }
  }
});

test("locale aliases normalize to canonical codes", () => {
  assert.equal(normalizeLang("pt"), "pt-BR");
  assert.equal(normalizeLang("pt_br"), "pt-BR");
  assert.equal(normalizeLang("es-MX"), "es");
  assert.equal(normalizeLang("de-DE"), "de");
  assert.equal(normalizeLang("zh-CN"), "zh-Hans");
  assert.equal(normalizeLang("uk-UA"), "uk");
  assert.equal(normalizeLang("ja-JP"), "ja");
  setLang("fr");
  assert.equal(getLang(), "fr");
  assert.equal(t("common.save"), "Enregistrer");
  setLang("en");
});

test("t() returns the key itself when unknown", () => {
  assert.equal(t("no.such.key"), "no.such.key");
});

test("t() substitutes {0} placeholders", () => {
  const out = t("err.http", [503]);
  assert.equal(out, "Server error (503)");
  assert.ok(!out.includes("{0}"));
});

test("t() with no params leaves text untouched", () => {
  assert.equal(t("common.save"), "Save");
});
