/* Avatar helper unit tests (pure functions). */

import test from "node:test";
import assert from "node:assert/strict";
import {
  avatarInitials, avatarCropRect, clampAvatarPan,
} from "../avatars.js";

test("avatarInitials takes up to two word initials", () => {
  assert.equal(avatarInitials("Анна Мария"), "АМ");
  assert.equal(avatarInitials("Mira"), "M");
  assert.equal(avatarInitials("  "), "👤");
  assert.equal(avatarInitials("", "🎭"), "🎭");
});

test("avatarInitials works with non-Latin names", () => {
  assert.equal(avatarInitials("李 明"), "李明");
});

test("avatarCropRect center-crops a wide image at zoom 1", () => {
  const r = avatarCropRect(100, 50, 512, 1, 0, 0);
  assert.ok(Math.abs(r.sx - 25) < 1e-9);
  assert.equal(r.sy, 0);
  assert.ok(Math.abs(r.sw - 50) < 1e-9);
  assert.ok(Math.abs(r.sh - 50) < 1e-9);
});

test("clampAvatarPan keeps the image covering the square", () => {
  assert.deepEqual(clampAvatarPan(100, 50, 512, 1, 999, -999), {
    panX: 256,
    panY: 0,
  });
  assert.deepEqual(clampAvatarPan(100, 50, 512, 2, 9999, -9999), {
    panX: 768,
    panY: -256,
  });
});

test("avatarCropRect stays inside the source image at extreme pan/zoom", () => {
  const r = avatarCropRect(100, 50, 512, 2, 9999, -9999);
  assert.ok(r.sx >= 0 && r.sy >= 0);
  assert.ok(r.sx + r.sw <= 100 + 1e-9);
  assert.ok(r.sy + r.sh <= 50 + 1e-9);
  assert.ok(Math.abs(r.sw - r.sh) < 1e-9);
});
