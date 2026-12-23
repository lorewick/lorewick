import test from "node:test";
import assert from "node:assert/strict";
import { searchHistory } from "../search.js";

const HISTORY = [
  { id: "m1", role: "user", content: "Hello world, the fox jumped." },
  { id: "m2", role: "assistant", content: "A quiet morning in the old castle." },
  { id: "m3", role: "user", content: "Привет, это русский текст про замок." },
  { id: "m4", role: "assistant", content: "Другой ответ модели." },
];

test("empty query returns []", () => {
  assert.deepEqual(searchHistory(HISTORY, ""), []);
  assert.deepEqual(searchHistory(HISTORY, "   "), []);
  assert.deepEqual(searchHistory(HISTORY, null), []);
});

test("single word, case-insensitive (Latin and Cyrillic)", () => {
  assert.equal(searchHistory(HISTORY, "HELLO")[0].id, "m1");
  assert.equal(searchHistory(HISTORY, "ЗАМОК")[0].id, "m3");
});

test("multiple words are AND", () => {
  const res = searchHistory(HISTORY, "old castle");
  assert.equal(res.length, 1);
  assert.equal(res[0].id, "m2");
  assert.deepEqual(searchHistory(HISTORY, "castle fox"), []);
});

test("result shape and chronological order", () => {
  const res = searchHistory(HISTORY, "the");
  assert.ok(res.length >= 1);
  for (const r of res) {
    for (const k of ["id", "index", "role", "content", "snippet"]) {
      assert.ok(k in r);
    }
  }
  const idxs = res.map((r) => r.index);
  assert.deepEqual(idxs, [...idxs].sort((a, b) => a - b));
});

test("snippet contains the found word and trims with ellipses", () => {
  const long = "x".repeat(200) + " needle " + "y".repeat(200);
  const res = searchHistory([
    { id: "a", role: "user", content: long },
  ], "needle");
  assert.equal(res.length, 1);
  assert.ok(res[0].snippet.includes("needle"));
  assert.ok(res[0].snippet.startsWith("…"));
  assert.ok(res[0].snippet.endsWith("…"));
  assert.ok(res[0].snippet.length <= 130);
});

test("limit is respected", () => {
  const many = Array.from({ length: 10 }, (_, i) => ({
    id: `m${i}`, role: "user", content: `word ${i}`,
  }));
  assert.equal(searchHistory(many, "word", 3).length, 3);
  assert.equal(searchHistory(many, "word", 50).length, 10);
});

test("malformed history entries do not throw", () => {
  const weird = [null, {}, { content: null }, { content: 5 }, { content: "ok" }];
  const res = searchHistory(weird, "ok");
  assert.equal(res.length, 1);
  assert.equal(res[0].content, "ok");
  assert.deepEqual(searchHistory(null, "ok"), []);
});
