"""우체국 점심시간 휴무와 개국·폐국을 우정사업본부 일반공고에서 모아 offices.json으로 만든다.

수탁자 이름 같은 개인정보는 저장하지 않는다(우체국 이름·시간·날짜만).
"""
import csv
import hashlib
import inspect
import io
import json
import logging
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import build
import collect
import plans

server = build.server
server.BOARDS["general"] = "94/279"
TIME = re.compile(r"(\d{1,2})\s*[:시]\s*(\d{2})분?\s*[~∼～\-–]\s*(\d{1,2})\s*[:시]\s*(\d{2})")
DAY = re.compile(r"[’'‘]?(\d{4}|\d{2})\s*\.\s*(\d{1,2})\s*\.\s*(\d{1,2})")
EVENT_WORDS = ("폐국", "개국", "폐지", "통폐합", "명칭", "이전", "창구망", "휴국")
EVENT_TITLE = re.compile(r"(우체국|취급국|출장소|창구).*(폐국|개국|폐지|폐소|통·?폐합|이전|명칭|재정비|신설|설치|휴국|해지)")
SKIP = re.compile(r"예고|\(안\)|모집|특급|취급시간에|우편수취함|사서함|관리위원회")
# 취소·연기·휴국은 자동으로 넣으면 틀린 날짜가 되므로 사람이 본다('세종연기' 같은 지명은 걸리지 않게)
HOLD = re.compile(r"(폐국|개국|폐지|이전|시행|변경)(예정)?(일자|일)?의?(취소|철회|연기)|휴국|재개|업무(일시)?(정지|중지)")
KINDS = (("폐국", "폐국|폐지|폐합|해지|폐소"), ("개국", "개국|신설|설치"), ("이전", "이전"), ("명칭 변경", "명칭"))
# 본문에서 날짜를 찾는 말. 앞의 것부터 본다(공백은 지우고 맞춘다)
DUE = r"(?:예정)?(?:일자|일시|일)"
SAID = {"폐국": (r"(?:폐국|폐지|폐합)\)?" + DUE, "해지" + DUE, "(?:시행|변경)" + DUE),
        "개국": ("(?:개국|신설)" + DUE, "업무개시일?", "(?:시행|변경)" + DUE),
        "이전": ("업무개시일?", "이전" + DUE, "(?:시행|변경)" + DUE),
        "명칭 변경": ("(?:시행|변경)" + DUE, "업무개시일?")}


def key(name):
    """'파주통일동산\\n우편취급국' → '파주통일동산'. 도장 사용관서·지도 이름과 맞추는 데도 쓴다."""
    name = re.sub(r"\([^()]*\)|\*", "", build.label(name or ""))
    return re.sub(r"(우편취급국|우편출장소|우편취급소|우편취급|우체국|취급국|출장소|우편)$", "", name).replace("우체국", "")


def days(text):
    out = []
    for y, m, d in DAY.findall(text or ""):
        try:
            out.append(date(int(y) + (2000 if len(y) == 2 else 0), int(m), int(d)).isoformat())
        except ValueError:
            pass
    return out


def said(text, words):
    """본문에서 words 뒤에 적힌 날짜. 서로 다른 날짜가 둘 이상이면 어느 것인지 몰라 ''."""
    found = set(days(" ".join(re.findall(words + r"[:：]?([’'‘]?\d{2,4}\.\d{1,2}\.\d{1,2})", build.label(text)))))
    return found.pop() if len(found) == 1 else ""


def office(cell, head):
    """이름 칸 → 우체국 이름('' = 이름 아님). '취급국명(수탁자)' 칸은 괄호 앞만 쓴다."""
    cell = cell or ""
    if "수탁" in head:  # 괄호가 없으면 사람 이름이 섞였을 수 있어 버린다
        cell = cell.partition("(")[0] if "(" in cell else ""
    name = key(cell)
    return name if len(name) <= 20 and re.search("[가-힣]", name) and "(" not in name else ""


def columns(rows):
    """머리글(한두 줄)을 칸마다 합친다. → (이름 칸 번호, 합친 머리글, 자료 줄)"""
    for depth, row in enumerate(rows[:3]):
        for col, cell in enumerate(row):
            if re.search(r"(?<!총괄)(취급국명|우체국명|관서명|국명|대상국|취급국명칭|시범운영국명|관서\(국\)|^우편취급국$)", build.label(cell or "").replace("총괄국", "")) \
                    and "총괄국명" != build.label(cell or "")[:4]:
                head = [build.label(cell or "") for cell in row]
                body = rows[depth + 1:]
                while body and not any(re.search(r"\d", c or "") for c in body[0]) and not (body[0][col] or "").strip():
                    head = [a + build.label(b or "") for a, b in zip(head, body[0])]
                    body = body[1:]
                return col, head, body
    return None, [], []


def ranks(rows):
    """표에서 알 수 있는 관서 등급 → {이름: 총괄국|6급|별정국|취급국|출장소}. 총괄국 칸의 이름은 총괄국이다."""
    col, head, body = columns(rows)
    if col is None:
        return {}
    out = {}
    rank = next((i for i, h in enumerate(head) if re.search(r"관서(등)?급", h)), None)
    for row in body:
        name = key(row[col])
        said = build.label(row[rank] or "") if rank is not None else ""
        grade = next((g for g in ("별정", "6급", "취급", "출장") if g in said), "취급" if "취급국" in head[col] else "")
        if grade and re.fullmatch(r"[가-힣0-9]{2,15}", name):
            out[name] = {"별정": "별정국", "6급": "6급", "취급": "취급국", "출장": "출장소"}[grade]
    for i, h in enumerate(head):
        if i != col and "총괄" in h:
            out |= {k: "총괄국" for row in body if re.fullmatch(r"[가-힣]{2,8}", k := key(row[i]))}
    return out


def carried(tables):
    """쪽이 넘어가며 머리글이 사라진 표에 앞 표의 머리글을 붙인다(칸 수가 같을 때만)."""
    # shortcut: 칸 수가 같은 별개의 표도 이어붙인다(2026-12 공고에는 없었음), 잘못 읽힌 곳이 나오면 시간 칸 확인을 더한다
    out, head = [], []
    for rows in tables:
        col, _, body = columns(rows)
        if col is not None:
            head = rows[:len(rows) - len(body)]
        elif head and rows and len(rows[0]) == len(head[0]):
            rows = head + rows
        out.append(rows)
    return out


def missed(text, read_count):
    """첨부 글의 점심시간 줄이 읽은 곳보다 뚜렷이 많으면 그 줄 수(표 일부를 놓친 것), 아니면 0."""
    lines = sum(any(10 <= int(h1) <= 14 and 10 <= int(h2) <= 15 for h1, _, h2, _ in TIME.findall(line)) for line in text.split("\n"))
    return lines if lines > read_count * 1.1 + 5 else 0


