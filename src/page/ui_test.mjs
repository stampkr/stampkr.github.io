// 화면 동작 자동 시험. 실행: node ui_test.mjs  (index.html을 다시 만든 뒤)
// 필요한 것: Node 22 이상, Edge 또는 Chrome (EDGE 환경변수로 경로 지정). 설치할 패키지 없음. 실패하면 종료코드 1.
// UI_ENGINE=webkit이면 아이폰 사파리와 같은 계열 엔진으로 돌린다(playwright 필요, 서버의 webkit.yml에서 씀).
// 기대 건수는 화면 코드를 쓰지 않고 index.html에 든 자료(JSON)에서 따로 센다. 오늘 날짜는 자료를 만든 날로 고정한다.
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, unlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const page = resolve(process.argv[2] || join(import.meta.dirname, "index.html"));
const html = readFileSync(page, "utf8");
const D = JSON.parse(html.match(/<script type="application\/json" id="data">([\s\S]*?)<\/script>/)[1]);
const TODAY = (D.built || new Date().toISOString()).slice(0, 10);
const browser = process.env.EDGE || ["C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Google/Chrome/Application/chrome.exe"].find(existsSync);
const profile = process.env.UI_PROFILE || mkdtempSync(join(tmpdir(), "ui-test-"));
const portFile = join(profile, "DevToolsActivePort");
if (existsSync(portFile)) unlinkSync(portFile);
const webkit = process.env.UI_ENGINE === "webkit";
const child = webkit ? null : spawn(browser, ["--headless=new", "--disable-gpu", "--no-first-run", `--remote-debugging-port=${process.env.UI_PORT || 0}`,
  `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
const sleep = ms => new Promise(r => setTimeout(r, ms));

// 브라우저가 응답하지 않아도 3분 안에 실패로 끝낸다
setTimeout(() => { console.error("시간 초과"); child?.kill(); process.exit(1); }, webkit ? 600000 : 180000).unref();

let ws, id = 0, failed = 0, passed = 0;
const waiting = new Map(), errors = [];
let send = (method, params = {}) => new Promise((ok, no) => {
  waiting.set(++id, [ok, no]);
  ws.send(JSON.stringify({ id, method, params }));
});
// 위의 시험이 쓰는 크롬 통신 명령만 playwright WebKit으로 옮긴다
async function connectWebKit() {
  const browser = await (await import("playwright")).webkit.launch();
  const p = await (await browser.newContext({ viewport: { width: 393, height: 700 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true })).newPage();
  p.on("pageerror", e => errors.push(String(e.stack || e)));
  // 파일로 열면 manifest를 못 불러온다는 오류가 난다(실제 주소에서는 없음)
  p.on("console", m => m.type() === "error" && !m.text().includes("Origin null is not allowed") && errors.push(m.text()));
  p.on("dialog", d => { errors.push("대화상자: " + d.message()); d.accept(); });
  send = async (method, a = {}) => {
    if (method === "Runtime.evaluate") return p.evaluate(a.expression).then(value => ({ result: { value } }), e => ({ exceptionDetails: { exception: { description: e.message } } }));
    if (method === "Page.addScriptToEvaluateOnNewDocument") await p.addInitScript(a.source);
    if (method === "Page.navigate") await p.goto(a.url);
    if (method === "Input.dispatchMouseEvent") { await p.mouse.move(a.x, a.y); await p.mouse[a.type === "mousePressed" ? "down" : "up"](); }
    if (method === "Input.dispatchKeyEvent" && a.type === "keyDown") await p.keyboard.press(a.key);
    if (method === "Browser.close") await browser.close();
  };
  ws = { readyState: 1 };  // 끝낼 때 Browser.close를 보내게 한다
}
async function connect() {
  if (webkit) return connectWebKit();
  let tabs;
  for (let i = 0; i < 150 && !tabs?.some(t => t.type === "page"); i++) {
    await sleep(100);
    const port = process.env.UI_PORT || (existsSync(portFile) && readFileSync(portFile, "utf8").split("\n")[0]);
    if (port) tabs = await fetch(`http://127.0.0.1:${port}/json/list`).then(r => r.json()).catch(() => null);
  }
  ws = new WebSocket(tabs.find(t => t.type === "page").webSocketDebuggerUrl);
  await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = no; });
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
    if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") errors.push(JSON.stringify(m.params.args));
    if (m.method === "Page.javascriptDialogOpening") { errors.push("대화상자: " + m.params.message); send("Page.handleJavaScriptDialog", { accept: true }); }
    const w = waiting.get(m.id);
    if (w) { waiting.delete(m.id); m.error ? w[1](new Error(m.error.message)) : w[0](m.result); }
  };
}
async function js(expression) {
  const r = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception.description);
  return r.result.value;
}
const fail = text => console.log((process.env.GITHUB_ACTIONS ? "::error::" : "") + text.replace(/\s*\n\s*/g, " ").slice(0, 900));
function check(name, got, want) {
  const same = JSON.stringify(got) === JSON.stringify(want);
  same ? passed++ : failed++;
  if (!same) fail(`실패 ${name}: 화면 ${JSON.stringify(got)} / 기대 ${JSON.stringify(want)}`);
}
// 실제 마우스 누르기: 다른 것에 가려 있으면 눌리지 않는다
async function click(selector) {
  const p = await js(`(() => { const e = document.querySelector(${JSON.stringify(selector)}); if (!e) return null;
    e.scrollIntoView({ block: "center", inline: "center", behavior: "instant" }); const r = e.getBoundingClientRect();
    return { x: r.x + r.width / 2, y: r.y + r.height / 2, w: r.width }; })()`);
  if (!p || !p.w) throw new Error("누를 수 없음: " + selector);
  for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x: p.x, y: p.y, button: "left", clickCount: 1 });
  await sleep(60);
}
const type = (field, value) => js(`{ const e = document.getElementById("${field}"); e.value = ${JSON.stringify(value)}; e.dispatchEvent(new Event("input", { bubbles: true })); }`);
const rows = name => js(`document.querySelectorAll("#s-${name} .list > details").length`);
const count = name => js(`Number(document.querySelector("#s-${name} h2 > b").textContent)`);
const visible = () => js(`[...document.querySelectorAll("main > div[id^=s-], main > section, #check")].filter(e => !e.hidden).map(e => e.id)`);
const tab = async v => { await click(`nav a[href="#${v}"]`); await sleep(60); };

// ---- 자료에서 따로 계산한 기대값 ----
const dated = D.stamps.filter(r => r["발행일"]);
const squash = v => (v || "").replace(/\s/g, "").toLowerCase();
const unsure = r => r["확인"] && r["끝"] === "9999-12-31";  // 끝난 날을 모르는 옛 도장은 지난 목록에만
const open = new Map();  // 최근 공고와 전체 자료의 같은 도장은 한 번
for (const r of [...D.marks, ...D.postmarks]) {
  const key = [squash(r["이름"]), r["시작"], squash(r["사용관서"])].join("|");
  if (r["끝"] && r["끝"] >= TODAY && !unsure(r) && !open.has(key)) open.set(key, r);
}
const lasting = r => r["끝"] === "9999-12-31" && r["시작"] <= TODAY;
const current = [...open.values()].filter(r => !lasting(r));
// 사용 우체국이 빈 재공고는 같은 도장이 있으면 뺀다
const always = [...open.values()].filter(lasting)
  .filter((r, _, all) => r["사용관서"] || !all.some(x => x["사용관서"] && x["시작"] === r["시작"] && squash(x["이름"]) === squash(r["이름"])));
const monthly = D.recent.filter(r => r["발행일"] >= TODAY.slice(0, 8) + "01");
const past = D.postmarks.filter(r => !r["끝"] || unsure(r) || r["끝"] < TODAY);
const yearsOfStamps = [...new Set(dated.map(r => r["발행일"].slice(0, 4)))].sort().reverse();
const has = (r, keys, word) => keys.some(k => String(r[k] || "").replace(/\s/g, "").toLowerCase().includes(word.toLowerCase()));
const STAMP = ["이름", "디자인", "디자이너", "원화작가", "우표번호", "공고번호", "발행량", "종수"];

