// ReadQuest Service Worker
// - Network-first for HTML navigation (so fresh deployments reach the client)
// - ETag-revalidated MEDIA_CACHE for /api/media/* (Cloud Storage is source of truth;
//   audio revalidates via If-None-Match/304 with offline fallback, art uses stale-while-revalidate)
// - Cache-first in MEDIA_CACHE for static /fonts/*
// - Cache-first in SHELL_CACHE for /manifest.webmanifest, /icon.svg, and /assets/*
// - Passthrough for Firebase Hosting /__/* auth handlers and HTTP Range requests
// - Emits auth-bounce to window clients on 401/403 from protected /api/* routes

const BUILD_ID = "__READQUEST_BUILD_ID__";
const MEDIA_CACHE = "readquest-media-v5";
const SHELL_CACHE = `readquest-shell-${BUILD_ID}`;

self.addEventListener("install", (event) => {
  event.waitUntil(
    Promise.all([
      caches
        .open(SHELL_CACHE)
        .then((cache) =>
          cache.addAll(["/manifest.webmanifest", "/icon.svg"]).catch(() => undefined)
        ),
      caches
        .open(MEDIA_CACHE)
        .then((cache) =>
          cache
            .addAll(["/fonts/Andika-Regular.ttf", "/fonts/Andika-Bold.ttf"])
            .catch(() => undefined)
        ),
    ])
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== MEDIA_CACHE && key !== SHELL_CACHE)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") {
    self.skipWaiting();
  }
});

function isAuthProtectedApi(url) {
  if (!url.pathname.startsWith("/api/")) return false;
  if (url.pathname === "/api/health") return false;
  if (url.pathname.startsWith("/api/auth/")) return false;
  return true;
}

async function notifyAuthBounce(status, pathname) {
  try {
    const clients = await self.clients.matchAll({
      type: "window",
      includeUncontrolled: true,
    });
    for (const client of clients) {
      client.postMessage({
        type: "auth-bounce",
        status: status || 401,
        pathname: pathname || null,
      });
    }
  } catch {
    // Ignore broadcast errors
  }
}

async function reportApiAuthFailure(url, response) {
  if (!response || !isAuthProtectedApi(url)) return false;
  if (response.status === 401 || response.status === 403) {
    await notifyAuthBounce(response.status, url.pathname);
    return true;
  }
  return false;
}

function isStaticFont(url) {
  return url.pathname.startsWith("/fonts/");
}

function isCloudMedia(url) {
  return url.pathname.startsWith("/api/media/");
}

function isCloudAudio(url) {
  return url.pathname.startsWith("/api/media/audio/");
}

async function fetchMediaWithEtag(url, request, cache, cached) {
  const headers = new Headers(request.headers);
  const cachedEtag = cached ? cached.headers.get("ETag") : null;
  if (cachedEtag) {
    headers.set("If-None-Match", cachedEtag);
  }
  const response = await fetch(new Request(request, { headers, cache: "no-cache" }));
  if (await reportApiAuthFailure(url, response)) {
    return response;
  }
  if (response.status === 304 && cached) {
    return cached;
  }
  if (response.ok && response.status === 200 && !response.redirected) {
    cache.put(request, response.clone()).catch(() => undefined);
  }
  return response;
}

function isShellStaticAsset(url) {
  return (
    url.pathname.startsWith("/assets/") ||
    url.pathname === "/manifest.webmanifest" ||
    url.pathname === "/icon.svg"
  );
}

function isNavigationRequest(request) {
  if (request.mode === "navigate") return true;
  const accept = request.headers.get("Accept") || "";
  return accept.includes("text/html");
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (
    url.pathname === "/sw.js" ||
    url.pathname === "/version.json" ||
    url.pathname.startsWith("/__/")
  ) {
    return;
  }

  // Never cache HTTP Range requests (used by <video> MP4 streaming)
  if (request.headers.has("range")) {
    event.respondWith(
      fetch(request)
        .then((response) => {
          void reportApiAuthFailure(url, response);
          return response;
        })
        .catch(() => Response.error())
    );
    return;
  }

  // Static fonts: cache-first in MEDIA_CACHE
  if (isStaticFont(url)) {
    event.respondWith(
      caches.open(MEDIA_CACHE).then(async (cache) => {
        const cached = await cache.match(request);
        if (cached) return cached;
        try {
          const response = await fetch(request);
          if (response.ok && response.status === 200 && !response.redirected) {
            cache.put(request, response.clone()).catch(() => undefined);
          }
          return response;
        } catch {
          return Response.error();
        }
      })
    );
    return;
  }

  // Cloud Storage media (/api/media/*): ETag-revalidated so GCS edits take effect without code changes
  if (isCloudMedia(url)) {
    event.respondWith(
      caches.open(MEDIA_CACHE).then(async (cache) => {
        const cached = await cache.match(request);

        // Small audio clips (words/phonemes/prompts): revalidate via If-None-Match/304 first
        // (with fast timeout fallback to cache if offline or slow) so regenerated GCS clips play immediately.
        if (isCloudAudio(url)) {
          if (!cached) {
            try {
              return await fetchMediaWithEtag(url, request, cache, null);
            } catch {
              return Response.error();
            }
          }
          const networkPromise = fetchMediaWithEtag(url, request, cache, cached).catch(
            () => cached
          );
          const timeoutPromise = new Promise((resolve) => {
            setTimeout(() => resolve(cached), 1500);
          });
          event.waitUntil(networkPromise.then(() => undefined));
          return Promise.race([networkPromise, timeoutPromise]);
        }

        // Art & other non-range media: instant stale-while-revalidate with ETag
        if (cached) {
          event.waitUntil(
            fetchMediaWithEtag(url, request, cache, cached).catch(() => undefined)
          );
          return cached;
        }
        try {
          return await fetchMediaWithEtag(url, request, cache, null);
        } catch {
          return Response.error();
        }
      })
    );
    return;
  }

  // Navigation HTML: network-first so latest bundle loads cleanly
  if (isNavigationRequest(request)) {
    event.respondWith(
      fetch(request, { cache: "no-store" })
        .then((response) => {
          if (response.ok && response.status === 200 && !response.redirected) {
            const copy = response.clone();
            caches
              .open(SHELL_CACHE)
              .then((cache) => cache.put(request, copy))
              .catch(() => undefined);
          }
          return response;
        })
        .catch(async () => {
          const cached = await caches.match(request);
          if (cached) return cached;
          return new Response("Offline", { status: 503, statusText: "Offline" });
        })
    );
    return;
  }

  // Dynamic /api/* requests: network-only with 401/403 auth-bounce notification
  if (url.pathname.startsWith("/api/")) {
    event.respondWith(
      fetch(request)
        .then(async (response) => {
          await reportApiAuthFailure(url, response);
          return response;
        })
        .catch(() => Response.error())
    );
    return;
  }

  // Shell static assets (/manifest.webmanifest, /icon.svg, /assets/*) in SHELL_CACHE
  if (isShellStaticAsset(url)) {
    event.respondWith(
      caches.open(SHELL_CACHE).then(async (cache) => {
        const cached = await cache.match(request);
        if (cached) return cached;

        try {
          const response = await fetch(request);
          if (response.ok && response.status === 200 && !response.redirected) {
            cache.put(request, response.clone()).catch(() => undefined);
          }
          return response;
        } catch {
          return Response.error();
        }
      })
    );
  }
});
