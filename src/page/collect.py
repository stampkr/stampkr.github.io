"""우표발행공고 전체를 읽어 과거 발행 목록(history.json·history.csv)을 만든다. 내 PC용.

실행: uv run --no-project --with mcp==2.3.0 --with olefile==0.47 python collect.py
받은 파일은 PC에 저장해 두고, 최근 60일 공고만 다시 받는다(접속에 실패하면 저장본을 쓴다).
환경변수 KR_OFFLINE=1이면 접속하지 않고 저장해 둔 목록·공고만 쓴다(개발 반복용).
"""
import csv, hashlib, json, os, re, sys
from datetime import date, timedelta
from pathlib import Path

import build, hwp5
from build import record, server, tidy

DATA = Path(__file__).resolve().parent.parent / "kr-stamp-mcp" / "data"
CACHE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "kr-stamp-cache"
FIELDS = ["이름", "발행일", "종수", "액면", "발행량", "디자인", "디자이너", "원화작가", "우표번호", "공고번호", "공고일", "원문", "정리", "변경공고", "변경원문"]
CHANGE = re.compile(r"변경(전|후|내용|사항|공고|발행|안)|정정|당초")


RECENT = set()  # 이번 실행에서 다시 받을 주소(최근 60일 공고와 그 첨부)


def get(url):
    """받은 적 있는 공고·첨부는 다시 요청하지 않는다. 최근 공고는 원문이 고쳐질 수 있어 다시 받는다."""
    path = CACHE / hashlib.sha256(url.encode()).hexdigest()
    stale = url in RECENT and not offline()
    if path.exists() and not stale:
        return path.read_bytes()
    if offline():
        raise server.Fail(f"저장본이 없습니다(KR_OFFLINE): {url}")
    try:
        data = build.retry(lambda: server.fetch(url))
    except server.Fail:
        if not path.exists():
            raise
        print(f"다시 받지 못해 저장본을 씁니다: {url}")
        return path.read_bytes()
    if stale:
        RECENT.discard(url)
        if "/bbsDataView/" in url:
            try:
                RECENT.update(link for _, link in server.parse_notice(data.decode("utf-8", "replace"))[1])
            except server.Fail:
                pass
    CACHE.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_bytes(data)
    temp.replace(path)
    return data


def offline():
    return os.environ.get("KR_OFFLINE") == "1"


def all_notices(kind="issue"):
    """게시판의 (번호, 공고일, 제목) 전체. 앞쪽부터 읽다가 한 쪽이 모두 아는 번호면 나머지는 저장해 둔 목록을 쓴다.
    지워진 공고를 걸러 내려고 30일마다 전체를 다시 읽는다."""
    path = CACHE / f"list-{kind}.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        full, old = saved["full"], [tuple(r) for r in saved["rows"]]
    except (OSError, ValueError, KeyError, TypeError):
        full, old = "", []
    if offline():
        if not old:
            raise server.Fail("저장해 둔 공고 목록이 없습니다. KR_OFFLINE 없이 한 번 실행하세요.")
        yield from old
        return
    before = len(old)
    if full < (date.today() - timedelta(days=30)).isoformat():
        full, old = date.today().isoformat(), []
    known = {r[0] for r in old}
    seen, rows, page = set(), [], 1
    while True:
        found = build.retry(lambda: server.list_notices(kind, "", page))
        new = [r for r in found if r[0] not in seen]
        if not new:  # 마지막 쪽을 넘으면 같은 글이 반복된다
            break
        seen.update(r[0] for r in new)
        rows += new
        if all(r[0] in known for r in found):
            rows += [r for r in old if r[0] not in seen]
            break
        page += 1
    if len(rows) < before * 0.95:  # 중간 쪽이 잘못 오면 목록이 일찍 끝난다. 저장하지 않고 멈춘다
        raise server.Fail(f"공고 목록이 일부만 읽혔습니다({len(rows)}/{before})")
    CACHE.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({"full": full, "rows": rows}, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)
    since = (date.today() - timedelta(days=60)).isoformat()
    RECENT.update(server.view_url(kind, no) for no, posted, _ in rows if posted >= since)
    yield from rows


