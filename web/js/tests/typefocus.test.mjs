/* Global type-to-focus helpers: pure field classification and priority. */

import test from "node:test";
import assert from "node:assert/strict";
import {
  isTextEntryField, isEditableElement, pickTypeTarget,
} from "../typefocus.js";

const input = (type, extra = {}) => ({
  tagName: "INPUT",
  type,
  disabled: false,
  readOnly: false,
  getAttribute: (name) => (name === "type" ? type : null),
  ...extra,
});

test("isTextEntryField accepts text-like inputs and textareas", () => {
  for (const type of ["text", "search", "email", "url", "tel", "password"]) {
    assert.equal(isTextEntryField(input(type)), true, type);
  }
  assert.equal(isTextEntryField({ tagName: "TEXTAREA" }), true);
  assert.equal(isTextEntryField({ tagName: "INPUT", type: "" }), true);
});

test("isTextEntryField rejects non-text controls and disabled fields", () => {
  for (const type of ["checkbox", "radio", "range", "file", "number", "color"]) {
    assert.equal(isTextEntryField(input(type)), false, type);
  }
  assert.equal(isTextEntryField(input("text", { disabled: true })), false);
  assert.equal(isTextEntryField(input("text", { readOnly: true })), false);
  assert.equal(isTextEntryField({ tagName: "TEXTAREA", disabled: true }), false);
  assert.equal(isTextEntryField({ tagName: "DIV" }), false);
  assert.equal(isTextEntryField(null), false);
});

test("isEditableElement keeps native keys in focused form controls", () => {
  assert.equal(isEditableElement({ tagName: "INPUT", type: "number" }), true);
  assert.equal(isEditableElement({ tagName: "SELECT" }), true);
  assert.equal(isEditableElement({ tagName: "DIV", isContentEditable: true }), true);
  assert.equal(isEditableElement({ tagName: "DIV" }), false);
});

test("pickTypeTarget prefers higher data-type-focus then DOM order", () => {
  assert.equal(pickTypeTarget([]), null);
  assert.equal(pickTypeTarget([
    { el: "low", priority: 0, order: 0 },
    { el: "high", priority: 100, order: 1 },
  ]), "high");
  assert.equal(pickTypeTarget([
    { el: "first", priority: 100, order: 0 },
    { el: "second", priority: 100, order: 1 },
  ]), "first");
  assert.equal(pickTypeTarget([
    { el: "default", priority: 0, order: 0 },
    { el: "neg", priority: -5, order: 1 },
  ]), "default");
});
