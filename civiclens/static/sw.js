const CACHE_NAME = "civiclens-static-v1";
const PUBLIC_ASSETS = [
  "/static/css/style.css",
  "/static/js/auth.js",
  "/static/js/pwa.js",
  "/static/icons/icon-192.svg",
  "/static/icons/icon-512.svg",
  "/static/manifest.webmanifest",
  "/static/offline.html",
];

// Never cache authenticated pages, private images, or API responses.
const PRIVATE_PREFIXES = [
  "/api/",
  "/auth/",
  "/citizen/",
  "/admin/",
  "/maintenance/",
  "/notifications",
  "/portal",
  "/map",
  "/health",
];

function isPublicStaticAsset(url) {
  return (
    url.origin === self.location.origin &&
    url.pathname.startsWith("/static/") &&
    !PRIVATE_PREFIXES.some((prefix) => url.pathname.startsWith(prefix))
  );
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PUBLIC_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") {
    return;
  }
  const url = new URL(request.url);
  if (isPublicStaticAsset(url)) {
    event.respondWith(
      caches.match(request).then(
        (cached) =>
          cached ||
          fetch(request).then((response) => {
            if (response.ok) {
              const copy = response.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
            }
            return response;
          })
      )
    );
    return;
  }

  if (
    request.mode === "navigate" &&
    url.origin === self.location.origin &&
    !PRIVATE_PREFIXES.some((prefix) => url.pathname.startsWith(prefix))
  ) {
    event.respondWith(
      fetch(request).catch(() => caches.match("/static/offline.html"))
    );
  }
});
