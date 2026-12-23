/* Lorewick — hand-drawn vector icon set.
   One source of truth for static markup and dynamic JS icons: definitions are
   compiled once into a hidden <symbol> sprite, and every icon is an SVG
   <use> reference. All strokes/fills use currentColor, so icons inherit the
   theme, palette and hover/active states and look identical on every OS
   (no dependency on system emoji fonts). */

const NS = "http://www.w3.org/2000/svg";
const SPRITE_ID = "lw-icon-sprite";

/* Circle as a closed path — lets every icon be built from plain <path>s. */
const dot = (x, y, r) => `M${x - r} ${y}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0Z`;

/* Icon definitions: p = stroked outlines, s = soft tonal fills (16%),
   f = solid details (dots, flame cores, sparkles). */
const ICONS = {
  lock: {
    s: [
      "M7 10h10a2.6 2.6 0 0 1 2.6 2.6v4.8A2.6 2.6 0 0 1 17 20H7a2.6 2.6 0 0 1-2.6-2.6v-4.8A2.6 2.6 0 0 1 7 10Z",
    ],
    p: [
      "M7 10h10a2.6 2.6 0 0 1 2.6 2.6v4.8A2.6 2.6 0 0 1 17 20H7a2.6 2.6 0 0 1-2.6-2.6v-4.8A2.6 2.6 0 0 1 7 10Z",
      "M8.4 10V7.7a3.6 3.6 0 0 1 7.2 0V10",
    ],
    f: ["M12 13.7a1.5 1.5 0 0 0-.8 2.8v1.3h1.6v-1.3a1.5 1.5 0 0 0-.8-2.8Z"],
  },
  "book-open": {
    s: [
      "M12 6.4C9.7 4.8 6.5 4.3 3.6 4.8V17.8c2.9-.5 6.1 0 8.4 1.5 2.3-1.5 5.5-2 8.4-1.5V4.8c-2.9-.5-6.1 0-8.4 1.6Z",
    ],
    p: [
      "M3.6 4.8c2.9-.5 6.1 0 8.4 1.6 2.3-1.6 5.5-2.1 8.4-1.6V17.8c-2.9-.5-6.1 0-8.4 1.5-2.3-1.5-5.5-2-8.4-1.5V4.8Z",
      "M12 6.4v12.9",
      "M6.4 8.7c1.1-.1 2.2 0 3.2.4",
      "M6.4 11.7c1.1-.1 2.2 0 3.2.4",
      "M14.4 9.1c1.1-.4 2.2-.5 3.2-.4",
      "M14.4 12.1c1.1-.4 2.2-.5 3.2-.4",
    ],
  },
  dice: {
    s: ["M7.5 3.5h9A4 4 0 0 1 20.5 7.5v9a4 4 0 0 1-4 4h-9a4 4 0 0 1-4-4v-9a4 4 0 0 1 4-4Z"],
    p: ["M7.5 3.5h9A4 4 0 0 1 20.5 7.5v9a4 4 0 0 1-4 4h-9a4 4 0 0 1-4-4v-9a4 4 0 0 1 4-4Z"],
    f: [
      dot(8.3, 8.3, 1.15),
      dot(15.7, 8.3, 1.15),
      dot(12, 12, 1.15),
      dot(8.3, 15.7, 1.15),
      dot(15.7, 15.7, 1.15),
    ],
  },
  plus: {
    p: ["M12 5v14", "M5 12h14"],
  },
  pencil: {
    s: ["M6.3 17.7l1.1-3.7L16 5.4a2 2 0 0 1 2.8 2.8L10.2 16.8l-3.9.9Z"],
    p: ["M6.3 17.7l1.1-3.7L16 5.4a2 2 0 0 1 2.8 2.8L10.2 16.8l-3.9.9Z", "M13.9 7.5l2.8 2.8"],
  },
  trash: {
    s: ["M6.9 7.4h10.2l-.8 11.2a1.8 1.8 0 0 1-1.8 1.7H9.5a1.8 1.8 0 0 1-1.8-1.7L6.9 7.4Z"],
    p: [
      "M4 7h16",
      "M9.5 7V4.7h5V7",
      "M6.8 7l.8 12.2a1.7 1.7 0 0 0 1.7 1.6h5.4a1.7 1.7 0 0 0 1.7-1.6L17.2 7",
      "M10 11v6",
      "M14 11v6",
    ],
  },
  chat: {
    s: [
      "M6 4.5h12A3 3 0 0 1 21 7.5v7A3 3 0 0 1 18 17.5h-7.2l-4.9 3.2 1-3.2H6A3 3 0 0 1 3 14.5v-7A3 3 0 0 1 6 4.5Z",
    ],
    p: [
      "M6 4.5h12A3 3 0 0 1 21 7.5v7A3 3 0 0 1 18 17.5h-7.2l-4.9 3.2 1-3.2H6A3 3 0 0 1 3 14.5v-7A3 3 0 0 1 6 4.5Z",
    ],
    f: [dot(8.6, 11.5, 1.05), dot(12, 11.5, 1.05), dot(15.4, 11.5, 1.05)],
  },
  books: {
    s: [
      "M6 4h11.2a1.8 1.8 0 0 1 1.8 1.8v1.4a1.8 1.8 0 0 1-1.8 1.8H6A1.8 1.8 0 0 1 4.2 7.2V5.8A1.8 1.8 0 0 1 6 4Z",
      "M5 11h13.2a1.8 1.8 0 0 1 1.8 1.8v2.4a1.8 1.8 0 0 1-1.8 1.8H5a1.8 1.8 0 0 1-1.8-1.8v-2.4A1.8 1.8 0 0 1 5 11Z",
      "M16.2 15.2v5.9l2-1.3 2 1.3v-5.9Z",
    ],
    p: [
      "M6 4h11.2a1.8 1.8 0 0 1 1.8 1.8v1.4a1.8 1.8 0 0 1-1.8 1.8H6A1.8 1.8 0 0 1 4.2 7.2V5.8A1.8 1.8 0 0 1 6 4Z",
      "M5 11h13.2a1.8 1.8 0 0 1 1.8 1.8v2.4a1.8 1.8 0 0 1-1.8 1.8H5a1.8 1.8 0 0 1-1.8-1.8v-2.4A1.8 1.8 0 0 1 5 11Z",
      "M7.8 4.4v4M8.1 11.3v5.6",
      "M16.2 15.2v5.9l2-1.3 2 1.3v-5.9Z",
    ],
  },
  wand: {
    s: ["M16.5 3.2l1.3 3.4 3.4 1.3-3.4 1.3-1.3 3.4-1.3-3.4-3.4-1.3 3.4-1.3z"],
    p: [
      "M4 20l9.1-9.1",
      "M11.2 9.4l3.5 3.5",
      "M16.5 3.2l1.3 3.4 3.4 1.3-3.4 1.3-1.3 3.4-1.3-3.4-3.4-1.3 3.4-1.3z",
    ],
    f: ["M19.4 14.1l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z", dot(8.6, 5.3, 1.05)],
  },
  sliders: {
    s: [dot(12, 7, 2.45), dot(7, 12, 2.45), dot(15, 17, 2.45)],
    p: [
      "M4 7h5.6M14.4 7H20",
      "M4 12h.6M9.4 12H20",
      "M4 17h8.6M17.4 17H20",
      dot(12, 7, 2.45),
      dot(7, 12, 2.45),
      dot(15, 17, 2.45),
    ],
    f: [dot(12, 7, 0.75), dot(7, 12, 0.75), dot(15, 17, 0.75)],
  },
  sun: {
    s: [dot(12, 12, 3.6)],
    p: [
      dot(12, 12, 3.6),
      "M12 2.8v2.1M12 19.1v2.1M2.8 12h2.1M19.1 12h2.1M5.5 5.5l1.5 1.5M17 17l1.5 1.5M18.5 5.5L17 7M7 17l-1.5 1.5",
    ],
  },
  moon: {
    s: ["M19.8 14.6A8 8 0 0 1 9.4 4.2 8.2 8.2 0 1 0 19.8 14.6Z"],
    p: ["M19.8 14.6A8 8 0 0 1 9.4 4.2 8.2 8.2 0 1 0 19.8 14.6Z"],
    f: ["M17.2 4.8l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z"],
  },
  search: {
    s: [dot(10.6, 10.6, 5.6)],
    p: [dot(10.6, 10.6, 5.6), "M14.8 14.8l4.7 4.7", "M7.9 9a3.8 3.8 0 0 1 2-1.7"],
  },
  upload: {
    s: [
      "M4.6 15h14.8v3.3a1.6 1.6 0 0 1-1.6 1.6H6.2a1.6 1.6 0 0 1-1.6-1.6V15Z",
      "M12 4.7l4.4 4.4h-2.7v6.5H10.3V9.1H7.6z",
    ],
    p: [
      "M12 15.5V4.8",
      "M7.8 8.9L12 4.7l4.2 4.2",
      "M4.6 15v3.3A1.6 1.6 0 0 0 6.2 20h11.6a1.6 1.6 0 0 0 1.6-1.7V15",
    ],
  },
  download: {
    s: [
      "M4.6 15h14.8v3.3a1.6 1.6 0 0 1-1.6 1.6H6.2a1.6 1.6 0 0 1-1.6-1.6V15Z",
      "M10.3 4.5h3.4V11h2.7L12 15.4 7.6 11h2.7z",
    ],
    p: [
      "M12 4.5v10.8",
      "M7.8 11.2l4.2 4.2 4.2-4.2",
      "M4.6 15v3.3A1.6 1.6 0 0 0 6.2 20h11.6a1.6 1.6 0 0 0 1.6-1.7V15",
    ],
  },
  scroll: {
    s: [
      "M7 4h10a2 2 0 0 1 2 2v11.6a2.2 2.2 0 0 1-2.2 2.2H7.2A2.2 2.2 0 0 1 5 17.6V6a2 2 0 0 1 2-2Z",
    ],
    p: [
      "M7 4h10a2 2 0 0 1 2 2v11.6a2.2 2.2 0 0 1-2.2 2.2H7.2A2.2 2.2 0 0 1 5 17.6V6a2 2 0 0 1 2-2Z",
      "M7.4 4.4c-.9 1.1-.9 2.3 0 3.4",
      "M5.4 17.2c1.1-.9 2.3-.9 3.4 0",
      "M8.8 10.6h6.4",
      "M8.8 13.6h4.4",
    ],
  },
  brain: {
    s: [
      "M9.4 4.2A3.1 3.1 0 0 0 6.3 7.2a3 3 0 0 0-1.9 5.1 3 3 0 0 0 2.5 4.8 3.1 3.1 0 0 0 5.1 1.7V5.2a1 1 0 0 0-.6-1Z",
      "M14.6 4.2a3.1 3.1 0 0 1 3.1 3 3 3 0 0 1 1.9 5.1 3 3 0 0 1-2.5 4.8 3.1 3.1 0 0 1-5.1 1.7V5.2a1 1 0 0 1 .6-1Z",
    ],
    p: [
      "M9.4 4.2A3.1 3.1 0 0 0 6.3 7.2a3 3 0 0 0-1.9 5.1 3 3 0 0 0 2.5 4.8 3.1 3.1 0 0 0 5.1 1.7V5.2a1 1 0 0 0-.6-1Z",
      "M14.6 4.2a3.1 3.1 0 0 1 3.1 3 3 3 0 0 1 1.9 5.1 3 3 0 0 1-2.5 4.8 3.1 3.1 0 0 1-5.1 1.7V5.2a1 1 0 0 1 .6-1Z",
      "M12 5.2v13.5",
      "M8 9.2c.8-.2 1.5.1 1.9.8M7.6 13.8c.8-.1 1.5.2 1.9.9",
      "M16 9.2c-.8-.2-1.5.1-1.9.8M16.4 13.8c-.8-.1-1.5.2-1.9.9",
    ],
  },
  clapper: {
    s: ["M4.2 11.4h15.6v7.4a1.5 1.5 0 0 1-1.5 1.5H5.7a1.5 1.5 0 0 1-1.5-1.5v-7.4Z"],
    p: [
      "M4.2 7.6L18.6 4l1.2 4L5.4 11.6z",
      "M4.2 11.4h15.6v7.4a1.5 1.5 0 0 1-1.5 1.5H5.7a1.5 1.5 0 0 1-1.5-1.5v-7.4Z",
      "M8.4 7.1l1.7 2.9M13.4 5.9l1.7 2.9",
    ],
  },
  play: {
    s: [dot(12, 12, 8.4)],
    p: [dot(12, 12, 8.4), "M10 8.3l5.7 3.7-5.7 3.7z"],
  },
  "pen-nib": {
    s: [
      "M12 3.4c3 3.1 4.7 5.8 4.7 8.5A4.7 4.7 0 0 1 12 16.6a4.7 4.7 0 0 1-4.7-4.7c0-2.7 1.7-5.4 4.7-8.5Z",
    ],
    p: [
      "M12 3.4c3 3.1 4.7 5.8 4.7 8.5A4.7 4.7 0 0 1 12 16.6a4.7 4.7 0 0 1-4.7-4.7c0-2.7 1.7-5.4 4.7-8.5Z",
      "M12 13.1v7.4",
      "M8.5 20.5h7",
    ],
    f: [dot(12, 11.4, 1.15)],
  },
  mask: {
    s: [
      "M4.2 5.3c2.6.8 5 1 7.8.3 2.8.7 5.2.5 7.8-.3v5.9c0 4.4-3.3 7.7-7.8 8.7-4.5-1-7.8-4.3-7.8-8.7V5.3Z",
    ],
    p: [
      "M4.2 5.3c2.6.8 5 1 7.8.3 2.8.7 5.2.5 7.8-.3v5.9c0 4.4-3.3 7.7-7.8 8.7-4.5-1-7.8-4.3-7.8-8.7V5.3Z",
      "M4.2 6.9L2.4 5.7M19.8 6.9l1.8-1.2",
      "M9 14.2c1.9 1.6 4.1 1.6 6 0",
    ],
    f: [dot(8.9, 10.5, 0.95), dot(15.1, 10.5, 0.95)],
  },
  sparkles: {
    s: ["M10 3.6l1.5 4 4 1.5-4 1.5-1.5 4-1.5-4-4-1.5 4-1.5z"],
    p: ["M10 3.6l1.5 4 4 1.5-4 1.5-1.5 4-1.5-4-4-1.5 4-1.5z"],
    f: ["M17.6 12l.9 2.3 2.3.9-2.3.9-.9 2.3-.9-2.3-2.3-.9 2.3-.9z", dot(18.1, 5.2, 1.15)],
  },
  clipboard: {
    s: ["M6 5h12a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2Z"],
    p: [
      "M6 5h12a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2Z",
      "M9 5V3.8a1.2 1.2 0 0 1 1.2-1.2h3.6A1.2 1.2 0 0 1 15 3.8V5",
      "M8.4 11l1.4 1.4 2.3-2.3M13.7 11.2h2.1",
      "M8.4 16l1.4 1.4 2.3-2.3M13.7 16.2h2.1",
    ],
  },
  image: {
    s: [
      "M5 4.5h14a1.5 1.5 0 0 1 1.5 1.5v12a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 18V6A1.5 1.5 0 0 1 5 4.5Z",
    ],
    p: [
      "M5 4.5h14a1.5 1.5 0 0 1 1.5 1.5v12a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 18V6A1.5 1.5 0 0 1 5 4.5Z",
      "M4 16.8l4.4-4.4 3.5 3.5 2.3-2.3 5.8 5.8",
    ],
    f: [dot(8.5, 8.4, 1.45)],
  },
  plug: {
    s: ["M6.5 8.8h11v2.7a5.5 5.5 0 0 1-4.5 5.4V20h-2v-3.1a5.5 5.5 0 0 1-4.5-5.4V8.8Z"],
    p: [
      "M9 3.5v5.3M15 3.5v5.3",
      "M6.5 8.8h11v2.7a5.5 5.5 0 0 1-4.5 5.4V20h-2v-3.1a5.5 5.5 0 0 1-4.5-5.4V8.8Z",
    ],
  },
  monitor: {
    s: [
      "M4 4h16a1.5 1.5 0 0 1 1.5 1.5v10A1.5 1.5 0 0 1 20 17H4a1.5 1.5 0 0 1-1.5-1.5v-10A1.5 1.5 0 0 1 4 4Z",
    ],
    p: [
      "M4 4h16a1.5 1.5 0 0 1 1.5 1.5v10A1.5 1.5 0 0 1 20 17H4a1.5 1.5 0 0 1-1.5-1.5v-10A1.5 1.5 0 0 1 4 4Z",
      "M8.5 20.5h7M12 17v3.5",
    ],
  },
  check: {
    s: [dot(12, 12, 8.4)],
    p: [dot(12, 12, 8.4), "M8 12.2l2.7 2.7 5.4-5.4"],
  },
  x: {
    p: ["M6.5 6.5l11 11", "M17.5 6.5l-11 11"],
  },
  "arrow-up": {
    p: ["M12 19V5", "M6.8 10.2L12 5l5.2 5.2"],
  },
  "arrow-down": {
    p: ["M12 5v14", "M6.8 13.8L12 19l5.2-5.2"],
  },
  undo: {
    p: ["M9.4 7L4.5 12l4.9 5", "M4.5 12h9.2a4.8 4.8 0 0 1 4.8 4.8v1.2"],
  },
  "corner-up-left": {
    p: ["M9 7l-4.5 4.5L9 16", "M4.5 11.5h10.2a4.8 4.8 0 0 1 4.8 4.8v1.2"],
  },
  volume: {
    s: [
      "M4.8 9.2h3.4l4.2-3.5a.8.8 0 0 1 1.4.6v11.4a.8.8 0 0 1-1.4.6l-4.2-3.5H4.8a1 1 0 0 1-1-1v-3.6a1 1 0 0 1 1-1Z",
    ],
    p: [
      "M4.8 9.2h3.4l4.2-3.5a.8.8 0 0 1 1.4.6v11.4a.8.8 0 0 1-1.4.6l-4.2-3.5H4.8a1 1 0 0 1-1-1v-3.6a1 1 0 0 1 1-1Z",
      "M16.2 9.2a4 4 0 0 1 0 5.6",
      "M18.8 6.8a7.5 7.5 0 0 1 0 10.4",
    ],
  },
  stop: {
    s: [
      "M8 6.8h8a1.2 1.2 0 0 1 1.2 1.2v8a1.2 1.2 0 0 1-1.2 1.2H8A1.2 1.2 0 0 1 6.8 16V8A1.2 1.2 0 0 1 8 6.8Z",
    ],
    p: [
      "M8 6.8h8a1.2 1.2 0 0 1 1.2 1.2v8a1.2 1.2 0 0 1-1.2 1.2H8A1.2 1.2 0 0 1 6.8 16V8A1.2 1.2 0 0 1 8 6.8Z",
    ],
  },
  refresh: {
    p: ["M19.8 12a7.8 7.8 0 1 1-2.2-5.5", "M19.8 4.5v5h-5"],
  },
  copy: {
    s: [
      "M9 9h9.3a1.7 1.7 0 0 1 1.7 1.7v8.6a1.7 1.7 0 0 1-1.7 1.7H9a1.7 1.7 0 0 1-1.7-1.7v-8.6A1.7 1.7 0 0 1 9 9Z",
    ],
    p: [
      "M9 9h9.3a1.7 1.7 0 0 1 1.7 1.7v8.6a1.7 1.7 0 0 1-1.7 1.7H9a1.7 1.7 0 0 1-1.7-1.7v-8.6A1.7 1.7 0 0 1 9 9Z",
      "M5.7 15H5a1.7 1.7 0 0 1-1.7-1.7V4.7A1.7 1.7 0 0 1 5 3h8.6a1.7 1.7 0 0 1 1.7 1.7V5",
    ],
  },
  ban: {
    s: [dot(12, 12, 8.4)],
    p: [dot(12, 12, 8.4), "M5.9 5.9l12.2 12.2"],
  },
  user: {
    s: [dot(12, 8, 3.6), "M4.8 20.2c.6-3.9 3.4-6.2 7.2-6.2s6.6 2.3 7.2 6.2Z"],
    p: [dot(12, 8, 3.6), "M4.8 20.2c.6-3.9 3.4-6.2 7.2-6.2s6.6 2.3 7.2 6.2"],
  },
  feather: {
    s: [
      "M19.8 4.1C13.8 4.2 9.2 6.8 7.5 11.2c-.8 2.1-.4 4.1.6 5.6L4 20.9l1.2 1.2 4.1-4.1c1.5 1 3.5 1.4 5.6.6 4.4-1.7 7-6.3 7.1-12.3l-2.2-2.2Z",
    ],
    p: [
      "M20 4C14 4.1 9.2 6.8 7.5 11.2c-.8 2.1-.4 4.1.6 5.6L4 20.9l1.2 1.2 4.1-4.1c1.5 1 3.5 1.4 5.6.6 4.4-1.7 7.1-6.3 7.1-12.3L18.8 4H20Z",
      "M4.7 20.2L15.4 9.5",
      "M11.1 7.6l5.4 5.4",
    ],
  },
};