def parse_notice_files(files, parse=build.issue_items):
    """(우표 목록, 사유). hwpx가 있으면 hwpx, 없으면 hwp를 읽는다."""
    reasons = []
    for suffix in (".hwpx", ".hwp"):  # 앞 형식에서 못 찾으면 다음 형식도 본다
        links = [u for n, u in files if n.lower().endswith(suffix)][:server.MAX_ATTACHMENTS]
        if not links:
            continue
        items = []
        for link in links:
            data = get(link)
            if data.startswith(b"HWP Document File"):
                reasons.append("옛 hwp 3.0")
                continue
            tables = build.read_tables(data) if data.startswith(b"PK") else hwp5.read_hwp(data)[0]
            for grid in tables:
                items += parse(grid)
        if items:
            return items, ""
        reasons.append("" if reasons else "발행일이 있는 표 없음")
    return [], next((r for r in reasons if r), "읽을 수 있는 첨부 없음")


def notice_text(files):
    """첫 번째로 읽히는 첨부의 글(띄어쓰기 없음)."""
    for suffix in (".hwpx", ".hwp"):
        for name, link in files:
            if name.lower().endswith(suffix):
                data = get(link)
                if data.startswith(b"PK"):
                    return build.label(server.hwpx_text(data))
                if not data.startswith(b"HWP Document File"):
                    tables, outside = hwp5.read_hwp(data)
                    return build.label(" ".join(outside) + " ".join(v for g in tables for v in g.values()))
    return ""


def mark_changes(records, changes):
    """뒤의 변경 공고에 이름이 나온 우표에 표시한다. 값은 바꾸지 않고 원문을 보게 한다.
    changes: (원문, 공고일, 공고번호, 띄어쓰기 없는 글), 최신순."""
    for url, posted, number, text in changes:
        day = date.fromisoformat(posted)
        since, until = (day - timedelta(days=60)).isoformat(), (day + timedelta(days=365)).isoformat()
        for r in records:
            name = build.label(re.sub(r"\([^)]*\)$", "", r["이름"]))
            if (r.get("정리") == "표" and r.get("원문") != url and r["공고일"] <= posted and since <= r["발행일"] <= until
                    and len(name) > 3 and name in text and not r.get("변경원문")):
                r["변경공고"], r["변경원문"] = number or f"{posted} 공고", url


def hollow(r):
    """표의 빈 줄이나 '전지 / 시트' 같은 머리글 줄이 우표로 읽힌 것."""
    number = r.get("우표번호", "")
    if r.get("정리") != "표":
        return False
    if number and not any(c.isdigit() for c in number):
        return True
    return not r.get("디자인") and not any(c.isdigit() for c in r.get("액면", "") + number)


def unique(records):
    """같은 이름·발행일·디자인은 앞의 것만 남긴다."""
    out = {}
    for r in records:
        key = [build.label(r["이름"]), r["발행일"]]
        key += [build.label(r.get(k, "")) for k in ("디자인", "액면", "디자이너", "원화작가", "우표번호")]
        key.append("" if r["발행일"] else r.get("원문", ""))  # 제목만 남긴 공고는 제목이 같아도 따로 둔다
        out.setdefault(tuple(key), r)
    return list(out.values())


def merge(records):
    """같은 우표(이름·발행일)를 뒤에 다시 알린 공고가 있으면 최신 공고 것을 남긴다(입력은 최신순)."""
    groups = {}
    for r in unique(records):
        notice = r.get("원문") if r["발행일"] else None  # 제목만 남긴 것은 묶지 않는다
        groups.setdefault((build.label(r["이름"]), r["발행일"]), {}).setdefault(notice, []).append(r)
    out = []
    for notices in groups.values():
        newest, *older = notices.values()
        out += newest
        seen = {(build.label(r.get("디자인", "")), r.get("액면", "")) for r in newest}
        for rows in older:  # 뒤 공고가 일부만 고쳤으면 빠진 것은 앞 공고에서 남긴다
            if len(rows) > len(newest):
                out += [r for r in rows if (build.label(r.get("디자인", "")), r.get("액면", "")) not in seen]
    notices = {}  # 원문 → (발행연도들, 우표번호, 이름 앞 두 글자, 공고일)
    for r in out:
        if r["발행일"] and r.get("원문"):
            years, nums, names, _ = notices.setdefault(r["원문"], (set(), set(), set(), r.get("공고일", "")))
            years.add(r["발행일"][:4])
            nums.update(numbers(r))
            names.add(build.label(r["이름"])[:2])
    # 더 새 공고가 같은 우표번호를 모두 다시 알리고 이름도 겹치면 앞 공고는 재공고 전의 것이다.
    # 번호만 겹치는 다른 우표(원문의 번호 오기)는 남긴다.
    old = {url for url, (years, nums, names, posted) in notices.items() if nums and any(
        later > posted and years == y and nums <= n and names & m for y, n, m, later in notices.values())}
    return sorted((r for r in out if r.get("원문") not in old), key=lambda r: r["발행일"] or r["공고일"], reverse=True)


