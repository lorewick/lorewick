#!/usr/bin/env python3
"""Generate PWA PNG icons with stdlib only (dark rounded square + gold diamond)."""

import os
import struct
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "web", "icons")
BG = (0x16, 0x16, 0x1C, 255)
GOLD = (0xD9, 0xA4, 0x41, 255)
CLEAR = (0, 0, 0, 0)


def _chunk(kind, data):
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def _inside_rounded(x, y, size, radius):
    cx = min(max(x, radius), size - 1 - radius)
    cy = min(max(y, radius), size - 1 - radius)
    return (x - cx) ** 2 + (y - cy) ** 2 <= radius * radius


def render(size):
    rows = []
    radius = int(size * 0.20)
    half = size * 0.31
    c = (size - 1) / 2.0
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            if abs(x - c) + abs(y - c) <= half:
                px = GOLD
            elif _inside_rounded(x, y, size, radius):
                px = BG
            else:
                px = CLEAR
            row.extend(px)
        rows.append(bytes(row))
    raw = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, 9))
        + _chunk(b"IEND", b"")
    )


def main():
    os.makedirs(OUT, exist_ok=True)
    for size in (192, 512):
        path = os.path.join(OUT, f"icon-{size}.png")
        with open(path, "wb") as f:
            f.write(render(size))
        print("wrote", path)


if __name__ == "__main__":
    main()
