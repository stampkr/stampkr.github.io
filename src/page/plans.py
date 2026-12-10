"""우정사업본부 '연간 기념우표 발행계획' 공고(발행계획·발행일정·사전공고·변경·추가)를 읽어 plans.json(공고별)과
plan_years.json(연도별 지금 유효한 계획 + 공고 이력)을 만든다. 내 PC용.

실행: uv run --no-project --with mcp==2.3.0 --with olefile==0.47 python -B plans.py
시험: 같은 명령 끝에 test
"""
import difflib, json, re, sys

import build, collect, hwp5
from collect import server

# 항목 이름: 표 머리글(띄어쓰기 무시)
HEADS = {"번호": ("구분", "번호", "연번", "순번"), "발행일": ("발행일", "발행예정일"), "내역": ("발행내역", "선정내역", "명칭", "우표명칭"),
         "종수": ("종수",), "비고": ("비고", "변경사유", "기타")}


def tame(text):
    """빈 줄을 빼고 긴 줄은 자른다(정규식 지연 방지)."""
    return "\n".join(line[:500] for line in text[:200_000].splitlines() if line.strip())


def is_plan(title):
    t = build.label(title)
    # '사전예약판매'는 계획 공고가 아니고, 우표책 계획과 엽서만 다루는 계획은 뺀다
    if re.search("사전예약|우표책|우표첩|책.첩", t) or ("엽서" in t and "기념우표" not in t):
        return False
    # 2024-136호는 제목이 '2025년 기념우표 발행공고'이고 첨부가 발행계획이다
    return re.search(r"발행계획|발행일정|사전|기념우표추가발행|20\d\d년도?기념우표발행공고", t) is not None


def kind(title):
    return next((k for word, k in (("변경", "변경"), ("추가", "추가"), ("사전", "사전공고"))
                 if word in title), "발행계획")


def plan_rows(grid):
    """(항목 목록, 합계 줄에 적힌 건수 또는 None). 계획 표가 아니면 ([], None)."""
    rows = build.rows_of(grid)
    head = [build.label(h) for h in rows[0]] if rows else []
    if "우표명칭" in head and "변경사항" in head:
        return change_rows(rows), None
    cols = {key: next((head.index(n) for n in names if n in head), None) for key, names in HEADS.items()}
    if cols["내역"] is None:
        return [], None
    items, total = [], None
    for row in rows[1:]:
        if build.label(row[0]) in ("합계", "계"):
            m = re.search(r"(\d+)\s*건", " ".join(row[1:]))
            total = int(m[1]) if m else None
            continue
        item = {key: "" if col is None else row[col] for key, col in cols.items()}
        if item["내역"]:
            items.append(item)
    return items, total


def change_rows(rows):
    """'변경 전 / 변경 후' 표(머리글 두 줄). 발행일 변경이면 새 날짜를 발행일에, 옛 날짜를 비고에 적는다."""
    items = []
    for row in rows[2:]:
        name, what, before, after = row[:4]
        dated = build.label(what) == "발행일"
        items.append({"번호": "", "발행일": after if dated else "", "내역": name, "종수": "",
                      "비고": f"변경 전 {before}" if dated else f"{what}: {before} → {after}"})
    return items


def text_changes(text):
    """표 없이 본문에 '우표명칭 / 변경내역 (기존) → (변경 후)'로 적은 일정 변경."""
    text = tame(text)
    found = re.findall(r"우표명칭\s*:\s*([^\n]+)\n[^\n]*변경내역\s*:\s*\(기존\)\s*([^\n]+?)\s*→\s*\(변경\s*후\)\s*([^\n]+)", text)
    rows = [["우표명칭", "변경사항", "변경내역", "변경내역"], ["", "", "변경 전", "변경 후"]]
    rows += [[name.strip(), "발행일", before, after.strip()] for name, before, after in found]
    return [{(r, c): v for r, row in enumerate(rows) for c, v in enumerate(row)}] if found else []


