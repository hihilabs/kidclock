// Page shell: network first, cached copy when the home server is unreachable.
// Photos: cache first, so the slideshow keeps working offline.
const CACHE = "kidclock-v1";
const PHOTOS = "kidclock-photos-v1";
const SHELL = ["./", "index.html", "style.css", "app.js", "extras.js", "grocery.js", "alarms.js", "cartoons.js", "stories.js", "holiday.js"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)));
  self.skipWaiting();
});
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/")) return;

  if (url.pathname.startsWith("/photos/") || url.host.endsWith("googleusercontent.com")) {
    e.respondWith(caches.open(PHOTOS).then(async (c) => {
      const hit = await c.match(e.request);
      if (hit) return hit;
      const r = await fetch(e.request);
      if (r.ok || r.type === "opaque") c.put(e.request, r.clone());
      return r;
    }));
    return;
  }

  if (url.origin !== location.origin && !url.host.includes("fonts.g")) return;
  e.respondWith(
    fetch(e.request)
      .then((r) => {
        const copy = r.clone();
        caches.open(CACHE).then((c) => c.put(e.request, copy));
        return r;
      })
      .catch(() => caches.match(e.request, { ignoreSearch: true }))
  );
});