const SPRITE_PATH_ATTRS = {
  s: { fill: "currentColor", opacity: "0.16", stroke: "none" },
  f: { fill: "currentColor", stroke: "none" },
};

function buildSymbol(doc, name) {
  const def = ICONS[name];
  const sym = doc.createElementNS(NS, "symbol");
  sym.setAttribute("id", "i-" + name);
  sym.setAttribute("viewBox", "0 0 24 24");
  for (const kind of ["s", "p", "f"]) {
    for (const d of def[kind] || []) {
      const path = doc.createElementNS(NS, "path");
      path.setAttribute("d", d);
      const attrs = SPRITE_PATH_ATTRS[kind];
      if (attrs) {
        for (const [k, v] of Object.entries(attrs)) path.setAttribute(k, v);
      } else {
        // absolute stroke width: strokes stay crisp at 12-20px render sizes
        path.setAttribute("vector-effect", "non-scaling-stroke");
      }
      sym.appendChild(path);
    }
  }
  return sym;
}

/* Insert the shared SVG sprite once (hidden, zero-size). */
export function ensureIconSprite() {
  if (document.getElementById(SPRITE_ID)) return;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("id", SPRITE_ID);
  svg.setAttribute("class", "icon-sprite");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  for (const name of Object.keys(ICONS)) svg.appendChild(buildSymbol(document, name));
  document.documentElement.appendChild(svg);
}