def by_year(title, text, tables):
    """([(연도, 항목, 합계 건수)], 사유). 연도는 본문 소제목, 제목, 발행일 칸 순으로 본다."""
    text = tame(text)
    found = [(items, total) for items, total in map(plan_rows, tables) if items]
    years = re.findall(r"^\s*\d\s*\.\s*(20\d\d)\s*년[^\n]*발행\s*계획", text, re.M) or re.findall(r"(20\d\d)\s*년", title)
    if not years:
        # '2022.4.14.' 또는 '’18. 10. 2.' 꼴
        years = sorted({"20" + y for items, _ in found for i in items for y in re.findall(r"(?:20|['‘’])(\d\d)\s*[.년]", i["발행일"])})
    years = [int(y) for y in dict.fromkeys(years)]
    if not found:
        return [(y, [], None) for y in years or [""]], "계획 표를 찾지 못함"
    if len(years) == 1:  # 표가 쪽마다 나뉘어 있으면 잇는다. 번호가 다시 1이면 다른 목록(기념엽서)이라 뺀다
        found = found[:1] + [(items, total) for items, total in found[1:] if items[0]["번호"] != "1"]
        totals = [t for _, t in found if t is not None]
        return [(years[0], [i for items, _ in found for i in items], totals[-1] if totals else None)], ""
    if len(years) == len(found):
        return [(y, items, total) for y, (items, total) in zip(years, found)], ""
    return [(y, [], None) for y in years or [""]], f"연도 {len(years)}개와 표 {len(found)}개를 짝지을 수 없음"


def read_plan(title, files, page):
    """hwpx가 있으면 hwpx, 없으면 hwp를 읽고, 첨부에 표가 없으면 본문 표를 본다."""
    text, tables, reason = "", [], ""
    for suffix in (".hwpx", ".hwp"):
        for name, link in [f for f in files if f[0].lower().endswith(suffix)][:server.MAX_ATTACHMENTS]:
            data = collect.get(link)
            if data.startswith(b"HWP Document File"):
                reason = "옛 hwp 3.0"
            elif data.startswith(b"PK"):
                tables += build.read_tables(data)
                text += server.hwpx_text(data) + "\n"
            else:
                grids, outside = hwp5.read_hwp(data)
                tables += grids
                text += "\n".join(outside) + "\n"
        if any(plan_rows(g)[0] for g in tables):
            break
    if not any(plan_rows(g)[0] for g in tables):
        tables = build.body_tables(page)
        if not any(plan_rows(g)[0] for g in tables):
            tables = text_changes(text)
    if files and not any(name.lower().endswith((".hwp", ".hwpx")) for name, _ in files):
        reason = "hwp·hwpx 첨부가 없음(PDF 등)"
    parts, why = by_year(title, text, tables)
    return parts, why and (reason or why)


FULL = 10  # shortcut: 항목 10개 이상이면 전체 목록으로 본다(실제 전체 16~26개, 일부 1~3개). 전체 목록이 10개 미만이면 고칠 것
SINCE = "2017-12-01"  # 가장 오래된 계획 공고(2018년분) 이후만 변경·취소를 찾는다


def op(name, new="", date="", old="", cancel=False):
    return {"내역": name.strip(), "새내역": new.strip(), "발행일": date.strip(), "이전": old.strip(), "취소": cancel}


