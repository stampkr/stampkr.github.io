"""우표 안내 화면(index.html, 틀은 template.html)을 만든다. 비공식.
과거 발행 목록은 collect.py, 연간 발행계획은 plans.py로 만든다. 'build.py page'는 접속 없이 화면만 다시 만든다.

실행: uv run --no-project --with mcp==2.3.0 python build.py
시험: uv run --no-project --with mcp==2.3.0 python build.py test
"""
import io, json, os, re, sys, time, zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / "kr-stamp-mcp"))
import server  # 접속 제한·캐시·공고 읽기를 그대로 쓴다
from region import region

PAGES = 2  # 게시판마다 확인할 쪽수(쪽당 10건)
LIVE = HERE / "live.json"  # 마지막으로 읽은 최근 공고


NUMBER = re.compile(r"([가-힣]*)\s*(고\s*시|공\s*고)\s*제?\s*(\d{4})\s*[-–−]\s*(\d+)")


def notice_number(title, files=(), page=""):
    """'우정사업본부 공고 제2026-71호'. 본문에는 이전 번호가 남은 곳이 있어 제목, 파일명, 본문 머리 순으로 본다."""
    body = page.partition('class="seedbbsContentWrap">')[2].partition('class="bbsFileList"')[0]
    for text in (title, *(name for name, _ in files), server.clean(body)[:60]):
        m = NUMBER.search(text[:200].replace("_", " "))
        if m:
            org = "우정사업본부" if m[1] in ("", "우정사업본무") else m[1]
            return f"{org} {''.join(m[2].split())} 제{m[3]}-{m[4]}호"
    return ""


def check_cell(row, col, filled):
    """비정상적으로 큰 표는 메모리를 다 쓰기 전에 거부한다."""
    if row >= 2000 or col >= 100 or filled > 50_000:
        raise ValueError("표가 너무 큽니다")


def local(element):
    return element.tag.rpartition("}")[2]


def read_tables(data):
    """hwpx의 표를 {(행, 열): 글} 목록으로 읽는다. 합쳐진 칸은 같은 글로 채운다."""
    server.hwpx_text(data)  # 압축 폭탄·형식 검사를 먼저 통과해야 한다
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)]
        for name in sorted(names, key=lambda n: int(re.search(r"\d+", n)[0])):
            xml = z.read(name)
            if b"\0" in xml or b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
                raise ValueError("허용하지 않는 XML 선언")
            for table in (e for e in ET.fromstring(xml).iter() if local(e) == "tbl"):
                out.append(grid_of(table))
    return out


def grid_of(table):
    grid = {}
    for cell in (c for row in table if local(row) == "tr" for c in row if local(c) == "tc"):
        info = {local(c): c.attrib for c in cell}
        paragraphs = ("".join("".join(t.itertext()) for t in p.iter() if local(t) == "t")
                      for p in cell.iter() if local(p) == "p")
        text = " ".join(" ".join(paragraphs).split())
        row, col = int(info["cellAddr"]["rowAddr"]), int(info["cellAddr"]["colAddr"])
        check_cell(row, col, len(grid))
        for r in range(row, row + min(int(info["cellSpan"]["rowSpan"]), 200)):
            for c in range(col, col + min(int(info["cellSpan"]["colSpan"]), 50)):
                grid[r, c] = text
    return grid


def rows_of(grid):
    width = max((c for _, c in grid), default=-1) + 1
    return [[grid.get((r, c), "") for c in range(width)] for r in sorted({r for r, _ in grid})]


def label(text):
    return "".join(text.split())


def parse_date(text, year=None):
    m = re.search(r"(?:(\d{4})\s*\.\s*)?(\d{1,2})\s*\.\s*(\d{1,2})", text)
    if not m or not (m[1] or year):
        return None
    try:
        return date(int(m[1] or year), int(m[2]), int(m[3]))
    except ValueError:
        return None


SPAN = re.compile(r"(?:(?<!\d)(\d{4}|[‘’']\d{2})\s*\.\s*)?(?<!\d)(\d{1,2})\s*[.\s]\s*(\d{1,2})(?!\d)")
DITTO = ("〃", '"', "″", "“", "”")


def parse_period(text):
    """(시작, 끝). '2026.10.22.~'처럼 끝이 없으면 끝은 date.max(계속 사용)."""
    text = re.sub(r"\(?\s*\d+\s*일\s*간\s*\)?|\([월화수목금토일]\)", " ", text).strip()
    start = end = None
    for m in SPAN.finditer(text):
        year = (int(m[1]) if m[1].isdigit() else 2000 + int(m[1][1:])) if m[1] else (end.year if end else None)
        if not year:
            continue
        try:
            day = date(year, int(m[2]), int(m[3]))
            if start and day < start and not m[1]:  # 해를 넘기는 기간
                day = day.replace(year=year + 1)
        except ValueError:
            continue
        start = start or day
        end = max(day, start)
    if start and re.search(r"[~∼～]$", text):
        return start, date.max
    tail = start and start == end and re.search(r"[~∼～]\s*(\d{1,2})\s*\.?$", text)  # '8.4. ~ 5.'
    if tail:
        try:
            end = max(start.replace(day=int(tail[1])), start)
        except ValueError:
            pass
    return start, end


