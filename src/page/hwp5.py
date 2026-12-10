"""옛 한글 파일(hwp 5.x)에서 표와 본문 글자를 읽는다. 표는 build.py와 같은 {(행, 열): 글} 모양이다."""
import io, struct, zlib

import olefile

PARA_TEXT, CTRL_HEADER, LIST_HEADER, TABLE = 67, 71, 72, 77
MAX_SECTION = 20_000_000


def records(data):
    """(태그, 깊이, 내용)을 차례로 낸다."""
    pos = 0
    while pos + 4 <= len(data):
        head = struct.unpack_from("<I", data, pos)[0]
        tag, level, size = head & 0x3FF, (head >> 10) & 0x3FF, head >> 20
        pos += 4
        if size == 0xFFF:
            size = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        yield tag, level, data[pos:pos + size]
        pos += size


def para_text(payload):
    """문단 글자. 제어 문자는 종류에 따라 1칸 또는 8칸을 차지한다."""
    units = struct.unpack(f"<{len(payload) // 2}H", payload[:len(payload) // 2 * 2])
    out, i = [], 0
    while i < len(units):
        code = units[i]
        if code >= 32:
            out.append(code)
            i += 1
        elif code in (0, 10, 13, 24, 25, 26, 27, 28, 29, 30, 31):
            out.append(32)
            i += 1
        else:
            if code == 9:
                out.append(32)
            i += 8
    return struct.pack(f"<{len(out)}H", *out).decode("utf-16-le", "replace")


def sections(data):
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        flags = struct.unpack_from("<I", ole.openstream("FileHeader").read(), 36)[0]
        if flags & 0b110:  # 암호 또는 배포용 문서
            raise ValueError("잠긴 hwp 문서")
        names = sorted((e for e in ole.listdir() if e[0] == "BodyText"), key=lambda e: int(e[1][7:]))
        total = 0
        for name in names:
            raw = ole.openstream(name).read()
            if flags & 1:
                unzip = zlib.decompressobj(-15)
                raw = unzip.decompress(raw, MAX_SECTION)
                if unzip.unconsumed_tail:
                    raise ValueError("본문이 너무 큽니다")
            total += len(raw)
            if total > MAX_SECTION:
                raise ValueError("본문이 너무 큽니다")
            yield raw


def read_hwp(data):
    """(표 목록, 표 밖 문단 목록)"""
    tables, outside = [], []
    for section in sections(data):
        stack = []  # [표 깊이, grid, 지금 칸들]
        for tag, level, payload in records(section):
            while stack and level < stack[-1][0]:
                stack.pop()
            if tag == TABLE:
                grid = {}
                tables.append(grid)
                stack.append([level, grid, []])
            elif tag == LIST_HEADER and stack and level == stack[-1][0] and len(payload) >= 16:
                col, row, cols, rows = struct.unpack_from("<4H", payload, 8)
                if row >= 2000 or col >= 100 or len(stack[-1][1]) > 50_000:
                    raise ValueError("표가 너무 큽니다")
                stack[-1][2] = [(r, c) for r in range(row, row + min(rows, 200)) for c in range(col, col + min(cols, 50))]
                for key in stack[-1][2]:
                    stack[-1][1].setdefault(key, "")
            elif tag == PARA_TEXT:
                text = " ".join(para_text(payload).split())
                if not text:
                    continue
                if stack and stack[-1][2]:
                    for key in stack[-1][2]:
                        stack[-1][1][key] = f"{stack[-1][1][key]} {text}".strip()[:5000]
                else:
                    outside.append(text)
    return tables, outside
