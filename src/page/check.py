"""모든 자동 시험을 한 번에(동시에) 돌린다. 접속하지 않는다.

실행: uv run --no-project --with mcp==2.3.0 --with olefile==0.47 --with pdfplumber==0.11.11 python -B check.py
"""
import os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
MCP = HERE.parent / "kr-stamp-mcp"
PY = [sys.executable, "-B"]
TESTS = [(HERE, [*PY, "build.py", "test"]), (HERE, [*PY, "collect.py", "test"]), (HERE, [*PY, "plans.py", "test"]), (HERE, [*PY, "offices.py", "test"]), (HERE, [*PY, "mystamp.py", "test"]),
         (HERE, [*PY, "update.py", "test"]), (HERE, [*PY, "holidays.py", "test"]), (HERE, [*PY, "watch.py", "test"]), (MCP, [*PY, "region.py"]), (MCP, [*PY, "test_server.py"]), (HERE, ["node", "ui_test.mjs"]), (HERE, ["node", "sw_test.mjs"])]


def one(test):
    cwd, args = test
    p = subprocess.run(args, cwd=cwd, env=os.environ | {"PYTHONUTF8": "1"}, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    return " ".join(args[-2:]), p.returncode, (p.stdout + p.stderr).strip()


with ThreadPoolExecutor(len(TESTS)) as pool:
    results = list(pool.map(one, TESTS))
for name, code, out in results:
    print(("통과" if not code else "실패"), name, "|", out.splitlines()[-1] if out and not code else out[-1500:])
sys.exit(any(code for _, code, _ in results))
