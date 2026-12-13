"""자료를 새로 모아 화면을 만들고, 이상이 없을 때만 GitHub에 올린다.
공개 화면은 GitHub Actions가 올리고, 내 PC의 작업 스케줄러(--no-push)는 MCP가 쓰는 자료를 새로 만든다.

실행: uv run --no-project --with mcp==2.3.0 --with olefile==0.47 python -B update.py [--no-push | test | release "커밋 설명"]
결과는 update.log에 남고, 실패하면 화면에 알림 창을 띄운다. 배포본은 실패 전 상태로 되돌린다.
"""
import json, os, re, shutil, subprocess, sys, time, urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE = Path(os.environ.get("STAMP_SITE") or HERE.parent / "우표안내_배포")  # GitHub Pages 저장소
LOG = HERE / "update.log"
URL = "https://stampkr.github.io/"
KEYS = ("stamps", "postmarks", "planYears")
PAGE_SOURCES = ("build.py", "collect.py", "plans.py", "hwp5.py", "offices.py", "offices_geo.json", "offices_list.json", "offices_fix.json", "mystamp.py", "holidays.py", "template.html", "ui_test.mjs", "update.py", "check.py", "watch.py", "sw_test.mjs")
MCP_SOURCES = ("server.py", "server.py.lock", "region.py", "test_server.py", "LICENSE", "README.md", "data/stamps_2020.csv")  # csv는 공개 자료라 함께 올린다


def counts(html):
    data = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)[1])
    return {k: len(data[k]) for k in KEYS} | {"lunch": len(data.get("offices", {}).get("lunch", {}))}


def shrunk(old, new):
    """2%(점심은 오래된 공고가 빠지므로 10%) 넘게 줄면 접속 문제나 공고 형식 변경으로 본다."""
    return [f"{k} {old[k]}→{new[k]}" for k in old if new[k] < old[k] * (0.9 if k == "lunch" else 0.98)]


def say(text):
    with LOG.open("a", encoding="utf-8") as f:
        f.write(text.rstrip() + "\n")
    if sys.stdout:
        print(text)


