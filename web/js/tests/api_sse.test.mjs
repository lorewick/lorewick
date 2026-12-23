/* P1-04: api.js SSE frame parsing unit tests.
   Run: node --test web/js/tests/ */

import test from "node:test";
import assert from "node:assert/strict";
import { parseSSEFrame } from "../api.js";

test("delta frame", () => {
  const f = parseSSEFrame('event: delta\ndata: {"text":"hello"}');
  assert.deepEqual(f, { event: "delta", payload: { text: "hello" } });
});

test("meta/done/stopped/error events parse", () => {
  assert.equal(parseSSEFrame('event: meta\ndata: {"m":1}').event, "meta");
  assert.equal(parseSSEFrame('event: done\ndata: {}').event, "done");
  assert.equal(parseSSEFrame('event: stopped\ndata: {}').event, "stopped");
  assert.equal(parseSSEFrame('event: error\ndata: {"error":"boom"}').event, "error");
});

test("frame without event: line defaults to message", () => {
  const f = parseSSEFrame('data: {"a":1}');
  assert.deepEqual(f, { event: "message", payload: { a: 1 } });
});

test("multiple data: lines are joined into one payload", () => {
  const f = parseSSEFrame('data: {"a":\ndata: 1}');
  assert.deepEqual(f, { event: "message", payload: { a: 1 } });
});

test("incomplete JSON in data returns null, never throws", () => {
  assert.equal(parseSSEFrame('event: delta\ndata: {"te'), null);
});

test("invalid JSON payload returns null, never throws", () => {
  assert.equal(parseSSEFrame("event: delta\ndata: not-json"), null);
});

test("empty frame returns null", () => {
  assert.equal(parseSSEFrame(""), null);
  assert.equal(parseSSEFrame("event: delta"), null);
});

test("tolerates spaces after the field name", () => {
  const f = parseSSEFrame("event:  delta\ndata:  {\"text\":\"x\"}");
  assert.deepEqual(f, { event: "delta", payload: { text: "x" } });
});

test("P2-05: comment frames (ping) and retry lines are ignored", () => {
  assert.equal(parseSSEFrame(": ping"), null);
  assert.equal(parseSSEFrame("retry: 3000"), null);
  // a comment mixed into a real frame does not corrupt the payload
  const f = parseSSEFrame(': ping\nevent: delta\ndata: {"text":"hi"}');
  assert.deepEqual(f, { event: "delta", payload: { text: "hi" } });
});
