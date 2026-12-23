import test from "node:test";
import assert from "node:assert/strict";
import {
  recognitionCtor,
  isDictationSupported,
  createDictation,
} from "../dictation.js";

test("recognitionCtor finds standard and webkit constructors", () => {
  class A {}
  class B {}
  assert.equal(recognitionCtor({ SpeechRecognition: A }), A);
  assert.equal(recognitionCtor({ webkitSpeechRecognition: B }), B);
  assert.equal(recognitionCtor({}), null);
  assert.equal(recognitionCtor(null), null);
});

test("isDictationSupported requires constructor and secure context", () => {
  class A {}
  assert.equal(isDictationSupported({ isSecureContext: true }), false);
  assert.equal(isDictationSupported({ SpeechRecognition: A, isSecureContext: false }), false);
  assert.equal(isDictationSupported({ SpeechRecognition: A, isSecureContext: true }), true);
});

test("createDictation without a constructor is safe", () => {
  const d = createDictation({});
  assert.equal(d.isActive(), false);
  assert.equal(d.start("en-US", "hi"), false);
  d.stop();
});