class BodyTables(HTMLParser):
    """공고 본문 HTML의 표를 {(행, 열): 글}로 읽는다."""

    def __init__(self):
        super().__init__()
        self.grids, self.open = [], []  # open: [grid, 행, 열, 지금 칸(칸 목록, 글 조각)]

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.open.append([{}, -1, 0, None])
            return
        if not self.open:
            return
        table = self.open[-1]
        if tag == "tr":
            self.close_cell()
            table[1], table[2] = table[1] + 1, 0
        elif tag in ("td", "th"):
            self.close_cell()
            row, col = max(table[1], 0), table[2]
            while (row, col) in table[0]:  # 위 칸이 내려와 차지한 자리
                col += 1
            size = dict(attrs)
            rows, cols = (min(int(v), limit) if (v := size.get(k) or "1").isdigit() else 1
                          for k, limit in (("rowspan", 200), ("colspan", 50)))
            check_cell(row, col, len(table[0]))
            cells = [(r, c) for r in range(row, row + rows) for c in range(col, col + cols)]
            table[0].update(dict.fromkeys(cells, ""))
            table[2], table[3] = col + cols, (cells, [])
        elif tag in ("p", "br", "div") and table[3]:
            table[3][1].append(" ")

    def handle_data(self, data):
        if self.open and self.open[-1][3]:
            self.open[-1][3][1].append(data)

    def handle_endtag(self, tag):
        if not self.open:
            return
        if tag in ("td", "th", "tr"):
            self.close_cell()
        elif tag == "table":
            self.close_cell()
            self.grids.append(self.open.pop()[0])

    def close_cell(self):
        table = self.open[-1]
        if table[3]:
            text = " ".join("".join(table[3][1]).split())
            table[0].update(dict.fromkeys(table[3][0], text))
            table[3] = None


def body_tables(page):
    parser = BodyTables()
    parser.feed(page.partition('class="seedbbsContentWrap">')[2].partition('class="bbsFileList"')[0])
    return parser.grids


def issue_items(grid):
    """열 하나가 우표 하나인 발행공고 표. 머리행은 '구분'(최근) 또는 '명칭'(예전)이다."""
    items, current = [], []
    for row in rows_of(grid):
        key = label(row[0])
        if key == "명칭구분":  # 2017년 일반우표 표의 머리글 '명 칭 구 분'
            key = "명칭"
        # '명칭' 줄이 연달아 두 번이면 아래 줄은 전지·시트 같은 세부 이름이다
        if key == "명칭" and current and all("명칭" in item and set(item) <= {"구분", "명칭"} for _, item in current):
            for col, item in current:
                if row[col] and row[col] != item["명칭"]:
                    item["명칭"] = f'{item["명칭"]} ({row[col]})'
        elif key == "구분" or (key == "명칭" and (not current or any("명칭" in item for _, item in current))):
            current = [(col, {key: row[col]}) for col in range(1, len(row)) if row[col]]
            items += [item for _, item in current]
        else:
            for col, item in current:
                old, new = item.get(key), row[col]  # '발 행 량'처럼 같은 항목이 두 줄일 수 있다
                item[key] = new if not old or old == new else f"{old} / {new}"
    out = {}
    for item in items:
        item["이름"] = item.get("명칭") or item.get("구분", "")
        if label(item["이름"]) in ("내용", "발행내용", "발행내역"):  # 이름 줄이 없는 표는 디자인 내용을 이름으로 쓴다
            item["이름"] = item.get("디자인내용") or item.get("디자인", "")
        d = parse_date(item.get("발행일", ""))
        # 판매가격이 있거나, 우표번호 없는 엽서·카드·책 종류는 우표가 아니다
        product = "판매가격" in item or (not item.get("우표번호") and re.search("엽서|서간|카드|우표책|우표첩|패킷", item["이름"]))
        if d and item["이름"] and not product:
            # 한 우표가 여러 열(전지·시트)에 걸치면 값이 온전한 마지막 열을 남긴다
            same = (item["이름"], d, item.get("디자인내용") or item.get("디자인"), item.get("액면") or item.get("액면가격"))
            out[same] = dict(item, 날짜=d)
    return list(out.values())


def ditto(value, above):
    text = value.strip()
    if text in DITTO:
        return above
    if text.startswith("〃"):  # '〃(영문)', '〃 - 편지쓰기의 날'
        return re.split(r"\s*[-(（]", above)[0] + text[1:]
    return value