async function run() {
  await connect();
  await send("Runtime.enable");
  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 393, height: 700, deviceScaleFactor: 3, mobile: true });
  await send("Page.addScriptToEvaluateOnNewDocument", { source: `{ const Real = Date, fixed = new Real("${TODAY}T12:00:00").getTime();
    Date = class extends Real { constructor(...a) { a.length ? super(...a) : super(fixed); } static now() { return fixed; } }; }` });
  await send("Page.navigate", { url: pathToFileURL(page).href });
  for (let i = 0; i < 100; i++) { await sleep(100); if (await js(`document.readyState !== "loading" && !!document.querySelector("#due")`).catch(() => false)) break; }
  await sleep(200);

  check("첫 화면은 홈", await visible(), ["s-home"]);
  check("홈 이달의 우표", await js(`document.querySelectorAll("#homeStamps > details").length`), Math.min(4, (monthly.length ? monthly : D.recent).length));

  await tab("month");
  check("이달 탭", [await visible(), await rows("month"), await count("month")],
    [D.check.length ? ["s-month", "check"] : ["s-month"], monthly.length, monthly.length]);

  await tab("search");
  check("과거검색 전체", [await count("search"), await rows("search")], [dated.length, Math.min(40, dated.length)]);
  if (dated.length > 40) { await click("#more"); check("더 보기", await rows("search"), Math.min(80, dated.length)); }
  const titleOnly = D.stamps.length - dated.length;
  if (titleOnly) {
    await click("#titles"); check("제목만 공고도 보기", await count("search"), D.stamps.length);
    await click("#titles"); check("우표만 보기", await count("search"), dated.length);
  }
  const choose = (field, value) => js(`{ const e = document.getElementById("${field}"); e.value = ${JSON.stringify(String(value))}; e.dispatchEvent(new Event("change", { bubbles: true })); }`);
  for (const y of yearsOfStamps) {
    await choose("searchYear", y);
    check(`${y}년 선택`, await count("search"), dated.filter(r => r["발행일"].startsWith(y)).length);
  }
  // 과거검색에서 고른 해가 다른 탭에 남지 않는다
  await tab("month");
  check("연도 선택 뒤 이달 탭", await count("month"), monthly.length);
  await tab("plan");
  check("연도 선택 뒤 계획 연도 버튼", await js(`document.getElementById("years").hidden`), false);
  check("계획 연도가 가로 스크롤 없이 보임", await js(`document.getElementById("years").scrollWidth <= document.getElementById("years").clientWidth`), true);
  await tab("search");
  await choose("searchYear", 0);
  check("연도 전체", await count("search"), dated.length);

  for (const word of ["김", "무궁화", "APEC", "apec", "<img src=x onerror=alert(1)>", "없는우표zzz"]) {
    await type("q", word);
    check(`검색 ${word}`, await count("search"), dated.filter(r => has(r, STAMP, word.replace(/\s/g, ""))).length);
  }
  check("0건 안내", await js(`!document.querySelector("#s-search .empty").hidden`), true);
  // 액면 쉼표 유무는 결과가 같고, '1월'은 11월에 걸리지 않는다
  await type("q", "1000원"); const noComma = await count("search");
  await type("q", "1,000원"); check("액면 쉼표 유무", await count("search"), noComma);
  await type("q", "2026년 1월");
  check("1월 검색", await count("search"), dated.filter(r => r["발행일"].startsWith("2026-01")).length);
  check("입력이 HTML로 들어가지 않음", await js(`document.querySelectorAll("main img, main script").length`), 0);
  await type("q", "   ");
  check("공백만 입력", await count("search"), dated.length);
  await type("q", "");
  await type("q", "표");
  check("숨은 칸(정리)은 검색하지 않음", await count("search"),
    dated.filter(r => Object.entries(r).some(([k, v]) => !["원문", "변경원문", "정리"].includes(k) && String(v).includes("표"))).length);
  await type("q", "");

  // 더 보기 뒤 다른 탭에 갔다 와도 펼친 만큼과 위치가 남는다
  await click("#more");
  await js(`scrollTo({ top: 2000, behavior: "instant" })`); await sleep(200);
  await tab("plan"); await js("history.back()"); await sleep(300);
  check("뒤로 가면 보던 곳", [await rows("search"), await js("scrollY")], [Math.min(80, dated.length), 2000]);
  await js(`scrollTo({ top: 0, behavior: "instant" })`);

  await click("#openSheet");
  await click("#close");
  check("닫기 버튼", await js(`document.getElementById("sheet").open`), false);

  await click("#openSheet");
  check("조건 창 열림", await js(`document.getElementById("sheet").open`), true);
  const designer = dated.find(r => r["디자이너"])?.["디자이너"].split(",")[0].trim() || "";
  await type("designer", designer);
  const byDesigner = r => has(r, ["디자이너", "원화작가"], designer.replace(/\s/g, ""));
  check("디자이너 조건", await count("search"), dated.filter(byDesigner).length);
  await type("from", "2015"); await type("to", "2020");
  const both = dated.filter(r => byDesigner(r) && r["발행일"] >= "2015" && r["발행일"] < "2021");
  check("디자이너+연도 조합", await count("search"), both.length);
  check("조건 개수 표시", await js(`document.getElementById("openSheet").textContent`), "조건 3");
  check("결과 N건 보기", await js(`document.getElementById("apply").textContent`), `결과 ${both.length}건 보기`);
  await click("#apply");
  check("결과 보기로 닫기", await js(`document.getElementById("sheet").open`), false);
  await click("#openSheet");
  await click("#reset");
  check("조건 모두 지우기", [await count("search"), await js(`document.getElementById("openSheet").textContent`)], [dated.length, "조건"]);
  await type("design", "한글");
  check("디자인 내용 조건", await count("search"), dated.filter(r => has(r, ["디자인"], "한글")).length);
  await type("design", ""); await type("from", "2026"); await type("to", "2004");
  check("연도 거꾸로 입력", await count("search"), 0);
  await click("#reset");
  await send("Input.dispatchMouseEvent", { type: "mousePressed", x: 100, y: 20, button: "left", clickCount: 1 });
  await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: 100, y: 20, button: "left", clickCount: 1 });
  check("바깥 눌러 닫기", await js(`document.getElementById("sheet").open`), false);
  await click("#openSheet");
  await click("#sheetTitle");  // 창 안을 누르면 닫히지 않는다
  check("창 안 눌러도 열림 유지", await js(`document.getElementById("sheet").open`), true);
  await click("#close");
  await click("#openMenu");
  await click("#closeMenu");
  check("메뉴 ✕", await js(`document.getElementById("menu").open`), false);
  await click("#openMenu"); await sleep(250);
  await send("Input.dispatchMouseEvent", { type: "mousePressed", x: 100, y: 20, button: "left", clickCount: 1 });
  await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: 100, y: 20, button: "left", clickCount: 1 });
  check("메뉴 바깥 눌러 닫기", await js(`document.getElementById("menu").open`), false);
  check("검색칸 자동 수정 끔·자판 '검색'", await js(`[...document.querySelectorAll('input[type="search"]')].every(i => i.getAttribute("autocorrect") === "off" && i.enterKeyHint === "search" && !i.spellcheck)`), true);
  check("Enter로 자판 내리기", await js(`{ const i = document.getElementById("lunchQ"); const s = i.closest("section"); const was = s.hidden; s.hidden = false; i.focus(); const had = document.activeElement === i; i.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); const left = document.activeElement !== i; s.hidden = was; [had, left] }`), [true, true]);

  // 자판의 '검색'(실제 Enter 입력): 위 검색칸은 자판을 내리고 맨 위로 간다
  await tab("search");
  await js(`scrollTo({ top: 900, behavior: "instant" }); document.getElementById("q").focus({ preventScroll: true })`);
  for (const type of ["keyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: type === "keyDown" ? "\r" : "" });
  await sleep(150);
  check("위 검색칸 Enter: 맨 위로·자판 내림", await js(`[scrollY, document.activeElement.id]`), [0, ""]);

  await tab("plan");
  for (let i = 0; i < D.planYears.length; i++) {
    const p = D.planYears[i];
    await click(`#years button:nth-child(${i + 1})`);
    check(`계획 ${p["연도"]}`, await js(`[document.querySelectorAll("#s-plan .plan").length, document.querySelector("#s-plan .plan h2").firstChild.textContent,
      document.querySelectorAll("#s-plan .plan ol li").length]`), [1, `${p["연도"]}년 기념우표`, p["항목"].length]);
  }

  // 통합 검색: 어느 탭에서든 날짜도장 결과 수가 보이고 누르면 간다
  await tab("search"); await type("q", "돈암서원");
  const donam = D.postmarks.filter(r => r["이름"].includes("돈암서원")).length;
  check("검색 분류 줄", await js(`[...document.querySelectorAll("#found button")].map(b => b.textContent)[2]`), `날짜도장 ${donam}`);
  await click("#found button:nth-child(3)"); await sleep(100);
  check("날짜도장 결과로 이동", [await js("location.hash"), (await visible()).filter(i => i !== "s-home").length], ["#marks", 1]);
  await type("q", "");

  await tab("marks");
  check("날짜도장 칸은 하나만", await visible(), ["s-marks"]);
  await click("#markTabs button:nth-child(3)");
  check("지난 날짜도장 칸", await visible(), ["s-past"]);
  check("날짜도장 지금·지난", [await count("marks"), await count("past"), await rows("past")], [current.length, past.length, Math.min(40, past.length)]);
  check("상시 도장", [await count("always"), await rows("always")], [always.length, Math.min(10, always.length)]);
  for (const [word, want] of [["상시", always.length], ["9999-12", 0]]) {
    await type("q", word);
    check(`상시 도장 검색 ${word}`, (await count("always")) >= want && (want > 0 || (await count("always")) === 0), true);
  }
  await type("q", "");
  await click("#markTabs button:nth-child(2)");
  check("9999년이 화면에 안 나옴", await js(`document.querySelector("main").textContent.includes("9999")`), false);
  await click("#markTabs button:nth-child(3)");
  const pick = (field, value) => js(`{ const e = document.getElementById("${field}"); e.value = "${value}"; e.dispatchEvent(new Event("change")); }`);
  const inCn = r => r["지역"] === "전국" || (r["지역"] || "").split(", ").includes("충남");  // 시·도를 고르면 전국 포함
  await pick("markArea", "충남"); await pick("markYear", "2020");
  check("지난 도장 지역+연도", await count("past"), past.filter(r => inCn(r) && (r["시작"] || r["공고일"]).startsWith("2020")).length);
  await tab("all"); await tab("marks");
  check("고른 지역·연도 유지", await js(`[document.getElementById("markArea").value, document.getElementById("markYear").value]`), ["충남", "2020"]);
  await pick("markArea", ""); await pick("markYear", "0");
  if (past.length > 40) { await click("#morePast"); check("지난 더 보기", await rows("past"), Math.min(80, past.length)); }

  await js(`scrollTo({ top: 3000, behavior: "instant" })`); await sleep(200);
  check("맨 위로 보임", await js(`!document.getElementById("top").hidden`), true);
  await click("#top"); await sleep(1500);
  check("맨 위로 동작", await js(`[scrollY, document.getElementById("top").hidden]`), [0, true]);

  for (const [selector, hash] of [['h2 a[href="#marks"]', "#marks"], ['h2 a[href="#month"]', "#month"],
    ['#homeLinks a:nth-child(1)', "#go"], ['#homeLinks a:nth-child(2)', "#plan"], ['#homeLinks a:nth-child(3)', "#marks"], ['#homeLinks a:nth-child(4)', "#search"]]) {
    await tab("all");
    if (selector.startsWith("h2")) await click("#s-home " + selector); else await click(selector);
    await sleep(100);
    check(`홈 바로 가기 ${selector}`, await js("location.hash"), hash);
  }
  // 갈 날: 오늘 이후의 발행일·도장 첫날·마지막 날이 날짜순으로 나온다
  await tab("go");
  const dates = await js('[...document.querySelectorAll("#s-go .when b")].map(e => e.textContent)');
  const ahead = D.marks.concat(D.postmarks).filter(r => r["끝"] !== "9999-12-31" && r["끝"] >= TODAY);
  check("갈 날 있음", dates.length >= (ahead.length ? 1 : 0), true);
  const order = dates.map(d => d.split(".").map(Number)).map(([m, d]) => (m < Number(TODAY.slice(5, 7)) ? 12 : 0) * 100 + m * 100 + d);
  check("갈 날 날짜순", order, [...order].sort((a, b) => a - b));
  check("갈 날만 보임", await visible(), ["s-go"]);
  await tab("all"); await tab("search");
  await js("history.back()"); await sleep(200);
  check("뒤로 가기", [await js("location.hash"), await visible()], ["#all", ["s-home"]]);
  // 우체국 명단: 누른 곳은 이 기기에 남고, 다시 그려도 표시된다
  check("우체국 명단 보유 체크", await js(`(async () => {
    const r = DATA.postmarks.find(x => x["명단"] !== undefined), cards = [];
    const open = async () => { const c = markCard(r); cards.push(c); document.body.append(c); const o = c.querySelector(".offices"); o.open = true; await new Promise(f => setTimeout(f, 80)); return o; };
    localStorage.clear();
    (await open()).querySelector(".pick button").click();
    const b = await open();
    const got = [b.querySelector(".pick button").getAttribute("aria-pressed"), b.querySelector("summary").textContent.endsWith("가진 곳 1"), b.querySelectorAll(".pick button").length > 1];
    localStorage.clear(); cards.forEach(c => c.remove()); return got;
  })()`), ["true", true, true]);
  // 한 곳짜리 도장도 찍는 곳이 바로 보이고 체크된다. 전국 총괄국처럼 이름이 없으면 만들지 않는다
  check("한 곳 도장 찍는 곳", await js(`(() => {
    localStorage.clear();
    const make = offices => markCard({ "이름": "시험", "시작": "2026-01-01", "끝": "2026-01-02", "사용관서": offices, "지역": "서울", "원문": "https://www.koreapost.go.kr/x" });
    const one = make("서울중앙*"); one.querySelector(".pick button").click();
    const got = [one.querySelector(".offices .head").textContent, one.querySelectorAll(".offices .btn").length,
      make("담양 및 우표전시장, 영월 (전시장, 1층)").querySelectorAll(".pick button").length, !!make("전국 총괄국 (44개 관서 제외)").querySelector(".offices")];
    localStorage.clear(); return got;
  })()`), ["찍는 곳 1곳 · 가진 곳 1", 0, 3, false]);
  // ⋯ 메뉴에서 새 화면으로 간다. 내 수집·백업·불러오기, 가까운 우체국, 점심시간
  await tab("all");
  await click("#openMenu");
  await click('#menu a[href="#my"]'); await sleep(100);
  check("메뉴 → 내 수집", [await visible(), await js(`document.getElementById("menu").open`)], [["s-my"], false]);
  check("수집 기록·백업·불러오기", await js(`(() => {
    localStorage.clear(); collection();
    const empty = document.querySelector("#mySum").textContent.startsWith("아직");
    const r = DATA.postmarks.find(x => x["명단"] !== undefined), k = \`have|\${r["원문"]}|\${r["이름"]}|\${r["시작"]}\`;
    store.set(k, new Set(["서울청|광화문", "서울청|서대문"])); collection();
    const sum = document.querySelector("#mySum .near").textContent, rows = document.querySelectorAll("#myList > details").length;
    document.getElementById("backup").click(); const text = document.getElementById("backupText").value;
    localStorage.clear(); store.set(k, new Set(["서울청|동대문"]));
    document.getElementById("backupText").value = text; document.getElementById("restore").click();
    const merged = store.get(k).size;
    document.getElementById("backupText").value = '{"size":["x"]}'; document.getElementById("restore").click();
    const bad = document.getElementById("backupNote").textContent.startsWith("백업 글이 아닙니다");
    localStorage.clear(); return [empty, sum, rows, merged, bad];
  })()`), [true, "도장 1종 · 소인 2개 · 우체국 2곳", 1, 3, true]);
  await js(`location.hash = "here"`); await sleep(100);
  check("가까운 우체국", await js(`(() => {
    const [key, at] = Object.entries(OFFICES.geo).find(([k, v]) => v.length === 3 && usable(k, v[2]).length);
    showNearby(at[0], at[1]);
    const first = document.querySelector("#nearby .card .near").textContent;
    arrive(at[0], at[1]);
    return [first.endsWith("0m"), document.querySelectorAll("#nearby .list > details").length > 0, document.getElementById("hereNote").textContent.includes("우체국 근처입니다"), nearest(0, 0).length];
  })()`), [true, true, true, 0]);
  check("다녀옴 기록·백업", await js(`(() => {
    localStorage.clear();
    const [key, at] = Object.entries(OFFICES.geo).find(([k, v]) => v.length === 3);
    showNearby(at[0], at[1]);
    const b = [...document.querySelectorAll("#nearby .card button")].find(e => e.textContent === "오늘 다녀옴");
    b.click(); collection();
    const sum = document.querySelector("#mySum").textContent.includes("다녀온 우체국 1곳 · 날짜 남긴 방문 1번");
    document.getElementById("backup").click(); const text = document.getElementById("backupText").value;
    b.click(); const off = savedKeys("visit|").length;
    document.getElementById("backupText").value = text; document.getElementById("restore").click();
    const back = savedKeys("visit|").length;
    localStorage.clear(); return [sum, off, back];
  })()`), [true, 0, 1]);
  check("방문 기록의 도장·받은 것", await js(`(() => {
    localStorage.clear();
    const [key, at] = Object.entries(OFFICES.geo).find(([k, v]) => v.length === 3 && stampsOn({ key: k, sido: v[2] }, todayIso).length);
    const box = document.createElement("div"), o = { key, sido: at[2] };
    visitEditor(box, o, todayIso);
    const b = box.querySelector("button"); b.click();
    box.querySelector(".pick button").click();
    [...box.querySelectorAll(".pick button")].find(e => e.textContent === "백봉").click();
    const kept = store.get("visit|" + o.sido + "|" + key).size, have = savedKeys("have|").length;
    collection(); const listed = document.querySelector("#mySum .visits li").textContent.includes("백봉");
    b.click(); const asked = b.textContent.startsWith("한 번 더"); b.click();
    const left = savedKeys("visit|").length;
    localStorage.clear(); return [kept, have, listed, asked, left];
  })()`), [3, 1, true, true, 0]);
  check("지난 방문 추가", await js(`(() => {
    localStorage.clear();
    const date = document.getElementById("pastDate"), name = document.getElementById("pastName");
    date.value = "2026-01-05"; name.value = Object.keys(OFFICES.geo)[0]; name.dispatchEvent(new Event("input"));
    document.querySelector("#pastFound button").click();
    document.querySelector("#pastEdit button").click();
    const saved = savedKeys("visit|").map(k => store.get(k).has("2026-01-05"));
    date.value = "2099-01-05"; date.dispatchEvent(new Event("change"));
    document.querySelector("#pastFound button").click();
    const refused = document.querySelector("#pastEdit").textContent.includes("지난 날짜");
    localStorage.clear(); name.value = ""; name.dispatchEvent(new Event("input")); return [saved, refused];
  })()`), [[true], true]);
  check("정복 지도: 방문한 곳이 시·도 → 시·군·구 → 목록에 칠해진다", await js(`(() => {
    localStorage.clear();
    const p = PLACES.find(x => x.sido === "경기" && x.gu === "파주시");
    store.set("visit|" + p.sido + "|" + p.name, new Set(["2026-01-05"]));
    store.set("visit||없는이름", new Set(["2026-01-05"]));
    mapMode = "visit"; mapSido = mapGu = ""; collection();
    const tile = name => [...document.querySelectorAll("#mapTiles button")].find(b => b.firstChild.textContent === name);
    const top = document.querySelector("#mapSum").textContent.includes("발자국 1/16"), sido = tile("경기").className;
    tile("경기").click(); const gu = tile("파주시").className; tile("파주시").click();
    const listed = [...document.querySelectorAll("#mapPick button")].filter(l => l.textContent.startsWith("✓")).map(l => l.textContent === "✓ " + p.name + " 26.1.5");
    const left = document.querySelector("#mapNote").textContent.includes("1곳은 빠졌습니다");
    document.querySelector("#mapPath button").click(); const back = document.querySelectorAll("#mapTiles button").length >= 16;
    localStorage.clear(); mapSido = mapGu = ""; return [top, sido, gu, listed, left, back];
  })()`), [true, "part", "part", [true], true, true]);
  check("정복 지도: 관광도장 전부가 어느 칸엔가 담긴다", await js(`(() => {
    localStorage.clear();
    const r = always.find(x => /관광/.test(x["구분"])); store.set(haveKey(r), new Set([OWN]));
    mapMode = "tour"; mapSido = mapGu = ""; collection();
    const cells = [...document.querySelectorAll("#mapTiles button small")].map(e => e.textContent.replace("완성 ", "").split("/"));
    const total = cells.reduce((n, c) => n + Number(c[1] ?? c[0]), 0), got = document.querySelector("#mapSum").textContent.startsWith("전국 1/" + tourItems().length + "종");
    mapMode = "visit"; localStorage.clear(); return [total === tourItems().length, got, tourItems().filter(x => x.sido === "기타").length < always.length / 10];
  })()`), [true, true, true]);
  check("정복 지도: 일반 일부인 탭은 방문 기록의 '일반 일부인'만 칠한다", await js(`(() => {

    localStorage.clear();

    const p = PLACES.find(x => x.sido === "경기" && x.gu === "파주시"), q = PLACES.find(x => x.sido === "경기" && x.gu !== "파주시" && !x.closed);

    store.set("visit|" + p.sido + "|" + p.name, new Set(["2026-01-05|도장|일반 일부인"]));

    store.set("visit|" + q.sido + "|" + q.name, new Set(["2026-01-06|도장|다른 도장"]));

    mapMode = "mark"; mapSido = mapGu = ""; collection();

    const chip = [...document.querySelectorAll("#mapMode button")].some(b => b.textContent === "일반 일부인" && b.getAttribute("aria-pressed") === "true");

    const sum = document.querySelector("#mapSum").textContent.startsWith("전국 1/");

    mapMode = "visit"; localStorage.clear(); mapSido = mapGu = ""; collection(); return [chip, sum];

  })()`), [true, true]);

  check("내 기록 삭제: 두 번 눌러야 지워지고 글자 크기는 남는다", await js(`(() => {
    localStorage.clear(); localStorage.setItem("size", "1.3");
    store.set("visit|경기|파주우체국", new Set(["2026-01-05"]));
    collection(); const btn = document.getElementById("wipe");
    btn.click(); const armed = btn.textContent.includes("한 번 더") && savedKeys("visit|").length === 1;
    show(); const reset = btn.textContent === "모두 삭제"; btn.click();  // 화면을 다시 그리면 확인이 처음으로 돌아간다
    const fast = btn.disabled; btn.click(); const kept = savedKeys("visit|").length === 1;  // 더블탭으로는 지워지지 않는다
    btn.disabled = false; btn.click(); const gone = savedKeys("visit|").length === 0 && localStorage.getItem("size") === "1.3";
    const again = document.getElementById("wipe").disabled && document.getElementById("wipeNote").textContent.includes("삭제했습니다");
    localStorage.clear(); return [armed, reset, fast, kept, gone, again];
  })()`), [true, true, true, true, true, true]);
  check("도장 완집 기념: 우표명 뒤 괄호 설명을 뺀다", await js(`(() => {

    pickedSet = "기념"; pickedYear = ""; showYear();

    const texts = [...document.querySelectorAll("#yearList button")].map(b => b.textContent);

    return [texts.length > 0, texts.filter(x => /[(（]/.test(x)).length < texts.length / 10];

  })()`), [true, true]);

  check("발행계획: 발행 표시가 있는데 우표를 못 찾으면 그렇게 알린다", await js(`(() => {
    const info = planInfo(planYears[0], { "내역": "목록에 없는 시험용 우표", "표시": ["10.31. 발행"], "날짜": "", "월": "", "종수": "", "비고": "" });
    const none = planInfo(planYears[0], { "내역": "목록에 없는 시험용 우표", "표시": [], "날짜": "", "월": "", "종수": "", "비고": "" });
    return [info.textContent.includes("발행된 우표인데"), none.textContent.includes("아직 발행공고가 없습니다")];
  })()`), [true, true]);
  check("첫 화면 바로 가기에 내 수집·지금 여기·우체국 소식이 있다", await js(`[...document.querySelectorAll("#homeLinks a.go[href^='#']")].map(a => a.getAttribute("href")).slice(4)`), ["#my", "#here", "#office"]);
  check("과거 검색: 2004년 이전은 한국우표포털 안내", await js(`[...document.querySelectorAll("#s-search a")].some(a => a.textContent === "한국우표포털" && a.href.startsWith("https://stamp.epost.go.kr/"))`), true);
  check("지금 여기: 쉬는 날에만 휴무 안내", await js(`document.getElementById("restNote").hidden === !isRestDay(todayIso)`), true);
  check("검색 칩: 전체에 우체국 건수가 들어간다", await js(`(() => {
    const q = document.getElementById("q"); location.hash = "all"; q.value = "문산"; q.dispatchEvent(new Event("input"));
    const chips = [...document.querySelectorAll("#found button")].map(b => b.textContent), n = Number((chips.find(c => c.startsWith("우체국 ")) || "").replace("우체국 ", ""));
    const all = Number(chips.find(c => c.startsWith("전체")).replace("전체 ", "")); q.value = ""; q.dispatchEvent(new Event("input"));
    return [n > 0, all >= n];
  })()`), [true, true]);
  check("나만의 우표 공지: 카드가 보이고 검색으로 걸러진다", await js(`(() => {
    const n = MY["건"].length, card = document.getElementById("msCard"), q = document.getElementById("msQ");
    const shown = !card.hidden && document.querySelectorAll("#msList li").length === n && [...document.querySelectorAll("#msList a")].every(a => a.href.startsWith("https://www.koreapost.go.kr/"));
    q.value = "없는검색어없는검색어"; q.dispatchEvent(new Event("input"));
    const empty = document.querySelector("#msList").textContent.includes("공지가 없습니다"); q.value = ""; q.dispatchEvent(new Event("input"));
    return [n > 0, shown, empty];
  })()`), [true, true, true]);
  check("의견 설문 링크에 들어온 경로가 담긴다", await js(`(() => {
    location.hash = "all";
    const open = a => { a.addEventListener("click", e => e.preventDefault(), { once: true }); a.click(); a.addEventListener("click", e => e.preventDefault(), { once: true }); a.click(); return new URL(a.href).searchParams.get("entry.279575436"); };
    const foot = open(document.querySelector("footer a[href^='" + FORM + "']")), home = open(document.querySelector("#homeLinks a[href^='" + FORM + "']"));
    const link = document.createElement("a"); link.className = "report"; link.href = report("날짜도장", "시험"); link.target = "_blank"; document.body.append(link);
    const card = open(link); link.remove();
    return [foot, home, card];
  })()`), ["[경로: 홈 > 아래 링크] ", "[경로: 홈 > 바로 가기] ", "[경로: 홈 > 틀린 정보 알리기] [시험] "]);
  check("발행계획: 우표명을 누르면 정보가 열린다", await js(`(() => {

    const btn = document.querySelector("#s-plan .plan ol li button.itemname"); if (!btn) return [false];

    const box = btn.parentElement.querySelector(".info"), shut = box.hidden;

    btn.click(); const open = !box.hidden && box.textContent.length > 10 && btn.getAttribute("aria-expanded") === "true";

    btn.click(); return [shut, open, box.hidden];

  })()`), [true, true, true]);

  check("연도별 완집: 누르면 표시, 우체국 기록은 지우지 않는다", await js(`(() => {
    localStorage.clear(); pickedYear = "2025"; collection();
    const rows = () => [...document.querySelectorAll("#yearList button")], n = rows().length;
    rows()[0].click(); const one = document.querySelector("#yearSum").textContent.includes(n + "종 중 1종"), card = document.querySelectorAll("#myList > details").length;
    const noOffice = !/소인|지방청별|등급별/.test(document.querySelector("#mySum").textContent);
    rows()[0].click(); const off = savedKeys("have|").length;
    rows()[0].click(); const key = savedKeys("have|")[0]; store.set(key, new Set(["서울청|동대문"])); collection(); rows()[0].click();
    const kept = [...store.get(key)];
    const unique = new Set(rows().map(b => b.textContent.replace("✓ ", ""))).size === rows().length;
    localStorage.clear(); pickedYear = ""; return [n > 15, one, card, noOffice, off, kept, unique];
  })()`), [true, true, 1, true, 0, ["서울청|동대문"], true]);
  check("연도별 완집: 다시 낸 공고는 한 줄, 어느 공고로 표시했든 가진 것", await js(`(() => {
    localStorage.clear();
    const group = issueMarks.find(g => g.length > 1); store.set(haveKey(group[1]), new Set([OWN]));
    pickedSet = setOf(group[0]); pickedYear = group[0]["시작"].slice(0, 4); collection();
    const row = [...document.querySelectorAll("#yearList button")][setRows().filter(g => g[0]["시작"].startsWith(pickedYear)).indexOf(group)];
    const on = row.getAttribute("aria-pressed"); row.click();
    const left = savedKeys("have|").length;
    localStorage.clear(); pickedYear = ""; return [on, left];
  })()`), ["true", 0]);
  check("지도 이름이 목록 이름과 달라도 칠해진다", await js(`(() => {
    localStorage.clear();
    const pairs = Object.entries(OFFICES.geo).flatMap(([k, v]) => v.filter((_, i) => i % 3 === 2).map(s => [s, k]));
    const [sido, name] = pairs.find(([s, k]) => !(byName.get(k) || []).some(p => p.sido === s) && placeOf(s, k));
    store.set("visit|" + sido + "|" + name, new Set(["2026-01-05"]));
    const done = visitItems().filter(x => x.done).length;
    const found = new Set(pairs.map(([s, k]) => placeOf(s, k)).filter(Boolean)).size;
    const input = document.getElementById("pastName"); input.value = placeOf(sido, name).name; input.dispatchEvent(new Event("input"));
    const buttons = [...document.querySelectorAll("#pastFound button")].map(b => b.textContent);
    input.value = ""; input.dispatchEvent(new Event("input")); localStorage.clear();
    return [done, found > 1500, buttons.includes(name + " (" + sido + ")"), buttons.some(t => t.includes("목록에 없음"))];
  })()`), [1, true, true, false]);
  check("폐국한 곳은 다녀온 기록이 있을 때만 지도에 든다", await js(`(() => {
    localStorage.clear();
    const gone = PLACES.find(p => p.closed), before = visitItems().length;
    if (!gone) return [true, true];
    store.set("visit|" + gone.sido + "|" + gone.name, new Set(["2026-01-05"]));
    const items = visitItems(); localStorage.clear();
    return [items.length === before + 1, items.some(x => x.done && x.label === gone.name + " (폐국)")];
  })()`), [true, true]);
  check("이름에 '관광'·'전시'가 든 발행 도장도 완집에 든다", await js(`(() => {
    const kept = new Set(issueMarks.flat().map(haveKey));
    const rows = DATA.postmarks.filter(r => r["시작"] >= "2019" && r["지역"] === "전국" && /발행/.test(r["구분"]) && /전시|관광|축제/.test(r["이름"]));
    return [rows.length > 0, rows.every(r => kept.has(haveKey(r)))];
  })()`), [true, true]);
  check("점심 검색이 100곳을 넘으면 알린다", await js(`(() => {
    const input = document.getElementById("lunchQ"); input.value = "대구"; input.dispatchEvent(new Event("input"));
    const first = document.querySelector("#lunchList li").textContent, n = document.querySelectorAll("#lunchList li").length;
    input.value = ""; input.dispatchEvent(new Event("input"));
    return [first.includes("곳 중 100곳"), n];
  })()`), [true, 101]);
  check("지도 목록에서 날짜 모름 체크·해제, 날짜 있는 기록은 남는다", await js(`(() => {
    localStorage.clear(); mapMode = "visit"; mapSido = "경기"; mapGu = "파주시"; collection();
    const button = i => document.querySelectorAll("#mapPick button")[i], sum = () => document.querySelector("#mySum").textContent;
    button(0).click();
    const on = [button(0).getAttribute("aria-pressed"), savedKeys("visit|").length, sum().includes("다녀온 우체국 1곳 · 날짜 모름 1곳")];
    document.getElementById("backup").click(); const saved = document.getElementById("backupText").value.includes("날짜모름");
    button(0).click(); const off = [button(0).getAttribute("aria-pressed"), savedKeys("visit|").length];
    button(0).click(); const key = savedKeys("visit|")[0]; store.set(key, new Set(["2026-01-05"])); collection(); button(0).click();
    const kept = [...store.get(key)], told = button(0).textContent.includes("지난 방문 추가");
    store.set(key, new Set(["메모"])); collection(); button(0).click(); const added = [...store.get(key)];
    store.set(key, new Set(["2026-01-05", UNKNOWN])); collection(); const once = sum().includes("날짜 모름");
    localStorage.clear(); mapSido = mapGu = ""; collection();
    return [on, saved, off, kept, once, told, added];
  })()`), [["true", 1, true], true, ["false", 0], ["2026-01-05"], false, true, ["메모", "날짜모름"]]);
  check("군사우체국은 '제'가 있든 없든 목록의 곳에 이어진다", await js(`(() => {
    const p = PLACES.find(x => /^제\\d+군사$/.test(x.name)), all = PLACES.filter(x => /군사$/.test(x.name));
    return [placeOf(p.sido, p.name.slice(1)) === p, all.some(x => !x.name.startsWith("제")), all.filter(x => placeOf(x.sido, x.name) !== x).map(x => x.name)];
  })()`), [true, true, []]);
  check("완집 5갈래: 발행 도장은 세 갈래로 빠짐없이 나뉘고, 원하는 형태가 복사 글에 든다", await js(`(() => {
    localStorage.clear(); const counts = ["기념", "연하", "일반"].map(s => (pickedSet = s, setRows().length));
    pickedSet = "연하"; pickedYear = "2025"; collection();
    Object.defineProperty(navigator, "clipboard", { value: null, configurable: true });
    [...document.querySelectorAll("#wantForm button")].find(b => b.textContent === "백봉").click();
    document.getElementById("yearCopy").click(); const text = document.getElementById("yearText").value;
    wanted.clear(); pickedSet = "기념"; collection();
    return [counts.every(n => n > 0), counts.reduce((a, b) => a + b) === issueMarks.length, text.startsWith("[구합니다] 2025년 연하우표 도장\\n원하는 형태: 백봉\\n")];
  })()`), [true, true, true]);
  check("완집 5갈래: 관광도장·일반 일부인은 받은 해에 담긴다", await js(`(() => {
    localStorage.clear(); const r = tourRows[0], mark = clean(r["이름"]), p = PLACES.find(x => x.sido === "경기");
    store.set("visit|" + p.sido + "|" + p.name, new Set(["2025-03-04", "2025-03-04|도장|" + mark + " (첫날)", "2025-03-04|도장|일반 일부인"]));
    const other = tourRows.find(x => clean(x["이름"]) !== mark); store.set(haveKey(other), new Set([OWN]));
    const sum = () => document.querySelector("#yearSum").textContent, items = () => document.querySelectorAll("#yearGot li").length;
    pickedSet = "관광"; pickedYear = "2025"; collection(); const tour = [sum(), items(), document.getElementById("yearCopy").hidden];
    pickedSet = "일부인"; collection(); const plain = [sum(), items()];
    localStorage.clear(); pickedSet = "기념"; collection();
    return [tour, plain, items()];
  })()`), [["2025년에 받은 관광도장 1종 · 받은 해를 모르는 1종", 1, true], ["2025년에 일반 일부인을 받은 우체국 1곳", 1], 0]);
  check("안 다녀온 곳·소식 검색에 지도 연결", await js(`(() => {
    localStorage.clear(); mapMode = "visit"; mapSido = "경기"; mapGu = "파주시"; collection();
    const all = document.querySelectorAll("#mapPick button").length, rest = () => document.querySelectorAll("#restList > li").length, before = rest();
    document.querySelector("#mapPick button").click(); const after = rest(), links = document.querySelectorAll("#restList a.map").length;
    mapSido = mapGu = ""; collection(); const gone = document.getElementById("mapRest").hidden; localStorage.clear();
    const q = document.getElementById("eventQ"), plain = document.querySelectorAll("#officeEvents a.map").length;
    const e = OFFICES.events.find(x => x["종류"] !== "폐국"); q.value = e["이름"]; q.dispatchEvent(new Event("input"));
    const found = document.querySelectorAll("#officeEvents a.map").length > 0, box = add(document.body, "div");
    maps(box, "가나우편출장소", ""); const twice = box.textContent.includes("출장소우체국"); box.remove(); q.value = ""; q.dispatchEvent(new Event("input"));
    return [before === all, after === all - 1, links === after * 2, gone, plain > 0, found, twice];
  })()`), [true, true, true, true, true, true, false]);
  check("연하우표는 2019년부터 해마다 한 종, 청산리는 기념우표", await js(`(() => {
    const years = {}; for (const g of issueMarks) if (setOf(g[0]) === "연하") { const y = g[0]["시작"].slice(0, 4); years[y] = (years[y] || 0) + 1; }
    const odd = issueMarks.find(g => g[0]["이름"].includes("청산리"));
    return [Object.keys(years).sort()[0], Object.values(years).every(n => n === 1), setOf(odd[0])];
  })()`), ["2019", true, "기념"]);
  check("지도 검색 이름은 등급대로", await js(`(() => {
    const of = g => Object.keys(OFFICES.grade).find(k => OFFICES.grade[k] === g);
    return [officeName(of("취급국")).endsWith("우편취급국"), officeName(of("출장소")).endsWith("우편출장소"), officeName("강릉우편집중국"), officeName("국립암센터").startsWith("국립암센터우")];
  })()`), [true, true, "강릉우편집중국", true]);
  check("명단 곳 수 표시", await js(`(() => {
    const r = DATA.postmarks.find(x => x["명단"] !== undefined && x["시작"]);
    return markCard(r).querySelector(".meta").textContent.includes(Object.values(DATA.lists[r["명단"]]).flat().length + "곳 · ");
  })()`), true);
  check("주말 확인 안내", await js(`(() => {
    const card = (a, b, name = "시험") => markCard({ "이름": name, "시작": a, "끝": b, "사용관서": "", "지역": "", "원문": "https://www.koreapost.go.kr/x" }).textContent.includes("주말 휴무");
    return [card("2099-01-02", "2099-01-03"), card("2099-01-05", "2099-01-06"), card("2020-01-04", "2020-01-05"), card("2099-01-02", "2099-01-03", "대한민국 우표전시회")];
  })()`), [true, false, false, false]);
  // 다른 시·도의 같은 이름에는 도장을 잇지 않는다
  check("지역이 다르면 잇지 않음", await js(`(() => {
    usable("x", "서울");
    stampsAt.set("시험국", [{ r: 1, areas: ["경기"] }, { r: 2, areas: null }]);
    OFFICES.geo["시험국"] = [37, 127, "경기", 35, 129, "부산"];
    const got = [usable("시험국", "경기"), usable("시험국", "부산"), usable("시험국", "전남광주"), within("전남광주", ["광주"])];
    stampsAt.delete("시험국"); delete OFFICES.geo["시험국"]; return got;
  })()`), [[1], [], [], true]);
  // 등급 표시와 고르기
  check("등급 고르기", await js(`(() => {
    const [key, at] = Object.entries(OFFICES.geo).find(([k]) => OFFICES.grade[k] === "총괄국");
    showNearby(at[0], at[1]);
    document.querySelectorAll("#grades button")[1].click();
    const titles = [...document.querySelectorAll("#nearby .card .near")].map(e => e.textContent);
    document.querySelectorAll("#grades button")[0].click();
    return [titles.length > 0, titles.every(t => t.includes("· 총괄국 ·"))];
  })()`), [true, true]);
  check("찍는 곳 등급", await js(`(() => {
    const c = markCard({ "이름": "시험", "시작": "2026-01-01", "끝": "2026-01-02", "사용관서": Object.keys(OFFICES.grade).find(k => OFFICES.grade[k] === "총괄국"), "지역": "", "원문": "https://www.koreapost.go.kr/x" });
    return c.querySelector(".pick button small").textContent;
  })()`), "총괄");
  check("우체국 소식의 시·도", await js(`[officeAreas({ "주소": "충청남도 금산군", "청": "충청청" }), officeAreas({ "주소": "파주시 탄현면", "청": "경인청" }), officeAreas({ "주소": "전남광주통합특별시 서구", "청": "전남청" }), officeAreas({ "주소": "대구시 달서구", "청": "경북청" })]`),
    [["충남"], ["경기", "인천"], ["전남", "광주"], ["대구"]]);
  await js(`location.hash = "office"`); await sleep(100);
  const first = D.offices.events[0];
  await type("eventQ", first["이름"] + "우체국");
  check("개국·폐국·이전 검색", await js(`[...document.querySelectorAll("#officeEvents li")].every(li => li.textContent.includes(OFFICES.events[0]["이름"])) && document.querySelectorAll("#officeEvents li").length > 0`), true);
  await type("eventQ", "없는이름xyz");
  check("개국·폐국·이전 없음 안내", await js(`[document.querySelectorAll("#officeEvents li").length, document.getElementById("eventCount").textContent.startsWith("찾는 공고가 없습니다")]`), [0, true]);
  await type("eventQ", "");
  const lunchName = Object.keys(D.offices.lunch)[0];
  await type("lunchQ", lunchName + "우체국");
  check("점심시간 찾기", await js(`document.querySelector("#lunchList li").textContent.includes(OFFICES.lunch[Object.keys(OFFICES.lunch)[0]][0])`), true);
  // 지역 검색: 이름에 지역명이 없는 우체국도 나와야 한다
  const paju = D.places["경기 파주시"];
  await type("lunchQ", "파주시");
  check("점심은 시·군·구로도 찾는다", await js(`(() => { const li = [...document.querySelectorAll("#lunchList li")].filter(x => !x.textContent.includes("폐국한 우체국"));
    return [li.length, li.every(x => x.textContent.includes("경기 파주시")), li.every(x => x.querySelectorAll("a.map").length === 2)]; })()`), [Math.min(100, paju.length), true, true]);
  const shutName = Object.values(D.closed || {}).flat().find(n => D.offices.lunch[n] && !Object.values(D.places).flat().includes(n));
  if (shutName) {
    await type("lunchQ", shutName);
    check("폐국한 곳은 점심 대신 폐국 표시", await js(`(() => { const li = [...document.querySelectorAll("#lunchList li")].find(x => x.textContent.startsWith("${shutName}"));
      return [li.textContent.includes("폐국한 우체국"), li.querySelectorAll("a").length]; })()`), [true, 0]);
  }
  await type("lunchQ", "부산 서구");
  check("'서구'에 '강서구'가 섞이지 않는다", await js(`[...document.querySelectorAll("#lunchList li")].map(x => x.textContent.includes("부산 서구")).every(Boolean)`), true);
  await type("lunchQ", "창원시");
  check("한 시·군은 모두 보인다", await js(`document.querySelectorAll("#lunchList li a.map").length`), D.places["경남 창원시"].length * 2);
  // 목록에서 빠졌고 폐국 공고가 지난 곳은 영업 중처럼 보이지 않는다
  const listedNames = new Set(Object.values(D.places).flat());
  const ended = D.offices.events.find(e => e["종류"] === "폐국" && (e["마지막영업일"] || e["날짜"]) < TODAY && D.offices.lunch[e["이름"]]?.[3] === e["청"] && !listedNames.has(e["이름"]));
  if (ended) {
    await type("lunchQ", ended["이름"]);
    check("폐국 공고가 난 곳은 폐국 표시", await js(`(() => { const li = [...document.querySelectorAll("#lunchList li")].find(x => x.textContent.startsWith("${ended["이름"]}"));
      return [li.textContent.includes("폐국한 우체국"), li.querySelectorAll("a").length]; })()`), [true, 0]);
  }
  const lastDay = e => e["종류"] === "폐국" && e["마지막영업일"] || e["날짜"];
  const soon = D.offices.events.filter(e => lastDay(e) >= TODAY && !(e["종류"] === "폐국" && !e["마지막영업일"] && e["날짜"] <= TODAY)), old = D.offices.events.length - soon.length;
  check("다가오는 소식이 위, 지난 소식은 접힘", await js(`[document.getElementById("eventCount").textContent, document.querySelectorAll("#officeEvents > ul > li").length,
    document.querySelector("#officeEvents > details")?.open ?? null]`), [`다가오는 소식 ${soon.length}건 · 지난 소식 ${old}건`, soon.length, old ? !soon.length : null]);
  check("다가오는 폐국은 남은 날을 보여준다", await js(`document.querySelectorAll("#officeEvents > ul .tag.warn").length`), soon.filter(e => e["종류"] === "폐국").length);
  await click("#eventKind button:nth-child(2)");
  check("폐국 버튼은 폐국만", await js(`[...document.querySelectorAll("#officeEvents li")].length`), D.offices.events.filter(e => e["종류"] === "폐국").length);
  await click("#eventKind button:nth-child(1)");
  await type("q", "한글"); await js(`location.hash = "office"`); await sleep(100);
  await click("#toHome"); await sleep(150);
  check("왼쪽 위 '우'는 홈 버튼", [await visible(), await js(`[document.getElementById("q").value, scrollY]`)], [["s-home"], ["", 0]]);
  await js(`location.hash = "office"`); await sleep(100);
  await js(`location.hash = "all"`); await type("q", "연하"); await js(`location.hash = "office"`); await sleep(100);
  check("우표 검색어는 우체국 화면에 남지 않는다", await js(`document.getElementById("q").value`), "");
  await type("q", "파주시");
  check("우체국 화면의 위 검색칸은 점심 찾기", [await visible(), await js(`[document.getElementById("lunchQ").value, document.querySelectorAll("#lunchList li").length > 0, document.getElementById("q").placeholder]`)],
    [["s-office"], ["파주시", true, "우체국 점심시간"]]);
  await type("lunchQ", "문산");
  check("아래 점심 칸을 고치면 위 칸도 같다", await js(`document.getElementById("q").value`), "문산");
  await js(`location.hash = "all"`); await sleep(100);
  check("점심 검색어는 우표 검색에 남지 않는다", await js(`[document.getElementById("q").value, document.getElementById("q").placeholder]`), ["", "우표·도장·우체국 검색"]);
  await js(`location.hash = "office"`); await sleep(100);
  // 맨 첫 화면 위 검색칸에서도 우체국을 찾는다
  await js(`location.hash = "all"`); await sleep(100);
  await type("q", "파주시");
  check("통합 검색에 우체국 1곳과 지도, 구역이 보인다", await js(`[document.querySelectorAll("#officeHits > div").length, [...document.querySelectorAll("#officeHits > div")].every(d => d.querySelectorAll("a.map").length === 2),
    [...document.querySelectorAll("#found button")].some(b => b.textContent.startsWith("우체국 ")), !document.getElementById("officeMore").hidden, !document.getElementById("s-offices").hidden]`), [1, true, true, true, true]);
  // 우체국이 없는 말을 한 글자씩 치면 빈 우체국 구역이 남지 않는다
  await type("q", "한"); await type("q", "한글");
  check("우체국이 없으면 구역이 숨는다", await js(`document.getElementById("s-offices").hidden`), true);
  await type("q", "파주시");
  await click("#officeMore");
  check("'우체국 모두 보기'는 우체국 화면 점심 찾기로 간다", [await visible(), await js(`[document.getElementById("lunchQ").value, document.querySelectorAll("#lunchList li").length > 3]`)], [["s-office"], ["파주시", true]]);
  await js(`location.hash = "all"`); await sleep(100);
  await type("q", "서울");
  check("시·도 이름만 치면 우체국은 분류 칸으로만", await js(`[document.querySelectorAll("#officeHits > div").length, [...document.querySelectorAll("#found button")].some(b => b.textContent.startsWith("우체국 "))]`), [0, true]);
  await js(`location.hash = "office"`); await sleep(100);
  // 모든 검색칸의 ✕
  check("검색칸마다 ✕ 버튼", await js(`[...document.querySelectorAll('input[type="search"]')].every(i => i.parentElement.classList.contains("clearable") && i.nextElementSibling.classList.contains("clear"))`), true);
  await js(`location.hash = "all"`); await sleep(100);
  await type("q", "");
  check("글이 없으면 ✕가 숨는다", await js(`getComputedStyle(document.querySelector("#q + .clear")).display`), "none");
  await type("q", "한글");
  check("글이 있으면 ✕가 보인다", await js(`getComputedStyle(document.querySelector("#q + .clear")).display !== "none"`), true);
  await click("#q + .clear");
  check("✕를 누르면 위 검색칸이 비고 처음 화면으로", [await visible(), await js(`document.getElementById("q").value`)], [["s-home"], ""]);
  await js(`location.hash = "office"`); await sleep(100);
  await type("lunchQ", "파주시");
  await click("#lunchQ + .clear");
  check("점심 찾기 ✕: 글과 결과가 지워진다", await js(`[document.getElementById("lunchQ").value, document.querySelectorAll("#lunchList li").length]`), ["", 0]);
  await type("lunchQ", "전북도청");
  check("법제처 훈령 점심은 원문 링크가 걸린다", await js(`(document.querySelector("#lunchList li a") || {}).href.startsWith("https://www.law.go.kr/")`), true);
  check("점심 시행일·예고", await js(`[
    lunchText(["12:00~13:00", "", false, "", "2099-01-05", "11:30~12:30", false], new Date(2026, 11, 11, 11, 40)),
    lunchText(["12:00~13:00", "", false, "", "2099-01-05", null, true], new Date(2026, 11, 11, 12, 30)),
    lunchText(["12:00~13:00", "", false, "", "2020-01-06", null, false], new Date(2026, 11, 11, 14, 0))]`),
    ["점심 휴무 지금 11:30~12:30, 2099.1.5.(월)부터 12:00~13:00 · 지금 휴무 중", "점심 휴무 예정: 2099.1.5.(월)부터 12:00~13:00 (아직 확정 아님)", "점심 휴무 12:00~13:00"]);
  check("점심 근거 날짜", await js(`[["u", "2024-06-04"], ["https://www.law.go.kr/x", "2026-07-01"], ["u", ""], ["", "2026-01-02"]].map(([url, posted]) =>
    lunchText(["12:00~13:00", url, false, "", "", null, false, posted], new Date(2026, 11, 11, 14, 0)))`),
    ["점심 휴무 12:00~13:00 · 2024.6.4 공고", "점심 휴무 12:00~13:00 · 2026.7.1 훈령", "점심 휴무 12:00~13:00", "점심 휴무 12:00~13:00 · 2026.1.2 공고"]);
  check("점심 시간 판정",await js(`[lunchNow("12:00~13:00", new Date(2026, 11, 11, 12, 30)), lunchNow("12:00~13:00", new Date(2026, 11, 11, 13, 0)), lunchNow("12:00~13:00", new Date(2026, 11, 13, 12, 30))]`), [true, false, false]);
  check("평일 공휴일도 쉰다", await js(`[isRestDay("2026-12-25"), isRestDay("2026-12-24"), lunchNow("12:00~13:00", new Date(2026, 11, 25, 12, 30))]`), [true, false, false]);
  await js(`location.hash = "about"`); await sleep(100);
  await click("#openSheet");
  check("새 화면에서 조건창", await js(`document.getElementById("apply").textContent.includes("undefined")`), false);
  await js(`document.getElementById("sheet").close()`);
  check("만든이·개인정보", await js(`["두부", "개인정보 처리 안내", "OpenStreetMap"].every(w => document.getElementById("s-about").textContent.includes(w))`), true);
  await type("q", "김"); await sleep(100);
  check("안내 화면에서 검색하면 전체로", await js("location.hash"), "#all");
  await type("q", ""); await sleep(100);
  await click("#openMenu"); await click(".size button:nth-of-type(3)");
  check("글자 크기", await js(`[document.querySelector("main").style.zoom, document.querySelector("nav").style.zoom, localStorage.getItem("size")]`), ["1.3", "1.15", "1.3"]);
  await js(`localStorage.clear(); document.querySelector(".size button").click(); localStorage.clear(); document.getElementById("menu").close()`);
  check("설문에 보내는 화면 값은 설문 선택지에 있는 것만", await js(`(() => {
    const boxes = [...planYears.flatMap(p => p["항목"].map(i => planInfo(p, i))), ...DATA.stamps.filter(r => r["발행일"]).slice(0, 30).map(stampCard), ...marks.slice(0, 5).map(markCard)];
    const sent = new Set(boxes.flatMap(e => [...e.querySelectorAll("a.report")]).map(a => new URL(a.href).searchParams.get("entry.574993868")));
    return [...sent].filter(v => !["우표 (이달·과거검색)", "발행계획", "날짜도장"].includes(v));
  })()`), []);
  await js(`localStorage.clear(); localStorage.setItem("have|old|없어진도장|2020-01-01", '["서울|광화문"]')`);
  await send("Page.navigate", { url: pathToFileURL(page).href }); await sleep(1500);
  await js(`location.hash = "#my"`); await sleep(300);
  check("목록에 없는 체크는 지우지 않고 알린다", await js(`(t => [t.includes("도장 1종 · 소인 1개 · 우체국 1곳"), t.includes("1종은 지금 목록에 없어"), localStorage.getItem("have|old|없어진도장|2020-01-01")])(document.getElementById("mySum").textContent)`), [true, true, '["서울|광화문"]']);
  await js(`localStorage.clear()`);
  check("같은 이름표를 쓰는 두 카드가 서로 기록을 덮지 않는다", await js(`(() => {
    localStorage.clear();
    const r = { "원문": "x", "이름": "시험", "시작": "2026-01-01", "사용관서": "가우체국, 나우체국" }, a = document.createElement("div"), b = document.createElement("div");
    officeList(a, r); officeList(b, r);
    a.querySelectorAll("button[aria-pressed]")[0].click(); b.querySelectorAll("button[aria-pressed]")[1].click();
    const n = JSON.parse(localStorage.getItem(haveKey(r))).length;
    localStorage.clear(); return n;
  })()`), 2);
  check("기록이 없으면 빈 백업 글을 만들지 않는다", await js(`(() => {
    localStorage.clear(); const box = document.getElementById("backupText"); box.value = "옛 글"; document.getElementById("backup").click();
    return [box.value, document.getElementById("backupNote").textContent];
  })()`), ["옛 글", "백업할 기록이 없습니다."]);
  check("끝난 날을 모르는 옛 도장은 상시로 보이지 않는다", await js(`(() => {
    const r = { "원문": "x", "이름": "옛시험", "시작": "2010-01-01", "끝": FOREVER, "사용관서": "광화문", "확인": true };
    const card = markCard(r).textContent;
    return [card.includes("사용 여부 확인"), card.includes("지금 쓰는지 미확인"), card.includes("계속"), markCard({ ...r, "끝": "2011-01-01" }).textContent.includes("시작일만"),
      always.some(unsure), marks.some(unsure), DATA.postmarks.filter(unsure).every(x => pastMarks.includes(x))];
  })()`), [true, true, false, false, false, false, true]);
  check("날짜 없는 도장 공고에 깨진 날짜가 안 나온다", await js(`markCard({ "원문": "x", "이름": "제목만", "시작": "", "끝": "", "공고일": "2020-01-01" }).textContent.includes("undefined")`), false);
  await send("Emulation.setDeviceMetricsOverride", { width: 320, height: 700, deviceScaleFactor: 1, mobile: true });
  check("좁은 화면에서 글자를 키워도 검색칸이 넓다", await js(`(() => {
    const top = () => getComputedStyle(document.documentElement).scrollPaddingTop;  // 커진 머리말만큼 비워야 이동한 곳이 안 가린다
    resize("1.3"); const w = document.getElementById("q").getBoundingClientRect().width, big = top(); resize("1"); return [w > 200, big, top()];
  })()`), [true, "150px", "64px"]);
  await send("Emulation.clearDeviceMetricsOverride");
  check("JS 오류", errors, []);
}

try { await run(); }
catch (e) { failed++; fail("실패(중단): " + e.message); }
finally {
  if (ws?.readyState === 1) await send("Browser.close").catch(() => {});
  else child?.kill();
  await sleep(500);
  if (!process.env.UI_PROFILE) try { rmSync(profile, { recursive: true, force: true }); } catch {}
}
console.log(`통과 ${passed}, 실패 ${failed}, 기준일 ${TODAY}`);
process.exit(failed ? 1 : 0);