def run(*args, cwd=HERE):
    # 창이 없는 실행에서 로그인 창을 기다리며 멈추지 않게 한다
    env = os.environ | {"PYTHONUTF8": "1", "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    p = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20000)  # 서버의 첫 수집은 몇 시간 걸린다
    if p.returncode:
        raise RuntimeError(f"{' '.join(map(str, args[-3:]))} 실패({p.returncode}): {(p.stdout + p.stderr)[-1500:]}")
    return p.stdout


def failed(what, e):
    """watch.py가 찾는 앞말이 잘리지 않게 오류 글만 자른다."""
    return f"{what} 자료 갱신 실패(이전 자료 사용): {str(e)[-500:]}"


def update(push):
    before = counts(run("git", "show", "HEAD:index.html", cwd=SITE))
    for args in (["build.py"], ["collect.py"], ["plans.py"]):
        say(run(sys.executable, "-B", *args)[-600:])
    try:  # 우체국 점심·개국·폐국을 못 읽어도 우표 갱신은 이어 간다
        say(run(sys.executable, "-B", "offices.py")[-600:])
    except RuntimeError as e:
        say(failed("우체국", e))
    try:  # 나만의 우표 소식도 못 읽으면 이전 자료로 이어 간다
        say(run(sys.executable, "-B", "mystamp.py")[-600:])
    except RuntimeError as e:
        say(failed("나만의 우표", e))
    say(run(sys.executable, "-B", "build.py", "page")[-600:])
    after = counts((SITE / "index.html").read_text(encoding="utf-8"))
    if shrunk(before, after):
        raise RuntimeError(f"목록이 줄었습니다: {shrunk(before, after)}")
    say(run("node", "ui_test.mjs")[-600:])
    if not push:
        return say(f"올리지 않고 끝냄: {after}")
    if run("git", "status", "--porcelain", "--", "index.html", cwd=SITE):
        run("git", "commit", "-m", f"자료 자동 갱신 {datetime.now():%Y-%m-%d}", "--", "index.html", cwd=SITE)
    try:
        run("git", "push", "origin", "main", cwd=SITE)
    except RuntimeError:
        run("git", "fetch", "origin", "main", cwd=SITE)
        if os.environ.get("GITHUB_ACTIONS") and run("git", "rev-list", "--count", "HEAD..origin/main", cwd=SITE).strip() != "0":
            return say("그사이 새 코드가 올라왔습니다. 대기 중인 실행이 이어서 갱신합니다.")
        raise
    say(f"올림: {after}")


def release(message):
    """코드를 고친 뒤: 서버 갱신분 받기 → 원본 복사 → 공개 자료로 화면 만들기 → 모든 시험 → 커밋·올리기 → 공개본 확인."""
    run("git", "checkout", "--", "index.html", cwd=SITE)  # 다시 만들 파일이라 버려도 된다
    run("git", "pull", "--ff-only", cwd=SITE)
    for folder, source, names in (("page", HERE, PAGE_SOURCES), ("kr-stamp-mcp", HERE.parent / "kr-stamp-mcp", MCP_SOURCES)):
        target = SITE / "src" / folder
        target.mkdir(parents=True, exist_ok=True)
        for name in names:  # 서버 갱신에 필요한 원본만. 모은 자료·기록 파일은 올리지 않는다
            (target / name).parent.mkdir(exist_ok=True)
            shutil.copyfile(source / name, target / name)
    run(sys.executable, "-B", "build.py", "keep")  # 화면 틀만 새로, 자료는 방금 받은 공개본 그대로
    say(run(sys.executable, "-B", "check.py"))
    files = ["index.html", "sw.js", "manifest.webmanifest", "icon-180.png", "icon-192.png", "icon-512.png",
             ".gitignore", ".github/workflows", "src"]
    run("git", "add", "--all", "--", *files, cwd=SITE)  # 정해 둔 것만 올린다
    if run("git", "status", "--porcelain", "--", *files, cwd=SITE):
        run("git", "commit", "-m", message, cwd=SITE)
    run("git", "push", "origin", "main", cwd=SITE)
    if run("git", "remote").strip():  # 비공개 백업 저장소(stamp-source)에 원본 이력도 올린다
        run("git", "push", "-q", "origin", "HEAD")
    built = (SITE / "index.html").read_text(encoding="utf-8")
    for _ in range(30):  # Pages 반영은 보통 1~2분
        time.sleep(10)
        with urllib.request.urlopen(f"{URL}?v={time.time_ns()}", timeout=30) as r:
            if r.read().decode("utf-8").splitlines() == built.splitlines():
                return say("공개본 일치: " + URL)
    raise RuntimeError("5분 안에 공개본이 바뀌지 않았습니다")


def test():
    page = '<script type="application/json" id="data">{"stamps":[1,2],"postmarks":[1],"planYears":[]}</script>'
    assert counts(page) == {"stamps": 2, "postmarks": 1, "planYears": 0, "lunch": 0}
    assert not shrunk({"lunch": 100}, {"lunch": 90}) and shrunk({"lunch": 100}, {"lunch": 0}) == ["lunch 100→0"]
    old = {"stamps": 100, "postmarks": 100, "planYears": 10}
    assert not shrunk(old, old | {"stamps": 98}) and shrunk(old, old | {"stamps": 97, "planYears": 9}) == ["stamps 100→97", "planYears 10→9"]
    assert failed("우체국", "x" * 2000).startswith("우체국 자료 갱신 실패")
    print("OK")


def main():
    if LOG.exists() and LOG.stat().st_size > 500_000:
        LOG.unlink()
    say(f"\n== {datetime.now():%Y-%m-%d %H:%M} 시작")
    page = SITE / "index.html"
    previous = page.read_bytes()
    try:
        update("--no-push" not in sys.argv)
    except Exception as e:
        say(f"실패: {e}")
        if os.environ.get("GITHUB_ACTIONS"):  # 서버 실행 화면 맨 위에 원인을 보여준다
            print("::error::" + str(e).replace("%", "%25").replace("\n", "%0A")[:3000])
        page.write_bytes(previous)  # 배포본은 이번 실행 전 상태로 되돌린다
        if shutil.which("msg"):  # 알림 창은 윈도에서만
            subprocess.run(["msg", "*", "우표 안내 자동 갱신에 실패했습니다. 우사사_웹페이지의 update.log를 확인하세요."], capture_output=True)
        sys.exit(1)


if __name__ == "__main__":
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sys.argv[1:2] == ["release"]:
        release(sys.argv[2])
    else:
        test() if sys.argv[1:] == ["test"] else main()
