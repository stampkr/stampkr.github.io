"""서버 갱신 뒤 점검. 실패로 끝나면 GitHub가 메일로 알린다(화면은 이미 올라간 뒤).

실행: python -B watch.py [test]
- 이번 갱신에서 우체국 자료를 못 읽었는가 (서버의 update.log는 실행마다 새로 생긴다)
- 손으로 넣은 법제처 훈령(offices_fix.json)보다 새 규정이 나왔는가
- 특일 정보에서 공휴일을 받았는가(holidays.json)
- 화면의 공휴일 목록(template.html + 받은 날)이 곧 끝나는가
"""
import json, re, sys, urllib.parse, urllib.request
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
FAILED = ("우체국 자료 갱신 실패", "나만의 우표 자료 갱신 실패")  # update.py가 남기는 말


def newer(rule, page):
    """법제처의 규정 이름 주소는 늘 현행본을 보여준다. 번호를 못 찾으면 None."""
    now = re.search(r'admRulSeq\s*:\s*"(\d+)"', page)
    return now and now[1] != rule["원문"].rsplit("=", 1)[1]


def holidays_due(html, today, extra=()):
    """공휴일 목록 마지막 해의 7월(다음 해 월력요항이 나온 뒤)부터 더하라고 알린다."""
    listed = re.search(r"const HOLIDAYS = new Set\(\[(.*?)\]\)", html, re.S)[1]
    last = max(int(y) for y in re.findall(r'"(20\d\d)-\d\d-\d\d"', listed) + [d[:4] for d in extra])
    return last if today >= date(last, 7, 1) else None


def main():
    problems = []
    log = HERE / "update.log"
    last = log.read_text(encoding="utf-8", errors="replace").rsplit("\n== ", 1)[-1] if log.exists() else ""  # 마지막 실행분만
    problems += [f"{word}. 실행 기록을 확인하세요." for word in FAILED if word in last]
    for rule in json.loads((HERE / "offices_fix.json").read_text(encoding="utf-8")).get("훈령", []):
        url = "https://www.law.go.kr/" + urllib.parse.quote("행정규칙/" + rule["이름"].replace(" ", ""))
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                changed = newer(rule, r.read().decode("utf-8", "replace"))
        except OSError as e:
            changed = None
            print(f"::warning::법제처 접속 실패({rule['청']}): {e}")
        if changed:
            problems.append(f"{rule['청']} 점심 훈령이 새로 나왔습니다: {url}")
        elif changed is None:
            print(f"::warning::{rule['청']} 훈령의 현행 번호를 확인하지 못했습니다.")
        else:
            print(f"{rule['청']} 훈령 변동 없음")
    got = HERE / "holidays.json"
    got = json.loads(got.read_text(encoding="utf-8")) if got.exists() else {"days": [], "오류": "실행 안 됨"}
    if got["오류"]:
        problems.append(f"공휴일 자료를 못 받았습니다(이전 목록 사용): {got['오류']}")
    if last_year := holidays_due((HERE / "template.html").read_text(encoding="utf-8"), date.today(), got["days"]):
        problems.append(f"공휴일 목록이 {last_year}년까지입니다. 월력요항을 보고 template.html의 HOLIDAYS를 더하세요.")
    for p in problems:
        print("::error::" + p)
    sys.exit(bool(problems))


def test():
    rule = {"원문": "https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=111"}
    assert newer(rule, 'var p = {admRulSeq:"111", a:1}') is False
    assert newer(rule, 'var p = {admRulSeq:"222"}') is True
    assert newer(rule, "<html>점검 중</html>") is None
    listed = 'const HOLIDAYS = new Set(["2026-12-25",\n "2027-01-01"]);'
    assert holidays_due(listed, date(2027, 6, 30)) is None and holidays_due(listed, date(2027, 7, 1)) == 2027
    assert holidays_due(listed, date(2027, 7, 1), ["2028-01-03"]) is None
    assert holidays_due((HERE / "template.html").read_text(encoding="utf-8"), date(2030, 1, 1)) >= 2027  # 실제 화면에서 목록을 찾는다
    print("OK")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    test() if sys.argv[1:] == ["test"] else main()