def lunch_items(rows):
    """점심시간 표 → [(우체국, '12:00~13:00' 또는 ''(휴무 안 함))]. 시간이 여럿이면 뒤 칸(변경 후)을 쓴다."""
    col, head, body = columns(rows)
    out, above = [], {}
    # 바꾼 뒤 칸이 빠지고 바꾸기 전 칸만 뽑힌 표는 옛 시간을 새 시간으로 읽게 되므로 버린다
    if any(re.search("변경전|기존|현행", h) for h in head) and not any(re.search("변경(?!전|내용|사항)|정정", h) for h in head):
        return []
    # '국명·시간 | 국명·시간'처럼 한 줄에 두 곳씩 적는 표가 있다
    names = [i for i, h in enumerate(head) if h == head[col]] if head else []
    for row in body:
        row = list(row)
        for i, h in enumerate(head):  # 휴무시간 칸이 세로로 합쳐지면 아랫줄은 None
            if "시간" in h:
                row[i] = above[i] = above.get(i) if row[i] is None else row[i]
        for n, at in enumerate(names):
            cells = row[at + 1:(names + [None])[n + 1]] if len(names) > 1 else [c for i, c in enumerate(row) if i != at]
            name = office(row[at], head[at])
            text = " ".join(c or "" for c in cells)
            found = TIME.findall(text)
            if not name:
                continue
            if "철회" in build.label(text) or build.label((cells[-1] if cells else "") or "") == "미시행":
                out.append((name, ""))
            elif found:
                h1, m1, h2, m2 = found[-1]
                if 10 <= int(h1) <= 14 and 10 <= int(h2) <= 15:
                    out.append((name, f"{int(h1):02d}:{m1}~{int(h2):02d}:{m2}"))
    return out


def lunch_notes(rows, text):
    """→ {우체국: {"시행일": 날짜, "이전": 바꾸기 전 시간(''=휴무 없었음)}}. 읽은 것만 담는다."""
    col, head, body = columns(rows)
    if col is None:
        return {}
    single = head.count(head[col]) == 1  # 한 줄에 두 곳인 표는 본문 날짜만 쓴다
    day = next((i for i, h in enumerate(head) if single and re.search(r"(시행|적용)(예정)?일|운영기간", h)), None)
    old = next((i for i, h in enumerate(head) if single and re.search("변경전|기존|현행", h)), None)
    told, out, above = said(text, "(?:시행|적용)" + DUE), {}, {}
    for row in body:
        for i in (day, old):
            if i is not None and row[i] is not None:
                above[i] = row[i]
        for at in (i for i, h in enumerate(head) if h == head[col]):
            if not (name := office(row[at], head[at])):
                continue
            note = {}
            if found := (days(above.get(day, "")) or ([told] if told else [])):
                note["시행일"] = found[0]
            before = above.get(old) or ""
            if times := TIME.findall(before):
                h1, m1, h2, m2 = times[-1]
                note["이전"] = f"{int(h1):02d}:{m1}~{int(h2):02d}:{m2}"
            elif "미시행" in build.label(before):
                note["이전"] = ""
            out[name] = note
    return out


def lunch_entry(entry, note, prev, today):
    """시행 전이면 시행일과 지금 시간('이전')을 함께 남긴다. prev는 앞 공고로 알던 항목."""
    day = note.get("시행일", "")
    if day:
        entry = entry | {"시행일": day}
    if day > today:
        old = note.get("이전")
        if old is None and prev:
            old = prev["이전"] if prev.get("시행일", "") > today and "이전" in prev else prev["시간"]
        if old is not None:
            entry["이전"] = old
    return entry


def proposal(text):
    """의견을 듣는 행정예고인지. 확정 전이라 개국·폐국에는 쓰지 않고 점심에는 '예고'로 표시한다."""
    return "행정예고" in build.label(text) and "의견" in text


def renamed(cell):
    """새 이름 칸 → 이름('' = 이름으로 볼 수 없음)."""
    name = key(cell)
    return name if re.fullmatch(r"[가-힣0-9·]{2,20}", name) and not re.search(r"(로|길)\d|특별|광역", name) else ""


def event_items(rows, title, text):
    """개국·폐국 표 → [{이름, 종류, 날짜, 마지막영업일}]. 날짜를 못 찾으면 넣지 않는다."""
    col, head, body = columns(rows)
    if col is None:
        return []
    when = next((i for i, h in enumerate(head) if re.search(r"(개국|폐국|신설|폐지|폐합|시행|변경|이전|개시)\S{0,4}(일|예정일)", h)), None)
    if not any(re.search("폐국|폐지", h) for h in head):  # 이전일에는 업무를 쉰다. 문 여는 날을 쓴다
        when = next((i for i, h in enumerate(head) if "업무개시" in h), when)
    column = head[when] if when is not None else ""
    subject = build.label(title).replace("설치장소", "")  # '설치장소 이전'은 개국이 아니다
    kind_of = lambda words: next((k for k, w in KINDS if re.search(w, words)), None)
    kind = kind_of(column)
    if not kind:
        if "개시" in column and re.search("폐|개국|신설|설치", subject):
            kind = "개국"
        elif "폐" in subject and re.search("개국|신설", subject):
            return []  # 제목에 폐국·개국이 함께 있고 표에 구분이 없으면 어느 쪽인지 모른다
        else:
            kind = kind_of(subject) or ("개국" if "개시" in column else None)
    if not kind:
        return []
    told = next((d for words in SAID[kind] if (d := said(text, words))), "")
    # 이름이 비슷한 곳이 있어 관서 등급과 주소를 함께 남긴다(통일동산우체국 ↔ 파주통일동산우편취급국)
    rank = next((i for i, h in enumerate(head) if i != col and re.search(r"관서(등)?급", h)), None)
    place = next((i for i, h in enumerate(head) if kind == "이전" and re.search(r"으로|(이전|변경)후|^(설치장소)?변경$|이전청사주소|이전장소", h)), None)
    if place is None:
        place = next((i for i, h in enumerate(head) if re.search(r"주소|위치|설치장소", h)
                      and not (kind == "이전" and re.search(r"현행|현재|임시|에서|(이전|변경)전", h))), None)
    closed = next((i for i, h in enumerate(head) if i != when and re.search(r"업무종료|종료일", h)), None)
    after = r"(이전|변경)후|으로"
    # 새 이름 칸: 같은 머리글의 두 번째 '국명' 칸, 또는 명칭·국명의 '변경 후' 칸
    sub = body[0] if body and not any(re.search(r"\d", c or "") for c in body[0]) else []
    if any(re.search(after, build.label(c or "")) for c in sub):  # '현재/변경' 줄은 자료가 아니라 머리글
        body, full = body[1:], [h + build.label(c or "") for h, c in zip(head, sub)]
    else:
        full = head
    fresh = next((i for i, h in enumerate(head) if kind == "명칭 변경" and i > col
                  and (h == head[col] or re.search(after, full[i]) and re.search("명칭|국명", full[i] + full[i - 1]))), None)
    out = []
    for row in body:
        name = office(row[col], head[col])
        if not name:
            # '설치 장소 / 취급국 명칭'을 줄로 나눈 표: 명칭 줄은 윗줄 국의 명칭 변경
            if row[col] is None and out and "명칭" in subject and any(build.label(c or "").endswith("명칭") for c in row):
                new = next((renamed(row[i]) for i, h in enumerate(head) if re.search(after, h)), "")
                out.append(out[-1] | {"종류": "명칭 변경"} | ({"새이름": new} if new else {}))
            continue
        grade = build.label(row[rank] or "") if rank is not None else ""
        if not grade:
            mark = re.search(r"\d급|별정국|출장소|취급국", build.label(row[col]))
            only = "우편취급국" in subject and "우체국" not in subject
            grade = mark[0] if mark else "취급국" if "취급국" in head[col] or only else ""
        address = " ".join((row[place] or "").split()) if place is not None else ""
        address = re.sub(r"\(지번\).*|\(도로명\)", "", address).strip()
        cell = (row[when] or "") if when is not None else ""
        found, last = days(cell), ""
        if "종료" in column and len(found) == 2:  # '업무종료일(폐국일)'처럼 두 날짜가 한 칸에
            last, found = min(found), [max(found)]
        elif column.startswith("업무종료"):
            found = []
        found = found or ([told] if told else [])
        if not found:
            continue
        inside = re.search(r"종료일\s*[:：]?\s*(.+)", cell.replace("\n", " "))
        last = (days(inside[1]) or [""])[0] if inside else last
        if not last and kind == "폐국":
            last = (days(row[closed] if closed is not None else "") or [said(text, "업무종료" + DUE)])[0]
        if last > found[0]:
            continue  # 마지막 영업일이 폐국일보다 늦으면 원문을 사람이 봐야 한다
        new = renamed(row[fresh]) if fresh is not None else ""
        out.append({"이름": name, "급": grade, "주소": address, "종류": kind, "날짜": found[0], "마지막영업일": last}
                   | ({"새이름": new} if new and new != name else {}))
    return out


