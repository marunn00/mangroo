importScripts('/offline-assets.js')
const cacheName = 'mangroo-v2-shell'
const REQUEST_TIMEOUT_MS = 7000
self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(cacheName)
    const signal = AbortSignal.timeout(REQUEST_TIMEOUT_MS)
    const paths = ['/','/tower.svg','/manifest.webmanifest','/snapshot_v2.json',...self.readerAssets]
    await cache.addAll(paths.map(path => new Request(path, {signal, cache:'reload'})))
  })())
})
self.addEventListener('activate', event => event.waitUntil((async () => {
  const cache = await caches.open(cacheName)
  const current = new Set(self.readerAssets.map(path => new URL(path, location.href).href))
  for (const key of await cache.keys()) {
    if (new URL(key.url).pathname.startsWith('/assets/') && !current.has(key.url)) {
      await cache.delete(key, {ignoreVary:true})
    }
  }
  await self.clients.claim()
})()))
self.addEventListener('fetch', event => {
  const url = new URL(event.request.url)
  if (url.origin !== location.origin || url.pathname.startsWith('/api/') || event.request.method !== 'GET') return
  event.respondWith((async () => {
    const cache = await caches.open(cacheName)
    // Preload and module requests can carry different Origin headers for the same hashed file.
    const asset = url.pathname.startsWith('/assets/')
    const saved = await cache.match(event.request, {ignoreVary:asset})
    if (saved && asset) return saved
    try {
      const result = await fetch(event.request, {signal:AbortSignal.timeout(REQUEST_TIMEOUT_MS)})
      if (result.ok && url.pathname === '/snapshot_v2.json' && !url.search) {
        await cache.put(event.request, result.clone()).catch(() => {})
      }
      return !result.ok && saved ? saved : result
    } catch {
      return saved || Response.error()
    }
  })())
})
