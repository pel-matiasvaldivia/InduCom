"use strict";
const C = {{ config|safe }};
const SHELL = `taller-base-${C.version}`, PAGES = "taller-paginas";

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(SHELL).then((cache) => cache.addAll(C.shell)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((names) => Promise.all(names.filter((n) => n.startsWith("taller-base-") && n !== SHELL).map((n) => caches.delete(n))))
    .then(() => self.clients.claim()));
});

const withTimeout = (promise, ms) => Promise.race([promise, new Promise((_, no) => setTimeout(() => no(new Error("lento")), ms))]);

async function fromNetwork(event, name, saved) {
  const request = event.request;
  const response = fetch(request).then((r) => {
    // Las respuestas redirigidas son el ingreso de usuario: no se guardan
    if (r.ok && !r.redirected) {
      const copy = r.clone();
      event.waitUntil(caches.open(name).then((cache) => cache.put(request, copy)));
    }
    return r;
  });
  // Con señal débil no se espera indefinidamente si hay una copia guardada
  return saved ? withTimeout(response, 6000) : response;
}

async function page(event) {
  const cache = await caches.open(PAGES);
  const saved = await cache.match(event.request);
  try {
    return await fromNetwork(event, PAGES, saved);
  } catch {
    if (saved) return saved;
    const base = await cache.match(event.request, { ignoreSearch: true });
    if (base && !new URL(event.request.url).search) return base;
    if (event.request.mode !== "navigate") return Response.error();
    // El ingreso sirve igual aunque se haya abierto con un equipo preseleccionado
    if (base && event.request.url.includes("/ingreso/")) return base;
    return caches.match(C.offline);
  }
}

async function asset(event) {
  const saved = await caches.match(event.request);
  if (saved && C.hashed) return saved;
  try { return await fromNetwork(event, SHELL, saved); } catch { return saved || Response.error(); }
}

async function search(event, url) {
  try { return await withTimeout(fetch(event.request), 5000); } catch {
    const saved = await caches.match(C.data);
    if (!saved) return Response.error();
    const items = (await saved.json())[url.pathname.split("/").at(-2)] || [];
    const words = (url.searchParams.get("q") || "").toLowerCase().split(/\s+/).filter(Boolean);
    const results = items.filter((i) => words.every((w) => i.label.toLowerCase().includes(w))).slice(0, 12);
    return Response.json({ results });
  }
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname.startsWith("/static/")) return event.respondWith(asset(event));
  if (!url.pathname.startsWith(C.home) || /\/(etiqueta|e\/.*|sw\.js|manifest\.webmanifest)\/?$/.test(url.pathname)) return;
  event.respondWith(url.pathname.startsWith(C.search) ? search(event, url) : page(event));
});
