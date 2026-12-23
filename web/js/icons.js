/* Lorewick — vector UI icons. One stroke-capable SVG set rendered with
   currentColor, so icons look the same on Windows, Linux and macOS instead
   of depending on each system's emoji font (Windows 10 lacks newer emoji
   such as the magic wand and draws them as empty boxes). */

const NS = "http://www.w3.org/2000/svg";

const PATHS = {
  lock: [
    "M6 11h12a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1z",
    "M8 11V8a4 4 0 0 1 8 0v3",
  ],
  "book-open": ["M3 5c3-1 6-1 9 1v14c-3-2-6-2-9-1z", "M21 5c-3-1-6-1-9 1v14c3-2 6-2 9-1z"],
  dice: [
    "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z",
    "M8 8h.01",
    "M16 8h.01",
    "M12 12h.01",
    "M8 16h.01",
    "M16 16h.01",
  ],
  plus: ["M12 5v14", "M5 12h14"],
  pencil: ["M4 20l4-1L19 8a2.8 2.8 0 0 0-4-4L4 15z", "M13.5 6.5l4 4"],
  trash: ["M4 7h16", "M9 7V4h6v3", "M6 7l1 13h10l1-13", "M10 11v6", "M14 11v6"],
  chat: [
    "M21 12a8 8 0 0 1-11.6 7.1L3 21l1.9-6.4A8 8 0 1 1 21 12z",
    "M8 12h.01",
    "M12 12h.01",
    "M16 12h.01",
  ],
  books: ["M4 5a2 2 0 0 1 2-2h5v18H6a2 2 0 0 1-2-2z", "M13 5a2 2 0 0 1 2-2h5v14h-5a2 2 0 0 0-2 2z"],
  wand: [
    "M4 20l10-10",
    "M14.5 4l1 2.5L18 7.5l-2.5 1L14.5 11l-1-2.5L11 7.5l2.5-1z",
    "M19 14l.7 1.8 1.8.7-1.8.7L19 19l-.7-1.8-1.8-.7 1.8-.7z",
  ],
  sliders: ["M4 6h9M17 6h3M4 12h3M11 12h9M4 18h7M15 18h5", "M15 4v4M9 10v4M13 16v4"],
  sun: [
    "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
    "M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4",
  ],
  moon: ["M20 15.5A8.5 8.5 0 0 1 8.5 4 8.5 8.5 0 1 0 20 15.5z"],
  search: ["M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z", "M20 20l-4-4"],
  upload: ["M12 15V4", "M8 8l4-4 4 4", "M5 14v5h14v-5"],
  download: ["M12 4v11", "M8 11l4 4 4-4", "M5 14v5h14v-5"],
  scroll: ["M6 3h9l3 3v15H6z", "M9 9h6M9 13h6M9 17h4"],
  brain: [
    "M9.5 4A3 3 0 0 0 6.5 7a3 3 0 0 0-2 5.2A3 3 0 0 0 7 17.5 3 3 0 0 0 12 19V5a1 1 0 0 0-1-1z",
    "M14.5 4A3 3 0 0 1 17.5 7a3 3 0 0 1 2 5.2 3 3 0 0 1-2.5 5.3A3 3 0 0 1 12 19V5a1 1 0 0 1 1-1z",
  ],
  play: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M10 8l6 4-6 4z"],
  "pen-nib": ["M12 3l6 7-4.5 9h-3L6 10z", "M12 3v7", "M9 14h6"],
  mask: [
    "M4 5c3 1 5 1 8 0 3 1 5 1 8 0v6c0 5-4 9-8 10-4-1-8-5-8-10z",
    "M8 10h.01",
    "M16 10h.01",
    "M9 15c2 1.5 4 1.5 6 0",
  ],
  sparkles: [
    "M11 3l1.7 4.3L17 9l-4.3 1.7L11 15l-1.7-4.3L5 9l4.3-1.7z",
    "M18.5 14l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z",
  ],
  clipboard: [
    "M6 4h12a1 1 0 0 1 1 1v15a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z",
    "M9 4V2h6v2",
    "M8 10h8M8 14h8M8 18h5",
  ],
  image: [
    "M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z",
    "M8.5 8h.01",
    "M21 15l-5-5-9 9",
  ],
  plug: ["M9 3v6M15 3v6", "M6 9h12v3a6 6 0 0 1-12 0z", "M12 18v3"],
  monitor: [
    "M3 4h18a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z",
    "M8 21h8M12 17v4",
  ],
  check: ["M5 12l4 4L19 6"],
  x: ["M6 6l12 12", "M18 6L6 18"],
  "arrow-up": ["M12 19V5", "M6 11l6-6 6 6"],
  "arrow-down": ["M12 5v14", "M6 13l6 6 6-6"],
  undo: ["M9 7L4 12l5 5", "M4 12h10a6 6 0 0 1 0 12"],
  "corner-up-left": ["M9 7L4 12l5 5", "M4 12h11a5 5 0 0 1 0 10"],
  volume: ["M4 9h3l4-4v14l-4-4H4z", "M15 9a4 4 0 0 1 0 6", "M17.5 6.5a8 8 0 0 1 0 11"],
  stop: ["M7 7h10v10H7z"],
  refresh: ["M20 12a8 8 0 1 1-2.3-5.7", "M20 4v5h-5"],
  copy: ["M9 9h11v11H9z", "M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"],
  ban: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M5.7 5.7l12.6 12.6"],
  user: ["M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8z", "M4 21a8 8 0 0 1 16 0"],
  feather: ["M20 4L9 15l-3 1 1-3L18 2z", "M8 16l-4 4", "M13 6l4 4"],
  clapper: [
    "M3 7l16-4 1 4L4 11z",
    "M3 11h18v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z",
    "M8 7l2 3M13 5.5l2 3",
  ],
};

export function hasIcon(name) {
  return Object.prototype.hasOwnProperty.call(PATHS, name);
}

/* Create an <svg class="icon …"> with the given icon name.
   Unknown names return null so callers can fall back to plain text. */
export function iconEl(name, extraClass = "") {
  if (!hasIcon(name)) return null;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "icon" + (extraClass ? " " + extraClass : ""));
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  for (const d of PATHS[name]) {
    const p = document.createElementNS(NS, "path");
    p.setAttribute("d", d);
    svg.appendChild(p);
  }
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

/* Replace every static <span data-icon="…"> in the document with its SVG. */
export function hydrateIcons(root = document) {
  root.querySelectorAll("[data-icon]").forEach((el) => {
    const svg = iconEl(el.getAttribute("data-icon"));
    if (svg) el.replaceChildren(svg);
  });
}
