// 접속이 되면 새 화면, 안 되면 저장해 둔 화면을 보여준다
const BOX = "stamp-v1";
self.addEventListener("install", e => {
  e.waitUntil(caches.open(BOX).then(c => c.addAll(["./", "manifest.webmanifest", "icon-180.png", "icon-192.png", "icon-512.png"])).then(() => self.skipWaiting()));
});
self.addEventListener("fetch", e => {
  if (e.request.method !== "GET" || new URL(e.request.url).origin !== location.origin) return;
  e.respondWith(fetch(e.request).then(res => {
    if (res.ok) { const copy = res.clone(); e.waitUntil(caches.open(BOX).then(c => c.put(e.request, copy))); }
    return res;
  }).catch(() => caches.match(e.request, { ignoreSearch: true }).then(r => r || Response.error())));
});