def numbers(r):
    """'3889∼3898' → {3889, …, 3898}"""
    out = set()
    for a, b in re.findall(r"(\d+)(?:\s*[~∼～-]\s*(\d+))?", r.get("우표번호", "")):
        if 0 <= int(b or a) - int(a) < 100:
            out.update(range(int(a), int(b or a) + 1))
    return out


def change_text(text, tables):
    """공고에서 바뀐 내용을 적은 곳(변경 전·후 표, 변경·정정·취소 줄)만 띄어쓰기 없이. 전체 계획 목록의 이름은 뺀다."""
    out = [line for line in text.split("\n") if re.search("변경|정정|당초|취소", line)]
    for grid in tables:
        rows = build.rows_of(grid)
        if re.search("변경(전|후|내용|내역)|기존|당초", build.label(" ".join(v for row in rows[:3] for v in row))):
            out += [v for row in rows for v in row]
    return build.label("\n".join(out))


def value_changes(tables):
    """'변경 전 / 변경 후' 표의 우표번호·발행량. [(이름, 항목, 옛 값, 새 값)]"""
    out = {}
    for grid in tables:
        rows = build.rows_of(grid)
        for top, row in enumerate(rows[:3]):
            head = [build.label(v) for v in row]
            before = next((i for i, v in enumerate(head) if v in ("변경전", "기존")), None)
            after = next((i for i, v in enumerate(head) if v in ("변경후", "변경")), None)
            if before is not None and after is not None:
                break
        else:
            continue
        # '한국의 옛 건축(성당) 공고(우정사업본부 …) 변경사항'처럼 표 첫 줄에 이름을 적은 모양
        title = rows[0][0] if top and "변경사항" in build.label(rows[0][0]) and len(set(rows[0])) == 1 else ""
        title = re.split(r"\s*(?:기념우표\s*발행)?\s*(?:공고)?\s*\(우정사업본부", title)[0]
        current = ""
        for row in rows[top + 1:]:
            cells = [build.label(v) for v in row]
            if cells[0] in ("명칭", "우표명칭"):
                current = row[after]
                continue
            field = next((v for v in cells[:before] if v in ("우표번호", "발행량")), None)
            if not field and build.label(rows[0][before]) == "발행량":
                field = "발행량"
            name = title or (current if cells[0] in ("우표번호", "발행량", "구분", "물품분류번호") else row[0])
            if field and name and re.search(r"\d", row[after]):
                values = out.setdefault((name, field), [])  # 전지·시트가 두 줄이면 잇는다
                if (row[before], row[after]) not in values:
                    values.append((row[before], row[after]))
    return [(name, field, *(" / ".join(v) for v in zip(*values))) for (name, field), values in out.items()]


def revised(value, before, after):
    """지금 값이 '변경 전'과 맞을 때만 새 값. 총량 하나만 바뀌었으면 그 수만 바꾸고, 안 맞으면 그대로."""
    amounts = lambda s: [int(n.replace(",", "")) for n in re.findall(r"\d{1,3}(?:,\d{3})+(?!\d)|\d+", s)]
    old, new = amounts(before), amounts(after)
    if old and sorted(amounts(value)) == sorted(old):
        return after
    if len(old) == 1 and len(new) == 1 and amounts(value).count(old[0]) == 1:
        return re.sub(rf"(?<![\d,]){old[0]:,}(?![\d,]*\d)", f"{new[0]:,}", value)
    return value