def change_ops(text, tables):
    """계획 공고든 발행 공고든 적힌 발행일 변경·명칭 변경·발행 취소."""
    text = tame(text)
    ops = []
    for grid in tables:
        rows = build.rows_of(grid)
        if len(rows) < 2:
            continue
        head, sub = ([build.label(v) for v in row] for row in rows[:2])
        if head == ["변경전", "변경전", "변경후", "변경후"] and sub == ["명칭", "발행일"] * 2:
            ops += [op(a, "" if build.label(c) == "상동" else c, d, b) for a, b, c, d in (r[:4] for r in rows[2:])]
            continue
        if head[:3] == ["우표명칭", "발행일", "발행일"] and sub[1:3] == ["기존", "변경"]:
            ops += [op(r[0], date=r[2], old=r[1]) for r in rows[2:]]
            continue
        for top, line in enumerate((head, sub)):
            before = next((i for i, v in enumerate(line) if v in ("변경전", "기존")), None)
            after = next((i for i, v in enumerate(line) if v in ("변경후", "변경")), None)
            if before is not None and after is not None:
                break
        else:
            continue
        one = {}  # 우표 하나를 '명칭 / 발행일' 줄로 적은 표
        for row in rows[top + 1:]:
            first, whats = build.label(row[0]), [build.label(v) for v in row[1:before]]
            if first in ("명칭", "우표명칭", "발행일"):
                one[first[-2:]] = (row[before], row[after])
            elif "발행일" in whats:
                ops.append(op(row[0], date=row[after], old=row[before]))
            elif "명칭" in whats or "우표명칭" in whats:
                ops.append(op(row[0], new=row[after]))
        names = one.get("명칭")
        if names:
            old, date = one.get("행일", ("", ""))
            if build.label(names[0]) != build.label(names[1]) or date:
                ops.append(op(names[0], names[1], date, old))
    # 표 없이 글로만 적은 것
    for name, old in re.findall(r"취소\s*우표명\s*:\s*(.+?)\s*(?:\(\s*발행\s*예정일[\s:]*(.*))?$", text, re.M):
        ops.append(op(name, old=old, cancel=True))
    for name, old in re.findall(r"([^\nㅇ]+?)\s*\(\s*([’'‘]\d\d[^)]*?)\s*계획\s*\)\s*우표\s*발행\s*계획을\s*취소", text):
        ops.append(op(name, old=old, cancel=True))
    ops += [op(a, b) for a, b in re.findall(r"명칭\s*변경\s*:\s*\(당초\)\s*(.+?)\s*→\s*\(변경\)\s*(.+)", text)]
    for name, old, new in re.findall(r"\*\s*(.+?)\s*기념우표\s*발행일은\s*당초\s*([\d.]+(?:\(.\))?)\s*에서\s*([\d.]+(?:\(.\))?)\s*로\s*변경", text):
        ops.append(op(name, date=new, old=old))
    ops += [op(name, date=new, old=old) for name, old, new in
            re.findall(r"우표명칭\s*:\s*([^\n]+)\n[^\n]*변경내역\s*:\s*\(기존\)\s*([^\n]+?)\s*→\s*\(변경\s*후\)\s*([^\n]+)", text)]
    return list({tuple(o.values()): o for o in ops}.values())


def added_rows(tables):
    """발행 공고에 섞인 '명칭 / 발행 예정일' 추가 표."""
    out = []
    for grid in tables:
        rows = build.rows_of(grid)
        if rows and [build.label(v) for v in rows[0]] == ["명칭", "발행예정일"]:
            out += plan_rows(grid)[0]
    return out


def when(text, year):
    """발행일 글에서만 (날짜, 월)을 만든다. 모르면 ('', None)."""
    rest = re.sub(r"(?:20\d\d|['‘’]\d\d)\s*[.년]", "", text)
    if re.search("[~∼～]", rest):  # '3 ~ 4월중' 같은 기간은 한 달로 정하지 않는다
        return "", None
    m = re.search(r"(\d{1,2})\s*\.\s*(\d{1,2})", rest)
    if m:
        day = build.parse_date(m[0], year)
        return (day.isoformat(), day.month) if day else ("", None)
    m = re.search(r"(\d{1,2})\s*월", rest)
    return "", int(m[1]) if m and 1 <= int(m[1]) <= 12 else None


def key(name):
    return re.sub(r"[\s·․,.:\-–'‘’\"「」『』()]", "", name).lower()


def base(name):
    return key(re.sub(r"\([^)]*\)", "", name))


def find(items, name, year, old=""):
    """같은 우표 하나. 이름이 같거나, 괄호를 뺀 이름이 같거나, 예전 발행일과 이름 앞부분이 같을 때만."""
    for same in (key, base):
        hits = [i for i in items if same(i["내역"]) == same(name)]
        if len(hits) == 1:
            return hits[0]
    day = when(old, year)[0]
    hits = [i for i in items if day and i["날짜"] == day and i["내역"][:4] == name[:4]]
    return hits[0] if len(hits) == 1 else None


def similar(a, b):
    a, b = key(a), key(b)
    return a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.6


def entry(item, year):
    date, month = when(item["발행일"], year)
    return {"발행일": item["발행일"], "날짜": date, "월": month, "내역": item["내역"],
            "종수": item["종수"], "비고": item["비고"], "표시": []}


