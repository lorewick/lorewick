/* Lorewick service worker — static shell only. /api/* and SSE are never
   intercepted or cached. */

const SHELL_VERSION = "0.5.0";
const CACHE = "lorewick-shell-" + SHELL_VERSION + "-r2";
const SHELL = [
  "/",
  "/index.html",
  "/css/style.css",
  "/fonts/NotoSerifDisplay-Regular.woff2",
  "/fonts/NotoSerifDisplay-Bold.woff2",
  "/favicon.svg",
  "/manifest.webmanifest",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/js/api.js",
  "/js/attachments.js",
  "/js/avatars.js",
  "/js/cast.js",
  "/js/dictation.js",
  "/js/display.js",
  "/js/i18n.js",
  "/js/icons.js",
  "/js/langcheck.js",
  "/js/locales/en.js",
  "/js/locales/ru.js",
  "/js/locales/es.js",
  "/js/locales/pt-BR.js",
  "/js/locales/de.js",
  "/js/locales/fr.js",
  "/js/locales/it.js",
  "/js/locales/pl.js",
  "/js/locales/uk.js",
  "/js/locales/tr.js",
  "/js/locales/zh-Hans.js",
  "/js/locales/ja.js",
  "/js/locales/ko.js",
  "/js/locales/id.js",
  "/js/main.js",
  "/js/markdown.js",
  "/js/pwa.js",
  "/js/queue.js",
  "/js/search.js",
  "/js/speech.js",
  "/js/store.js",
  "/js/tooltip.js",
  "/js/typefocus.js",
  "/js/ui.js",
  "/js/wallpaper.js",
  "/js/views/characters.js",
  "/js/views/chat.js",
  "/js/views/lorebook.js",
  "/js/views/settings.js",
  "/js/views/wizard.js",
];

self.addEventListener("install", (event) => {
  // cache: "reload" bypasses the HTTP cache so a restarted server always
  // puts fresh JS/CSS into the new shell cache
  event.waitUntil(
    caches
      .open(CACHE)
      .then((c) => c.addAll(SHELL.map((url) => new Request(url, { cache: "reload" })))),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            // Drop every other shell cache on this origin, including caches
            // left over from older app versions/names.
            .filter((k) => k !== CACHE)
            .map((k) => caches.delete(k)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;

  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then((c) => c.put("/index.html", copy));
          }
          return res;
        })
        .catch(() => caches.match("/index.html")),
    );
    return;
  }

  event.respondWith(
    caches.match(req).then((hit) => {
      if (hit) return hit;
      return fetch(req).then((res) => {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy));
        }
        return res;
      });
    }),
  );
});
