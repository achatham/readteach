// ReadQuest Service Worker
// - Network-first for HTML navigation (so fresh deployments & auth bounces reach the gate)
// - Cache-first in MEDIA_CACHE for immutable /api/media/* and /fonts/* assets
// - Cache-first in SHELL_CACHE for /manifest.webmanifest, /icon.svg, and /assets/*
// - Safe .catch() handling + /api/health probe so cross-origin oauth2-proxy redirects always emit auth-bounce

const BUILD_ID = "__READQUEST_BUILD_ID__";
const MEDIA_CACHE = "readquest-media-v2";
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

async function notifyAuthBounce(loginUrl) {
  try {
    const clients = await self.clients.matchAll({
      type: "window",
      includeUncontrolled: true,
    });
    for (const client of clients) {
      client.postMessage({ type: "auth-bounce", loginUrl: loginUrl || null });
    }
  } catch {
    // Ignore broadcast errors
  }
}

function detectAuthBounce(response) {
  if (!response) return null;
  if (response.redirected) {
    return response.url || null;
  }
  if (response.status === 401 || response.status === 403) {
    const header = response.headers && response.headers.get("X-Auth-Login");
    if (header) return header;
  }
  return null;
}

async function probeAuthOnFetchError() {
  try {
    const probe = await fetch("/api/health", {
      cache: "no-store",
      credentials: "same-origin",
    });
    const loginUrl = detectAuthBounce(probe);
    if (loginUrl) {
      await notifyAuthBounce(loginUrl);
      return true;
    }
  } catch {
    // Truly offline or cross-origin blocked
  }
  return false;
}

function isImmutableMedia(url) {
  return url.pathname.startsWith("/api/media/") || url.pathname.startsWith("/fonts/");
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
  if (url.pathname === "/sw.js" || url.pathname === "/version.json") return;

  // Never cache HTTP Range requests (used by <video> MP4 streaming)
  if (request.headers.has("range")) {
    event.respondWith(
      fetch(request)
        .then((response) => {
          const loginUrl = detectAuthBounce(response);
          if (loginUrl) void notifyAuthBounce(loginUrl);
          return response;
        })
        .catch(async () => {
          await probeAuthOnFetchError();
          return Response.error();
        })
    );
    return;
  }

  // Immutable media & fonts in MEDIA_CACHE
  if (isImmutableMedia(url)) {
    event.respondWith(
      caches.open(MEDIA_CACHE).then(async (cache) => {
        const cached = await cache.match(request);
        if (cached) return cached;

        try {
          const response = await fetch(request);
          const loginUrl = detectAuthBounce(response);
          if (loginUrl) {
            await notifyAuthBounce(loginUrl);
            return response;
          }
          if (response.ok && response.status === 200 && !response.redirected) {
            cache.put(request, response.clone()).catch(() => undefined);
          }
          return response;
        } catch {
          await probeAuthOnFetchError();
          return Response.error();
        }
      })
    );
    return;
  }

  // Navigation HTML: network-first so auth gate and latest bundle work
  if (isNavigationRequest(request)) {
    event.respondWith(
      fetch(request, { cache: "no-store" })
        .then(async (response) => {
          const loginUrl = detectAuthBounce(response);
          if (loginUrl) {
            await notifyAuthBounce(loginUrl);
            return response;
          }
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
          const bounced = await probeAuthOnFetchError();
          if (bounced) {
            return new Response("Authentication required", {
              status: 401,
              statusText: "Unauthorized",
            });
          }
          const cached = await caches.match(request);
          if (cached) return cached;
          return new Response("Offline", { status: 503, statusText: "Offline" });
        })
    );
    return;
  }

  // Dynamic /api/* requests: network-only with auth-bounce detection & safe .catch()
  if (url.pathname.startsWith("/api/")) {
    event.respondWith(
      fetch(request)
        .then(async (response) => {
          const loginUrl = detectAuthBounce(response);
          if (loginUrl) {
            await notifyAuthBounce(loginUrl);
          }
          return response;
        })
        .catch(async () => {
          await probeAuthOnFetchError();
          return Response.error();
        })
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
          const loginUrl = detectAuthBounce(response);
          if (loginUrl) {
            await notifyAuthBounce(loginUrl);
            return response;
          }
          if (response.ok && response.status === 200 && !response.redirected) {
            cache.put(request, response.clone()).catch(() => undefined);
          }
          return response;
        } catch {
          await probeAuthOnFetchError();
          return Response.error();
        }
      })
    );
  }
});