def correct(records, fixes):
    """정정 공고의 발행일·우표번호·발행량을 앞서 공고한 우표에 적용한다.
    fixes: (원문, 공고일, 공고번호, 날짜 변경 [(이름, 옛 날짜, 새 날짜)], 값 변경 [(이름, 항목, 옛 값, 새 값)]), 오래된 순."""
    def same(records, name):
        for strip in (lambda s: s, lambda s: re.sub(r"\([^)]*\)", "", s)):
            hits = [r for r in records if build.label(strip(r["이름"])) == build.label(strip(name))]
            if hits:
                return hits
        return []

    for url, posted, number, dates, values in fixes:
        day = date.fromisoformat(posted)
        since, until = (day - timedelta(days=90)).isoformat(), (day + timedelta(days=365)).isoformat()
        near = [r for r in records if r.get("정리") == "표" and r.get("원문") != url and r["공고일"] <= posted
                and since <= r["발행일"] <= until]
        found = [(r, "발행일", new) for name, old, new in dates for r in same([r for r in near if r["발행일"] == old], name)]
        found += [(r, field, revised(r.get(field, ""), old, new)) for name, field, old, new in values for r in same(near, name)
                  if revised(r.get(field, ""), old, new) != r.get(field, "")]  # 안 맞는 줄이 앞서 바꾼 값을 되돌리지 않게
        for r, field, new in found:
            if build.label(r.get(field, "")) != build.label(new):
                r[field] = new
                r["변경공고"], r["변경원문"] = number or f"{posted} 공고", url


def squeeze(text):
    return re.sub(r"[\s·․.,\-()（）'‘’\"*]|우체국", "", text)


def office_key(text):
    """'천안오룡동'·'광주 운림동'·'광주운림 (취)'를 같은 관서로 본다. 앞부분만 같은 관서('수원'과 '수원행궁')는 다르다."""
    return re.sub(r"\([^)]*\)|\*|우체국|\s", "", text).rstrip("동")


OFFICE_HEADS = ("사용관서", "사용국명", "사용국")


def closures(tables):
    """관광우편날짜도장 폐지·중지 [(관서, 명칭, 마지막 사용일)]."""
    out = []
    for grid in tables:
        rows = build.rows_of(grid)
        if len(rows) < 2:
            continue
        head, sub = ([build.label(v) for v in row] for row in rows[:2])
        when = next((i for i, v in enumerate(head) if "폐지일" in v or "중지일" in v), None)
        name = next((i for i, v in enumerate(head) if v.endswith("명칭")), None)
        office = next((i for line in (sub, head) for i, v in reversed(list(enumerate(line))) if v in OFFICE_HEADS), None)
        if when is not None and name is not None and office is not None:
            for row in rows[1:]:
                last = last_day(row[when])
                if last:
                    out.append((row[office], row[name], last))
        # 새 도장 비고의 '폐지: 옛 명칭 (9.26.까지 사용)'
        elif "사용기간" in head and "비고" in head:
            # 사용관서가 두 칸(총괄국, 관서)이면 뒤 칸이 실제 관서다
            office = next((i for i, v in reversed(list(enumerate(head))) if v.startswith("사용관서")), None)
            for row in rows[1:]:
                m = re.search(r"폐지\s*[:：]\s*(.+?)\s*\(\s*([\d.\s]+)\s*까지", row[head.index("비고")])
                start = build.parse_period(row[head.index("사용기간")])[0]
                if m and start and office is not None:
                    end = build.parse_date(m[2], start.year)
                    if end:
                        end = end.replace(year=end.year - 1) if end > start else end
                        out.append((row[office], m[1], end.isoformat()))
    return out


def stop_only(title):
    """사용 공고 없이 폐지·중지만 알리는 공고. 표에 실린 도장은 새 도장이 아니다."""
    return bool(re.search("중지|폐지", title)) and not re.search(r"사용\s*(및|공고)", title)


def listed_stops(tables, posted, whole):
    """날짜 칸 없이 폐지·중지 목록만 있는 표(옛 공고). 공고 전날까지 쓴 것으로 본다. whole이면 폐지 전용 공고라 모든 표가 대상."""
    last, out = (date.fromisoformat(posted) - timedelta(days=1)).isoformat(), []
    for grid in tables:
        rows = build.rows_of(grid)
        head = [build.label(v) for v in rows[0]] if rows else []
        name = next((i for i, v in enumerate(head) if v.endswith("명칭")), None)
        office = next((i for i, v in enumerate(head) if v in OFFICE_HEADS), None)
        dated = any("폐지일" in v or "중지일" in v for v in head)  # 날짜가 있으면 closures가 읽는다
        if name is None or office is None or dated or not (whole or any("폐지" in v or "중지" in v for v in head)):
            continue
        out += [(row[office], row[name], last) for row in rows[1:]]
    return out