def odd(day, posted):
    """공고일과 너무 먼 날짜(연도 오타 등)."""
    return not -180 <= (date.fromisoformat(day) - date.fromisoformat(posted)).days <= 400


def office_of(title, text=""):
    """공고를 낸 지방우정청. 같은 이름의 다른 지역 우체국과 섞이지 않게 쓴다.
    제목에 없으면 본문의 발신 명의('○○지방우정청장', '○○지방우정청 고시')를 본다. 둘 이상이면 비운다."""
    names = r"(서울|경인|부산|충청|전남|경북|전북|강원|제주)지방우정청"
    found = set(re.findall(names, build.label(title))) or set(re.findall(names + "(?:장|고시|공고)", build.label(text)))
    return found.pop() + "청" if len(found) == 1 else ""


def corrected(events, item):
    """정정공고의 항목이 갈아치우는 옛 항목: 같은 청·종류·날짜이고 이름이 서로 품는 것."""
    return [k for k, e in events.items() if (e["청"], e["종류"], e["날짜"]) == (item["청"], item["종류"], item["날짜"])
            and (e["이름"] in item["이름"] or item["이름"] in e["이름"])]


def province(name):
    """'충청북도' → '충북', '전남광주통합특별시' → '전남광주'"""
    short = re.sub(r"(통합특별시|특별자치도|특별자치시|특별시|광역시|도)$", "", name)
    return {"충청북": "충북", "충청남": "충남", "전라북": "전북", "전라남": "전남", "경상북": "경북", "경상남": "경남"}.get(short, short)


