/* Display preferences (font scale, text width) unit tests. */

import test from "node:test";
import assert from "node:assert/strict";
import {
  applyFontScale,
  applyTextWidth,
  currentFontScale,
  currentTextWidth,
  normalizeFontScale,
  normalizeTextWidth,
  setFontScale,
  setTextWidth,
} from "../display.js";

const fakeRoot = () => {
  const styles = {};
  return {
    styles,
    style: { setProperty(name, value) { styles[name] = value; } },
  };
};

const withStorage = (fn) => {
  const prev = globalThis.localStorage;
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
  };
  try {
    fn(store);
  } finally {
    if (prev === undefined) delete globalThis.localStorage;
    else globalThis.localStorage = prev;
  }
};

test("font scale keeps only supported percentages", () => {
  assert.equal(normalizeFontScale("100"), "100");
  assert.equal(normalizeFontScale("150"), "150");
  assert.equal(normalizeFontScale("999"), "100");
  assert.equal(normalizeFontScale(""), "100");
  assert.equal(normalizeFontScale(undefined), "100");
});

test("text width keeps only 100/150/200", () => {
  assert.equal(normalizeTextWidth("100"), "100");
  assert.equal(normalizeTextWidth("150"), "150");
  assert.equal(normalizeTextWidth("200"), "200");
  assert.equal(normalizeTextWidth("50"), "100");
  assert.equal(normalizeTextWidth(undefined), "100");
});

test("apply writes unitless scale custom properties", () => {
  const root = fakeRoot();
  assert.equal(applyFontScale("125", root), "125");
  assert.equal(root.styles["--font-scale"], "1.25");
  assert.equal(applyTextWidth("200", root), "200");
  assert.equal(root.styles["--text-width-scale"], "2");
});

test("set stores valid values and falls back invalid ones", () => {
  withStorage((store) => {
    const root = fakeRoot();
    assert.equal(setFontScale("150", root), "150");
    assert.equal(store.get("cm3-font-scale"), "150");
    assert.equal(root.styles["--font-scale"], "1.5");
    assert.equal(setFontScale("bogus", root), "100");
    assert.equal(store.get("cm3-font-scale"), "100");
    assert.equal(root.styles["--font-scale"], "1");
    assert.equal(setTextWidth("150", root), "150");
    assert.equal(store.get("cm3-text-width"), "150");
    assert.equal(root.styles["--text-width-scale"], "1.5");
    assert.equal(setTextWidth("bogus", root), "100");
    assert.equal(store.get("cm3-text-width"), "100");
    assert.equal(root.styles["--text-width-scale"], "1");
  });
});

test("current readers fall back to defaults without storage", () => {
  const prev = globalThis.localStorage;
  delete globalThis.localStorage;
  try {
    assert.equal(currentFontScale(), "100");
    assert.equal(currentTextWidth(), "100");
  } finally {
    if (prev !== undefined) globalThis.localStorage = prev;
  }
});