def last_day(text):
    """'2026.1.1.~(12.31.까지사용)' → '2025-12-31'. '까지'가 없으면 폐지일 전날."""
    m = re.search(r"(?:20|['‘’])(\d\d)\s*\.\s*(\d{1,2})\s*\.\s*(\d{1,2})", text)
    if not m:
        return ""
    try:
        closed = date(2000 + int(m[1]), int(m[2]), int(m[3]))
        until = re.search(r"(\d{1,2})\s*\.\s*(\d{1,2})\s*\.?\s*까지", text)
        if not until:
            return (closed - timedelta(days=1)).isoformat()
        end = date(closed.year, int(until[1]), int(until[2]))
        return (end.replace(year=end.year - 1) if end > closed else end).isoformat()
    except ValueError:
        return ""


def close_marks(rows, closed):
    """폐지한 상시 도장의 끝을 마지막 사용일로 바꾼다. 폐지 뒤에 새로 시작한 것은 그대로 둔다."""
    for office, name, last in closed:
        office, name = office_key(office), squeeze(name)
        for r in rows:
            mine, title = office_key(r["사용관서"]), squeeze(r["이름"])
            if (r["끝"] == "9999-12-31" and r["시작"] <= last and name and title and mine and mine == office
                    and (name in title or title in name)):
                r["끝"] = last


def drop_repeats(rows):
    """상시 도장을 30일 안에 시작일만 바꿔 다시 알렸으면 최신 공고 것만 남긴다."""
    kept, out = {}, []
    for r in sorted(rows, key=lambda r: (r["공고일"], r["시작"]), reverse=True):
        if r["끝"] == "9999-12-31":
            key, start = (squeeze(r["이름"]), squeeze(r["사용관서"])), date.fromisoformat(r["시작"])
            if any(abs((start - other).days) <= 30 for other in kept.get(key, [])):
                continue
            kept.setdefault(key, []).append(start)
        out.append(r)
    return out


def write(records):
    DATA.mkdir(parents=True, exist_ok=True)
    target = DATA / "history.json"
    if target.exists() and len(records) < len(json.loads(target.read_text(encoding="utf-8"))) * 0.8:
        sys.exit("목록이 크게 줄었습니다. 공고 형식 변경이나 접속 문제를 확인하세요. 기존 파일은 그대로 둡니다.")
    temp = DATA / "history.tmp"
    temp.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(target)
    with (DATA / "history.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, FIELDS)
        writer.writeheader()
        for r in records:  # 엑셀이 수식으로 실행하지 않게 한다
            writer.writerow({k: "'" + v if v.startswith(("=", "+", "-", "@")) and len(v) > 1 else v for k, v in r.items()})


def postmark_record(item):
    return {"이름": item["이름"], "시작": item["시작"].isoformat(), "끝": item["끝"].isoformat(), "구분": item["구분"],
            "사용관서": item["사용관서"], "디자이너": tidy(item["디자이너"])} | ({"확인": True} if item.get("확인") else {})


def postmark_history():
    """우편날짜도장 공고 전체를 postmarks.json으로 만든다. 못 읽은 공고는 제목만 남긴다."""
    out, count, closed = {}, 0, []
    for no, posted, title in all_notices("postmark"):
        count, tables = count + 1, []
        url = server.view_url("postmark", no)
        base = {"공고번호": build.notice_number(title), "공고일": posted, "원문": url}
        try:
            page = get(url).decode("utf-8", "replace")
            _, files = server.parse_notice(page)
            base["공고번호"] = build.notice_number(title, files, page)
            items, _ = parse_notice_files(files, build.postmark_items)
            if not items:
                items = [i for grid in build.body_tables(page) for i in build.postmark_items(grid)]
            import plans  # plans가 collect를 가져오므로 여기서 가져온다
            tables = plans.read_text(files)[1] or build.body_tables(page)
            if stop_only(title):  # 옛 폐지 목록의 '개시일' 도장만 뺀다
                items = [i for i in items if not i.get("확인")]
            # 폐지 표시 칸이 없는 목록은 2008·2009년 양식뿐이다. 뒤의 공고는 표시 칸이 있는 표만 읽는다(현황표를 폐지로 보지 않게)
            closed += closures(tables) + listed_stops(tables, posted, stop_only(title) and posted < "2011")
        except Exception as e:
            print(f"  도장 공고 읽기 실패 {title}: {e}"[:120])
            items, tables = [], []
        records = [postmark_record(i) | base | ({} if i["이름"] else {"이름": title})
                   | ({"명단": o} if (o := build.office_list(tables, i["사용관서"])) else {}) for i in items] or [
            {"이름": title, "시작": "", "끝": "", "구분": "", "사용관서": "", "디자이너": ""} | base]
        for r in records:  # 같은 도장을 다시 알린 공고는 최신 것만
            key = (build.label(r["이름"]), r["시작"], build.label(r["사용관서"])) if r["시작"] else (url,)  # 화면의 중복 기준과 같다
            out.setdefault(key, r)
    close_marks(out.values(), closed)
    rows = sorted(drop_repeats(out.values()), key=lambda r: r["시작"] or r["공고일"], reverse=True)
    target = DATA / "postmarks.json"
    if target.exists() and len(rows) < len(json.loads(target.read_text(encoding="utf-8"))) * 0.8:
        sys.exit("날짜도장 목록이 크게 줄었습니다. 기존 파일은 그대로 둡니다.")
    target.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"도장 공고 {count}건 → 도장 {sum(bool(r['시작']) for r in rows)}건, 제목만 {sum(not r['시작'] for r in rows)}건")


