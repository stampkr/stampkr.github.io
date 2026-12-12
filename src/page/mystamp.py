"""우체국이 파는 '나만의 우표' 소식 목록(mystamp.json)을 만든다.
우정사업본부 공지사항 게시판의 목록 쪽만 읽는다(제목·우체국·작성일·원문 주소). 상세·첨부·그림은 받지 않는다.
가격·수량·판매처는 그림 속에 있는 경우가 많아 읽지 않고, 원문 링크로 안내한다.

실행: uv run --no-project --with mcp==2.3.0 --with olefile==0.47 python -B mystamp.py [test]
"""
import json, re, sys, urllib.parse
from datetime import date, timedelta

import build, collect
from build import server

BOARD = "110/98/3782"  # 전국 공지사항 게시판(조사 때 확인한 주소 형식)
WORDS = ("나만의", "예약판매", "우표첩", "예약접수")
MONTHS = 12  # 최근 12개월만
MAX_PAGES = 12  # 낱말 하나당 읽는 쪽 수 상한(월 2건 안팎이라 넉넉하다)
# 제목에 있으면 우표 판매 소식이 아니다. 애매하면 넣는다
OUT = re.compile(r"업무\s*중지|휴무|채용|수탁|계약\s*해지|환급|당첨|폐국|입찰|택배|소포|쇼핑|농산물|특산|선물세트|예금|보험|편지쓰기|대회")
YEAR = r"(?:(\d{4}|[’'`‘]\s?\d{2})\s*[.년/-]\s*)?"
START = re.compile(YEAR + r"(\d{1,2})\s*[./월-]\s*(\d{1,2})\s*일?\.?")
# 시작일 뒤 '~', 끝에는 연·월이 빠질 수 있다('9.4.', '27')
RANGE = re.compile(YEAR + r"(\d{1,2})\s*[./월-]\s*(\d{1,2})\s*일?\.?\)?\s*[~∼～]\s*" + YEAR + r"(?:(\d{1,2})\s*[./월-]\s*)?(\d{1,2})(?!\d)")