def make_geo(path):
    """공개 지도(OpenStreetMap) 조회 결과 → offices_geo.json. 지도 자료는 가끔만 손으로 새로 받는다.

    overpass-api.de 조회문:
    [out:json][timeout:150];area["ISO3166-1"="KR"][admin_level=2]->.kr;
    rel(area.kr)["boundary"="administrative"]["admin_level"="4"];map_to_area->.p;
    foreach.p->.a(.a out tags;nwr["amenity"="post_office"](area.a);out center tags;);
    """
    spots, where, ranked = {}, "", {}
    for e in json.loads(Path(path).read_text(encoding="utf-8"))["elements"]:
        tags = e.get("tags", {})
        if e["type"] == "area":
            where = province(tags.get("name:ko") or tags.get("name", ""))
            continue
        full = build.label(tags.get("name:ko") or tags.get("name") or "")
        name, at = key(full), e.get("center") or e
        if len(name) >= 2 and re.search("[가-힣]", name) and "lat" in at:
            spots.setdefault(name, {})[round(at["lat"], 4), round(at["lon"], 4)] = where
            if grade := ("취급국" if "취급" in full else "출장소" if "출장소" in full else ""):
                ranked[name] = grade
    (build.HERE / "offices_geo.json").write_text(json.dumps(
        {"출처": "© OpenStreetMap contributors (ODbL)", "받은날": date.today().isoformat(), "급": ranked,
         "곳": {k: [v for at, w in spots[k].items() for v in (*at, w)] for k in sorted(spots)}},
        ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("좌표", len(spots), "곳")


SIDO = {"서울": "서울", "서우": "서울", "부산": "부산", "대구": "대구", "인천": "인천", "전남": "전남광주", "광주": "전남광주", "대전": "대전", "울산": "울산",
        "세종": "세종", "경기": "경기", "강원": "강원", "충청북": "충북", "충청남": "충남", "전북": "전북", "경상북": "경북", "경상남": "경남", "제주": "제주"}  # '서우'는 원본 오타


def place(address):
    """도로명 주소 → '시·도 시·군·구'. 세종은 나누지 않는다."""
    words = re.sub(r"^\s*\([^)]*\)", "", address).split()
    sido = next(v for k, v in SIDO.items() if words[0].startswith(k))
    if sido == "세종":
        return "세종 세종"
    gu = {"안신시": "안산시", "갇동구": "강동구"}.get(words[1], words[1])  # 원본 오타
    if gu[-1] == "읍":  # '대구광역시 군위읍'처럼 군 이름이 빠진 주소
        gu = gu[:-1] + "군"
    elif gu[-1] not in "시군구":  # '서대문구독립문공원길13'처럼 붙은 주소
        gu = re.match(".+?구", gu)[0]
    return f"{sido} {gu}"


# 2026.7.1. 인천 중구·동구 폐지(법률 제21247호). 원본 목록에 옛 주소가 남은 곳
NEW_GU = {"국제우편물류센터": "인천 영종구"}


def make_list(path):
    """공공데이터포털 '전국 우체국 현황' CSV → offices_list.json. 새 파일이 나오면 손으로 받아 다시 만든다."""
    rows = list(csv.reader(io.StringIO(Path(path).read_text(encoding="utf-8-sig"))))[1:]
    heads, ranked = {r[1].strip() for r in rows}, {}
    for r in rows:
        full = r[2].strip()
        if grade := ("총괄국" if full in heads else "취급국" if full.endswith("우편취급국") else "출장소" if full.endswith("출장소") else ""):
            ranked[key(full)] = grade
    assert len(rows) > 3000 and list(ranked.values()).count("총괄국") > 200, "우체국 목록 모양이 다릅니다"
    places = {}
    for r in rows:
        if "운영중지" not in r[4]:
            places.setdefault(NEW_GU.get(key(r[2])) or place(r[4]), set()).add(key(r[2]))
    assert not {"인천 중구", "인천 동구"} & set(places), "폐지된 인천 중구·동구 주소가 남았습니다"
    (build.HERE / "offices_list.json").write_text(json.dumps(
        {"출처": "공공데이터포털 15070368 전국 우체국 현황(우정사업본부)", "기준일": "2026-08-31", "급": dict(sorted(ranked.items())),
         "곳": {k: sorted(v) for k, v in sorted(places.items())}},
        ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("등급", len(ranked), "곳, 지역", len(places), "개 시·군·구", sum(map(len, places.values())), "곳")


def lids(page):
    """쪽 첫 줄에 윗선이 없는 표(세로선만 위로 나와 있다)의 윗선 자리."""
    h, v = [e["top"] for e in page.horizontal_edges], [e["top"] for e in page.vertical_edges]
    return [min(v)] if h and v and 5 < min(h) - min(v) < 60 else []


def framed(page):
    """바깥 세로선이 없는 표: 가로줄 양끝을 세로선으로 삼아 다시 뽑는다."""
    out, lid = [], {"explicit_horizontal_lines": lids(page)}
    for table in page.find_tables(lid):
        top, bottom = max(table.bbox[1] - 2, 0), min(table.bbox[3] + 2, page.height)
        lines = [e for e in page.horizontal_edges if top <= e["top"] <= bottom]
        if lines:
            left, right = min(e["x0"] for e in lines), max(e["x1"] for e in lines)
            area = page.crop((max(left - 1, 0), top, min(right + 1, page.width), bottom))
            out += area.extract_tables({"explicit_vertical_lines": [left, right], **lid})
    return out


def paired(words):
    """한 곳이 두 줄인 '업무취급시간 | 점심휴무' 표(경북 훈령)는 표로 안 뽑혀 낱말 위치로 읽는다.
    앞 영업시간이 끝나는 시각과 점심 시작이 같은 줄만 받는다. → [[우체국, 점심시간, 시행일]]"""
    span = lambda w: re.fullmatch(r"(\d{1,2}):(\d\d)[~∼](\d{1,2}):(\d\d)", w["text"])
    out = []
    for lunch in words:
        if not (got := span(lunch)):
            continue
        hours = [w for w in words if abs(w["top"] - lunch["top"]) <= 3 and 30 < lunch["x0"] - w["x0"] < 90
                 and (m := span(w)) and (m[3], m[4]) == (got[1], got[2])]
        if not hours:
            continue
        below = [w for w in words if 1 < w["top"] - lunch["top"] <= 9]
        names = [w for w in below if re.search("[가-힣]", w["text"]) and 0 < hours[0]["x0"] - w["x0"] < 110]
        if not names:
            continue
        name = max(names, key=lambda w: w["x0"])["text"]
        if len(name.partition("(")[0]) < 2:  # 긴 이름이 두 줄로 나뉜 곳: 윗줄 앞부분을 붙인다
            name = "".join(w["text"] for w in words if abs(w["top"] - lunch["top"]) <= 3 and 0 < hours[0]["x0"] - w["x0"] < 110
                           and re.search("[가-힣]", w["text"])) + name
        if name != "접수계":  # 우편집중국 접수 창구는 우체국이 아니다
            start = next((w["text"] for w in below if 0 < w["x0"] - lunch["x0"] < 110 and DAY.search(w["text"])), "")
            out.append([name, lunch["text"], start])
    return out


def parse(page, files, outer):
    """공고 한 건의 (표 목록, 글). PDF·한글 첨부와 본문 표를 본다. outer는 PDF 표의 바깥선을 채워 읽는다."""
    tables, text = [], ""
    pdfs = [link for name, link in files if name.lower().endswith(".pdf")]
    if pdfs:
        import pdfplumber  # 이 수집에만 필요하다
        logging.getLogger("pdfminer").setLevel(logging.ERROR)
        for link in pdfs[:3]:
            data = collect.get(link)
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                pairs, listing = [], False
                for p in pdf.pages[:40]:
                    tables += framed(p) if outer else p.extract_tables({"explicit_horizontal_lines": lids(p)})
                    said_here = p.extract_text() or ""
                    text += said_here + "\n"
                    listing = listing or "점심휴무" in said_here and "대상국명" in said_here
                    if listing:
                        pairs += paired(p.extract_words(use_text_flow=True))  # 글자가 흩어진 줄도 낱말이 된다
                if pairs:
                    tables.append([["국명", "점심휴무시간", "시행일"], *pairs])
    else:
        text, grids = plans.read_text(files)
        tables = [build.rows_of(g) for g in grids or build.body_tables(page)]
    return tables, text


PARSE = 1  # plans.read_text·build의 표 읽기를 고치면 올린다(parse·framed 변경은 저절로 반영)


def read(url, outer=False):
    """parse 결과를 저장해 두고, 첨부 내용과 해석 코드가 같으면 다시 쓴다."""
    page = collect.get(url).decode("utf-8", "replace")
    _, files = server.parse_notice(page)
    mark = hashlib.sha256(f"{PARSE}{outer}{inspect.getsource(parse)}{inspect.getsource(framed)}{inspect.getsource(paired)}{inspect.getsource(lids)}".encode())
    mark.update(page.partition('class="seedbbsContentWrap">')[2].partition('class="bbsFileList"')[0].encode())
    for name, link in files:
        if name.lower().endswith((".pdf", ".hwpx", ".hwp")):
            mark.update(name.encode() + hashlib.sha256(collect.get(link)).digest())
    saved = collect.CACHE / f"parsed-{mark.hexdigest()}.json"
    if saved.exists():
        return tuple(json.loads(saved.read_text(encoding="utf-8")))
    tables, text = parse(page, files, outer)
    if "수탁" not in build.label(text + str(tables).replace("\\n", "")):  # 수탁자 이름이 있는 공고는 해석 결과를 남기지 않는다
        collect.CACHE.mkdir(parents=True, exist_ok=True)
        temp = saved.with_suffix(".tmp")
        temp.write_text(json.dumps([tables, text], ensure_ascii=False), encoding="utf-8")
        temp.replace(saved)
    return tables, text


def titles(words, since):
    """일반공고에서 낱말로 찾은 (번호, 날짜, 제목). since보다 옛것이 나오면 그만 넘긴다."""
    found = {}
    for word in words:
        for page in range(1, 60):
            rows = build.retry(lambda: server.list_notices("general", word, page))
            new = [r for r in rows if r[0] not in found]
            found.update({r[0]: r for r in new})
            if not new or min(r[1] for r in rows) < since:
                break
    return sorted((r for r in found.values() if r[1] >= since), key=lambda r: r[1])


def add_rule(lunch, rule):
    """게시판에 없는 훈령(법제처)을 점심 목록에 넣는다. 그보다 뒤에 나온 게시판 공고는 그대로 둔다."""
    out = []
    for full, time in rule["점심"].items():
        name = key(full)
        old = lunch.get(name)
        if old and old["청"] not in ("", rule["청"]):
            out.append(f"훈령과 다른 지역의 같은 이름(넣지 않음): {name} {rule['원문']}")
        elif not old or old["공고일"] <= rule["공고일"]:
            lunch[name] = {"시간": time, "공고일": rule["공고일"], "원문": rule["원문"], "청": rule["청"]}
    return out


def fixed(lunch, events, fixes):
    """손으로 고친 내용(offices_fix.json)을 덮어쓴다."""
    for old, new in fixes.get("별칭", {}).items():  # 점심 공고의 이름이 공식 목록과 다른 곳
        if old in lunch and new not in lunch:
            lunch[new] = lunch.pop(old)
    for name, time in fixes.get("점심", {}).items():
        if isinstance(time, dict):  # 공고 정보까지 통째로 바꿀 때(시범·예고 표시를 남기지 않는다)
            lunch[name] = time
            continue
        kept = {k: v for k, v in lunch.get(name, {}).items() if k not in ("시행일", "이전")}
        lunch[name] = {"원문": "", "청": ""} | kept | {"시간": time}
    for f in fixes.get("소식", []):
        if "추가" in f:
            events.append(f["추가"])
            continue
        hit = [e for e in events if all(e.get(k) == f[k] for k in ("이름", "종류", "원문") if k in f)]
        for e in hit:
            if f.get("삭제"):
                events.remove(e)
            else:
                e.update(f.get("고침", {}))
    return ({k: v for k, v in sorted(lunch.items()) if v["시간"] or v.get("이전")}, sorted(events, key=lambda e: e["날짜"], reverse=True))


def doubtful(events):
    """사람이 확인할 것: 이름이 서로 품는데 등급·주소가 다른 곳, 주소를 못 읽은 곳."""
    out = [f"주소 없음: {e['이름']} {e['종류']} {e['원문']}" for e in events if not e.get("주소")]
    for i, a in enumerate(events):
        for b in events[i + 1:]:
            if (a["이름"] in b["이름"] or b["이름"] in a["이름"]) and (a["급"], a["주소"]) != (b["급"], b["주소"]):
                out.append(f"비슷한 이름: {a['이름']}({a['급']}) {a['종류']} / {b['이름']}({b['급']}) {b['종류']} {a['원문']}")
    return out


def merge(old, new):
    """뒤 공고가 이긴다. 다만 한 번 총괄국으로 나온 곳은 그대로 둔다."""
    return old | {k: v for k, v in new.items() if old.get(k) != "총괄국"}


def regulations(rows):
    """청마다 가장 새 '업무취급 시간 규정' 훈령(현행 전체 목록). rows는 날짜순 (번호, 날짜, 제목)."""
    return {office_of(r[2]): r for r in rows
            if re.search(r"훈령.*취급시간", build.label(r[2])) and "예고" not in r[2] and office_of(r[2])}


def gather(today):
    lunch, events, failed, check, grades = {}, {}, 0, [], {}
    since = (today - timedelta(days=1100)).isoformat()
    # 훈령은 '점심' 검색에 안 걸리는 것이 있어 따로 찾는다. 날짜순이라 그보다 앞선 시범·예고를 덮는다
    rules = {r[0]: r for r in regulations(titles(("업무취급", "취급시간", "취급 시간"), since)).values()}
    listed = {}
    notices = {r[0]: r for r in titles(("점심",), since)} | rules
    for no, posted, title in sorted(notices.values(), key=lambda r: r[1]):
        if no not in rules and (SKIP.search(title) and "시범" not in title or "예고" in title):
            continue
        url = server.view_url("general", no)
        try:
            tables, text = read(url)
            tables, outer = carried(tables), carried(read(url, outer=True)[0])
        except Exception as e:
            failed += 1
            print(f"  점심 공고 읽기 실패 {title}: {e}"[:140])
            continue
        for rows in tables:
            grades = merge(grades, ranks(rows))
        items = [i for rows in tables for i in lunch_items(rows)]
        wide = [i for rows in outer for i in lunch_items(rows)]
        if {n for n, _ in items} <= {n for n, _ in wide}:  # 바깥선을 채우면 빠진 칸이 살아난다
            items, tables = wide, outer
        if not items and not proposal(text):
            check.append(f"점심 표를 못 읽음: {title} {url}")
        elif items and (lines := missed(text, len(items))):
            check.append(f"점심 표 일부를 놓쳤을 수 있음(글 {lines}줄, 읽은 곳 {len(items)}): {title} {url}")
        notes, known = {}, dict(lunch)
        for rows in tables:
            notes |= lunch_notes(rows, text)
        undated, office = False, office_of(title, text)
        for name, time in items:  # 날짜순이라 최신 공고가 남는다
            note = dict(notes.get(name, {}))
            if note.get("시행일", "") > posted and odd(note["시행일"], posted):
                del note["시행일"]
            undated = undated or "시행일" not in note
            entry = {"시간": time, "공고일": posted, "원문": url, "청": office} | ({"시범": True} if "시범" in title else {}) | ({"예고": True} if proposal(text) else {})
            lunch[name] = lunch_entry(entry, note, known.get(name), today.isoformat())
        if no in rules and items:
            listed[office] = posted, {n for n, _ in items}
        if undated and no not in rules and posted >= (today - timedelta(days=60)).isoformat():
            check.append(f"점심 시행일을 못 읽음(바로 시행으로 표시됨): {title} {url}")
    fixes = build.read_json(build.HERE / "offices_fix.json", {})
    for rule in fixes.get("훈령", []):
        check += add_rule(lunch, rule)
        listed[rule["청"]] = rule["공고일"], {key(n) for n in rule["점심"]}
    for name, v in lunch.items():
        posted, names = listed.get(v["청"], ("", set()))
        if (v.get("시범") or v.get("예고")) and v["공고일"] < posted and name not in names:
            check.append(f"새 훈령 목록에 없는 시범·예고(운영 여부 확인): {name} {v['원문']}")
    since = (today - timedelta(days=400)).isoformat()
    by_hand = {f["추가"]["원문"] for f in fixes.get("소식", []) if "추가" in f}
    for no, posted, title in titles(EVENT_WORDS, since):
        if SKIP.search(title) or not EVENT_TITLE.search(build.label(title)):
            continue
        url = server.view_url("general", no)
        if HOLD.search(build.label(title)):
            check.append(f"취소·연기·휴국 공고(손보정 필요): {title} {url}")
            continue
        try:
            tables, text = read(url)
            items = [i for rows in tables for i in event_items(rows, title, text)]
            if not items:
                items = [i for rows in read(url, outer=True)[0] for i in event_items(rows, title, text)]
        except Exception as e:
            failed += 1
            print(f"  개국·폐국 공고 읽기 실패 {title}: {e}"[:140])
            continue
        if proposal(text):
            continue
        for rows in tables:
            grades = merge(grades, ranks(rows))
        if not items and url not in by_hand:
            check.append(f"개국·폐국 표를 못 읽음: {title} {url}")
        if re.search(r"취급국(으로)?전환", build.label(text)) and {i["종류"] for i in items} == {"폐국"} and url not in by_hand:
            check.append(f"취급국 전환 개국이 표에 없음: {title} {url}")
        for item in items:
            if odd(item["날짜"], posted):
                check.append(f"공고일과 먼 날짜({item['이름']} {item['날짜']}): {title} {url}")
                continue
            if item["종류"] == "명칭 변경" and "새이름" not in item:
                check.append(f"명칭 변경 새 이름 못 읽음({item['이름']}): {title} {url}")
            item |= {"청": office_of(title, text), "공고일": posted, "원문": url}
            if "정정" in title:
                for old in corrected(events, item):
                    del events[old]
            events[item["이름"], item["급"], item["종류"]] = item
    lunch, events = fixed(dict(sorted(lunch.items())), list(events.values()), fixes)
    return lunch, events, failed, check + doubtful(events), grades


def test():
    word = lambda t, x, top: {"text": t, "x0": x, "top": top}
    ruled = lambda h, v: type("P", (), {"horizontal_edges": [{"top": y} for y in h], "vertical_edges": [{"top": y} for y in v]})
    assert place("(임시청사)충청남도 천안시 동남구 1") == "충남 천안시" and place("인천광역시 제물포구송화로 10") == "인천 제물포구" and place("세종특별자치시  시청대로 180") == "세종 세종" and place("경기도 안신시 단원구 1") == "경기 안산시"
    assert lids(ruled([95, 119], [71, 430])) == [71] and lids(ruled([95], [95])) == [] and lids(ruled([300], [71])) == []
    page = [word("9:00~11:30", 208, 111), word("11:30~12:30", 267, 111), word("1", 54, 116), word("대구", 95, 116), word("남대구", 155, 116),
            word("2026.12.01.", 330, 116), word("12:30~18:00", 206, 121), word("(1시간)", 275, 121),
            word("9:00~12:00", 208, 150), word("13:00~18:00", 267, 150), word("시간제", 155, 155)]  # 마지막 줄은 점심이 아니라 오후 영업
    assert paired(page) == [["남대구", "11:30~12:30", "2026.12.01."]]
    wrapped = [word("9:00~12:00", 208, 192), word("12:00~13:00", 267, 192), word("대구법원서부지", 139, 192), word("원(출)", 155, 200), word("13:00~18:00", 206, 200)]
    assert paired(wrapped) == [["대구법원서부지원(출)", "12:00~13:00", ""]]
    head, more = [["총괄국명", "국명", "점심휴무시간"], ["인천", "덕적", "12:00~13:00"]], [["파주", "파주다율동", "12:30~13:30"]]
    assert [i for rows in carried([head, more]) for i in lunch_items(rows)] == [("덕적", "12:00~13:00"), ("파주다율동", "12:30~13:30")]
    assert carried([head, [["a", "b"]]])[1] == [["a", "b"]]  # 칸 수가 다르면 붙이지 않는다
    assert missed("12:00~13:00\n" * 20, 5) == 20 and not missed("12:00~13:00\n" * 20, 18)
    assert key("포천관인\n우편출장소 (포천)") == "포천관인" and office_of("경인지방우정청 고시 제2026-29호(우체국 폐국)") == "경인청"
    assert office_of("점심시간 휴무 고시", "◉ 서울지방우정청 고시 제2026 - 15호\n서울지방우정청장") == "서울청"
    assert office_of("고시", "서울지방우정청장 경인지방우정청장") == "" and office_of("고시", "전남지방우정청 관내") == ""
    assert corrected({("통일동산", "개국"): {"이름": "통일동산", "종류": "개국", "날짜": "d", "청": "경인청"}},
                     {"이름": "파주통일동산", "종류": "개국", "날짜": "d", "청": "경인청"}) == [("통일동산", "개국")]
    a = {"이름": "통일동산", "급": "6급", "주소": "법흥로13", "종류": "폐국", "날짜": "2026-10-06", "원문": "u"}
    b = a | {"이름": "파주통일동산", "급": "취급국", "주소": "약산로61", "종류": "개국"}
    assert doubtful([a, b])[0].startswith("비슷한 이름") and doubtful([a]) == []
    got = fixed({"가": {"시간": "12:00~13:00"}}, [dict(a), dict(b)], {"점심": {"가": ""}, "소식": [{"이름": "통일동산", "종류": "폐국", "삭제": True},
                {"이름": "파주통일동산", "종류": "개국", "고침": {"주소": "새 주소"}}]})
    assert got[0] == {} and [(e["이름"], e["주소"]) for e in got[1]] == [("파주통일동산", "새 주소")]
    assert fixed({"전북대": {"시간": "1"}}, [], {"별칭": {"전북대": "전북대학교"}})[0] == {"전북대학교": {"시간": "1"}}
    rows = [["총괄국", "대상국", "관서급", "폐국일"], ["파주", "통일동산\n우체국", "6급", "x"]]
    assert ranks(rows) == {"통일동산": "6급", "파주": "총괄국"} and merge({"파주": "총괄국"}, {"파주": "6급", "가": "별정국"}) == {"파주": "총괄국", "가": "별정국"}
    assert ranks([["총괄국", "취급국명", "휴무시간"], ["서대문", "경찰청", "12:00~13:00"]]) == {"경찰청": "취급국", "서대문": "총괄국"}
    listed = build.read_json(build.HERE / "offices_list.json", {})["곳"]
    assert not {"인천 중구", "인천 동구"} & set(listed) and "국제우편물류센터" in listed["인천 영종구"]
    got = {"가": {"시간": "1", "공고일": "2024-01-01", "청": "전북청"}, "나": {"시간": "1", "공고일": "2026-08-01", "청": "전북청"},
           "다": {"시간": "1", "공고일": "2024-01-01", "청": "경인청"}}
    warned = add_rule(got, {"청": "전북청", "공고일": "2026-07-01", "원문": "u", "점심": {"가우체국": "2", "나": "2", "다": "2", "라(취)": "2"}})
    assert [got[k]["시간"] for k in "가나다라"] == ["2", "1", "1", "2"] and len(warned) == 1
    assert province("전남광주통합특별시") == "전남광주" and province("충청북도") == "충북" and province("강원특별자치도") == "강원"
    assert key("정읍우체국옹동") == "정읍옹동" and key("포천관인우편") == "포천관인"
    assert key("파주통일동산\n우편취급국") == "파주통일동산" and key("서울중계동\n(서울노원)") == "서울중계동" and key("광주운림 (취)") == "광주운림"
    rows = [["순번", "총괄국", "취급국명", "휴무시간", "시행일"], ["1", "서대문", "경찰청", "11:30~12:30", "2026. 9. 1."]]
    assert lunch_items(rows) == [("경찰청", "11:30~12:30")]
    rows = [["총괄국", "취급국명", "휴무시간", None, "시행일"], [None, None, "기존", "정정", None], ["중랑", "서울면목2동", "12:00~13:00", "12:30~13:30", ""]]
    assert lunch_items(rows) == [("서울면목2동", "12:30~13:30")]
    rows = [["순번", "취급국명", "변경 내용"], ["1", "서울경안", "점심시간 휴무(11:30~12:30)에서 교대근무로 변경(휴무제 철회)"]]
    assert lunch_items(rows) == [("서울경안", "")]
    rows = [["총괄국", "대상국", "관서급", "폐 국\n예정일"], ["파주", "통일동산\n우체국", "6급", "2026.10.6.\n(업무종료일:\n2026.10.2.)"]]
    assert event_items(rows, "우체국 폐국에 관한 고시", "") == [{"이름": "통일동산", "급": "6급", "주소": "", "종류": "폐국", "날짜": "2026-10-06", "마지막영업일": "2026-10-02"}]
    rows = [["총괄국명", "우편취급국명", "수탁자명"], ["서광주", "광주서구청\n우편취급국", "아무개"]]
    got = event_items(rows, "우편취급국 폐국에 관한 고시", "2. 폐국일자 : 2026. 11. 30.")
    assert got == [{"이름": "광주서구청", "급": "취급국", "주소": "", "종류": "폐국", "날짜": "2026-11-30", "마지막영업일": ""}] and "아무개" not in str(got)
    one = lambda rows, title, text="": [(e["이름"], e["종류"], e["날짜"], e["마지막영업일"], e["주소"]) for e in event_items(rows, title, text)]
    # 날짜 칸 없이 본문에 띄어 쓴 '폐 국 일'(서울중계동)
    assert one([["국명\n(총괄국명)", "관서급", "위 치"], ["서울중계동\n(서울노원)", "6급", "한글비석로 286"]], "우체국 폐국에 관한 고시",
               "2. 업무 종료일 : 2026. 10. 30.(금) 18:00\n3. 폐 국 일 : 2026. 11. 2.(월)") == [("서울중계동", "폐국", "2026-11-02", "2026-10-30", "한글비석로 286")]
    # 서로 다른 폐국일이 둘이면 못 읽음
    assert said("폐국일 : 2026. 1. 2. / 폐국일 : 2026. 1. 5.", "폐국일") == ""
    # '업무종료일(폐국일)' 한 칸에 두 날짜(서울신당1동)
    assert one([["총괄국", "우편취급국", "업무종료일(폐국일)"], ["서울중앙", "서울신당1동", "’26. 6. 30.(화) 업무종료 후\n(’26. 7. 1.(수))"]],
               "우편취급국 폐국에 관한 고시") == [("서울신당1동", "폐국", "2026-07-01", "2026-06-30", "")]
    # 이전: '설치장소' 제목·'업무개시일' 칸이 있어도 개국이 아니고, 주소는 옮긴 곳
    assert one([["대상국\n(총괄국)", "이전 전", "이전 후", "업무개시일"], ["서울역삼한라\n(서울강남)", "옛길 42", "새길 27", "2027.1.4.(월)"]],
               "우편취급국 설치장소 이전에 관한 고시") == [("서울역삼한라", "이전", "2027-01-04", "", "새길 27")]
    # 본문 '신청사 업무개시', 변경 전 주소는 쓰지 않는다(가평·함평)
    assert one([["대상국", "관서급", "변경 전", "변경 후"], ["제102군사", "출장소", "옛 건물 1", "힐링센터 1층"]], "우체국 설치 장소 이전에 관한 고시",
               "※ 신청사 업무 개시일 : 2026. 9. 22.(화)") == [("제102군사", "이전", "2026-09-22", "", "힐링센터 1층")]
    # 이전+명칭 변경을 줄로 나눈 표(서울명일삼익)
    assert [e[1] for e in one([["대상국\n(총괄국)", "변경 항목", "이전 전", "이전 후", "업무개시일"], ["서울명일삼익", "설치 장소", "옛 1", "새 56", "2025. 12. 1."],
                               [None, "취급국 명칭", "서울명일삼익", "서울길동", None]], "우편취급국 설치장소 이전 및 명칭 변경에 관한 고시")] == ["이전", "명칭 변경"]
    # 폐국+신설 제목인데 표에 구분이 없으면 못 읽음
    assert one([["대상국"], ["소안"]], "별정우체국 폐국 및 우체국 신설에 관한 고시", "폐국일: 2026. 1. 2.") == []
    # '취급국명(수탁자)' 칸: 사람 이름을 남기지 않는다
    assert office("구미낙계\n(아무개)", "취급국명(수탁자)") == "구미낙계" and office("구미낙계\n아무개", "취급국명(수탁자)") == ""
    # 세로로 합쳐진 휴무시간 칸(경인 점심)
    assert lunch_items([["총괄국", "취급국명", "휴무시간"], ["인천", "인천용유동", "12:00~13:00"], ["군포", "의왕신안", None]])[1] == ("의왕신안", "12:00~13:00")
    # 한 줄에 두 곳씩 적은 표(전남)
    assert lunch_items([["국명", "휴무시간", "국명", "휴무시간"], ["장산", "12:00~13:00", "압해", "11:30~12:30"]]) == [("장산", "12:00~13:00"), ("압해", "11:30~12:30")]
    assert not SKIP.search("전남지방우정청 훈령(제644호) 개정 알림(우체국 업무취급 시간에 관한 규정)")  # 점심 목록이 들어 있다
    # '12시 00분' 표기, 바꾸기 전 칸만 남은 표(충청)
    assert lunch_items([["취급국명", "휴무시간"], ["의왕신안", "12시 00분 ~ 13시 00분"]]) == [("의왕신안", "12:00~13:00")]
    assert lunch_items([["취급국명", "기존 휴무시간"], ["대전산내", "12:00~13:00"]]) == []
    # 이전: 이전예정일(업무 중지)이 아니라 업무개시일, 임시청사·현재 장소 주소는 쓰지 않는다(남원산내·안동남선·예천호명)
    assert one([["대상국", "설치장소 현행", "변경", "이전예정일", "신청사 업무개시일"], ["포천관인", "옛 1", "새 2", "‘26.8.1.", "‘26.8.3."]],
               "우체국 설치장소 이전 고시") == [("포천관인", "이전", "2026-08-03", "", "새 2")]
    for old, new in (("임시청사 주소", "이전청사 주소"), ("주소 현재장소", "이전장소")):
        assert one([["대상국", old, new, "업무개시일"], ["안동남선", "옛 1", "새 2", "2026.1.26."]], "신청사 이전에 관한 고시")[0][4] == "새 2"
    got = event_items([["대상국(관서급)", "업무개시일"], ["태백구문소동\n(6급)", "2026.10.6."]], "우체국 설치장소 이전에 관한 고시", "")
    assert got[0]["급"] == "6급"
    assert HOLD.search("우체국폐국연기에관한고시") and HOLD.search("우체국일시휴국") and not HOLD.search("세종연기우체국이전에관한고시")
    # 점심 시행일과 바꾸기 전 시간(세종다정동), 시행 전에만 '이전'을 남긴다
    note = lunch_notes([["취급국명", "변경 전", "변경 후"], ["세종다정동", "11:30~12:30", "12:00 ~ 13:00"]], "2. 시 행 일 : 2026. 12. 21.")["세종다정동"]
    assert note == {"시행일": "2026-12-21", "이전": "11:30~12:30"}
    assert lunch_entry({"시간": "12:00~13:00"}, note, None, "2026-12-11")["이전"] == "11:30~12:30"
    assert "이전" not in lunch_entry({"시간": "12:00~13:00"}, note, None, "2026-12-21")
    assert lunch_entry({"시간": ""}, {"시행일": "2027-01-04"}, {"시간": "12:00~13:00"}, "2026-12-11")["이전"] == "12:00~13:00"
    assert lunch_notes([["취급국명", "휴무시간", "시행일"], ["가가", "12:00~13:00", "2026. 2. 2."], ["나나", None, None]], "")["나나"] == {"시행일": "2026-02-02"}
    assert list(fixed({"가": {"시간": "", "이전": "12:00~13:00"}}, [], {})[0]) == ["가"]
    assert proposal("「점심시간 휴무제 시범운영」에 따른 행정예고\n의견제출") and not proposal("행정예고를 거쳐 고시합니다.")
    assert lunch_notes([["국명", "휴무시간", "시범운영기간"], ["마산합포", "12:00~13:00", "'27.3.8. ∼ 6.7."]], "")["마산합포"] == {"시행일": "2027-03-08"}
    # 명칭 변경의 새 이름: '국명' 칸 둘(화곡), '현재/변경' 칸(안동대학교), 줄로 나눈 표(서울명일삼익)
    new = lambda rows, title, text="": [e.get("새이름") for e in event_items(rows, title, text)]
    assert new([["관서등급", "국명", "한글", "국명"], ["6급", "화곡", "화곡", "서울화곡"]], "우체국 명칭 변경에 따른 고시", "시행일: 2026. 4. 20.") == ["서울화곡"]
    assert new([["우편취급국명", None, "변경일자"], ["현재(~에서)", "변경(~으로)", None], ["안동대학교\n우편취급국", "국립경국대학교\n우편취급국", "2026.1.1."]],
               "우편취급국 명칭 변경에 관한 고시") == ["국립경국대학교"]
    assert new([["대상국", "변경 항목", "이전 전", "이전 후", "업무개시일"], ["서울명일삼익", "설치 장소", "옛 1", "새 56", "2025. 12. 1."],
                [None, "취급국 명칭", "서울명일삼익", "서울길동", None]], "우편취급국 설치장소 이전 및 명칭 변경에 관한 고시") == [None, "서울길동"]
    # 청마다 가장 새 업무취급 시간 훈령만, 행정예고는 뺀다
    assert [r[0] for r in regulations([("1", "d1", "부산지방우정청 훈령 제711호(우체국 업무취급 시간에 대한 규정)"),
                                       ("2", "d2", "부산지방우정청 훈령 제726호(우체국 업무취급 시간에 대한 규정)"),
                                       ("3", "d3", "부산지방우정청 공고(업무취급 시간 훈령 개정 행정예고)")]).values()] == ["2"]
    assert odd("2025-01-01", "2025-12-20") and not odd("2027-01-01", "2026-11-30")

    class Page:  # 바깥선 없는 표(성남수진역): 가로줄 양끝을 세로선으로 넘긴다
        height, width, bbox = 800, 600, (100, 300, 500, 400)
        horizontal_edges = [{"x0": 40, "x1": 560, "top": 300}, {"x0": 36, "x1": 562, "top": 48}]
        vertical_edges = []
        find_tables = lambda self, s: [self]
        crop = lambda self, box: self
        extract_tables = lambda self, s: [s["explicit_vertical_lines"]]
    assert framed(Page()) == [[40, 560]]
    print("OK")


def main():
    lunch, events, failed, check, grades = gather(date.today())
    target = collect.DATA / "offices.json"
    if target.exists():
        old = json.loads(target.read_text(encoding="utf-8"))
        if len(lunch) < len(old["lunch"]) * 0.9 or len(events) < len(old["events"]) * 0.7:
            sys.exit("우체국 자료가 크게 줄었습니다. 기존 파일은 그대로 둡니다.")
    elif not lunch:
        sys.exit("점심시간 자료를 하나도 읽지 못했습니다.")
    official = build.read_json(build.HERE / "offices_list.json", {})  # 조회 도구의 시·군·구 검색과 폐국 판정용
    target.write_text(json.dumps({"lunch": lunch, "events": events, "grades": dict(sorted(grades.items())), "places": official.get("곳", {}), "listed": official.get("기준일", "")}, ensure_ascii=False, indent=1), encoding="utf-8")
    (collect.DATA / "offices_check.txt").write_text("\n".join(check) + "\n", encoding="utf-8")
    print(f"점심시간 {len(lunch)}곳, 개국·폐국 등 {len(events)}건, 읽기 실패 {failed}건, 확인할 것 {len(check)}건(offices_check.txt)")


if __name__ == "__main__":
    if sys.argv[1:2] == ["geo"]:
        make_geo(sys.argv[2])
    elif sys.argv[1:2] == ["list"]:
        make_list(sys.argv[2])
    else:
        test() if sys.argv[1:] == ["test"] else main()