def main():
    import plans  # plans가 collect를 가져오므로 여기서 가져온다
    records, failed, reasons, count, changes, fixes = [], [], {}, 0, [], []
    for no, posted, title in all_notices():
        count += 1
        url = server.view_url("issue", no)
        base = {"공고번호": build.notice_number(title), "공고일": posted, "원문": url}
        try:
            page = get(url).decode("utf-8", "replace")
            _, files = server.parse_notice(page)
            base["공고번호"] = build.notice_number(title, files, page)
            items, reason = parse_notice_files(files)
            if not items:  # 첨부를 못 읽으면 본문에 있는 표를 본다(2016년 등)
                items = [i for grid in build.body_tables(page) for i in build.issue_items(grid)]
            if CHANGE.search(build.label(title) + notice_text(files)):
                text, tables = plans.read_text(files)
                tables = tables or build.body_tables(page)
                changes.append((url, posted, base["공고번호"], build.label(title) + change_text(text, tables)))
            else:
                text, tables = plans.read_text(files)
            year = int(posted[:4])
            dates = [(c["내역"], plans.when(c["이전"], year)[0], plans.when(c["발행일"], year)[0]) for c in plans.change_ops(text, tables)]
            dates = [d for d in dates if d[1] and d[2] and d[1] != d[2]]
            values = value_changes(tables)
            if dates or values:
                fixes.append((url, posted, base["공고번호"], dates, values))
        except Exception as e:
            items, reason = [], f"읽기 실패: {e}"[:120]
            failed.append((no, title, reason))
        records += [record(i) | base | {"정리": "표"} for i in items]
        if not items:  # 표를 못 읽어도 제목 검색은 되게 남긴다
            reasons[reason] = reasons.get(reason, 0) + 1
            records.append(dict.fromkeys(FIELDS, "") | base | {"이름": title, "정리": "제목만"})
        if count % 25 == 0:
            print(f"{count}건 처리 ({posted})", flush=True)
    records = merge([r for r in records if not hollow(r)])
    for r in records:
        r["변경공고"] = r["변경원문"] = ""
    correct(records, fixes[::-1])
    mark_changes(records, changes)
    records.sort(key=lambda r: r["발행일"] or r["공고일"], reverse=True)
    write(records)
    postmark_history()
    build.write_page(strict=False)
    parsed = sum(r["정리"] == "표" for r in records)
    print(f"공고 {count}건 → 우표 {parsed}건, 제목만 {len(records) - parsed}건, 읽기 실패 {len(failed)}건")
    for reason, n in sorted(reasons.items(), key=lambda x: -x[1]):
        print(f"  제목만 남긴 사유: {reason} ({n}건)")
    for f in failed[:20]:
        print("  실패:", *f)


