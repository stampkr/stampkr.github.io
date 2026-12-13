// 접속이 되면 새 화면, 안 되면 저장해 둔 화면을 보여준다
const BOX = "stamp-v1";
self.addEventListener("install", e => {
  e.waitUntil(caches.open(BOX).then(c => c.addAll(["./", "manifest.webmanifest", "icon-180.png", "icon-192.png", "icon-512.png"])).then(() => self.skipWaiting()));
});
self.addEventListener("fetch", e => {
  if (e.request.method !== "GET" || new URL(e.request.url).origin !== location.origin) return;
  const net = fetch(e.request).then(res => {
    if (res.ok) { const copy = res.clone(); e.waitUntil(caches.open(BOX).then(c => c.put(e.request, copy))); }
    return res;
  });
  e.waitUntil(net.catch(() => {}));  // 저장본을 먼저 보여줘도 새 화면은 끝까지 받아 둔다
  // 저장본 화면에는 표시를 붙여 화면이 '저장해 둔 화면'이라고 알리게 한다(아이콘 등은 그대로)
  const saved = () => caches.match(e.request, { ignoreSearch: true }).then(r => r && e.request.mode === "navigate"
    ? r.text().then(t => {
      const headers = new Headers(r.headers);  // 글을 고쳤으니 압축·길이 표시는 뺀다
      headers.delete("content-encoding"); headers.delete("content-length");
      return new Response(t.replace("<body", "<body data-saved"), { headers });
    }) : r);
  const slow = new Promise(ok => setTimeout(ok, 3000)).then(saved).then(r => r || net);  // 3초 넘게 걸리면 저장본
  e.respondWith(Promise.race([net, slow]).then(res => res.status >= 500 ? saved().then(r => r || res) : res).catch(() => saved().then(r => r || Response.error())));
});
