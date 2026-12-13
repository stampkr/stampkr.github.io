// sw.js 시험: 빠르면 새 화면, 느리거나 끊기면 표시 붙은 저장본. 실행: node sw_test.mjs
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { runInNewContext } from "node:vm";
import assert from "node:assert/strict";

const site = process.env.STAMP_SITE || join(import.meta.dirname, "..", "우표안내_배포");
const code = readFileSync(join(site, "sw.js"), "utf8");
async function open(net, stored, mode = "navigate") {
  const on = {};
  let answer;
  runInNewContext(code, {
    URL, Response, Headers, Promise, location: { origin: "https://x" }, setTimeout: f => setImmediate(f),
    self: { addEventListener: (name, f) => { on[name] = f; } },
    caches: { match: async () => stored === undefined ? undefined : new Response(stored, { headers: { "content-encoding": "gzip", "content-length": "1", "content-type": "text/html" } }), open: async () => ({ put: async () => {} }) },
    fetch: net,
  });
  on.fetch({ request: { method: "GET", url: "https://x/", mode }, respondWith: p => { answer = p; }, waitUntil: () => {} });
  return answer;
}
const fast = async () => new Response("<body>new"), never = () => new Promise(() => {}), down = async () => { throw new TypeError("offline"); };
assert.equal(await (await open(fast, "<body>old")).text(), "<body>new");
assert.equal(await (await open(never, "<body>old")).text(), "<body data-saved>old");
assert.equal(await (await open(down, "<body>old")).text(), "<body data-saved>old");
assert.equal((await open(down, undefined)).type, "error");
const broken = async () => new Response("503", { status: 503 });
assert.equal(await (await open(broken, "<body>old")).text(), "<body data-saved>old");
assert.equal((await open(broken, undefined)).status, 503);
assert.equal(await (await open(down, "<body>icon", "no-cors")).text(), "<body>icon");
const headers = (await open(down, "<body>old")).headers;  // 글을 고쳐 돌려주므로 압축·길이 표시는 뺀다
assert.deepEqual([headers.get("content-encoding"), headers.get("content-length"), headers.get("content-type")], [null, null, "text/html"]);
console.log("OK");
