# kr-stamp-mcp (비공식)

한국 우표 발행공고와 우편날짜도장 사용공고를 AI 도구에서 조회하는 MCP 서버입니다.
**우정사업본부·한국우표포털의 공식 서비스가 아닙니다.** 중요한 내용은 원문 링크에서 확인하세요.

## 기능

| 도구 | 하는 일 |
|---|---|
| `search_notices` | 공고 목록·검색. `in_attachments=true`면 최근 공고의 hwpx 첨부까지 검색 |
| `get_notice` | 공고 본문과 hwpx 첨부 내용. `find`로 필요한 줄만, `offset`으로 이어 읽기 |
| `search_stamps` | 명칭·디자이너·디자인·발행연도로 여러 조건 검색. 기본 자료는 2020년 12건이며, `data/history.json`이 있으면 그 목록을 씁니다 |
| `get_plan` | 연도별 발행계획(추가·변경 반영)과 공고 이력. `data/plan_years.json` 필요 |
| `search_postmarks` | 과거·현재 날짜도장을 명칭·관서·디자이너·연도로 검색. `data/postmarks.json` 필요 |
| `search_mystamps` | 우체국별 '나만의 우표' 판매 소식(제목·우체국·판매기간·원문 링크)을 키워드·시·도로 검색. `data/mystamp.json` 필요 |
| `search_offices` | 우체국 점심시간 휴무와 개국·폐국 공고를 이름·시·도·시·군·구로 검색. `data/offices.json` 필요 |
| `portal_link` | 한국우표포털 등 바로가기 |

질문 예: "최근 우표발행공고 보여줘", "연하우표 발행일과 액면 알려줘", "이번 달 기념 날짜도장 알려줘"

## 설치

[uv](https://docs.astral.sh/uv/)가 필요합니다. 이 폴더를 받은 뒤 Claude Code에 등록합니다.

```bash
claude mcp add --scope user kr-stamp -- uv run --locked --script "<폴더 전체 경로>/server.py"
```

삭제: `claude mcp remove --scope user kr-stamp`

## 한계

- 한국우표포털은 robots.txt가 자동 접근을 금지하므로 접속하지 않고 링크만 알려 줍니다.
- 최근 공고는 우표 이름이 첨부에만 있어 일반 검색에 안 잡힐 수 있습니다. 첨부 검색은 최근 30건까지이며, 90초가 지나면 확인한 건수를 밝히고 멈춥니다. 공고 하나에서 첨부는 3개까지 엽니다.
- hwp·pdf 첨부와 그림(우표 도안, 도장 인영)은 읽지 않습니다.
- 가격·시세는 제공하지 않습니다.
- 게시판 화면이 바뀌면 "조회 실패"가 뜹니다. 신고해 주세요.

## 보안과 개인정보

- 조회 전용입니다. 파일을 쓰거나 명령을 실행하지 않습니다.
- `https://www.koreapost.go.kr`에만 접속하며, 다른 주소로의 이동은 막습니다.
- 검색어를 따로 저장하거나 개발자에게 보내지 않습니다. 검색어는 우정사업본부 사이트에 전달됩니다.
- 요청은 1초 간격이고, 받은 내용은 10분간(합계 30MB까지) 메모리에 두고 다시 씁니다.
- 공고 글은 외부 자료입니다. 그 안의 지시를 AI가 따르지 않도록 경고를 붙입니다.

## 출처

- 공고: [우정사업본부](https://www.koreapost.go.kr) (각 결과에 원문 링크)
- `data/stamps_2020.csv`: [과학기술정보통신부 우정사업본부_우표정보 발행정보](https://www.data.go.kr/data/15070361/fileData.do), 이용허락범위 제한 없음. 인코딩만 UTF-8로 바꿨습니다.

MIT 라이선스는 코드에만 적용합니다. 데이터와 공고 내용은 각 제공처의 조건을 따릅니다.

## 개발

```bash
uv run --no-project --with mcp==2.3.0 python test_server.py          # 오프라인
uv run --no-project --with mcp==2.3.0 python test_server.py --live   # 실제 사이트까지
```

`mcp` 버전을 바꾸면 `uv lock --script server.py`로 잠금 파일을 다시 만듭니다.