export const ICON_NAMES = Object.freeze(Object.keys(ICONS));

export function hasIcon(name) {
  return Object.prototype.hasOwnProperty.call(ICONS, name);
}

/* Create an <svg class="icon …"><use href="#i-name"/></svg>. */
export function iconEl(name, extraClass = "") {
  if (!hasIcon(name)) return null;
  ensureIconSprite();
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "icon" + (extraClass ? " " + extraClass : ""));
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  const use = document.createElementNS(NS, "use");
  use.setAttribute("href", "#i-" + name);
  svg.appendChild(use);
  return svg;
}

export function setIcon(el, name) {
  const svg = iconEl(name);
  if (!svg) {
    el.textContent = name;
    return;
  }
  el.replaceChildren(svg);
}

export function iconSpan(name, cls = "") {
  const span = document.createElement("span");
  if (cls) span.className = cls;
  span.setAttribute("data-icon", name);
  const svg = iconEl(name);
  if (svg) span.appendChild(svg);
  else span.textContent = name;
  return span;
}

/* Replace every static <span data-icon="…"> in the document with its icon. */
export function hydrateIcons(root = document) {
  if (!root.querySelectorAll) return;
  root.querySelectorAll("[data-icon]").forEach((el) => {
    const name = el.getAttribute("data-icon");
    if (!hasIcon(name)) return;
    const svg = iconEl(name);
    if (svg) el.replaceChildren(svg);
  });
}