def mark_full(items, first):
    """첫 확정 전체 목록과 견줘 '추가'·'일정 변경'을 붙인다."""
    left = list(first)
    pairs = {}
    for test in (lambda a, b: key(a["내역"]) == key(b["내역"]),
                 lambda a, b: a["날짜"] and a["날짜"] == b["날짜"] and similar(a["내역"], b["내역"]),
                 lambda a, b: similar(a["내역"], b["내역"]),
                 # 이름이 통째로 바뀐 것(K-POP → 블랙핑크): 같은 달, 같은 종수
                 lambda a, b: a["월"] and (a["월"], a["종수"]) == (b["월"], b["종수"])):
        for n, item in enumerate(items):
            hit = None if n in pairs else next((o for o in left if test(item, o)), None)
            if hit:
                pairs[n] = hit
                left.remove(hit)
    for n, item in enumerate(items):
        old = pairs.get(n)
        if old is None:
            item["표시"] = ["추가"]
        else:
            item["표시"] = list(old["표시"])
            if not similar(item["내역"], old["내역"]) and not item["비고"]:
                item["비고"] = f"변경 전 명칭 {old['내역']}"
            if (item["날짜"], item["월"]) != (old["날짜"], old["월"]):
                item["표시"].append("일정 변경")


def merge_year(year, notices):
    """notices: 공고일 순. 각각 {"종류", "공고일", "공고번호", "원문", "목록": 전체 목록, "추가": [], "변경": []}.
    반환: (연도 카드, 적용하지 못한 것)."""
    confirmed = any(n["종류"] != "사전공고" for n in notices)
    fixed = any(n["목록"] and n["종류"] != "사전공고" for n in notices)
    items, first, history, missed, latest = [], [], [], [], ""
    for n in notices:
        advance = n["종류"] == "사전공고"
        applied = bool(n["목록"])
        if n["목록"] and not (advance and fixed):
            items = [entry(i, year) for i in n["목록"]]
            if not advance:
                if first:
                    mark_full(items, first)
                else:
                    first = [i | {"표시": []} for i in items]
        for add in n["추가"]:
            new = entry(add, year)
            hit = find(items, new["내역"], year)
            applied = True
            if hit is None:
                new["표시"] = ["추가"]
                items.append(new)
            elif new["발행일"] and (new["날짜"], new["월"]) != (hit["날짜"], hit["월"]):
                hit.update({k: new[k] for k in ("발행일", "날짜", "월")})
                hit["표시"] = list(dict.fromkeys(hit["표시"] + ["일정 변경"]))
        done = 0
        for change in n["변경"]:
            hit = find(items, change["내역"], year, change["이전"])
            if hit is None:
                missed.append(f"{n['공고일']} {change['내역']}")
                continue
            done += 1
            if change["취소"]:
                items.remove(hit)
                continue
            if change["새내역"] and key(change["새내역"]) != key(hit["내역"]):
                hit["비고"] = f"변경 전 명칭 {hit['내역']}"
                hit["내역"] = change["새내역"]
            date, month = when(change["발행일"], year)
            if month and (date, month) != (hit["날짜"], hit["월"]):
                hit["비고"] = f"변경 전 {hit['발행일']}"
                hit.update({"발행일": change["발행일"], "날짜": date, "월": month})
                hit["표시"] = list(dict.fromkeys(hit["표시"] + ["일정 변경"]))
        # 목록을 못 읽은 해는 공고만 남긴다
        if applied or done or n["계획"] or (n["변경"] and not items):
            latest = n["공고일"] if applied or done else latest
            history.append({k: n[k] for k in ("종류", "공고일", "공고번호", "원문")}
                           | {"건수": len(n["목록"]) or len(n["추가"]) + (done or len(n["변경"]))})
    items.sort(key=lambda i: (i["월"] or 13, i["날짜"] or "9999"))
    return {"연도": year, "상태": "확정" if confirmed else "사전", "최종반영": latest or notices[-1]["공고일"],
            "항목": items, "이력": history[::-1]}, missed


def read_text(files):
    """(글, 표). hwpx가 있으면 hwpx, 없으면 hwp."""
    for suffix in (".hwpx", ".hwp"):
        for name, link in files:
            if name.lower().endswith(suffix):
                data = collect.get(link)
                if data.startswith(b"PK"):
                    return server.hwpx_text(data), build.read_tables(data)
                if not data.startswith(b"HWP Document File"):
                    tables, outside = hwp5.read_hwp(data)
                    return "\n".join(outside), tables
    return "", []


# 계획 이름과 발행 이름이 크게 달라 자동으로 못 맞추는 것(연도, 계획 이름 일부) → 발행 이름 일부
ISSUED = {(2025, "APEC정상회의"): "(APEC)정상회의", (2018, "남북공동회담"): "남북정상회담", (2018, "정약용의해"): "정약용해배",
          (2018, "영광의메달리스트"): "영광의메달리스트", (2018, "역경을이겨낸영웅들"): "도전과승리의영웅들"}


