const cacheName = 'mangroo-v2-shell'
self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(cacheName)
    const html = await fetch('/')
    const paths = [...(await html.clone().text()).matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)]
    await cache.addAll(['/tower.svg','/manifest.webmanifest',...paths.map(m => m[1])])
    await cache.put('/', html)
    const snapshot = await fetch('/snapshot_v2.json').catch(() => null)
    if (snapshot?.ok) await cache.put('/snapshot_v2.json',snapshot)
    await self.skipWaiting()
  })())
})
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()))
self.addEventListener('fetch', event => {
  const url = new URL(event.request.url)
  if (url.origin !== location.origin || url.pathname.startsWith('/api/') || event.request.method !== 'GET') return
  event.respondWith((async () => {
    const cache = await caches.open(cacheName)
    try {
      const result = await fetch(event.request)
      if (result.ok) await cache.put(event.request,result.clone())
      return result
    } catch {
      return (await cache.match(event.request)) || Response.error()
    }
  })())
})
