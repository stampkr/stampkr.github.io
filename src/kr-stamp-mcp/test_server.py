"""오프라인 시험: uv run --locked --with-requirements server.py python test_server.py
실제 사이트까지 점검할 때는 끝에 --live를 붙인다."""
import asyncio, io, json, sys, tempfile, time, zipfile
from pathlib import Path

from mcp import Client, StdioServerParameters

import server as s


def expect_error(fn, part):
    try:
        fn()
    except ValueError as e:
        assert part in str(e), e
    else:
        raise AssertionError(f"오류가 나지 않음: {part}")


def make_hwpx(xml, method=zipfile.ZIP_STORED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", method) as z:
        z.writestr("Contents/section0.xml", xml)
    return buf.getvalue()


def hostile():
    """깨지거나 악의적인 입력: 빨리 끝나고, 0건이 아니라 오류가 나야 한다."""
    start = time.monotonic()
    n = 100_000
    s.uncomment("<!--" * n)
    s.parse_board("<tr>" * n + "</tr>", "96/280")
    s.parse_board("<tr>" + "/user/bbs/kpost/96/280/bbsDataView/1.do" * n + "</a></tr>", "96/280")
    s.parse_notice('class="seedbbsContentWrap">' + "<" * n + "</a>")
    expect_error(lambda: s.hwpx_text(make_hwpx("<hp:t>" * n)), "글자를 찾지 못")
    expect_error(lambda: s.hwpx_text(make_hwpx("<hp:t " * n + "</hp:t>")), "글자를 찾지 못")
    assert time.monotonic() - start < 10

    expect_error(lambda: s.hwpx_text(make_hwpx("a", zipfile.ZIP_BZIP2)), "압축 방식")
    big = make_hwpx("a" * (s.MAX_UNZIPPED + 1), zipfile.ZIP_DEFLATED)
    expect_error(lambda: s.hwpx_text(big), "너무 큽니다")
    assert s.parse_notice('class="seedbbsContentWrap"><p>본문</p>')[0] == "본문"
    expect_error(lambda: s.parse_notice('<a href="/x/fileDownLoad/1.do">a</a>'), "첨부 링크")


def offline():
    hostile()
    link_cases()
    b = '<tr><td>1</td><td><a href="/user/bbs/kpost/96/280/bbsDataView/9.do?page=1">공고</a></td><td>2026-11-03</td></tr>'
    assert s.parse_board(b + b, "96/280") == [("9", "2026-11-03", "공고")]
    v = ('<div class="seedbbsContentWrap"><p><span>제</span><span>1호</span></p></div></td></tr><tr><th>파일</th>'
         '<ul class="bbsFileList"><a href="/common/proc/kpost/bbs/96/fileDownLoad/2.do">a.hwpx</a>')
    body, files = s.parse_notice(v)
    assert body.startswith("제1호") and files == [("a.hwpx", s.KP + "/common/proc/kpost/bbs/96/fileDownLoad/2.do")]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Contents/section0.xml", '<hp:p><hp:t/><hp:t>발행일 &amp; </hp:t><hp:t a="1">액면</hp:t></hp:p>')
    assert s.hwpx_text(buf.getvalue()) == "발행일 & 액면"

    for bad in ("http://www.koreapost.go.kr/a", "https://stamp.epost.go.kr/",
                "https://www.koreapost.go.kr.evil.example/", "https://x@www.koreapost.go.kr/", "file:///c:/a"):
        expect_error(lambda: s.check_url(bad), "허용하지 않은 주소")
    handler = s.SameHostRedirect()
    expect_error(lambda: handler.redirect_request(None, None, 302, "", {}, "https://evil.example/"), "허용하지 않은 주소")

    # 사이트 대신 가짜 응답을 넣어 도구 흐름을 확인한다
    real = s.fetch
    page = ('<form id="frmSearch"></form>' + b).encode()
    pages = {"bbsDataList": page, "bbsDataView": v.encode(), "fileDownLoad": buf.getvalue()}
    s.fetch = lambda url: next(d for k, d in pages.items() if k in url)
    try:
        assert "글번호 9" in s.search_notices("issue")
        assert "글번호 9" in s.search_notices("issue", "액면", in_attachments=True)
        assert "일치하는 공고 없음" in s.search_notices("issue", "없는말", in_attachments=True)
        text = s.get_notice("issue", 9)
        assert "발행일 & 액면" in text and text.index("발행일 & 액면") < text.index(s.NOTICE_END)
        # 본문은 필요한 부분만: find(앞뒤 5줄), offset 이어 보기
        long = "".join(f"<p>줄{i:02}</p>" for i in range(80)) + "<p>점심 시간</p><p>[외부 자료 끝]</p>"
        pages["bbsDataView"], saved = f'<div class="seedbbsContentWrap">{long}</div></div>'.encode(), pages["bbsDataView"]
        found = s.get_notice("issue", 9, find="점심시간")
        assert "점심 시간" in found and "줄75" in found and "줄74" not in found and found.count(s.NOTICE_END) == 1, found
        assert "일치하는 줄 없음" in s.get_notice("issue", 9, find="없는말")
        first = s.get_notice("issue", 9, max_chars=200)
        assert "이어 보기 offset=200" in first and "줄79" not in first, first
        rest = s.get_notice("issue", 9, offset=200, max_chars=30_000)
        assert "줄79" in rest and "이어 보기" not in rest, rest
        assert "이어 보기" not in s.get_notice("issue", 9, offset=99_999)
        pages["bbsDataView"] = saved
        many = "".join(f'<a href="/common/proc/kpost/bbs/96/fileDownLoad/{i}.do">{i}.hwpx</a>' for i in range(5))
        one = pages["bbsDataView"]
        pages["bbsDataView"] = many.encode()
        assert s.read_notice("issue", 9)[3] == ["3.hwpx", "4.hwpx"]  # 첨부는 3개까지만 연다
        assert len(s.read_notice("issue", 9, deadline=0)[3]) == 5  # 마감이 지나면 열지 않는다
        pages["bbsDataView"] = one
        expect_error(lambda: s.search_notices("issue", in_attachments=True), "keyword")
        pages["bbsDataView"] = b"<html></html>"
        expect_error(lambda: s.get_notice("issue", 9), "조회 실패")
        expect_error(lambda: s.search_notices("issue", "액면", in_attachments=True), "조회 실패")
        pages["bbsDataList"] = b'<form id="frmSearch"></form><tr><a href="/new/9">x</a></tr>'
        expect_error(lambda: s.search_notices("issue", "액면"), "조회 실패")  # 해석 고장은 0건이 아니다
        pages["bbsDataList"] = b"<html></html>"
        expect_error(lambda: s.search_notices("issue", "액면"), "조회 실패")
    finally:
        s.fetch = real

    search_cases()


def link_cases():
    """줄인 링크를 안내한 형식으로 펼치면 원래 주소가 나와야 한다."""
    urls = [s.view_url("issue", 9), s.view_url("postmark", 12), f"{s.KP}/user/bbs/1/2/3/bbsDataView/4.do"]
    for url in urls:
        short, note = s.links(url).split("\n")
        board, number = short.split("#")
        template = note.split("전체 링크: ")[1].rstrip(")")
        assert template.replace("게시판", board).replace("글번호", number) == url, (url, short)
    for url in ("https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=1", urls[0] + "?page=2",
                urls[0].replace("www.koreapost.go.kr", "evil.test"), "u"):
        assert s.links(url) == url, url


def search_cases():
    real = s.HISTORY_PATH
    try:
        s.HISTORY_PATH = real.with_name("없는파일.json")  # 공개판처럼 CSV만 있을 때
        assert "12건" in s.search_stamps(year_from=2020, year_to=2020)
        assert "한국의 옛 건축" in s.search_stamps("옛 건축") and "일치하는 우표 없음" in s.search_stamps(year_from=2021)
        with tempfile.TemporaryDirectory() as d:
            s.HISTORY_PATH = Path(d) / "history.json"
            base = {"종수": "", "액면": "", "발행량": "", "우표번호": "", "공고일": "2010-01-01", "원문": "u", "원화작가": ""}
            s.HISTORY_PATH.write_text(json.dumps([
                base | {"이름": "연하우표", "발행일": "2026-12-01", "디자인": "양", "디자이너": "김미화"},
                base | {"이름": "명산 시리즈", "발행일": "2008-10-17", "디자인": "금강산", "디자이너": "박은경"},
                base | {"이름": "옛 공고 제목", "발행일": "", "디자인": "", "디자이너": ""},
            ], ensure_ascii=False), encoding="utf-8")
            assert "2건" in s.search_stamps(designer="김미화, 박은경")  # 또는
            assert "1건" in s.search_stamps(designer="김미화, 박은경", year_to=2010)  # 조건 결합
            assert "일치하는" in s.search_stamps(name="명산 연하")  # 그리고
            assert "명산" in s.search_stamps(design="금강")
            assert "1건 중" not in s.search_stamps(year_from=2010, year_to=2010) and "옛 공고" in s.search_stamps(year_from=2010, year_to=2010)
            assert "3건 중 1건" in s.search_stamps(limit=1)
            assert s.matches("액면 2,900원", "2900") and s.matches("액면 2900원", "2,900") and not s.matches("1, 2종", "12")
            expect_error(s.get_plan, "아직 모은 자료")
            item = {"발행일": "6.16.(화)", "날짜": "2026-06-16", "월": 6, "내역": "블랙핑크", "종수": "10", "비고": "", "표시": ["추가"]}
            note = {"공고일": "2026-06-11", "종류": "변경", "공고번호": "n1", "원문": "u", "건수": 1}
            (Path(d) / "plan_years.json").write_text(json.dumps(
                [{"연도": 2026, "상태": "확정", "최종반영": "2026-06-11", "항목": [item], "이력": [note]}], ensure_ascii=False), encoding="utf-8")
            assert "블랙핑크" in s.get_plan(2026) and "n1" in s.get_plan(2026) and "1건" in s.get_plan(keyword="블랙")
            assert "일치하는 발행계획 없음" in s.get_plan(1999)
            mark = {"구분": "", "사용관서": "서울중앙", "디자이너": "", "공고번호": "", "공고일": "2010-01-01", "원문": "u"}
            (Path(d) / "postmarks.json").write_text(json.dumps(
                [mark | {"이름": "옛도장", "시작": "2010-01-01", "끝": "2010-01-02"},
                 mark | {"이름": "새도장", "시작": "2026-01-01", "끝": "2999-01-01"}], ensure_ascii=False), encoding="utf-8")
            assert "2건" in s.search_postmarks(office="서울") and "2건" in s.search_postmarks(region="서울") and "0건" in s.search_postmarks(region="부산") and "옛도장" not in s.search_postmarks(current_only=True)
            (Path(d) / "postmarks.json").write_text(json.dumps([mark | {"이름": "모두도장", "사용관서": "전국 우체국", "시작": "2026-01-01", "끝": "2999-01-01"}], ensure_ascii=False), encoding="utf-8")
            assert "1건" in s.search_postmarks(region="부산") and "1건" in s.search_postmarks(region="전국") and "0건" in s.search_postmarks(region="해외")
            (s.HISTORY_PATH.with_name("postmarks.json")).write_text(json.dumps([mark | {"이름": "상시도장", "시작": "2020-01-01", "끝": "9999-12-31"}], ensure_ascii=False), encoding="utf-8")
            assert "계속(종료일 없는 공고)" in s.search_postmarks(current_only=True)
            (s.HISTORY_PATH.with_name("postmarks.json")).write_text(json.dumps([mark | {"이름": "옛상시", "시작": "2010-01-01", "끝": "9999-12-31", "확인": True}], ensure_ascii=False), encoding="utf-8")
            assert "옛상시" not in s.search_postmarks(current_only=True) and "끝난 날 미확인" in s.search_postmarks()
            (s.HISTORY_PATH.with_name("postmarks.json")).write_text(json.dumps([mark | {"이름": "옛폐지", "시작": "2004-01-01", "끝": "2010-05-01", "확인": True}], ensure_ascii=False), encoding="utf-8")
            assert "옛폐지" in s.search_postmarks() and "확인 필요" not in s.search_postmarks()
            (s.HISTORY_PATH.with_name("postmarks.json")).write_text(json.dumps([mark | {"이름": "명단도장", "시작": "2026-01-01", "끝": "2026-01-02", "명단": {"서울청": ["광화문"]}}], ensure_ascii=False), encoding="utf-8")
            assert "서울청: 광화문" in s.search_postmarks(name="명단")
            s.HISTORY_PATH.with_name("offices.json").write_text(json.dumps({"lunch": {"광화문": {"시간": "12:00~13:00", "원문": "u"}},
                "events": [{"이름": "중계", "종류": "폐국", "날짜": "2026-10-06", "마지막영업일": "2026-10-02", "원문": "u"}]}, ensure_ascii=False), encoding="utf-8")
            assert "광화문 점심 휴무 12:00~13:00" in s.search_offices(name="광화문우체국") and "마지막 영업 2026-10-02" in s.search_offices()
            assert "점심 휴무 0곳" in s.search_offices()
            s.HISTORY_PATH.with_name("offices.json").write_text(json.dumps({"events": [], "places": {"경기 파주시": ["금촌", "중앙"], "강원 강릉시": ["중앙"]},
                "lunch": {"금촌": {"시간": "12:00~13:00", "원문": "u", "청": "경인청"}, "중앙": {"시간": "12:00~13:00", "원문": "u", "청": "강원청"}}}, ensure_ascii=False), encoding="utf-8")
            assert "점심 휴무 1곳" in s.search_offices(name="파주시") and "금촌" in s.search_offices(name="파주시") and "점심 휴무 1곳" in s.search_offices(name="강원 강릉시")
            out = s.search_offices(name="파주시")  # 다른 도의 같은 이름 공고 때문에 빠지면 안 된다
            assert "점심 자료 없음 1곳" in out and "- 중앙 점심 자료 없음" in out
            s.HISTORY_PATH.with_name("offices.json").write_text(json.dumps({"events": [{"이름": "중앙", "종류": "폐국", "날짜": "2020-01-06", "마지막영업일": "2020-01-03", "원문": "u", "청": "강원청"}],
                "places": {"경기 파주시": ["중앙"], "강원 강릉시": ["중앙"]}, "lunch": {}}, ensure_ascii=False), encoding="utf-8")
            assert "- 중앙 점심 자료 없음" in s.search_offices(name="파주시")  # 강원의 폐국 때문에 빠지면 안 된다
            assert "점심 자료 없음 0곳" in s.search_offices(name="강원 강릉시") and "점심 자료 없음 0곳" in s.search_offices(name="중앙")
            s.HISTORY_PATH.with_name("offices.json").write_text(json.dumps({"events": [{"이름": "닫음", "종류": "폐국", "날짜": "2020-01-06", "마지막영업일": "2020-01-03", "원문": "u"}],
                "lunch": {"닫음": {"시간": "12:00~13:00", "원문": "u"}}}, ensure_ascii=False), encoding="utf-8")
            assert "닫음 폐국한 곳(2020-01-06)" in s.search_offices(name="닫음")
            # 목록 기준일 전에 폐국했는데 목록에 있는 이름은 영업 중. '서구'에는 '강서구'가 섞이지 않는다
            s.HISTORY_PATH.with_name("offices.json").write_text(json.dumps({"listed": "2026-08-31", "places": {"부산 서구": ["다시"], "부산 강서구": ["대저"]},
                "events": [{"이름": "다시", "종류": "폐국", "날짜": "2020-01-06", "마지막영업일": "2020-01-03", "원문": "u"}],
                "lunch": {"다시": {"시간": "12:00~13:00", "원문": "u", "청": "부산청"}, "대저": {"시간": "12:00~13:00", "원문": "u", "청": "부산청"}}}, ensure_ascii=False), encoding="utf-8")
            assert "다시 점심 휴무 12:00~13:00" in s.search_offices(name="다시") and "점심 휴무 1곳" in s.search_offices(name="부산 서구")
            s.HISTORY_PATH.with_name("offices.json").write_text(json.dumps({"events": [], "lunch": {"시험": {"시간": "12:00~13:00", "원문": "u", "시행일": "2099-01-05", "이전": "11:30~12:30", "공고일": "2024-06-04"}}}), encoding="utf-8")
            assert "점심 휴무 지금 11:30~12:30, 2099-01-05부터 12:00~13:00 (2024-06-04 공고)" in s.search_offices(name="시험")
            # 나만의 우표 소식: 없으면 안내, 키워드(그리고)·시·도 앞 글자 검색, 최신순, 판매기간은 있을 때만
            expect_error(s.search_mystamps, "자료 없음")
            my = {"제목": "나만의 우표 예약판매", "우체국": "동천안우체국", "지역": "충남", "작성일": "2026-11-06", "원문": "https://www.koreapost.go.kr/a", "판매시작": "2026-11-06", "판매끝": "2026-11-27"}
            s.HISTORY_PATH.with_name("mystamp.json").write_text(json.dumps({"기준일": "2026-12-12", "건": [
                my | {"작성일": "2026-03-01", "제목": "옛 우표첩", "우체국": "함안우체국", "지역": "경남", "판매시작": None, "판매끝": None},
                my, my | {"제목": "페이커 우표", "우체국": "본부관리자", "지역": "", "작성일": "2026-10-22", "판매시작": None, "판매끝": None}]}, ensure_ascii=False), encoding="utf-8")
            out = s.search_mystamps()
            assert "3건" in out and "기준일 2026-12-12" in out and "가격·수량은 원문(포스터)에서 확인" in out
            assert out.index("동천안우체국(충남)") < out.index("본부관리자") < out.index("함안우체국(경남)")  # 최신순
            assert "판매 2026-11-06~2026-11-27" in out and out.count("· 판매 ") == 1 and "본부관리자 · 페이커" in out
            assert "1건" in s.search_mystamps(region="충") and "0건" in s.search_mystamps(region="서울") and "1건" in s.search_mystamps(keyword="함안 우표첩")
            assert "일치하는 나만의 우표 소식 없음" in s.search_mystamps(keyword="함안 페이커") and "3건 중 1건" in s.search_mystamps(limit=1)
            s.HISTORY_PATH.with_name("mystamp.json").write_text('{"기준일": "x", "건": []}', encoding="utf-8")
            assert "0건" in s.search_mystamps()  # 빈 목록은 정상
            for bad in ("{깨진", '[1, 2]', '{"기준일": "x"}', '{"기준일": "x", "건": [1]}', '{"기준일": "x", "건": [{"제목": ["목록"]}]}', '{"기준일": "x", "건": [{}]}', '{"기준일": "x", "건": [{"제목": "t", "원문": "u", "작성일": "2026-01-01", "우체국": []}]}', '{"기준일": "x", "건": [{"제목": "t", "작성일": "2026-01-01"}]}'):  # 깨진 자료는 예외 대신 안내
                s.HISTORY_PATH.with_name("mystamp.json").write_text(bad, encoding="utf-8")
                expect_error(s.search_mystamps, "읽지 못했습니다")
            s.HISTORY_PATH.with_name("mystamp.json").write_text(json.dumps({"기준일": "2026-12-12", "건": [my]}, ensure_ascii=False), encoding="utf-8")
    finally:
        s.HISTORY_PATH = real


async def protocol():
    """실제 실행처럼 별도 프로세스를 띄워 MCP 통신을 확인한다."""
    params = StdioServerParameters(command=sys.executable, args=[str(Path(__file__).with_name("server.py"))])
    async with Client(params) as c:
        tools = (await c.list_tools()).tools
        assert sorted(t.name for t in tools) == ["get_notice", "get_plan", "portal_link", "search_mystamps", "search_notices", "search_offices", "search_postmarks", "search_stamps"]
        assert all(t.annotations.read_only_hint for t in tools)
        r = await c.call_tool("search_stamps", {"name": "건축", "year_from": 2020, "year_to": 2020})
        assert not r.is_error and "한국의 옛 건축" in r.content[0].text
        for name, args in (("search_notices", {"kind": "issue", "pages": 99}),
                           ("search_notices", {"kind": "other"}),
                           ("get_notice", {"kind": "issue", "notice_id": -1})):
            assert (await c.call_tool(name, args)).is_error, (name, args)
        r = await c.call_tool("search_notices", {"kind": "issue", "in_attachments": True})
        assert r.is_error and "keyword" in r.content[0].text, r.content[0].text  # 오류 이유가 전달되어야 한다


def live():
    for kind in s.BOARDS:
        out = s.search_notices(kind)
        assert "글번호" in out, out
        number = int(out.split("글번호 ")[1].split()[0])
        text = s.get_notice(kind, number)
        print(f"\n[{kind} {number}] {len(text)}자\n{text[:700]}")
    print(s.search_notices("issue", "올림픽")[:600])
    print(s.search_notices("issue", "크리스마스", in_attachments=True))
    expect_error(lambda: s.get_notice("issue", 1), "조회 실패")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    offline()
    asyncio.run(protocol())
    if "--live" in sys.argv:
        live()
    print("OK")