def test_fixes():
    grid = lambda *rows: {(r, c): v for r, row in enumerate(rows) for c, v in enumerate(row)}
    plan = grid(["구분", "발행일", "발행내역", "변경사유"], ["1", "1.1.", "블랙핑크", ""])
    moved = grid(["명칭", "구분", "변경 전", "변경 후"], ["궁중채화", "우표번호", "3826", "3827"])
    got = change_text("발행일정 변경 공고\n블랙핑크", [plan, moved])
    assert "궁중채화" in got and "블랙핑크" not in got
    title = "옛 건축(성당) 공고(우정사업본부 공고 제2022-18호) 변경사항"
    two = grid([title] * 4, ["구분", "구분", "기존", "변경"], ["우표 번호", "전지", "3571", "3582"], ["우표 번호", "시트", "3575", "3586"])
    assert value_changes([moved, two]) == [("궁중채화", "우표번호", "3826", "3827"), ("옛 건축(성당)", "우표번호", "3571 / 3575", "3582 / 3586")]
    swapped = grid(["구분", "변경 전", "변경 후"], ["우표 명칭", "해양", "해양"], ["우표번호", "063", "3512"])
    assert value_changes([swapped]) == [("해양", "우표번호", "063", "3512")]
    assert revised("500,000", "5,000,000", "9,298,000") == "500,000"
    assert revised("각 162,500장 (총 650,000장)", "650,000", "704,000") == "각 162,500장 (총 704,000장)"
    r = {"이름": "선면화", "발행일": "2021-05-04", "공고일": "2021-03-01", "원문": "a", "정리": "표", "우표번호": "1"}
    late = r | {"공고일": "2021-04-30", "원문": "c"}
    correct([r, late], [("b", "2021-04-19", "46호", [("선면화", "2021-05-04", "2021-05-17")], [("선면화(부채)", "우표번호", "1", "2")])])
    assert (r["발행일"], r["우표번호"], r["변경원문"]) == ("2021-05-17", "2", "b") and late["발행일"] == "2021-05-04"

    whole = r | {"이름": "취임", "발행량": "5,000,000"}
    sheet = whole | {"이름": "취임(소형시트)", "발행량": "500,000"}
    correct([whole, sheet], [("b", "2021-04-19", "", [], [("취임", "발행량", "5,000,000", "9,298,000"), ("취임(시트)", "발행량", "500,000", "751,000")])])
    assert (whole["발행량"], sheet["발행량"]) == ("9,298,000", "751,000")

    table = grid(["사용관서", "사용관서", "디자인명칭", "폐지일"], ["총괄국", "사용관서", "디자인명칭", "폐지일"],
                 ["안성", "보개", "남사당놀이", "2026.1.1.~(12.31.까지사용)"])
    assert closures([table]) == [("보개", "남사당놀이", "2025-12-31")] and last_day("2025.9.5.") == "2025-09-04"
    note = grid(["사용관서", "사용관서", "사용기간", "비고"], ["광주", "광주운림", "2025.9.29. ~", "디자인 변경 * 폐지: 입석대 (9.26.까지 사용)"])
    assert closures([note]) == [("광주운림", "입석대", "2025-09-26")]
    old = grid(["명칭", "사용개시일", "총괄국명", "사용관서"], ["향일암", "1998.10.30.", "여수", "여수죽포"])
    assert listed_stops([old], "2009-12-22", True) == [("여수죽포", "향일암", "2009-12-21")] and not listed_stops([old], "2009-12-22", False)
    assert stop_only("관광통신일부인 폐지 공고") and stop_only("관광통신일부인 사용폐지 공고") and not stop_only("관광통신일부인 사용 및 폐지 공고")
    mark = {"이름": "남사당 놀이", "사용관서": "보개", "시작": "2021-09-24", "끝": "9999-12-31", "공고일": "2021-09-01"}
    new = mark | {"시작": "2026-02-01"}
    close_marks([mark, new], [("보개동", "남사당놀이", "2025-12-31"), ("보", "남사당놀이", "2027-01-01")])
    assert mark["끝"] == "2025-12-31" and new["끝"] == "9999-12-31"
    a = new | {"시작": "2025-09-29", "공고일": "2025-09-16"}
    b = new | {"시작": "2025-09-26", "공고일": "2025-09-23"}
    assert drop_repeats([a, b]) == [b]

    global CACHE
    real, CACHE_WAS = server.fetch, CACHE
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        CACHE = Path(folder)
        try:
            server.fetch = lambda url: b"old"
            assert get("https://x/a") == b"old"
            server.fetch = lambda url: b"new"
            assert get("https://x/a") == b"old"
            RECENT.add("https://x/a")
            assert get("https://x/a") == b"new"
            def down(url):
                raise server.Fail("x")
            server.fetch, build.retry, retry = down, lambda action: action(), build.retry
            RECENT.add("https://x/a")
            assert get("https://x/a") == b"new"
            build.retry = retry
        finally:
            server.fetch, CACHE = real, CACHE_WAS
            RECENT.clear()