def postmark_items(grid):
    """'사용기간'(공고에 따라 '사용일'·'개시일'·'사용개시일') 머리글이 있는 날짜도장 표."""
    rows = rows_of(grid)
    head = [label(h) for h in rows[0]] if rows else []
    period = next((k for k in ("사용기간", "사용일", "개시일", "사용개시일") if k in head), "")
    opening = period.endswith("개시일")
    if not period or opening and any("폐지" in h or "중지" in h for h in head):  # 폐지·중지 목록은 새 도장이 아니다
        return []
    out, values = [], {}
    for row in rows[1:]:
        # '〃'(위와 같음)는 윗줄 값으로 바꾼다
        values = {k: ditto(v, values.get(k, "")) for k, v in zip(head, row)}
        start, end = parse_period(values.get(period, ""))
        if opening and start:  # 개시일만 적힌 도장은 중지 공고가 나올 때까지 계속 쓴다
            end = date.max
        office = next((v for k, v in values.items() if v and k.startswith(("사용관서", "사용장소", "사용국")) and "변경" not in k), "")
        name = next((v for k, v in values.items() if v and ("명칭" in k or opening and k == "디자인")), "")
        if opening and not (name or office):  # 제목만 적힌 줄은 도장이 아니다
            continue
        if start and end:
            designer = values.get("디자이너", "")
            if not designer:  # 옛 공고는 비고 칸에 적는다
                m = re.search(r"디자이너\s*[:：]\s*([^\s,)]+)", values.get("비고", ""))
                designer = m[1] if m else ""
            sort = values.get("구분", "") or ("관광우편날짜도장" if any("관광" in k and "명칭" in k for k in head)
                                                      or (end == date.max and "디자인명칭" in head) else "")
            old = {"확인": True} if opening and start < date(2019, 1, 1) else {}  # 폐지 공고를 다 대조하지 못하는 옛 도장
            out.append(old | {"이름": name or values.get("구분", ""), "구분": sort, "시작": start, "끝": end,
                        "사용관서": office, "디자이너": designer})
    return out


def office_list(grids, offices):
    """사용관서의 'N개 우체국'과 곳 수가 맞는 명단 표(머리글이 지방우정청) → {청: [우체국]}. 맞는 표가 없으면 {}."""
    want = re.search(r"(\d+)개\s*우체국", offices)
    if not want:
        return {}
    found = []
    for grid in grids:
        rows = rows_of(grid)
        head = [label(v) for v in rows[0]] if rows else []
        if "서울청" not in head or "경인청" not in head:
            continue
        out = {}
        for col, name in enumerate(head):
            if not name.endswith(("청", "원")):
                continue
            cells = (re.sub(r"\(\s*\d+\s*\)", "", row[col]).strip() for row in rows[1:] if label(row[0]) not in ("계", "합계"))
            names = list(dict.fromkeys(v for v in cells if v and v not in ("-", "계") and not v.isdigit()))
            if names:
                out[name] = names
        found.append(out)
    # shortcut: 공고에 적힌 숫자와 표가 몇 곳 어긋나는 일이 있어 4곳까지 같은 명단으로 본다
    gap = lambda t: abs(sum("박물관" not in v for names in t.values() for v in names) - int(want[1]))
    best = min(found, key=gap, default={})
    return best if best and gap(best) <= 4 else {}


def retry(action, tries=3, wait=3):
    """접속이 잠깐 끊기는 일이 있어 몇 번 다시 시도한다."""
    for attempt in range(1, tries + 1):
        try:
            return action()
        except server.Fail:
            if attempt == tries:
                raise
            time.sleep(wait * attempt)


def read_items(kind, no, parse, title=""):
    page = retry(lambda: server.fetch(server.view_url(kind, no))).decode("utf-8", "replace")
    _, files = server.parse_notice(page)
    found = []
    readable = [link for name, link in files if name.lower().endswith(".hwpx")]
    for link in readable[:server.MAX_ATTACHMENTS]:
        for grid in read_tables(retry(lambda: server.fetch(link))):
            found += parse(grid)
    skipped = len(files) - len(readable[:server.MAX_ATTACHMENTS])  # 못 여는 형식, 개수 초과
    number = notice_number(title, files, page)
    return [dict(item, 공고번호=number) for item in found], skipped


def collect(kind, parse):
    """(항목, 직접 확인할 공고, 읽지 못한 공고). 같은 항목은 최신 공고 것만 남긴다."""
    items, check, failed, seen = [], [], [], set()
    for page in range(1, PAGES + 1):
        for no, posted, title in retry(lambda: server.list_notices(kind, "", page)):
            notice = (posted, title, server.view_url(kind, no))
            try:
                found, skipped = read_items(kind, no, parse, title)
            except Exception as e:  # 한 공고가 실패해도 나머지는 만든다
                print(f"읽기 실패 {no} {title}: {e}", file=sys.stderr)
                failed.append(notice)
                continue
            if not found or skipped or "변경" in title:
                check.append(notice)
            for item in found:
                key = (label(item["이름"]), item.get("날짜") or item.get("시작"), item.get("사용관서"))
                if key not in seen:
                    seen.add(key)
                    items.append(dict(item, 원문=notice[2]))
    return items, check, failed


