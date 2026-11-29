/* Alpago service worker — served at /sw.js (scope "/").
 * - Web push for admins (new bookings) and customers (booking status, reminders)
 * - Cache-first for static assets so fonts/CSS/icons work on a flaky venue connection
 */
const VERSION = 'alpago-v1.0.0';
const STATIC_CACHE = `${VERSION}-static`;
const PRECACHE = [
  '/static/css/tokens.css', '/static/css/fonts.css', '/static/css/icons.css', '/static/css/alpago.css',
  '/static/css/bs-theme.css', '/static/css/admin.css', '/static/css/pos.css',
  '/static/js/alp.js', '/static/js/admin.js',
  '/static/fonts/jost-latin-400-normal.woff2', '/static/fonts/jost-latin-500-normal.woff2',
  '/static/fonts/cormorant-garamond-latin-300-normal.woff2', '/static/fonts/cormorant-garamond-latin-400-normal.woff2',
  '/static/fonts/lucide.woff2',
  '/static/icons/icon-192.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(STATIC_CACHE)
      .then((cache) => Promise.all(PRECACHE.map((url) => cache.add(url).catch(() => null))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => !k.startsWith(VERSION)).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith('/static/')) return;
  if (url.pathname.startsWith('/static/uploads/')) return;
  event.respondWith(
    caches.open(STATIC_CACHE).then((cache) =>
      cache.match(req).then((hit) => {
        const network = fetch(req).then((res) => {
          if (res && res.ok) cache.put(req, res.clone());
          return res;
        }).catch(() => hit);
        return hit || network;
      })
    )
  );
});

self.addEventListener('push', (event) => {
  let data = { title: 'Alpago', body: '', url: '/' };
  try { data = Object.assign(data, event.data ? event.data.json() : {}); } catch (e) {
    if (event.data) data.body = event.data.text();
  }
  event.waitUntil(
    self.registration.showNotification(data.title, {
      body: data.body,
      icon: '/static/icons/icon-192.png',
      badge: '/static/icons/badge-72.png',
      data: { url: data.url || '/' },
      tag: data.tag || undefined,
    })
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || '/';
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((list) => {
      for (const client of list) {
        if (new URL(client.url).pathname === target && 'focus' in client) return client.focus();
      }
      return self.clients.openWindow(target);
    })
  );
});
