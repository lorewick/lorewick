import test from "node:test";
import assert from "node:assert/strict";
import { toggleCast, castNames } from "../cast.js";

test("toggleCast adds, removes, keeps order, respects limit, no mutation", () => {
  let sel = [];
  sel = toggleCast(sel, "a");
  sel = toggleCast(sel, "b");
  sel = toggleCast(sel, "c");
  assert.deepEqual(sel, ["a", "b", "c"]);
  const removed = toggleCast(sel, "b");
  assert.deepEqual(removed, ["a", "c"]);
  assert.deepEqual(sel, ["a", "b", "c"]); // original untouched
  const four = ["a", "b", "c", "d"];
  const fifth = toggleCast(four, "e", 4);
  assert.deepEqual(fifth, four);
  assert.notEqual(fifth, four); // a copy, never the same reference
});

test("castNames keeps ids order and skips missing", () => {
  const chars = [
    { id: "a", name: "Aria" },
    { id: "b", name: "Boris" },
  ];
  assert.equal(castNames(chars, ["b", "x", "a"]), "Boris + Aria");
  assert.equal(castNames(chars, []), "");
  assert.equal(castNames(null, ["a"]), "");
});
