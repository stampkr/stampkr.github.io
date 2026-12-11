"""서버 갱신 뒤 점검. 실패로 끝나면 GitHub가 메일로 알린다(화면은 이미 올라간 뒤).

실행: python -B watch.py [test]
- 이번 갱신에서 우체국 자료를 못 읽었는가 (서버의 update.log는 실행마다 새로 생긴다)
- 손으로 넣은 법제처 훈령(offices_fix.json)보다 새 규정이 나왔는가
"""
import json, re, sys, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
FAILED = "우체국 자료 갱신 실패"  # update.py가 남기는 말


def newer(rule, page):
    """법제처의 규정 이름 주소는 늘 현행본을 보여준다. 번호를 못 찾으면 None."""
    now = re.search(r'admRulSeq\s*:\s*"(\d+)"', page)
    return now and now[1] != rule["원문"].rsplit("=", 1)[1]


def main():
    problems = []
    log = HERE / "update.log"
    if log.exists() and FAILED in log.read_text(encoding="utf-8", errors="replace").rsplit("\n== ", 1)[-1]:  # 마지막 실행분만
        problems.append("우체국 자료를 못 읽었습니다. 실행 기록을 확인하세요.")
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
    for p in problems:
        print("::error::" + p)
    sys.exit(bool(problems))


def test():
    rule = {"원문": "https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=111"}
    assert newer(rule, 'var p = {admRulSeq:"111", a:1}') is False
    assert newer(rule, 'var p = {admRulSeq:"222"}') is True
    assert newer(rule, "<html>점검 중</html>") is None
    print("OK")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    test() if sys.argv[1:] == ["test"] else main()