def tidy(names):
    """'신 재 용'처럼 한 글자씩 띄어 쓴 이름은 붙인다."""
    parts = (part.split() for part in names.split(","))
    return ", ".join(("" if all(len(w) == 1 for w in words) else " ").join(words) for words in parts)


def record(item):
    """발행공고 표의 우표 하나를 검색 자료 모양으로 바꾼다."""
    first = lambda *keys: next((item[k] for k in keys if item.get(k)), "")
    return {"이름": item["이름"], "발행일": item["날짜"].isoformat(), "종수": first("발행종수", "종수"),
            "액면": first("액면", "액면가격", "액면가"), "발행량": first("발행량"), "디자인": first("디자인내용", "디자인"),
            "디자이너": tidy(first("디자이너")), "원화작가": tidy(first("원화작가", "원화")), "우표번호": first("우표번호")}


def live_data(issues, postmarks, check, today, failed=()):
    """이번에 새로 읽은 공고(최근 발행·날짜도장·직접 확인할 공고)."""
    since = date(today.year - (today.month == 1), (today.month - 2) % 12 + 1, 1)  # 지난달 1일
    recent = sorted((i for i in issues if i["날짜"] >= since), key=lambda i: i["날짜"], reverse=True)
    marks = [{"이름": p["이름"], "시작": p["시작"].isoformat(), "끝": p["끝"].isoformat(), "구분": p["구분"], "사용관서": p["사용관서"],
              "디자이너": p["디자이너"], "공고번호": p.get("공고번호", ""), "원문": p["원문"]}
             for p in postmarks if p["끝"] >= today]
    return {"recent": [record(i) | {"공고번호": i.get("공고번호", ""), "원문": i["원문"]} for i in recent], "marks": marks,
            "check": sorted(check, reverse=True), "failed": sorted(failed, reverse=True),
            "since": since.isoformat(), "built": f"{datetime.now():%Y-%m-%d %H:%M}"}


def render(data):
    empty = {"recent": [], "marks": [], "check": [], "failed": [], "since": "", "built": "", "stamps": [], "planYears": [], "postmarks": [], "lists": [], "places": {}, "offices": {"geo": {}, "lunch": {}, "events": [], "grade": {}}, "mystamp": {"기준일": "", "건": []}}
    text = json.dumps(empty | data, ensure_ascii=False).replace("<", "\\u003c")  # 글 속 </script>가 끼어들지 못하게
    return (HERE / "template.html").read_text(encoding="utf-8").replace("__DATA__", text)


def read_json(path, empty):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else empty


def keep_offices(new, html):
    """서버에서 우체국 수집이 실패하거나 크게 비면 공개 중인 화면의 우체국 자료를 지킨다."""
    found = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    old = json.loads(found[1]).get("offices", {}) if found else {}
    return old if len(new["lunch"]) < len(old.get("lunch", {})) * 0.9 else new


def keep_mystamp(new, html):
    """나만의 우표 공지 수집이 비면(서버 첫 실행 실패 등) 공개 중인 화면의 자료를 지킨다."""
    found = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    old = json.loads(found[1]).get("mystamp", {}) if found else {}
    return old if old.get("건") and len(new["건"]) < len(old["건"]) * 0.5 else new


def keep_holidays(new, html):
    """공휴일을 이번에 못 받았으면 공개 중인 화면의 목록을 잇는다."""
    found = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    return new or (json.loads(found[1]).get("holidays", []) if found else [])


def keep_public(new, html):
    """배포할 때는 공개 중인 자료를 그대로 쓰고, 공개본에 없는 새 항목만 PC 자료로 채운다. 자료 갱신은 서버가 한다.
    shortcut: 기존 항목 안의 모양이 바뀌면 서버가 다시 모을 때까지 옛 모양이다. 화면은 옛 자료도 읽을 수 있어야 한다."""
    return new | json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)[1])


