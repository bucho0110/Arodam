# 실전 구성 예시 및 AI별 세팅 가이드

[English](CASE_STUDY.md) · [README로 돌아가기](../README.ko.md)

아로담을 PC 2대와 여러 AI 클라이언트에 걸쳐 매일 실제로 써 온 구성을 익명화해 정리했습니다. 이름·경로·정확한
수치는 일반화했고 규모는 범위로 적었습니다. 아래 후반부에는 **Claude Code · Claude Desktop · Antigravity · Codex**
각각의 차이점, 세팅 방법, 연결 확인 절차도 함께 정리해 두었습니다.

## 구성

- **Windows PC 2대** — *PC-A*(집)와 *PC-B*(사무실) — 가 같은 개인 클라우드 폴더를 동기화합니다.
- **AI 클라이언트 4종** — 두 PC에서 Claude Code·Antigravity·Claude Desktop을 함께 쓰고, 필요에 따라 Codex도
  같은 브레인에 연결해 사용합니다.
- **업무 도메인 2개**를 브레인 2개로 나눠 규칙과 참고 문서가 섞이지 않게 했습니다.
  - **Domain A — 기술 기준.** 방대한 기술 기준서와 과거 프로젝트 노트를 수시로 참조하는 엔지니어링 설계 업무입니다.
  - **Domain B — 자동화·개발.** 스크립트, 도구 개발, PC 환경 구성, 웹 자동화 업무입니다.

## 규모

