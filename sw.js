"use strict";

const CACHE_NAME = "mangroo-pwa-v1";
// 발표장 Wi-Fi 지연을 흡수하되 구버전 스냅샷 고착을 막기 위한 Network-First 상한 (2.8초)
const SW_SNAPSHOT_TIMEOUT_MS = 2800;
const SHELL_ASSETS = [
  "./app.html",
  "./manifest.webmanifest",
  "./assets/mangroo-icon.svg"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((k) => k.startsWith("mangroo-pwa-") && k !== CACHE_NAME)
          .map((k) => caches.delete(k))
      ))
      .then(() => self.clients.claim())
  );
});

async function networkFirstWithTimeout(request, timeoutMs, noStore) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const fetchOpts = noStore
      ? { signal: ctrl.signal, cache: "no-store" }
      : { signal: ctrl.signal };
    const response = await fetch(request, fetchOpts);
    if (response && response.ok) {
      const cache = await caches.open(CACHE_NAME);
      cache.put(request, response.clone()).catch(() => {});
      return response;
    }
    throw new Error("Non-OK response");
  } catch (_err) {
    const cached = await caches.match(request);
    if (cached) return cached;
    throw _err;
  } finally {
    clearTimeout(timer);
  }
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.includes("/api/")) return;

  if (url.pathname.endsWith("/assets/live_snapshot.json")) {
    event.respondWith(networkFirstWithTimeout(req, SW_SNAPSHOT_TIMEOUT_MS, true));
    return;
  }

  if (req.mode === "navigate" || url.pathname.endsWith("/app.html")) {
    event.respondWith(
      networkFirstWithTimeout(req, SW_SNAPSHOT_TIMEOUT_MS, false)
        .catch(() => caches.match("./app.html"))
    );
    return;
  }

  if (url.pathname.endsWith("/manifest.webmanifest") || url.pathname.endsWith("/assets/mangroo-icon.svg")) {
    event.respondWith(
      caches.match(req).then((hit) => hit || fetch(req))
    );
  }
});