def moved(places, events, since, until):
    """공식 우체국 목록 기준일 뒤의 폐국·개국·이름 변경을 지도 목록에 반영한다. (남은 곳, 닫은 곳)"""
    places, closed = {k: set(v) for k, v in places.items()}, {}
    for e in sorted(events, key=lambda e: (e["날짜"], e["종류"] != "폐국")):
        if not since < e["날짜"] <= until:
            continue
        address = e.get("주소") or ""
        near = [k for k in places if k.split()[1] in address]  # '파주시 탄현면…'처럼 시·도 없는 주소도 있다
        near = [k for k in near if k.split()[0] in address] or near
        has = [k for k in places if e["이름"] in places[k]]
        has = has if len(has) < 2 else [k for k in has if k in near]
        if e["종류"] in ("폐국", "명칭 변경") and len(has) == 1:
            places[has[0]].discard(e["이름"])
            if e["종류"] == "폐국":
                closed.setdefault(has[0], set()).add(e["이름"])
            elif e.get("새이름"):
                places[has[0]].add(e["새이름"])
        elif e["종류"] == "개국" and len(near) == 1:
            places[near[0]].add(e["이름"])
            closed.get(near[0], set()).discard(e["이름"])  # 같은 이름으로 다시 연 곳
    tidy_ = lambda d: {k: sorted(v) for k, v in d.items() if v}
    return tidy_(places), tidy_(closed)


def write_page(strict=True, keep=False):
    """저장해 둔 자료로 index.html을 만든다. 접속하지 않는다. keep은 배포용(keep_public)."""
    data = read_json(LIVE, {}) | {"stamps": read_json(server.HISTORY_PATH, []),
                                  "planYears": read_json(server.HISTORY_PATH.with_name("plan_years.json"), []),
                                  "postmarks": read_json(server.HISTORY_PATH.with_name("postmarks.json"), [])}
    empty = [k for k in ("stamps", "planYears", "postmarks") if not data[k]]
    if empty:  # 자료 파일이 없으면 빈 화면으로 배포본을 덮지 않는다
        text = f"자료가 비어 있습니다({', '.join(empty)}). 기존 화면을 그대로 둡니다."
        if strict:
            sys.exit(text)
        return print(text)  # 처음 모으는 중(수집 순서상 아직 없는 파일이 있다)
    lists, index = [], {}
    for r in data["postmarks"]:
        offices = r.pop("명단", None)
        if offices:
            key = json.dumps(offices, ensure_ascii=False)
            if key not in index:
                index[key] = len(lists)
                lists.append(offices)
            r["명단"] = index[key]
    same = lambda r: (r["원문"], r["이름"], r.get("사용관서"))  # 같은 이름이라도 사용관서가 다르면 명단이 다르다
    known = {same(r): r["명단"] for r in data["postmarks"] if "명단" in r}
    for r in data.get("marks", []):
        if same(r) in known:
            r["명단"] = known[same(r)]
    data["lists"] = lists
    found = read_json(server.HISTORY_PATH.with_name("offices.json"), {"lunch": {}, "events": []})  # 없어도 우표 화면은 만든다
    spots = read_json(HERE / "offices_geo.json", {"곳": {}})
    official = read_json(HERE / "offices_list.json", {})  # 공식 우체국 목록
    listed, data["places"] = official.get("급", {}), official.get("곳", {})
    data["places"], data["closed"] = moved(data["places"], found["events"], official.get("기준일", ""), date.today().isoformat())
    grade = listed | spots.get("급", {})
    for r in data["postmarks"]:  # 도장 공고의 '(취)', '(출)' 표시
        for name, mark in re.findall(r"([가-힣0-9]{2,15})\s*\((취|출)\)", r["사용관서"] or ""):
            grade[name] = "취급국" if mark == "취" else "출장소"
    grade |= found.get("grades", {})
    grade |= {k: v for k, v in listed.items() if v == "총괄국"}
    data["offices"] = {"geo": spots["곳"], "events": found["events"], "grade": grade,
                       "lunch": {k: [v["시간"], v["원문"] if "law.go.kr" in v["원문"] else v["원문"].rsplit("/", 1)[-1][:-3], v.get("시범", False), v.get("청", ""),
                  v.get("시행일", ""), v.get("이전"), v.get("예고", False), v.get("공고일", "")] for k, v in found["lunch"].items()}}  # 새 칸은 맨 뒤에(옛 자료도 읽히게)
    for r in data.get("marks", []) + data["postmarks"]:
        r["지역"] = region(r["사용관서"], r["이름"])
    data["mystamp"] = read_json(server.HISTORY_PATH.with_name("mystamp.json"), {"기준일": "", "건": []})
    data["holidays"] = read_json(HERE / "holidays.json", {}).get("days", [])  # 손 목록(template.html)에 더할 평일 공휴일
    upload = Path(os.environ.get("STAMP_SITE") or HERE.parent / "우표안내_배포")  # GitHub에 올리는 폴더(아이콘·설정 파일은 거기 있다)
    if keep:  # 공개본을 못 읽으면 여기서 멈춘다. PC 자료가 올라가면 안 된다
        data = keep_public(data, (upload / "index.html").read_text(encoding="utf-8"))
    elif (upload / "index.html").is_file():
        data["offices"] = keep_offices(data["offices"], (upload / "index.html").read_text(encoding="utf-8"))
        data["mystamp"] = keep_mystamp(data["mystamp"], (upload / "index.html").read_text(encoding="utf-8"))
        data["holidays"] = keep_holidays(data["holidays"], (upload / "index.html").read_text(encoding="utf-8"))
    page = render(data)
    (HERE / "index.html").write_text(page, encoding="utf-8")
    if upload.is_dir():
        (upload / "index.html").write_text(page, encoding="utf-8")
    print("화면 ->", HERE / "index.html")