def confirm(cards, stamps):
    """날짜 없는 계획 항목이 발행공고에 이미 나왔으면 발행일을 표시한다. 계획의 값은 바꾸지 않는다."""
    names = [(r["발행일"], collect.build.label(re.sub(r"\([^)]*\)$|나만의\s*우표", "", re.sub(r"\([^)]*\)$", "", r["이름"]))))
             for r in stamps if r["발행일"] and r.get("정리") == "표"]
    for card in cards:
        for item in card["항목"]:
            wanted = collect.build.label(item["내역"])
            wanted = next((v for (year, part), v in ISSUED.items() if year == card["연도"] and part in wanted), wanted)
            days = [d for d, n in names if d[:4] == str(card["연도"]) and len(n) >= 3 and (n in wanted or wanted in n)]
            if days and not item["날짜"]:
                item["표시"].append(f"{int(days[0][5:7])}.{int(days[0][8:])}. 발행")


def main():
    plans, years = [], {}
    for no, posted, title in reversed(list(collect.all_notices())):
        planned = is_plan(title)
        if not planned and posted < SINCE:
            continue
        url = server.view_url("issue", no)
        number = build.notice_number(title)
        text, tables, files = "", [], []
        try:
            page = collect.get(url).decode("utf-8", "replace")
            _, files = server.parse_notice(page)
            number = build.notice_number(title, files, page)
            text, tables = read_text(files)
            tables = tables or build.body_tables(page)
            parts, reason = read_plan(title, files, page) if planned else ([], "")
        except Exception as e:  # 한 공고가 실패해도 나머지는 만든다
            parts, reason = [("", [], None)] if planned else [], f"읽기 실패: {e}"[:120]
        if reason:
            print(f"못 읽음: {posted} {title} - {reason}")
        notice = {"공고일": posted, "공고번호": number, "원문": url, "계획": planned}
        changes = change_ops(text, tables)
        for year, items, total in parts:
            print(f"{posted} {year}년 {kind(title)} {len(items)}건 {number}")
            if total is not None and total != len(items):
                print(f"  확인 필요: 원문 합계 {total}건, 읽은 항목 {len(items)}건")
            plans.append({"연도": year, "제목": title, "종류": kind(title), "공고일": posted,
                          "공고번호": number, "원문": url, "항목": items})
            if year:
                full = len(items) >= FULL
                years.setdefault(year, []).append(notice | {
                    "종류": kind(title), "목록": items if full else [],
                    "추가": [] if full or changes else items, "변경": [] if full else changes})
        if planned:
            continue
        # 발행 공고에 섞인 추가·변경·취소
        grouped = {}
        for item in added_rows(tables):
            m = re.search(r"20\d\d", item["발행일"])
            if m:
                grouped.setdefault(int(m[0]), ([], []))[0].append(item)
            else:  # 연도를 추측하지 않는다
                print(f"확인 필요(연도 없는 추가라 적용 안 함): {posted} {item['내역']}")
        for change in changes:
            m = re.search(r"(?:20|['‘’])(\d\d)\s*[.년]", change["이전"] + " " + change["발행일"])
            grouped.setdefault(2000 + int(m[1]) if m else int(posted[:4]), ([], []))[1].append(change)
        for year, (adds, edits) in grouped.items():
            words = [w for w, on in (("추가", adds), ("변경", any(not c["취소"] for c in edits)),
                                     ("취소", any(c["취소"] for c in edits))) if on]
            years.setdefault(year, []).append(notice | {"종류": "·".join(words), "목록": [], "추가": adds, "변경": edits})
    if not any(p["항목"] for p in plans):
        sys.exit("읽은 항목이 없습니다. 기존 파일은 그대로 둡니다.")
    cards = []
    for year in sorted(years, reverse=True):
        if not any(n["계획"] for n in years[year]):  # 계획 공고가 없는 해는 카드를 만들지 않는다
            continue
        card, missed = merge_year(year, years[year])
        cards.append(card)
        print(f"{year}년 {card['상태']} {len(card['항목'])}건, 이력 {len(card['이력'])}건")
        for line in missed:
            print(f"  확인 필요(목록에 없는 우표라 적용 안 함): {line}")
    plans.sort(key=lambda p: p["공고일"], reverse=True)
    collect.DATA.mkdir(parents=True, exist_ok=True)
    confirm(cards, json.loads((collect.DATA / "history.json").read_text(encoding="utf-8")))
    for name, data in (("plans.json", plans), ("plan_years.json", cards)):
        temp = collect.DATA / "plans.tmp"
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(collect.DATA / name)
    print(f"공고 {len({p['원문'] for p in plans})}건, 객체 {len(plans)}개, 연도 {len(cards)}개 저장")


