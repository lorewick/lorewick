/* Language-check helper unit tests (pure functions; no DOM needed). */

import test from "node:test";
import assert from "node:assert/strict";
import { buildWhitelist, findSuspiciousWords } from "../langcheck.js";

test("buildWhitelist collects names, titles, keys and their words", () => {
  const wl = buildWhitelist(
    [{ name: "Анна Мария" }, { name: "Sword" }],
    [{ title: "Тёмная башня", keys: ["tower", "башня"] }],
  );
  assert.ok(wl.has("анна"));
  assert.ok(wl.has("мария"));
  assert.ok(wl.has("sword"));
  assert.ok(wl.has("tower"));
  assert.ok(wl.has("башня"));
});

test("Russian text flags Latin words except whitelisted names", () => {
  const wl = buildWhitelist([{ name: "Sword" }], []);
  const found = findSuspiciousWords(
    "Он взял sword и открыл portal в комнату.",
    "ru",
    wl,
  );
  assert.deepEqual(found.map((x) => x.text), ["portal"]);
});

test("English text flags Cyrillic words", () => {
  const found = findSuspiciousWords("She opened the door quietly.", "en", new Set());
  assert.deepEqual(found, []);
  const mixed = findSuspiciousWords("She opened дверь quietly.", "en", new Set());
  assert.deepEqual(mixed.map((x) => x.text), ["дверь"]);
});

test("single-letter Latin inserts are not flagged", () => {
  assert.deepEqual(findSuspiciousWords("Он сказал a потом ушёл.", "ru", new Set()), []);
});

test("whitelist matching is case-insensitive", () => {
  assert.deepEqual(findSuspiciousWords("Это Sword и portal.", "ru", new Set(["sword"])).map((x) => x.text), ["portal"]);
});
