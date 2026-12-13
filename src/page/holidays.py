"""한국천문연구원 특일 정보에서 평일 공휴일(올해·다음 해)을 받아 holidays.json에 적는다. 인증키는 환경변수 DATA_GO_KR_KEY.

실행: python -B holidays.py [test]
실패해도 0으로 끝내고 '오류'를 적는다. 화면은 공개 중인 목록을 잇고, watch.py가 알린다.
출력과 파일은 공개 저장소의 실행 기록에 남으므로 요청 주소(인증키)와 응답 글은 어디에도 쓰지 않는다.
"""
import io, json, os, sys, urllib.error, urllib.parse, urllib.request
from datetime import date, datetime
from pathlib import Path

OUT = Path(__file__).with_name("holidays.json")
URL = "https://apis.data.go.kr/B090041/openapi/service/SpcdeInfoService/getRestDeInfo"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):  # 인증키가 다른 주소로 따라가지 않게 한다
        return None


def download(key, year):
    query = urllib.parse.urlencode({"serviceKey": urllib.parse.unquote(key), "solYear": year, "numOfRows": 100, "_type": "json"})
    with urllib.request.build_opener(NoRedirect).open(f"{URL}?{query}", timeout=30) as r:
        return r.read(1_000_000).decode("utf-8", "replace")


def parse(text):
    """토·일이 아닌 쉬는 날. 정상 응답이 아니면 예외."""
    response = json.loads(text)["response"]
    if response["header"]["resultCode"] != "00":
        raise ValueError
    items = response["body"]["items"]  # 없으면 "", 1건이면 객체 하나
    items = items["item"] if items else []
    if isinstance(items, dict):
        items = [items]
    days = [datetime.strptime(str(i["locdate"]), "%Y%m%d").date() for i in items if i["isHoliday"] == "Y"]
    return [d.isoformat() for d in days if d.weekday() < 5]


def collect(key, today, get=download):
    if not key:
        return {"days": [], "오류": "인증키 없음"}
    days = []
    try:
        for year in (today.year, today.year + 1):
            found = parse(get(key, year))
            if not found and year == today.year:  # 올해가 비는 일은 없다. 다음 해는 발표 전이면 빌 수 있다
                raise ValueError
            days += found
    except urllib.error.HTTPError as e:
        return {"days": [], "오류": f"HTTP {int(e.code)}"}
    except Exception as e:  # 예외 글에 주소가 섞일 수 있어 종류만 남긴다
        return {"days": [], "오류": type(e).__name__}
    return {"days": sorted(set(days)), "오류": ""}


def test():
    def body(items, code="00"):
        return json.dumps({"response": {"header": {"resultCode": code}, "body": {"items": items}}})
    day = lambda d, rest="Y": {"locdate": d, "isHoliday": rest}
    assert parse(body({"item": [day(20261225), day(20261226), day(20261224, "N")]})) == ["2026-12-25"]  # 토요일·안 쉬는 날 제외
    assert parse(body({"item": day(20270101)})) == ["2027-01-01"] and parse(body("")) == []
    for bad in (body("", "30"), "<OpenAPI_ServiceResponse/>", "{}"):
        try:
            parse(bad)
            raise AssertionError(bad)
        except (ValueError, KeyError):
            pass
    today, key = date(2026, 12, 13), "ab+cd/ef=="
    got = collect(key, today, lambda k, y: body({"item": day(20261225)}) if y == 2026 else body(""))
    assert got == {"days": ["2026-12-25"], "오류": ""}

    def fail(error):
        def get(k, y):
            raise error
        return collect(key, today, get)
    for error, want in ((urllib.error.HTTPError(URL + "?serviceKey=" + key, 403, key, {}, io.BytesIO()), "HTTP 403"),
                        (OSError(URL + "?serviceKey=" + key), "OSError")):
        got = fail(error)
        assert got == {"days": [], "오류": want} and key not in json.dumps(got), got
    assert collect(key, today, lambda k, y: body(""))["오류"] == "ValueError"
    assert collect("", today)["오류"] == "인증키 없음"
    assert NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.test") is None
    print("OK")


def main():
    got = collect(os.environ.get("DATA_GO_KR_KEY", "").strip(), date.today())
    OUT.write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
    print(f"공휴일 {len(got['days'])}일" + (f", 못 읽음({got['오류']})" if got["오류"] else ""))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    test() if sys.argv[1:] == ["test"] else main()