def test_merge():
    row = lambda name, day="", note="": {"발행일": day, "내역": name, "종수": "", "비고": note}
    full = [row(f"우표{n}호", f"{n}.1.") for n in range(1, 11)]
    note = lambda kind, posted, items=(), adds=(), edits=(), planned=True: {
        "종류": kind, "공고일": posted, "공고번호": posted, "원문": "", "계획": planned,
        "목록": list(items), "추가": list(adds), "변경": list(edits)}
    card, missed = merge_year(2026, [
        note("사전공고", "2025-07-01", full), note("발행계획", "2025-12-01", full),
        note("추가", "2026-02-01", adds=[row("페이커", "2026년 12월")]),
        note("사전공고", "2026-03-01", adds=[row("새우표")]),
        note("변경", "2026-04-01", edits=[op("우표2호", date="2.9."), op("우표3호", cancel=True), op("없는것", cancel=True)], planned=False)])
    got = {i["내역"]: i for i in card["항목"]}
    assert card["상태"] == "확정" and len(got) == 11 and "우표3호" not in got and card["최종반영"] == "2026-04-01"
    assert got["우표2호"]["날짜"] == "2026-02-09" and got["우표2호"]["표시"] == ["일정 변경"] and got["우표2호"]["비고"] == "변경 전 2.1."
    assert (got["페이커"]["날짜"], got["페이커"]["월"], got["페이커"]["표시"]) == ("", 12, ["추가"])
    assert got["새우표"]["월"] is None and card["항목"][-1]["내역"] == "새우표"
    assert missed == ["2026-04-01 없는것"] and card["이력"][0]["건수"] == 2 and len(card["이력"]) == 5
    # 뒤의 일부 사전공고는 전체 사전공고를 덮어쓰지 않는다
    card, _ = merge_year(2027, [note("사전공고", "2026-07-01", full), note("사전공고", "2026-08-01", adds=[row("덤")])])
    assert card["상태"] == "사전" and len(card["항목"]) == 11
    # 뒤의 전체 목록은 대체하고, 이름이 조금 다른 같은 우표는 '추가'로 보지 않는다
    later = [row("한국의 단청", "10.1.")] + full[:9]
    card, _ = merge_year(2026, [note("발행계획", "2025-12-01", [row("단청", "10.1.")] + full[:9]), note("변경", "2026-01-01", later)])
    assert len(card["항목"]) == 10 and not any(i["표시"] for i in card["항목"])
    assert merge_year(2020, [note("변경", "2020-02-12")])[0]["항목"] == []
    assert when("'18. 10. 2.(화).", 2018) == ("2018-10-02", 10) and when("2018. 4월말", 2018) == ("", 4)
    assert when("6월(예정)", 2026) == ("", 6) and when("", 2027) == ("", None)
    assert when("2018.3 ~ 4월중", 2018) == ("", None)

    grid = lambda *rows: {(r, c): v for r, row in enumerate(rows) for c, v in enumerate(row)}
    moved = grid(["변경 전", "변경 전", "변경 후", "변경 후"], ["명칭", "발행일", "명칭", "발행일"], ["가", "8.9.", "상동", "8.14."])
    assert change_ops("", [moved]) == [op("가", date="8.14.", old="8.9.")]
    one = grid(["구 분", "기 존", "변 경"], ["명 칭", "나", "다"], ["발 행 일", "5. 3.", "5. 30."])
    assert change_ops("", [one]) == [op("나", "다", "5. 30.", "5. 3.")]
    single = grid(["기념우표 명", "변경사항", "변경 전", "변경 후"], ["라", "발행일", "5.4.", "5.17."], ["마", "발행량", "1", "2"])
    assert change_ops("", [single]) == [op("라", date="5.17.", old="5.4.")]
    text = "ㅇ 취소우표명 : 바(발행예정일 2023.12.29.(금))\nㅇ 사(’19.8.01. 계획) 우표 발행계획을 취소함\n* 아 기념우표 발행일은 당초 3.08.(금)에서 3.15.(금)로 변경"
    assert [(o["내역"], o["취소"]) for o in change_ops(text, [])] == [("바", True), ("사", True), ("아", False)]
    assert is_plan("2025년 기념우표 발행공고") and not is_plan("2025년 우체국 연하카드 및 연하엽서 발행 공고")