def test():
    page = '<script type="application/json" id="data">{"built":"서버","stamps":[2]}</script>'
    assert keep_public({"built": "PC", "stamps": [1], "새항목": 3}, page) == {"built": "서버", "stamps": [2], "새항목": 3}
    try:
        body_tables('class="seedbbsContentWrap"><table>' + '<tr><td colspan="50" rowspan="200">x</td></tr>' * 300)
        raise AssertionError("큰 표를 거부해야 한다")
    except ValueError:
        pass
    got = postmark_items({(0, 0): "명칭", (0, 1): "사용기간", (0, 2): "비고", (1, 0): "전시회", (1, 1): "2012.12.6. ~ 12.8.", (1, 2): "디자인: 폭포 디자이너: 김소정"})
    assert (got[0]["이름"], got[0]["디자이너"]) == ("전시회", "김소정")
    got = issue_items({(0, 0): "구 분", (0, 1): "내 용", (1, 0): "발 행 일", (1, 1): "2018. 8. 1.", (2, 0): "디자인 내용", (2, 1): "항아리"})
    assert [g["이름"] for g in got] == ["항아리"]
    got = issue_items({(0, 0): "명 칭 구 분", (0, 1): "일반우표(330)", (1, 0): "명 칭 구 분", (1, 1): "천공", (2, 0): "발 행 일", (2, 1): "2017.4.3."})
    assert [g["이름"] for g in got] == ["일반우표(330) (천공)"]
    assert issue_items({(0, 0): "명칭", (0, 1): "항공서간", (1, 0): "발행일", (1, 1): "2013.8.1."}) == []
    assert notice_number("우정사업본부 공고 제2026-71호(우표류 발행)") == "우정사업본부 공고 제2026-71호"
    assert notice_number("기념우표 발행", [("우정사업본부_공고_제2009-21호.hwp", "x")]) == "우정사업본부 공고 제2009-21호"
    event = lambda kind, name, day, **more: {"종류": kind, "이름": name, "날짜": day, "주소": "파주시 탄현면"} | more
    assert moved({"경기 파주시": ["통일동산", "가"]}, [event("개국", "파주통일동산", "2026-10-06"), event("폐국", "통일동산", "2026-10-06"),
                  event("명칭 변경", "가", "2026-10-07", 새이름="나"), event("폐국", "나", "2027-01-01")], "2026-08-31", "2026-12-11") == (
        {"경기 파주시": ["나", "파주통일동산"]}, {"경기 파주시": ["통일동산"]})
    head = 'class="seedbbsContentWrap">우정사업본부 고시 제 2008 - 5 호'
    assert notice_number("발행", [], head) == "우정사업본부 고시 제2008-5호" and notice_number("2004년도 발행계획") == ""
    assert "</script><b>" not in render({"stamps": [{"이름": "</script><b>"}]})
    def tc(r, c, text, cs=1, rs=1):
        return (f'<tc><subList><p><run><t>{text}</t></run></p></subList><cellAddr colAddr="{c}" rowAddr="{r}"/>'
                f'<cellSpan colSpan="{cs}" rowSpan="{rs}"/></tc>')
    def grid(*rows):
        return grid_of(ET.fromstring("<tbl>" + "".join(f"<tr>{''.join(r)}</tr>" for r in rows) + "</tbl>"))

    got = issue_items(grid([tc(0, 0, "구  분"), tc(0, 1, "가"), tc(0, 2, "나")],
                           [tc(1, 0, "발 행 일"), tc(1, 1, "2026. 12. 1.(화)", cs=2)],
                           [tc(2, 0, "액    면"), tc(2, 1, "500"), tc(2, 2, "600")]))
    assert [(g["이름"], g["날짜"], g["액면"]) for g in got] == [("가", date(2026, 12, 1), "500"), ("나", date(2026, 12, 1), "600")]
    got = issue_items(grid([tc(0, 0, "구 분"), tc(0, 1, "발행 내용"), tc(0, 2, "발행 내용")],
                           [tc(1, 0, "명 칭"), tc(1, 1, "일반우표 10원"), tc(1, 2, "일반우표 50원")],
                           [tc(2, 0, "발 행 일"), tc(2, 1, "2026. 11. 25.", cs=2)],
                           [tc(3, 0, "발 행 량"), tc(3, 1, "1,000장", cs=2)],
                           [tc(4, 0, "발 행 량"), tc(4, 1, "계속 발행", cs=2)]))
    assert [g["이름"] for g in got] == ["일반우표 10원", "일반우표 50원"] and got[0]["발행량"] == "1,000장 / 계속 발행"
    got = issue_items(grid([tc(0, 0, "명 칭"), tc(0, 1, "산"), tc(0, 2, "강")], [tc(1, 0, "발 행 일"), tc(1, 1, "2008. 10. 17.", cs=2)]))
    assert [g["이름"] for g in got] == ["산", "강"]
    got = issue_items(grid([tc(0, 0, "구 분"), tc(0, 1, "옛 건축", cs=2)], [tc(1, 0, "발 행 일"), tc(1, 1, "2023. 4. 14.", cs=2)],
                           [tc(2, 0, "우표번호"), tc(2, 1, "전지"), tc(2, 2, "3664")]))
    assert len(got) == 1 and got[0]["우표번호"] == "3664"
    got = postmark_items(grid([tc(0, 0, "구분"), tc(0, 1, "기념인 명칭 (디자인 설명)"), tc(0, 2, "사용기간")],
                              [tc(1, 0, "기념"), tc(1, 1, "양"), tc(1, 2, "2026.12.1. ~ 12.31.")]))
    assert (got[0]["이름"], got[0]["끝"]) == ("양", date(2026, 12, 31))
    assert parse_period("2026.12.1. ~ 2027.1.10.")[1] == date(2027, 1, 10) and parse_date("미정") is None
    for text, want in (("2020. 9.14. ∼ 9.30.", date(2020, 9, 30)), ("2026.6.11.∼", date.max), ("2023.8.4. ~ 5.", date(2023, 8, 5)),
                       ("2004.04.23-04.25 (3일간)", date(2004, 4, 25)), ("‘19. 5. 31. ~ 6. 2.", date(2019, 6, 2)),
                       ("2011. 12. 1. 2012. 1. 10. (41일간)", date(2012, 1, 10)), ("2026.12.1.~1.10.", date(2027, 1, 10)),
                       ("2009. 9 16.~ 9 20.(5일간)", date(2009, 9, 20)), ("2026.7.29.(수)", date(2026, 7, 29))):
        assert parse_period(text)[1] == want, (text, parse_period(text))
    got = postmark_items({(0, 0): "디자인 명칭", (0, 1): "사용일", (1, 0): "태극기", (1, 1): "2020. 8. 13. ∼ 8. 19."})
    assert [(p["시작"], p["끝"]) for p in got] == [(date(2020, 8, 13), date(2020, 8, 19))]
    got = postmark_items({(0, 0): "관광인 명칭", (0, 1): "개시일", (1, 0): "남간정사", (1, 1): "2025.12.1."})
    assert [(p["이름"], p["시작"], p["끝"], p["구분"]) for p in got] == [("남간정사", date(2025, 12, 1), date.max, "관광우편날짜도장")]
    assert "확인" not in got[0] and postmark_items({(0, 0): "명칭", (0, 1): "사용개시일", (1, 0): "향일암", (1, 1): "1998.10.30."})[0]["확인"]
    got = postmark_items({(0, 0): "명칭", (0, 1): "사용개시일", (0, 2): "사용국", (1, 0): "화홍문", (1, 1): "2005.8.1.", (1, 2): "수원", (2, 0): "", (2, 1): "2005.8.1.", (2, 2): ""})
    assert [g["사용관서"] for g in got] == ["수원"]  # 이름도 관서도 없는 줄은 도장이 아니다
    assert postmark_items({(0, 0): "디자인", (0, 1): "사용개시일", (0, 2): "사용국", (1, 0): "신풍루", (1, 1): "2015.8.10.", (1, 2): "수원"})[0]["이름"] == "신풍루"
    assert not postmark_items({(0, 0): "디자인명칭", (0, 1): "사용개시일", (0, 2): "중지사유", (1, 0): "가", (1, 1): "2005.8.1.", (1, 2): "휴관"})
    got = postmark_items({(0, 0): "관광인 명칭", (0, 1): "사용기간", (0, 2): "사용관서", (1, 0): "백련사", (1, 1): "2026.1.1.~", (1, 2): "강진",
                          (2, 0): "〃", (2, 1): "〃", (2, 2): "영암"})
    assert [(g["이름"], g["끝"], g["사용관서"]) for g in got] == [("백련사", date.max, "강진"), ("백련사", date.max, "영암")]
    assert got[0]["구분"] == "관광우편날짜도장"
    table = {(0, 0): "순번", (0, 1): "서울청", (0, 2): "경인청", (1, 0): "1", (1, 1): "서울중앙 (4)", (1, 2): "인천",
             (2, 0): "2", (2, 1): "광화문", (2, 2): "-", (3, 0): "계", (3, 1): "31", (3, 2): "42"}
    assert office_list([table], "서울중앙 등 3개 우체국") == {"서울청": ["서울중앙", "광화문"], "경인청": ["인천"]}
    assert office_list([table], "15개 우체국") == office_list([table], "광화문") == office_list([{(0, 0): "명칭"}], "3개 우체국") == {}
    html = ('class="seedbbsContentWrap"><table><tr><td><p>구 분</p></td><td colspan="2">웹툰</td></tr>'
            '<tr><td>발 행<br>일</td><td colspan="2">2017. 2. 10.</td></tr></table>')
    assert [(g["이름"], g["날짜"]) for t in body_tables(html) for g in issue_items(t)] == [("웹툰", date(2017, 2, 10))]
    got = issue_items(grid([tc(0, 0, "명 칭"), tc(0, 1, "연하우표", cs=2)], [tc(1, 0, "명 칭"), tc(1, 1, "전지"), tc(1, 2, "시트")],
                           [tc(2, 0, "발 행 일"), tc(2, 1, "2018. 12. 3.", cs=2)]))
    assert [g["이름"] for g in got] == ["연하우표 (전지)", "연하우표 (시트)"]
    assert issue_items(grid([tc(0, 0, "명 칭"), tc(0, 1, "행운카드")], [tc(1, 0, "발 행 일"), tc(1, 1, "2026. 12. 1.")],
                            [tc(2, 0, "판매가격"), tc(2, 1, "2,000원")])) == []
    assert issue_items(grid([tc(0, 0, "명 칭"), tc(0, 1, "우주 기념엽서")], [tc(1, 0, "발 행 일"), tc(1, 1, "2008. 4. 4.")])) == []
    mark = {"이름": "도장", "구분": "", "사용관서": "", "디자이너": "", "원문": "https://a"}
    new = {"이름": "새우표", "날짜": date(2026, 12, 1), "원문": "https://a", "액면": "500", "공고번호": "공고 제2026-1호"}
    got = live_data([new, new | {"이름": "옛우표", "날짜": date(2026, 10, 31)}],
                    [mark | {"시작": date(2026, 12, 1), "끝": date(2026, 12, 9)},
                     mark | {"이름": "남음", "시작": date(2026, 12, 9), "끝": date(2026, 12, 11)}], [], date(2026, 12, 10))
    assert [r["이름"] for r in got["recent"]] == ["새우표"] and [m["이름"] for m in got["marks"]] == ["남음"]
    assert got["since"] == "2026-11-01" and "공고 제2026-1호" in render(got) and "__DATA__" in render({"stamps": [{"이름": "__DATA__"}]})
    assert live_data([], [], [], date(2027, 1, 5))["since"] == "2026-12-01"
    assert tidy("신 재 용, 모지원") == "신재용, 모지원"
    had = render({"holidays": ["2026-12-31"]})
    assert keep_holidays([], had) == ["2026-12-31"] and keep_holidays(["2027-01-01"], had) == ["2027-01-01"] and keep_holidays([], render({})) == []
    before = render({"offices": {"lunch": {"가": [1], "나": [2]}}})
    assert keep_mystamp({"건": []}, render({"mystamp": {"기준일": "x", "건": [1, 2]}}))["건"] == [1, 2] and keep_mystamp({"건": [3]}, render({"mystamp": {"건": [1, 2]}}))["건"] == [3]
    assert keep_offices({"lunch": {}}, before)["lunch"] and keep_offices({"lunch": {"다": [3], "라": [4]}}, before)["lunch"].keys() == {"다", "라"}
    real = server.fetch, server.parse_notice
    server.fetch, server.parse_notice = lambda url: b"", lambda s: ("", [("a.pdf", "x")])
    try:
        assert read_items("issue", "1", issue_items) == ([], 1)  # 못 읽은 첨부는 알려야 한다
    finally:
        server.fetch, server.parse_notice = real
    calls = []
    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise server.Fail("x")
        return "ok"
    assert retry(flaky, wait=0) == "ok" and len(calls) == 3
    print("OK")


def main():
    issues, check1, failed1 = collect("issue", issue_items)
    postmarks, check2, failed2 = collect("postmark", postmark_items)
    if not issues or not postmarks:
        sys.exit("정리된 항목이 없습니다. 공고 형식이 바뀐 것 같아 기존 화면을 그대로 둡니다.")
    data = live_data(issues, postmarks, check1 + check2, date.today(), failed1 + failed2)
    LIVE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print(f"발행 {len(issues)}건, 날짜도장 {len(postmarks)}건, 직접 확인 {len(check1 + check2)}건, 읽기 실패 {len(failed1 + failed2)}건")
    write_page(strict=False)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    {"test": test, "page": write_page, "keep": lambda: write_page(keep=True)}.get("".join(sys.argv[1:]), main)()
