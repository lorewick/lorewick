/* Image attachment helper unit tests (pure functions). */

import test from "node:test";
import assert from "node:assert/strict";
import { attachmentUrl, fitImageSize } from "../attachments.js";

test("fitImageSize keeps aspect ratio inside the max side", () => {
  assert.deepEqual(fitImageSize(4000, 2000, 1280), { width: 1280, height: 640 });
  assert.deepEqual(fitImageSize(1000, 1500, 1280), { width: 853, height: 1280 });
});

test("fitImageSize never upscales small images and tolerates bad input", () => {
  assert.deepEqual(fitImageSize(320, 240, 1280), { width: 320, height: 240 });
  assert.deepEqual(fitImageSize(0, 0), { width: 1, height: 1 });
});

test("attachmentUrl builds a data URL only for image payloads", () => {
  assert.equal(
    attachmentUrl({ mime: "image/jpeg", data: "abc" }),
    "data:image/jpeg;base64,abc",
  );
  assert.equal(attachmentUrl({ mime: "text/html", data: "abc" }), "");
  assert.equal(attachmentUrl({ mime: "image/png", data: "" }), "");
  assert.equal(attachmentUrl(null), "");
});