def test():
    cards = [{"연도": 2026, "항목": [{"내역": "e스포츠선수 페이커", "날짜": "", "표시": []}]}]
    confirm(cards, [{"이름": "페이커 나만의우표(전지)", "발행일": "2026-10-23", "정리": "표"}])
    assert cards[0]["항목"][0]["표시"] == ["10.23. 발행"]
    cards = [{"연도": 2025, "항목": [{"내역": "2025년 APEC 정상회의 기념", "날짜": "", "표시": []}]}]
    confirm(cards, [{"이름": "2025 아시아·태평양 경제협력체(APEC) 정상회의", "발행일": "2025-10-31", "정리": "표"}])
    assert cards[0]["항목"][0]["표시"] == ["10.31. 발행"]
    assert is_plan("2027년 기념우표 발행대상 사전 공고") and is_plan("2026년도 기념우표 발행계획 변경 공고")
    assert not is_plan("기념우표 사전예약판매 온라인서비스 시행") and not is_plan("2005년도 기념엽서 발행계획")
    assert not is_plan("2004년도 우표책.첩 발행계획")
    assert [kind(t) for t in ("발행계획 변경 공고", "발행계획 추가 공고", "발행계획 사전 공고", "발행계획")] == ["변경", "추가", "사전공고", "발행계획"]

    grid = lambda *rows: {(r, c): v for r, row in enumerate(rows) for c, v in enumerate(row)}
    a = grid(["구 분", "발 행 내 역"], ["1", "가"], ["합 계", "1 건"])
    b = grid(["구분", "발행일", "발행내역", "종수", "변경사유"], ["1", "1.28.(수)", "나", "4", "일정"])
    assert plan_rows(a) == ([{"번호": "1", "발행일": "", "내역": "가", "종수": "", "비고": ""}], 1)
    assert plan_rows(b)[0] == [{"번호": "1", "발행일": "1.28.(수)", "내역": "나", "종수": "4", "비고": "일정"}]
    assert plan_rows(grid(["붙임", "", "계획(안)"])) == ([], None)

    text = "1. 2025년 기념우표 추가 발행계획(안)\n2. 2026년 기념우표 발행계획(안)"
    parts, why = by_year("2025년 및 2026년", text, [a, b])
    assert [(y, i[0]["내역"]) for y, i, _ in parts] == [(2025, "가"), (2026, "나")] and not why
    parts, why = by_year("2025년 및 2026년", text, [a])
    assert why and all(not i for _, i, _ in parts)
    c = grid(["명칭", "발행 예정일"], ["다", "2018. 4월말"], ["라", "‘’"])
    assert by_year("기념우표 발행 사전공고", "", [c])[0][0][0] == 2018
    assert by_year("기념우표 발행 사전공고", "", []) == ([("", [], None)], "계획 표를 찾지 못함")
    assert is_plan("2018년도 기념우표․엽서 발행일정 공고") and is_plan("제2026-44호(기념우표 추가 발행)")
    assert not is_plan("2004년도 기념엽서 발행계획") and kind("기념우표 추가 발행") == "추가" and kind("발행일정 공고") == "발행계획"
    d = grid(["우표명칭", "변경사항", "변경내역", "변경내역"], ["우표명칭", "변경사항", "변경 전", "변경 후"],
             ["마", "발행일", "2022.3.30.", "2022.4.14."])
    assert by_year("발행일정 변경공고", "", [d])[0] == [(2022, [{"번호": "", "발행일": "2022.4.14.", "내역": "마", "종수": "", "비고": "변경 전 2022.3.30."}], None)]
    body = "ㅇ 우표명칭 : 바\nㅇ 변경내역 : (기존) '18. 11. 13. → (변경 후) '18. 10. 2."
    assert by_year("변경 공고", body, text_changes(body))[0][0][:2] == (2018, [{"번호": "", "발행일": "'18. 10. 2.", "내역": "바", "종수": "", "비고": "변경 전 '18. 11. 13."}])
    assert len(by_year("2022년", "", [b, b])[0][0][1]) == 1  # 번호가 1부터 다시 시작하는 엽서 표는 뺀다
    test_merge()
    print("OK")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    test() if sys.argv[1:] == ["test"] else main()