- 두 PC의 모든 AI가 함께 쓰는 **100여 건의 장기기억**(교정, 절차, 사례, 참고 노트)을 축적해 두었습니다.
- 두 도메인을 합쳐 읽기 전용으로 색인한 **20만 줄 이상의 참고 문서**를 바로 검색합니다.
- 어느 PC에서든 노트·매뉴얼 검색 1회가 **로컬 FTS5 조회**로 보통 20ms 안에 끝납니다.
- 긴 매뉴얼은 통째로 첨부하지 않고, AI가 필요한 부분만 찾아 읽습니다. 비용 차이는 아래 [비용 실측](#비용-실측-통째로-첨부할-때와-비교)에
  조건과 함께 정리했습니다.

## 비용 실측: 통째로 첨부할 때와 비교

중립 합성 매뉴얼 3종을 만들어 한 대화에서 질문 10개를 차례로 묻고, 실제 AI 세션이 보고한 토큰 사용량에 공식 단가를
적용했습니다(2026-12-30 · 아로담 0.9.9 · Claude Opus 5.6). 개인 브레인이나 실제 업무 문서는 쓰지 않았습니다. 금액은 해당
질문까지의 누적이며, 괄호는 통째로 첨부할 때와의 차이입니다(음수는 비용 절감, 양수는 통째 첨부보다 비용이 더 든 경우).

| 매뉴얼 | 방식 | 질문 1개 | 질문 5개 | 질문 10개 |
|---|---|---|---|---|
| 대형 152,819자 (149,477토큰) | 통째로 첨부 | $1.220 | $1.349 | $1.511 |
|  | AI의 자체 파일 검색 | $0.165 (−86%) | $0.258 (−81%) | $0.365 (−76%) |
|  | **아로담** (기본 설정) | $0.057 (−95%) | $0.114 (−92%) | $0.194 (−87%) |
|  | **아로담** (질문마다 본문까지 읽음) | $0.057 (−95%) | $0.115 (−91%) | $0.198 (−87%) |
| 중형 38,024자 (37,235토큰) | 통째로 첨부 | $0.322 | $0.361 | $0.410 |
|  | AI의 자체 파일 검색 | $0.133 (−59%) | $0.214 (−41%) | $0.298 (−27%) |
|  | **아로담** (기본 설정) | $0.056 (−83%) | $0.113 (−69%) | $0.193 (−53%) |
|  | **아로담** (질문마다 본문까지 읽음) | $0.056 (−83%) | $0.114 (−68%) | $0.196 (−52%) |
| 소형 6,098자 (5,967토큰) | 통째로 첨부 | $0.072 | $0.086 | $0.104 |
|  | AI의 자체 파일 검색 | $0.142 (+97%) | $0.193 (+124%) | $0.248 (+138%) |
|  | **아로담** (기본 설정) | $0.055 (−24%) | $0.111 (+29%) | $0.190 (+83%) |
|  | **아로담** (질문마다 본문까지 읽음) | $0.055 (−24%) | $0.113 (+31%) | $0.194 (+87%) |

- **절감이 큰 경우:** 문서가 길수록, 질문이 적을수록 큽니다. 질문 10개 기준으로 15만 자 매뉴얼은 87%, 3만 8천 자 매뉴얼은
  52–53% 낮았습니다.
- **절감이 없는 경우:** 6천 자 안팎의 짧은 문서를 한 대화에서 여러 번 묻는 경우입니다. 한 번 첨부한 문서는 프롬프트 캐시가
  낮은 단가로 다시 읽으므로, 세 번째 질문부터는 통째로 첨부하는 편이 저렴했습니다.
- **조건이 나쁠 때:** 위 질문은 절 이름을 그대로 말해서 훅이 맞는 절을 바로 가리켰습니다. 가리키지 못하면 질문마다 검색이 먼저
  들어갑니다. 중형 매뉴얼에 질문 10개를 물을 때, 훅 없이 매번 검색부터 하면 $0.338 (−18%), 본문까지 매번 열면 $0.468 (+14%)였습니다.
  PDF 변환본처럼 절 제목 없이 쪽 표시만 있으면 $0.395 (−4%)으로, 통째로 첨부할 때와 비슷했습니다.
- **AI의 자체 파일 검색과 비교:** 이 표에서는 아로담이 더 저렴했지만, 훅이 절을 가리키지 못하면(질문 10개 $0.338) 자체 검색($0.298)보다
  비쌀 수 있습니다. 아로담은 `.docx`·`.hwpx`·`.xlsx`·`.pdf`까지 함께 찾고, 여러 폴더와 여러 PC에서 같은 방식으로 검색한다는 점이 다릅니다.
- **포함한 비용:** 도구 설명, 규칙 블록, `[ARODAM-ROUTE]` 훅 포인터, `arodam_manual`·`arodam_read` 응답, 추가 왕복, 출력 토큰을
  모두 포함했습니다. 단가는 100만 토큰당 1시간 캐시 쓰기 $8 · 캐시 읽기 $0.20 · 출력 $20입니다. 5분 캐시 단가($5)로 계산하면
  표의 첨부 대비 차이가 아로담은 대형·중형 최대 5%포인트·소형 최대 15%포인트, 자체 파일 검색은 최대 6.3%포인트·16.3%포인트 불리해집니다.
- **한계:** 방식별로 1–3회 측정했고, 통째로 첨부와 자체 파일 검색은 2026-12-29에 잰 값입니다. 결과는 모델·문서·질문에 따라
  달라집니다. 질문별 토큰 원자료는 [cost-2026-12-30.json](benchmarks/cost-2026-12-30.json)에 있습니다.

속도는 2026-12-16에 따로 측정했습니다.

- 로컬 FTS5 검색 1회: **`4.41 ms`** (문서 수와 질문에 따라 보통 20ms 이내)
- Windows `arodam-hook.exe` 콜드 스타트 5회: 중앙값 **`158.8 ms`** (최대 `160.5 ms`) — 프롬프트를 보낼 때마다
  한 번 실행되는 훅이 체감 지연 없이 끝난다는 뜻입니다.

### 직접 재현해 보기

본인 문서에서 도구가 AI에 돌려주는 글자 수와 검색 시간을 확인할 수 있습니다. 비용은 모델·캐시·질문 수에 따라 달라집니다. 경로는 모두 예시입니다.

1. 매뉴얼이 든 폴더를 참고 폴더로 연결하고 색인합니다.

   ```bash
   arodam add-root <매뉴얼 폴더>
   arodam reindex
   ```

2. 아래 스크립트를 `measure_saving.py`로 저장하고, 아로담이 설치된 파이썬으로 실행합니다. `arodam_manual`과
   `arodam_read`가 돌려주는 글자 수를 매뉴얼 전체와 비교하고, FTS5 검색 5회의 중앙값을 보여 줍니다.

   ```python
   """사용: python measure_saving.py <참고 폴더 안의 매뉴얼.md> "<질문>"  (도구 응답 글자 수·검색 시간)"""
   import pathlib, statistics, sys, time
   from arodam import config
   from arodam.manuals import ManualIndex, read_window
   from arodam.plugins import plugin_for_config

   manual, question = pathlib.Path(sys.argv[1]), sys.argv[2]
   cfg = config.load_config()  # 활성 프로필(ARODAM_PROFILE로 바꿀 수 있음)
   mi = ManualIndex.from_config(cfg, plugin_for_config(cfg, []))
   mi.open()
   if mi.stats()["docs"] == 0:
       mi.reindex()
   times, hits = [], []
   for _ in range(5):
       t0 = time.perf_counter()
       hits = mi.search(question)
       times.append((time.perf_counter() - t0) * 1000)
   text = manual.read_text(encoding="utf-8")
   hit = next((h for h in hits if h["rel_path"].endswith(manual.name)), hits[0])
   found = sum(len(f"{h['rel_path']} L{h['line_start']} {h['title']} {h['breadcrumb']} {h['snippet']}") for h in hits)
   body = len(read_window(text, hit["line_start"], section=True)["text"])
   print(f"full={len(text):,} chars · arodam_manual={found:,} chars ({len(hits)} hits) · arodam_read={body:,} chars")
   print(f"FTS5 median={statistics.median(times):.2f} ms")
   ```

   ```bash
   python measure_saving.py <매뉴얼 폴더>/manual.md "<매뉴얼에 물어볼 질문>"
   ```

3. 훅 콜드 스타트는 Windows PowerShell에서 5회 재고 중앙값을 봅니다.

   ```powershell
   1..5 | ForEach-Object { (Measure-Command { '{"prompt":"<질문>"}' | arodam-hook route --agent claude | Out-Null }).TotalMilliseconds }
   ```

## 폴더 구성 (도메인마다 브레인 1개)

```text
<클라우드 폴더>/
  domain-a/
    arodam.manifest.json
    KNOWLEDGE/            <- 노트, _inbox/, routing_rules.json
    Manuals/              <- doc_root (읽기 전용): 기준서, 지침
    Projects/             <- doc_root (읽기 전용): 과거 프로젝트 보고서
  domain-b/
    arodam.manifest.json
    KNOWLEDGE/
    Manuals/              <- doc_root (읽기 전용): 도구·플랫폼 매뉴얼
    Notes/                <- doc_root (읽기 전용): 기존 마크다운 볼트
```

PC마다 로컬 프로필(`~/.arodam/profiles.json`)에 브레인별 프로필을 하나씩 두었습니다. 두 브레인 모두
PC-A를 `writable_canonical`로 지정해, 규칙 제안 반영과 공유용 변환본 갱신은 PC-A에서만 진행합니다.

## 매니페스트

Domain A — 기술 기준:

```json
{
  "schema": 1,
  "app": "arodam",
  "name": "domain-a",
  "min_reader_version": "0.9.0",
  "min_writer_version": "0.9.0",
  "server_name": "arodam-a",
  "tool_prefix": "arodam_a_",
  "knowledge_rel": "KNOWLEDGE",
  "doc_roots": ["Manuals", "Projects"],
  "index_globs": [],
  "skip_dirs": [".git", ".trash", "node_modules", "__pycache__", ".venv", "_archive"],
  "scopes": [
    {"id": "design", "label": "설계", "color": "#38bdf8", "shared": false},
    {"id": "field", "label": "현장 자료", "color": "#f59e0b", "shared": false},
    {"id": "common", "label": "공통", "color": "#34d399", "shared": true}
  ],
  "lang": "ko"
}
```

Domain B — 자동화·개발:

```json
{
  "schema": 1,
  "app": "arodam",
  "name": "domain-b",
  "min_reader_version": "0.9.0",
  "min_writer_version": "0.9.0",
  "server_name": "arodam-b",
  "tool_prefix": "arodam_b_",
  "knowledge_rel": "KNOWLEDGE",
  "doc_roots": ["Manuals", "Notes"],
  "index_globs": [],
  "skip_dirs": [".git", ".trash", "node_modules", "__pycache__", ".venv"],
  "scopes": [
    {"id": "tools", "label": "도구", "color": "#a78bfa", "shared": false},
    {"id": "env", "label": "PC 환경", "color": "#f472b6", "shared": false},
    {"id": "common", "label": "공통", "color": "#34d399", "shared": true}
  ],
  "lang": "ko"
}
```

## 하루의 흐름

1. **오전, PC-A.** Claude Code를 켜면 세션 시작 훅이 다른 PC에서 남긴 새 인계 카드를 알려 줍니다. 설계 질문을
   하면 라우팅 훅이 맞는 매뉴얼 구역을 가리키고, 에이전트는 `arodam_manual`로 그 구역만 읽습니다.
2. **교정 내용 자동 축적.** 사용자가 작업 방식을 바로잡아 주면 AI가 묻지 않고 `arodam_save`로 `_inbox/`에
   `feedback` 카드를 남깁니다. 매번 새 파일로 저장되므로 PC-B와 동기화 충돌이 나지 않습니다.
3. **오후, PC-B.** Antigravity나 Claude Desktop이 동기화된 폴더에서 같은 카드를 바로 이어 읽습니다. 작업이 PC를
   넘나들면 AI가 `type: handoff` 카드를 남겨 다음 세션이 어디서 이어서 시작할지 알 수 있게 합니다.
4. **주간 정리.** 정리를 요청하면 `arodam-tidy` 스킬이 인박스를 요약하고 정본 노트 병합을 제안하며, 승인된 결정을
   `arodam tidy record`로 기록합니다. 규칙 변경은 PC-A에서 `arodam rules apply`로 검증·반영하기 전까지 제안 카드로만
   남으며, 문서를 읽은 세션에서 나온 제안(`external_doc`)은 내용을 검토한 뒤 `arodam rules apply --proposal <ID>`로
   직접 승인해야 반영됩니다.
5. **돌아보기.** 시작 메뉴 **Arodam Atlas**(`arodam atlas --live --app`)를 열면 정중앙의 길잡이별(Lodestar)을
   기준으로 두 PC의 기여, 인계 카드, 노트와 참고 문서 사이의 연결을 **3D 입체 은하 ↔ 2D 평면 목차 트리**로
   살펴볼 수 있습니다.

## AI 클라이언트별 차이, 세팅 및 연결 확인

아로담은 같은 `KNOWLEDGE/` 폴더를 서로 다른 4가지 AI 프로그램에서 함께 쓸 수 있게 해 줍니다.

| 클라이언트 | 어떤 프로그램인가요? | 아로담이 자동 등록하는 항목 | 특징 · 주의사항 |
|---|---|---|---|
| **Claude Code** | 터미널·코드 편집기 안에서 로컬 파일을 읽고 명령을 실행하는 **코딩 에이전트** | 사용자 범위 MCP 서버(`claude mcp add-json -s user`), 훅 4종(`~/.claude/settings.json`), `CLAUDE.md` 규칙 블록, 스킬 2종(`~/.claude/skills/`) | 1등급 · 세션 시작 인계 알림과 `[ARODAM-ROUTE]` 자동 라우팅 지원 |
| **Claude Desktop** | Windows·macOS에 설치해 일반 대화창으로 쓰는 **공식 데스크톱 채팅 앱** | `claude_desktop_config.json`의 `mcpServers`에 아로담 MCP 서버 등록(Microsoft Store 설치본 경로까지 자동 감지) | 1등급(MCP) · 훅·`CLAUDE.md`·스킬은 없으며 MCP `instructions`로 같은 사용 규칙을 자동 전달받음 |
| **Antigravity** | CLI·IDE·전용 앱 형태로 쓰는 **AI 에이전트** | 알려진 MCP 설정 경로 최대 3곳, `hooks.json` 훅 2종, `GEMINI.md`(또는 `--agents-md`) 규칙 블록, 스킬 2종 | 1등급 · CLI·IDE·앱 중 설치된 설정을 한 번에 등록 |
| **Codex** | 터미널·앱에서 쓰는 **코딩 에이전트** | `codex mcp add` 또는 `~/.codex/config.toml` 마커 블록, `~/.codex/AGENTS.md` 규칙 블록 | 실험 등급 · 훅은 미지원이며 `AGENTS.md`와 MCP 도구로 동작 |

> **왜 Claude만 체크박스가 2개인가요? (Claude Code vs Claude Desktop)**
> **Claude Code**는 터미널이나 코드 편집기 안에서 코드를 고치고 명령을 실행하는 개발용 에이전트이고,
> **Claude Desktop**은 평소 창을 띄워 채팅하는 공식 데스크톱 앱입니다. 이름은 비슷하지만 설정 파일과
> 확장 방식이 완전히 다른 별개 프로그램이므로, 두 프로그램을 함께 쓰신다면 둘 다 체크해서 연결해야 같은
> 기억(`KNOWLEDGE/`)을 공유합니다. 반면 **Antigravity**(CLI·일반앱·IDE)와 **Codex**(CLI·앱·IDE 확장)는
> 공식 설계상 전역 설정 파일을 공유하므로 각각 한 번만 연결해도 모든 인터페이스에 함께 적용됩니다.

### 공통 빠른 연결 (권장)

1. 시작 메뉴에서 **Arodam Launcher**를 엽니다(터미널에서는 `arodam gui`).
2. **③ AI 연결** 카드에서 이 PC에 감지된 클라이언트를 체크하고 [**AI에 연결**]을 누릅니다.
   - 터미널에서는 `arodam connect all` 또는 개별 클라이언트(`claude`, `claude-desktop`, `antigravity`, `codex`)를
     지정해 실행할 수 있습니다.
   - `arodam connect all`을 실행해도 Claude Desktop이 설치되지 않은 PC에서는 빈 설정 폴더를 만들지 않고
     안전하게 건너뜁니다.
   - 모든 설정 파일은 수정 직전에 `%USERPROFILE%\.arodam\backups\connect\`에 자동 백업됩니다.

### 클라이언트별 세부 세팅과 확인 방법

#### 1. Claude Code

```text
arodam connect claude
```

- **사전 조건:** `claude` CLI가 설치되어 `PATH`에서 실행될 수 있어야 MCP 서버까지 자동 등록됩니다. CLI가 아직
  없으면 훅·`CLAUDE.md`·스킬만 먼저 반영하고 안내 메시지를 표시합니다.
- **적용:** 이미 열려 있는 Claude Code 세션을 닫고 새 세션을 시작합니다.
- **연결 확인:** 터미널에서 `claude mcp list`에 `arodam`이 보이는지 확인합니다. 새 세션에서
  *"아로담에서 장기기억을 검색해 줘"*라고 요청했을 때 `arodam_search` 도구가 호출되면 정상입니다.

#### 2. Claude Desktop

```text
arodam connect claude-desktop
```

- **자동 감지 경로:**
  - Windows 최신 앱 데이터 경로: `%LOCALAPPDATA%\Claude-Data\claude_*\claude_desktop_config.json`
  - Windows 일반 설치: `%APPDATA%\Claude\claude_desktop_config.json`
  - Windows 구 Microsoft Store(MSIX) 설치: `%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude\claude_desktop_config.json`
  - macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
  - 다른 위치에 두고 있다면 환경변수 `CLAUDE_DESKTOP_CONFIG_DIR`로 지정할 수 있습니다.
- **적용:** 창 닫기(`X`)만 누르면 백그라운드에 남아 있을 수 있으므로, **시스템 트레이(작업표시줄 오른쪽)에서
  Claude Desktop을 완전히 종료(Quit)한 뒤 다시 실행**합니다.
- **연결 확인:** 새 대화를 열어 도구/연결 목록에 `arodam` 서버와 6개 도구(`arodam_search`, `arodam_read`,
  `arodam_manual`, `arodam_save`, `arodam_inbox`, `arodam_reindex`)가 보이면 정상입니다.
- **참고:** Claude Desktop은 코딩 에이전트용 훅과 스킬 파일은 쓰지 않지만, 아로담 MCP 서버가 연결 시 전달하는
  `instructions`와 도구 설명에 *"먼저 검색 → 교정·결정 시 `_inbox/`에 능동 저장 → 비밀값 금지"* 규칙이 함께
  들어 있어 동일한 원칙으로 동작합니다.

#### 3. Antigravity (CLI · IDE · 앱)

```text
arodam connect antigravity
# 특정 프로젝트의 AGENTS.md에 규칙 블록을 넣고 싶다면:
arodam connect antigravity --agents-md <프로젝트>/AGENTS.md
```

- **자동 등록 범위:** `~/.gemini/config/mcp_config.json`, `~/.gemini/antigravity-ide/mcp_config.json`,
  `~/.gemini/antigravity/mcp_config.json` 중 존재하는 위치에 한 번에 등록합니다(셋 다 없으면 기본
  `config/mcp_config.json`을 생성합니다). 훅은 `~/.gemini/config/hooks.json`에 공식 그룹 형식(`"arodam"`,
  `SessionStart`·`PreInvocation`)으로 등록되며, 스킬 2종은 `~/.gemini/config/skills/`에 설치됩니다.
- **적용:** 사용 중인 Antigravity CLI·IDE·앱을 재시작해 MCP 서버와 훅을 다시 읽게 합니다.
- **연결 확인:** 새 대화에서 *"아로담에서 참고 문서를 찾아 줘"*라고 물었을 때 `arodam_search` 또는
  `arodam_manual`이 실행되고, `"인박스 정리"` 요청 시 `arodam-tidy` 스킬이 인식되면 정상입니다.

#### 4. Codex (CLI · 앱)

```text
arodam connect codex
```

- **자동 등록 범위:** `codex` CLI가 있으면 `codex mcp add`로 먼저 등록하고, 없거나 실패하면
  `~/.codex/config.toml`에 전용 마커 블록(`# >>> arodam managed:codex >>>`)을 추가한 뒤 TOML 문법을
  검증합니다(`CODEX_HOME` 환경변수 지원). 동시에 `~/.codex/AGENTS.md`에 사용 규칙 블록을 기록합니다.
- **적용:** Codex CLI 또는 앱 세션을 새로 시작합니다.
- **연결 확인:** `arodam doctor`에서 설정 오류가 없는지 확인하고, 새 세션에서 `arodam_search` 호출을 시험합니다.

### 상태 점검과 정밀 연결 해제

- **상태 점검:** 런처 **[상태 점검]** 또는 `arodam doctor`로 색인 무결성, 훅 상태, 설정 경로 이상 여부를
  한 번에 확인합니다.
- **연결 해제:** 런처 **[연결 해제]** 또는 `arodam disconnect <클라이언트|all>`을 실행하면 아로담이 추가한 항목과
  마커 블록만 정밀하게 제거하고, 사용자가 원래 설정해 둔 다른 MCP 서버·규칙은 그대로 보존합니다.

## 배운 점

- **도메인마다 브레인을 따로.** 매니페스트가 다르면 라우팅 규칙·스코프·MCP 도구 접두어도 달라, 한 도메인의
  질문이 다른 도메인의 매뉴얼을 끌어오지 않습니다.
- **에이전트가 공유 파일을 직접 고치지 않게.** 추가 전용 카드와 승인 기반 정리 단계로, 예전에 공유 파일을 직접
  덮어쓰던 방식에서 생기던 동기화 충돌이 완전히 사라졌습니다.
- **변환은 로컬에서.** Office 파일을 PC별 로컬 캐시로 변환하니, 두 클라우드 계정이 함께 쓰는 폴더에서도 충돌
  사본과 소유자 문제가 생기지 않았습니다.
- **통째로 붙여 넣기보다 구역 포인터.** 장 전체 대신 필요한 구역의 포인터만 보내니 프롬프트가 가벼워지고,
  AI 답변도 정확한 출처 구역을 인용하게 되었습니다.