def robots_ok(text):
    """모든 접속자(*) 규칙으로 게시판 목록을 읽어도 되는지. 맞는 규칙 중 가장 긴 것이 이기고, 길이가 같으면 Allow가 이긴다."""
    path = f"/user/bbs/{BOARD}/bbsDataList.do"
    star, after_agent, best = False, False, (-1, True)  # (규칙 길이, 허용 여부)
    for line in text.splitlines():
        key, _, value = line.partition("#")[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            star = (star and after_agent) or value == "*"  # 이름이 줄줄이 이어진 묶음 안에 *가 있으면 그 묶음
            after_agent = True
        elif key in ("allow", "disallow"):
            after_agent = False
            if star and value:
                rule = re.escape(value).replace(r"\*", ".*")
                rule = rule[:-2] + "$" if rule.endswith(r"\$") else rule  # 끝 표시 $
                if re.match(rule, path) and (len(value), key == "allow") > best:
                    best = (len(value), key == "allow")
        else:
            after_agent = False
    return best[1]


def full_year(text, base):
    """'2026', '’26' → 정수. 없으면 base."""
    return base if not text else int(text[-4:] if text[:1].isdigit() else "20" + text[-2:])


def span(m, posted):
    """범위 한 개가 실제 판매 기간(시작, 끝 ISO)으로 맞으면 그 값, 아니면 None.
    연도가 없으면 작성일 연도로 본다(작성일보다 일주일 넘게 앞서면 다음 해)."""
    y1, m1, d1, y2, m2, d2 = m.groups()
    try:
        year = full_year(y1, posted.year)
        start = date(year, int(m1), int(d1))
        if not y1 and start < posted - timedelta(days=7):
            start = date(year + 1, int(m1), int(d1))
        end = date(full_year(y2, start.year), int(m2 or m1), int(d2))
        if not y2 and end < start:
            end = date(end.year + 1, end.month, end.day)
    except ValueError:  # 13월·32일처럼 날짜가 아닌 숫자 범위
        return None
    if not 0 <= (end - start).days <= 120 or abs((start - posted).days) > 240:
        return None
    return start.isoformat(), end.isoformat()


SALE = re.compile(r"판매|예약|신청|접수|주문|기간")
NOT_SALE = re.compile(r"행사|축제|전시|개최")


def labeled(title, m):
    """그 범위가 판매 기간이라고 제목이 밝힌 것만: 괄호 안에 날짜만 있거나, 괄호 안(괄호 밖이면 바로 앞)에 판매·신청 같은 말이 있다.
    '행사'·'개최' 기간이면 버린다."""
    start, end = m.span()
    left, right = title.rfind("(", 0, start), title.find(")", end)
    if left >= 0 and right >= 0 and ")" not in title[left:start]:
        around = title[left + 1:start] + " " + title[end:right]
        bare = not re.search(r"[가-힣A-Za-z]", around)
        return not NOT_SALE.search(around) and (bare or bool(SALE.search(around)))
    before = title[max(0, start - 12):start].split(")")[-1]  # 앞 괄호 안의 말은 이 범위의 것이 아니다
    return bool(SALE.search(before)) and not NOT_SALE.search(before + title[end:end + 6])


def period(title, written):
    """제목의 '판매 기간'을 (시작, 끝) ISO로. 날짜 범위 후보가 정확히 하나일 때만 쓰고, 없거나 둘 이상이면 (None, None).
    틀린 날짜보다 비움이 낫다."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", written):
        return None, None
    posted = date.fromisoformat(written)
    found = {span(m, posted) for m in RANGE.finditer(title) if labeled(title, m)} - {None}  # 같은 기간이 두 번 적힌 것은 하나로 센다
    return found.pop() if len(found) == 1 else (None, None)


def rows(page):
    """목록 HTML에서 [(글번호, 제목, 우체국, 작성일)]. 칸 순서는 번호·지역·제목·작성부서·작성일·조회수."""
    out = {}
    for row in server.pieces(server.uncomment(page), "</tr>"):
        row = row.rpartition("<tr")[2]
        link = re.search(rf"/user/bbs/{BOARD}/bbsDataView/(\d+)\.do[^<>]{{0,500}}>(.*?)</a>", row, re.S)
        if not link:
            continue
        cells = [server.clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        title = server.clean(link[2])
        after = cells[cells.index(title) + 1:] if title in cells else []
        office = after[0] if after else ""
        day = next((c for c in after[1:] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", c)), "")
        out[link[1]] = (link[1], title, office, day)
    return list(out.values())


def keep(title):
    """검색은 본문까지 찾아서(사진 콘테스트 등) 제목에 우표·찾은 낱말이 없으면 뺀다."""
    squash = title.replace(" ", "")
    return not OUT.search(title) and ("우표" in squash or any(w in squash for w in WORDS))


def entry(no, title, office, day):
    start, end = period(title, day)
    # 제목 앞 [ ] 의 우체국이 파는 곳이다(작성부서는 지방우정청일 때가 있다)
    office = (re.match(r"\s*\[([가-힣]+우체국)\]", title) or [0, office])[1]
    office = "우정사업본부" if office == "본부관리자" else office  # 게시판 계정 이름이지 우체국이 아니다
    return {"제목": title, "우체국": office, "지역": build.region(re.sub(r"우체국$", "", office)) if office else "", "작성일": day,
            "원문": f"{server.KP}/user/bbs/{BOARD}/bbsDataView/{no}.do", "판매시작": start, "판매끝": end}


def gather(today):
    """네 낱말로 찾은 목록의 합집합(번호로 중복 제거). 12개월보다 옛 글이 나오면 그 낱말은 멈춘다."""
    cutoff = (today - timedelta(days=365 * MONTHS // 12)).isoformat()
    found = {}
    for word in WORDS:
        for page in range(1, MAX_PAGES + 1):
            query = urllib.parse.urlencode({"pSiteIdx": 155, "page": page, "column": "bbsDataTitleContent", "search": word})
            html = build.retry(lambda: server.fetch(f"{server.KP}/user/bbs/{BOARD}/bbsDataList.do?{query}")).decode("utf-8", "replace")
            if 'id="frmSearch"' not in html:  # 화면 구조가 바뀐 것: 0건이 아니라 고장이다
                raise server.Fail("게시판 화면 구조가 바뀐 것 같습니다")
            got = rows(html)
            new = [r for r in got if r[0] not in found]
            found.update({r[0]: r for r in new})
            if not new or min((r[3] for r in got if r[3]), default="9") < cutoff:
                break
    items = [entry(*r) for r in found.values() if r[3] >= cutoff and keep(r[1])]
    return sorted(items, key=lambda e: (e["작성일"], e["원문"]), reverse=True)


def shrunk(old, new):
    """0건이거나 이전의 절반 아래로 줄면 접속 문제나 화면 변경으로 본다."""
    return not new or new < old * 0.5


def main():
    if collect.offline():
        sys.exit("KR_OFFLINE=1이라 접속하지 않습니다. 기존 파일은 그대로 둡니다.")
    if not robots_ok(build.retry(lambda: server.fetch(f"{server.KP}/robots.txt")).decode("utf-8", "replace")):
        sys.exit("robots.txt가 게시판 목록 접근을 막고 있어 중단합니다.")
    today = date.today()
    items = gather(today)
    target = collect.DATA / "mystamp.json"
    old = len(json.loads(target.read_text(encoding="utf-8"))["건"]) if target.exists() else 0
    if shrunk(old, len(items)):
        sys.exit(f"나만의 우표 자료가 비었거나 크게 줄었습니다({old}→{len(items)}건). 기존 파일은 그대로 둡니다.")
    temp = target.with_suffix(".tmp")
    try:
        temp.write_text(json.dumps({"기준일": today.isoformat(), "건": items}, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)  # 쓰다 실패해도 임시 파일을 남기지 않는다
    print(f"나만의 우표 소식 {len(items)}건(기간을 제목에서 읽은 것 {sum(1 for e in items if e['판매시작'])}건)")


def test():
    # 기간 읽기: 연도가 있는 쓰임·없는 쓰임·끝의 월 생략·읽으면 안 되는 쓰임
    assert period("[동천안우체국] 나만의 우표 예약판매 안내 (11/6 ~ 11/27)", "2026-11-06") == ("2026-11-06", "2026-11-27")
    assert period("<행운의 우표> 예약 판매 안내 (신청기간 : `26. 8. 13. ~ 9. 4.)", "2026-08-13") == ("2026-08-13", "2026-09-04")
    assert period("예약판매 2026.09.21 ~ 10.9", "2026-09-21") == ("2026-09-21", "2026-10-09")
    assert period("예약접수 12/20~1/10 안내", "2026-12-15") == ("2026-12-20", "2027-01-10")  # 해를 넘는 기간
    assert period("예약판매 3.2~15", "2026-03-02") == ("2026-03-02", "2026-03-15")  # 끝의 월 생략
    assert period("예약판매 안내", "2026-03-02") == (None, None)  # 기간 없음
    assert period("나만의 우표 11/6 판매", "2026-11-06") == (None, None)  # 날짜 하나만: 비움
    assert period("예약판매 13/45 ~ 14/50", "2026-03-02") == (None, None)  # 없는 날짜
    assert period("예약판매 (1/5 ~ 1/20)", "2026-11-06") == ("2027-01-05", "2027-01-20")  # 작성일보다 앞선 달은 다음 해
    assert period("예약판매 (1/5 ~ 1/20)", "2026-03-30") == (None, None)  # 작성일과 9개월 넘게 떨어지면 비움
    assert period("예약판매 (3/2 ~ 3/15)", "") == (None, None)
    assert period("예약판매 (1/5 ~ 1/20 행사) 신청 5/6 ~ 5/27", "2026-05-06") == ("2026-05-06", "2026-05-27")  # 무관한 범위가 앞: 작성일과 멀어 후보가 아니다
    assert period("예약판매 (1/5 ~ 1/20 행사) 신청 11/6 ~ 11/27", "2026-11-06") == ("2026-11-06", "2026-11-27")  # 행사 기간은 빼고 신청 기간만 읽는다
    assert period("나만의 우표 11/6 ~ 11/20 (사전 11/8 ~ 11/27)", "2026-11-06") == (None, None)  # 후보 둘: 비움
    assert period("예약판매 11/6 ~ 11/27 (11/6 ~ 11/27)", "2026-11-06") == ("2026-11-06", "2026-11-27")  # 같은 기간 반복은 하나
    assert period("나만의 우표 13/40 ~ 14/50", "2026-11-06") == (None, None)  # 날짜가 아닌 범위
    assert period("예약판매 규격 13/40 ~ 14/50, 기간 11/6 ~ 11/27", "2026-11-06") == ("2026-11-06", "2026-11-27")  # 날짜 아닌 범위는 후보가 아님  # 작성일을 모르면 연도를 못 정한다
    assert period("예약판매 (1/5 ~ 1/20 행사)", "2026-11-06") == (None, None)  # 행사 기간은 판매 기간이 아니다
    assert period("축제 1/5 ~ 1/20 기념 나만의 우표", "2026-11-06") == (None, None)  # 판매·신청이라는 말이 없으면 비움
    assert entry("1", "페이커 우표", "본부관리자", "2026-10-22")["우체국"] == "우정사업본부"
    # 제외 규칙: 우표와 무관한 공지만 뺀다. 애매하면 넣는다
    assert not keep("서울반포4동우편취급국 업무중지 안내") and not keep("추석 택배 예약접수 안내") and not keep("우체국 직원 채용 공고")
    assert not keep("부산우체국 취미우표 통신판매 계약해지 및 환급대상자 명단")
    assert not keep("[반려동물과 함께 한 강원 여행] 사진 콘테스트 개최") and keep("페이커 기념우표 상품 및 판매처 안내")
    assert keep("나만의 우표 예약판매 안내") and keep("우표첩 예약판매") and keep("예약판매 안내") and keep("행운의 우표 예약 판매 안내")
    # 목록 읽기: 가짜 목록(칸 순서 번호·지역·제목·작성부서·작성일·조회수), 쪽 경계의 중복 줄
    def tr(no, title, office, day):
        return (f'<tr><td>{no}</td><td>충청</td><td class="al bbsTitle"><a href="/user/bbs/{BOARD}/bbsDataView/{no}.do?page=1" '
                f'class="list_bbsDataTitle"> {title} </a></td><td>{office}</td><td>{day}</td><td>10</td></tr>')
    page = "<table>" + tr(100102308, "[동천안우체국] 나만의 우표 예약판매 안내 (11/6 ~ 11/27)", "동천안우체국", "2026-11-06") + \
        tr(100102308, "[동천안우체국] 나만의 우표 예약판매 안내 (11/6 ~ 11/27)", "동천안우체국", "2026-11-06") + tr(7, "채용 안내", "함안우체국", "2026-01-02") + "</table>"
    got = rows(page)
    assert [r[0] for r in got] == ["100102308", "7"] and got[0][2:] == ("동천안우체국", "2026-11-06"), got
    e = entry(*got[0])
    assert e["지역"] == "충남" and e["판매시작"] == "2026-11-06" and e["원문"].endswith(f"/{BOARD}/bbsDataView/100102308.do"), e
    assert entry("1", "예약판매 안내", "", "2026-01-02")["우체국"] == "" and entry("1", "[제주우체국] 예약판매", "제주지방우정청", "2026-01-02")["우체국"] == "제주우체국"
    assert entry("1", "부산영도우체국 [이야기] 예약판매", "부산영도우체국", "2026-01-02")["우체국"] == "부산영도우체국"
    # 급감 방지: 처음(이전 0건)에도 0건이면 실패, 이전의 절반 아래로 줄어도 실패
    assert shrunk(0, 0) and shrunk(20, 0) and shrunk(20, 9) and not shrunk(20, 10) and not shrunk(0, 3)
    # robots: 모두에게 열린 규칙은 통과, 목록을 막으면 거짓(Googlebot 전용 막기는 상관없다)
    assert robots_ok("User-agent: *\nAllow: /\nUser-agent: Googlebot\nDisallow: /*bbs*\n")
    assert not robots_ok("User-agent: *\nDisallow: /user/bbs/\n") and not robots_ok("User-agent: *\nDisallow: /\n")
    assert robots_ok(f"User-agent: *\nDisallow: /\nAllow: /user/bbs/{BOARD}/\n")  # 넓은 Disallow + 구체적 Allow: 긴 규칙이 이긴다
    assert not robots_ok(f"User-agent: *\nAllow: /\nDisallow: /user/bbs/{BOARD}/\n")  # 반대: 구체적 Disallow
    assert robots_ok("User-agent: *\nDisallow: /user/bbs/\nAllow: /user/bbs/\n")  # 같은 길이면 Allow
    assert not robots_ok("User-agent: Googlebot\nUser-agent: *\nDisallow: /user/\n") and robots_ok("User-agent: *\nAllow: /\n\nUser-agent: Googlebot\nUser-agent: Bingbot\nDisallow: /\n")
    assert not robots_ok("User-agent: *\nDisallow: /*bbs*  # 주석\n") and robots_ok("User-agent: *\nDisallow: /*.pdf$\n")
    print("OK")


if __name__ == "__main__":
    test() if sys.argv[1:] == ["test"] else main()