def test_list():
    global CACHE
    import tempfile
    real, was = server.list_notices, CACHE
    board = [(str(n), "2020-01-01", f"공고{n}") for n in range(30, 0, -1)]
    asked = []
    def pages(kind, keyword, page):
        asked.append(page)
        return board[(page - 1) * 10:page * 10] or board[-10:]
    with tempfile.TemporaryDirectory() as folder:
        CACHE, server.list_notices = Path(folder), pages
        try:
            assert list(all_notices()) == board and len(asked) == 4
            asked.clear()
            assert list(all_notices()) == board and asked == [1]
            board = [("31", "2020-01-02", "새 공고")] + board
            asked.clear()
            assert list(all_notices()) == board and asked == [1, 2]
            os.environ["KR_OFFLINE"] = "1"
            asked.clear()
            assert list(all_notices()) == board and not asked
            try:
                get("https://x/none")
                raise AssertionError("저장본이 없으면 접속하지 말고 알려야 한다")
            except server.Fail:
                pass
            del os.environ["KR_OFFLINE"]
            stored = json.loads((CACHE / "list-issue.json").read_text(encoding="utf-8"))
            (CACHE / "list-issue.json").write_text(json.dumps(stored | {"full": "2000-01-01"}), encoding="utf-8")
            asked.clear()
            assert list(all_notices()) == board and len(asked) == 5  # 30일이 지나면 전체
        finally:
            server.list_notices, CACHE = real, was
            os.environ.pop("KR_OFFLINE", None)
            RECENT.clear()


def test():
    r = {"이름": "가", "발행일": "2020-01-01", "디자인": "", "액면": "", "공고일": "2020-01-01"}
    assert merge([r | {"원문": "new"}, r | {"원문": "old"}]) == [r | {"원문": "new"}]
    fixed = r | {"원문": "new", "우표번호": "3927", "디자인": "부조상"}
    assert merge([fixed, r | {"원문": "old", "우표번호": "3922", "디자인": "동상"}]) == [fixed]
    row = {"정리": "표", "디자인": "산", "액면": "", "우표번호": ""}
    assert hollow(row | {"우표번호": "전지 / 시트"}) and hollow(row | {"디자인": ""}) and not hollow(row)
    old = {"이름": "책가도 병풍", "발행일": "2022-03-30", "공고일": "2022-02-01", "원문": "a", "정리": "표"}
    mark_changes([old], [("b", "2022-03-02", "제2022-59호", "책가도병풍발행량변경")])
    assert old["변경공고"] == "제2022-59호" and old["변경원문"] == "b"
    assert len(merge([r | {"발행일": "", "원문": "x"}, r | {"발행일": "", "원문": "y"}])) == 2
    assert parse_notice_files([("a.pdf", "x")]) == ([], "읽을 수 있는 첨부 없음")
    import struct
    text = "가".encode("utf-16-le") + struct.pack("<8H", 11, 0, 0, 0, 0, 0, 0, 11) + "나\r".encode("utf-16-le")
    assert hwp5.para_text(text) == "가나 "
    head = struct.pack("<I", 67 | (1 << 10) | (2 << 20))
    assert list(hwp5.records(head + b"ab")) == [(67, 1, b"ab")]
    new = r | {"원문": "n", "이름": "블랙핑크(전지)", "우표번호": "3889∼3899", "공고일": "2020-01-02"}
    before = r | {"원문": "o", "이름": "블랙핑크 기념우표", "우표번호": "3889∼3898"}
    assert merge([new, before]) == [new] and len(merge([new, before | {"이름": "단군왕검"}])) == 2
    assert len(merge([r | {"우표번호": "1"}, r | {"우표번호": "2"}])) == 2
    test_fixes()
    test_list()
    assert tidy("신 재 용, 모지원") == "신재용, 모지원" and tidy("태광 문화사") == "태광 문화사" and tidy("") == ""
    print("OK")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    test() if sys.argv[1:] == ["test"] else main()
