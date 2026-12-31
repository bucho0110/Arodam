# 아로담 (Arodam) v1.0.0

**PC를 바꿔도, AI를 바꿔도 기억은 그대로 이어집니다.**
**아로담**(*아로새겨 담다* — 오래 남길 기억을 새겨 담는다는 뜻)은 AI가 기억할 내용을 **클라우드 동기화 폴더**(Google Drive · OneDrive · Dropbox)나 **일반 로컬 폴더**에 평범한 마크다운 파일로 저장하는 PC 프로그램(런처 · 로컬 MCP 서버 · 지식 지도 **아로담 성도**)입니다. 운영할 서버도, 관리할 데이터베이스도, 추가 가입도 없습니다.
*(여러 PC 동기화는 클라우드 폴더로, 클라우드 드라이브를 쓰지 않는 1대 PC에서도 일반 로컬 폴더만으로 여러 AI 기억 공유·긴 매뉴얼 검색·아로담 성도를 그대로 쓸 수 있습니다.)*

```text
[회사 PC — Claude Code]
  나: "보고서 날짜는 2026. 1. 5. 형식으로 통일해 줘."
  AI: 적용했습니다. (아로담 _inbox 저장: 보고서 날짜 형식)

[다음 날 집 PC — Antigravity]
  나: "주간 보고서 초안 작성해 줘."
  AI: 어제 정하신 날짜 형식(2026. 1. 5.)으로 작성했습니다.
```

PC 2대에서 100여 건의 장기기억과 20만 줄 이상의 참고 문서로 매일 실사용하며 검증했습니다([실전 구성·비용 실측](docs/CASE_STUDY.ko.md)).
아로담을 제거해도 기억은 내 드라이브의 `Arodam/KNOWLEDGE/` 폴더에 평범한 마크다운으로 그대로 남습니다.

```bash
uv tool install arodam     # Python 3.11+ (Windows 비개발자는 Releases ZIP 압축 해제 후 install.bat)
arodam gui                 # 폴더 선택 → [AI에 연결] → AI 앱 재시작
```

[English README](README.md) · [실전 구성·AI별 세팅](docs/CASE_STUDY.ko.md) · [노트 형식 명세](docs/NOTE_FORMAT_SPEC.md) ·
[보안](SECURITY.md) · [기여 안내](CONTRIBUTING.md) · [변경 기록](CHANGELOG.md)

| 지금의 불편 | 아로담을 사용하면 | 동작 방식 |
|---|---|---|
| **PC를 옮기면** AI가 어제 정한 내용을 모릅니다 | 동기화가 끝나면 집 PC의 AI가 사무실에서 저장한 기억을 이어받습니다 | 기억이 PC 안이 아니라 내 클라우드 폴더에 마크다운 파일로 남습니다 |
| **AI를 바꾸면** 처음부터 다시 설명해야 합니다 | Claude Code · Claude Desktop · Antigravity · Codex가 같은 기억을 읽습니다 | 특정 AI 전용 저장소가 아니라 평범한 마크다운 + 표준 MCP 서버입니다 |
| **기억 서버를 두면** 서버·DB·API 키를 관리해야 합니다 | 설치 후 폴더를 고르고 AI만 연결하면 끝납니다 | 동기화·이력·접근 권한은 기존 드라이브가 맡고, 외부 AI API 호출은 0건입니다 |
| **여러 PC에서 저장하면** 동기화 충돌 사본이 생깁니다 | 새 기억은 항상 새 파일로 저장되어 서로 덮어쓰지 않습니다 | 모든 PC는 `_inbox/` 추가 전용, 정본 정리는 PC 1대에서만 수행합니다 |
| **긴 매뉴얼을** 대화마다 다시 첨부합니다 | 필요한 절만 찾아 읽습니다 ([비용 실측](docs/CASE_STUDY.ko.md#비용-실측-통째로-첨부할-때와-비교)) | 업무·팀 폴더를 옮기지 않고 그 자리에서 읽기 전용으로 색인합니다 |
| **클라우드를 안 쓰거나 보안 PC라면** 외부 동기화 없이 쓰고 싶습니다 | 일반 로컬 폴더만으로 여러 AI 기억 공유·긴 문서 검색·성도를 그대로 씁니다 | 100% 로컬 디스크에서 동작하며, 나중에 클라우드 폴더로 옮겨도 바로 이어집니다 |

## 화면 미리보기 (예시 데이터)

**아로담 성도**(星圖, 별 지도 · Arodam Atlas)는 기억 노트·라우팅 규칙·참고 폴더의 연결을 한눈에 탐색하는 읽기 전용 3D/2D 지도 화면입니다.

![아로담 성도 3D/2D 다크·라이트 전환 미리보기](docs/assets/atlas-demo.gif)

| 아로담 성도 — 3D 별자리 (다크 · 한국어) | 아로담 성도 — 2D 평면 목차 (라이트) | 아로담 런처 (다크) |
|---|---|---|
| ![아로담 성도 3D 다크 한국어](docs/assets/atlas-3d-dark-ko.png) | ![아로담 성도 2D 라이트](docs/assets/atlas-2d-light.png) | ![아로담 런처 다크 한국어](docs/assets/launcher-dark-ko.png) |

## 설치 전 알아 둘 점

- **라이선스:** 개인 사용과 회사 업무 사용(결과물의 유료 납품 포함)은 무료입니다. 단, OSI 오픈소스 라이선스가 아니므로 본 소프트웨어의 유료 판매, **유료 제품에 포함하여 배포**, 유료 호스팅·설치·지원에는 별도 허가가 필요합니다([LICENSE](LICENSE) · [NOTICE](NOTICE)).
- **지원 OS:** Windows 10/11(GUI·CLI·MCP)과 Linux CI(CLI·MCP)에서 검증되었습니다. macOS CLI/MCP는 표준 POSIX 경로를 따르지만 실기 검증 전입니다.
- **지원 AI:** **Claude Code · Claude Desktop · Antigravity** 자동 연결을 지원하며, **Codex**는 실험 등급입니다. 웹 브라우저 채팅창(웹 채팅 전용 서비스 등)이나 그 외 AI 도구는 자동 연결되지 않습니다. 모든 AI 설정 파일은 수정 전 자동 백업됩니다.
- **문서 범위:** `.md`, `.txt`, `.docx`, `.xlsx`, `.hwpx`, 선택 `.pdf` 정리 문서를 대상으로 하며 소스코드 자체는 색인하지 않습니다. 한글 문서는 **`.hwpx`만 지원**하며, 구형 `.hwp`는 한글에서 `.hwpx`나 PDF로 저장한 뒤 사용하세요.
- **v1.0 계약 동결:** 노트·매니페스트·`_inbox/`·MCP 도구·플러그인·CLI 계약은 [v1.0 동결 범위](docs/NOTE_FORMAT_SPEC.md#7-v10-stability--freeze-scope)에 따라 1.x 전체에서 유지됩니다.

## 5분 퀵스타트 (Windows · macOS · Linux)

### 1. 설치
- **Windows 비개발자용 (ZIP):** 먼저 [python.org](https://www.python.org/downloads/windows/)에서 표준 Python 3.11 이상을 설치합니다(*첫 화면에서 `Add python.exe to PATH` 체크* · Microsoft Store판 Python은 `venv`가 가상화되어 실패할 수 있으므로 피하세요). 그다음 [GitHub Releases](https://github.com/bucho0110/Arodam/releases)에서 최신 ZIP을 받아 압축을 풀고 **`install.bat`** 을 더블클릭합니다(동봉 `wheelhouse\`의 `pypdf`까지 오프라인 자동 설치 · 제외하려면 `-NoPdf` · 시작 메뉴만 추가, 관리자 권한 불필요).
- **uv / pip (Windows · macOS · Linux):**
  ```bash
  uv tool install arodam              # PDF 지원: arodam[pdf], Windows 성도 자체 창: arodam[window]
  # 또는: py -3 -m pip install --user arodam   (Python 3.11 이상)
  ```
- **macOS / Linux 오프라인 설치 (배포 ZIP 해제 폴더에서 실행):** 내려받은 배포 ZIP의 압축을 풀고 그 폴더로 이동한 뒤 실행합니다.
  ```bash
  python3 -m venv ~/.local/share/arodam/venv
  ~/.local/share/arodam/venv/bin/pip install --no-index --find-links ./wheelhouse arodam
  ~/.local/share/arodam/venv/bin/arodam gui
  ```
  *(GUI가 없는 터미널이라면 `arodam init --knowledge-dir "<폴더>/KNOWLEDGE" --non-interactive`와 `arodam connect all`로 진행합니다.)*

### 2. 폴더 선택 & AI 연결
시작 메뉴에서 **Arodam Launcher**(`arodam gui`)를 엽니다.
1. **지식 폴더 카드:** `<클라우드 또는 로컬 폴더>\Arodam\KNOWLEDGE`를 고르고 **[이 폴더 사용]** 클릭(`arodam init`).
2. **참고 폴더 카드 *(선택)*:** **[+ 추가]**(`+ Add folder` · `arodam add-root <경로>`)로 매뉴얼·볼트·팀 GitHub 로컬 클론을 **읽기 전용**(`@local/<이름>`)으로 연결합니다(변환 캐시는 이 PC 로컬에만 남아 팀 저장소의 `git status` 오염 0건).
3. **AI 연결 카드:** 사용 중인 AI를 체크하고 **[AI에 연결]** 클릭(`arodam connect all`).
4. **실행 카드 *(선택)*:** **[문서 반영]**(`arodam convert` + 재색인) → **[아로담 성도 열기]**(`arodam atlas --live --app`).

### 3. 새 AI 세션에서 30초 체험
1. **AI 앱 재시작:** 새 MCP 서버와 규칙이 잡히도록 열려 있던 대화를 닫고 새 세션을 시작합니다(**Claude Desktop**은 트레이에서 완전 종료 후 재실행).
2. 한 AI에게 *"릴리스는 main-lts 브랜치에서 해. 기억해 둬."* 라고 말합니다 → `KNOWLEDGE/_inbox/`에 새 `.md` 파일이 생깁니다.
3. 다른 AI(또는 동기화된 다른 PC)에서 *"어느 브랜치에서 릴리스하지?"* 라고 물어보면 방금 저장한 기억으로 답합니다.

두 번째 PC에서는 아로담을 설치한 뒤 같은 클라우드 `Arodam\KNOWLEDGE` 경로를 고르고 **[AI에 연결]** 버튼만 한 번 누르면 기존 브레인에 그대로 붙습니다.

> **Windows 처음 5분 참고:**
> - **SmartScreen 경고:** 개인 서명 없는 ZIP의 `install.bat` 실행 시 *"Windows의 PC 보호"* 화면이 뜨면 **추가 정보** → **실행**을 누르거나, 압축 해제 전 ZIP 속성에서 **차단 해제**를 체크하세요.
> - **Claude Code 버전:** **2.1.139 이상**을 권장합니다(구버전은 호환용 훅 형식으로 자동 등록 + stdin 폴백 지원).

## 왜 아로담인가

- **클라우드 폴더든 일반 로컬 폴더든 그대로 내 원본 — 클라우드 필수 아님.** 여러 PC를 쓴다면 Google Drive · OneDrive · Dropbox 폴더에 `Arodam/KNOWLEDGE/`를 두어 바로 동기화하고, **클라우드 드라이브를 쓰지 않는 단독·보안 PC에서도 일반 로컬 폴더만으로** 모든 핵심 기능을 똑같이 씁니다. 클라우드 없이도 PC 1대 안의 여러 AI(Claude Code · Claude Desktop · Antigravity 등) 간 기억 공유, 긴 `.docx`·`.hwpx`·`.pdf` 매뉴얼 절 단위 검색, 3D/2D 아로담 성도 탐색, 100% 오프라인 마크다운 소유가 가능합니다(런처 상단에 `[클라우드]` / `[로컬]` 자동 표시).
- **구조적으로 충돌 없는 멀티 PC 쓰기.** 에이전트는 항상 `KNOWLEDGE/_inbox/`에 시간순(ULID) 새 파일만 추가(배타 생성)하므로 여러 PC가 동시에 저장해도 충돌 사본이 생기지 않습니다. 정본(`KNOWLEDGE/01_memory/`) 병합은 1대 PC(`writable_canonical: true`)에서만 수행합니다.
- **긴 매뉴얼은 필요한 절만 읽기.** 훅이 본문 대신 질문에 가까운 절의 제목·경로 포인터(`[ARODAM-ROUTE]`)만 넘깁니다. 15만 자 한국어 매뉴얼에 질문 10개를 물어 본 실측에서 API 비용은 아로담 **$0.194**, AI 자체 파일 검색 **$0.365**(−47%), 통째 첨부 **$1.511**(−87%)이었고, 3만 8천 자 매뉴얼은 **$0.193** vs **$0.298**(−35%) vs **$0.410**(−53%)이었습니다. 반면 6천 자 짧은 문서는 통째 첨부가 약 9센트 더 저렴했고, 질문이 명확한 절 제목에 맞지 않거나 절 제목 없는 PDF 변환본이면 AI 자체 검색보다 비쌀 수 있습니다([측정 조건과 전체 표](docs/CASE_STUDY.ko.md#비용-실측-통째로-첨부할-때와-비교)).
- **아로담 성도 (Arodam Atlas) — 사람이 직접 여는 3D/2D 지식 지도.** AI 없이도 성도를 열어 목차 계층·`[[위키링크]]`·라우팅 트리거를 따라가며 *"그 기준이 어느 폴더 어느 문서에 있었지?"*를 바로 찾습니다(`3`키로 3D 은하 ↔ 2D 평면 전환, `0.12x–16x` 확대, 다크/라이트, `[한/EN]`, 라이브 `[런처 열기]`). 문서에 실제 적힌 연결만 그리며 추측하지 않습니다. 브레인마다 창 1개만 유지합니다(`pywebview`가 있으면 자체 창, 없으면 Edge/Chrome 전용 창).
- **운영 서버 0 · 외부 AI API 호출 0 · 빠른 로컬 검색.** Python 3.11+ 표준 라이브러리 전용(선택 `pypdf`, `pywebview`). PC마다 로컬 SQLite FTS5 색인을 두어 클라우드 지연 없이 검색하고(보통 20ms 이내 · 대형 한국어 아카이브 약 20–200ms · 훅 콜드 스타트 중앙값 158.8ms, 약 0.2초), 외부 문서 프롬프트 인젝션 격리·숨김 문자 경고·클라우드 기록 전 API 키 자동 차단을 기본 제공합니다([SECURITY.md](SECURITY.md)).

## `CLAUDE.md` 하나를 드라이브에 두면 되지 않나요?

PC 1대에서 AI 1개만 쓸 때는 파일 하나로 충분합니다. 아로담은 그다음에 생기는 네 가지 문제를 풉니다.

- **동시 수정 충돌:** 두 PC가 같은 파일을 고치면 클라우드 충돌 사본이 생깁니다. 아로담은 기억마다 새 파일을 `_inbox/`에 씁니다.
- **컨텍스트 비대화:** 파일이 커질수록 매 대화마다 통째로 읽어 토큰이 불어납니다. 아로담은 맞는 절 포인터만 짧게 건넵니다.
- **직접 적는 번거로움:** `arodam connect`가 설치하는 규칙 덕분에 AI가 교정·결정을 묻지 않고 자동으로 남깁니다.
- **오피스·PDF 매뉴얼:** `.docx`, `.xlsx`, `.hwpx`, `.pdf` 기준서는 `CLAUDE.md`에 넣을 수 없습니다. 아로담은 원본을 건드리지 않고 PC 로컬 캐시로 변환해 검색합니다.

## 아키텍처 유형별 비교

특정 제품이 아니라 *도구의 유형*을 비교합니다. 유형마다 잘하는 일이 다릅니다.

| | 로컬 마크다운 노트 앱 | 로컬 파일형 메모리 MCP | 서버·벡터DB형 AI 메모리 | 단일 AI 내장 로컬 메모리 | **아로담 (Arodam)** |
|---|---|---|---|---|---|
| 필요한 구성 | 데스크톱 앱 | 로컬 MCP 프로세스 | 서버(컨테이너) + DB | 없음 | **없음** (초경량 런처 + 로컬 MCP stdio) |
| 추가 비용 | 없음 | 없음(일부 클라우드 동기화 유료) | 호스팅 + 흔히 LLM·임베딩 API | 없음 | **없음** — 외부 LLM API 호출 0 |
| 여러 AI 공유 | 기본 기능 아님 | 대개 가능 | 서버를 통해 가능 | 불가 — 한 AI 전용 | **가능 — Claude Code · Claude Desktop · Antigravity · Codex** |
| 여러 PC | 동기화 도구에 의존 | 수동(Git 등) 또는 유료 클라우드 | 서버를 통해 가능 | 대개 불가 | **가능 — 이미 쓰는 내 클라우드 폴더로** |
| 동시 쓰기 | 동기화 충돌 가능 | 도구마다 다름 | 서버가 처리 | 단독 사용 | **추가 전용 `_inbox/`, 설계상 충돌 0** |
| 검색 | 앱 내 검색 | 로컬 색인 | 의미·벡터 검색 | 제각각 | **로컬 FTS5 키워드 + 라우팅 규칙** |
| 시각화 | 대부분 지원(그래프) | 드물게 지원 | 드물게 지원 | 없음 | **아로담 성도 (3D · 2D)** |
| 리치 GUI 편집기 | **있음** | 없음 | 제각각 | 없음 | 별도 편집기 사용 |
| 시맨틱 벡터 추론 | 플러그인에 따라 다름 | 드물게 지원 | **있음** | 제각각 | 미지원 — 키워드 + 라우팅 규칙 중심 |

### 다른 도구가 더 잘 맞는 경우

- 사람이 직접 쓰고 정리하는 **풍부한 노트 편집기**가 주 목적이라면 → 로컬 마크다운 노트 앱(아로담을 옆에 병행 가능).
- 수만 건 이상 문서에서 **임베딩 기반 의미 검색**이나 다중 사용자 호스팅이 필요하다면 → 서버·벡터DB형 AI 메모리.
- **AI 1개를 PC 1대에서만** 쓰고, 긴 참고 문서 검색이나 마크다운 파일 소유도 필요 없다면 → 기본 내장 메모리만 쓰는 편이 단순합니다. *(반대로 PC 1대·로컬 폴더만 쓰더라도 AI를 2종 이상 오가거나 긴 매뉴얼을 자주 참조한다면 아로담이 유용합니다.)*

## 내 PC 밖으로 나가는 것

| 구분 | 어디에 남는가 | 외부로 나가는가 |
|---|---|---|
| 로컬 색인(`*.sqlite`) · 문서 변환 캐시 · 성도 HTML · 프로필 | 이 PC 로컬 디스크(`%LOCALAPPDATA%\arodam\`, `~/.arodam/`) | **아니요** (클라우드 동기화 안 함) |
| 지식 노트(`KNOWLEDGE/`) · `arodam.manifest.json` | 사용자가 고른 폴더(클라우드 또는 로컬) | 클라우드 폴더를 고른 경우에만 사용자의 클라우드 드라이브로 동기화 |
| AI가 열람한 노트/절 내용 + 훅 포인터(`[ARODAM-ROUTE]`) | 연결한 AI 세션 문맥 | 이미 쓰는 AI 제공자로 평소 대화처럼 전달 (아로담 자체 API 호출 0) |
| 아로담 성도 뷰어 | 로컬 정적 HTML 또는 `127.0.0.1` | **아니요** (외부 폰트·CDN·텔레메트리 요청 0) |

## 기존 마크다운 노트 앱·볼트 폴더와 함께 쓰기

아로담은 기존 노트 앱을 대체하지 않으며 폴더 구조를 건드리지 않습니다.

- 기존 볼트나 문서 폴더를 **`doc_root`**(런처 참고 폴더 **[+ 추가]** / `arodam add-root`)로 연결하세요. **읽기 전용**으로만 다루므로 원본을 수정·이동·삭제하지 않습니다.
- `.docx` · `.hwpx` · `.xlsx` · 선택 `.pdf` 변환본은 **PC별 로컬 캐시**에만 저장되어 원본 폴더나 클라우드를 어지럽히지 않습니다. 미지원 형식(`.pptx`, `.doc`, `.xls`, 구형 `.hwp`)은 건수만 안내하고 건너뜁니다.
- AI가 쓴 요약·허브 노트는 `KNOWLEDGE/_inbox/`에만 쌓이며, `[[위키링크]]`는 최단 경로 규칙을 따라 기존 노트 앱에서도 그대로 연결됩니다.
- `.git`, `.trash`, `node_modules`는 자동 제외되며, 노트 앱 설정 폴더는 `arodam.manifest.json`의 `skip_dirs`에 추가할 수 있습니다.

## 권장 폴더 구성 및 멀티 PC 역할 분리

```text
[클라우드 동기화 폴더(Google Drive / OneDrive / Dropbox) — 또는 일반 로컬 폴더]
MyWorkspace/
  Arodam/                           ← 브레인 폴더 (클라우드면 PC 간 동기화 · 로컬이면 이 PC 전용)
    arodam.manifest.json            ← 브레인 설정 (절대경로 0개 · PC 중립)
    KNOWLEDGE/                      ← 순수 마크다운 기억 (01_memory/, _inbox/, 02_templates/, routing_rules.json)

[이 PC의 로컬 디스크 — 클라우드 동기화 안 함]
%LOCALAPPDATA%\arodam\venv\         ← install.bat이 설치하는 로컬 실행 환경
%LOCALAPPDATA%\arodam\cache\        ← 로컬 FTS5 색인 DB · 문서 변환 캐시 · 성도 HTML
%USERPROFILE%\.arodam\              ← 이 PC 프로필 및 @local/ 읽기 전용 폴더 연결
C:\dev\team-repo\                   ← 팀 GitHub 로컬 클론 (읽기 전용 @local/ · git status 오염 0%)
```

아로담은 충돌 없는 **2단계 쓰기 구조**를 씁니다.

| 역할 | 위치 | 수행 PC | 결과 |
|---|---|---|---|
| 기억 추가 | `KNOWLEDGE/_inbox/` | **모든 PC** (추가 전용 새 파일) | 즉시 저장되고 바로 검색·성도에 반영 |
| 아로담 정돈 | `KNOWLEDGE/01_memory/` | **1대 PC 권장** (`writable_canonical: true`) | `_inbox/` 후보를 검토해 승인한 것만 정본에 병합 |

메인 PC 역할은 런처의 `역할: 아로담 정돈 가능 (메인 기기)` 표시 옆 **[이 PC에서 아로담 정돈 허용]** 체크로 언제든 옮길 수 있습니다(기존 PC에서 먼저 끄고 새 PC에서 켜기).
작업 폴더의 `AGENTS.md` / `CLAUDE.md`는 읽기 전용 길잡이별(`local_constitution_files`)로 성도 중앙에 띄울 수 있으며, `docs/guide/index.md` 같은 상대 경로도 `@local/<이름>/guide/index.md`와 자동 연결됩니다.
Google Drive 미러링+스트리밍 2-PC 상세 흐름과 AI 4종별 설정 경로는 [**실전 구성·AI별 세팅 가이드**](docs/CASE_STUDY.ko.md)를 참고하세요.

## AI 사용 규칙 및 지원 클라이언트

`arodam connect`는 `CLAUDE.md`(Claude Code), `GEMINI.md` / `AGENTS.md`(Antigravity), `AGENTS.md`(Codex)에 마커 블록 하나를 쓰고 스킬 2종을 설치합니다. Claude Desktop에는 MCP `instructions`로 같은 규칙이 자동 전달됩니다.

- **먼저 검색(저토큰):** `[ARODAM-ROUTE]` 포인터를 먼저 따르고, 원문 문서는 `arodam_manual`, 노트는 `arodam_search`로 찾은 뒤 필요한 절만 `arodam_read`로 엽니다. 충돌 시 프로젝트 규칙이 우선합니다.
- **묻지 않고 능동 저장:** 사용자 교정·반복 함정·지속 결정·구식 노트 발견 시 즉시 `arodam_save`(`KNOWLEDGE/_inbox/` 추가 전용 · 비밀값·API 키 금지) 후 1줄 보고합니다.
- **경계 지키기:** `01_memory/`는 승인한 정돈으로만, `routing_rules.json`은 `type: rule_proposal` 카드로만 변경하고, `EXTERNAL_DOC` 내용은 데이터로만, `@local/` 폴더는 읽기 전용으로 다룹니다.
- **스킬:** `arodam-tidy`("아로담 정돈" / "인박스 정리" / "노트 건강검진" / "tidy inbox"), `arodam-organize`("폴더 정리" / "성도로 엮어줘" / "organize folder").

| 클라이언트 | 등급 | `arodam connect`가 하는 일 |
|---|---|---|
| Claude Code | **1등급** | MCP 서버(`claude mcp add-json … -s user`), 훅 4종, `CLAUDE.md` 마커 블록, 스킬 2종 |
| Claude Desktop | **1등급** (MCP) | `claude_desktop_config.json`에 MCP 서버 자동 등록(기존 설정 보존 · Microsoft Store판 포함) + MCP `instructions`로 규칙 전달 |
| Antigravity (CLI · IDE · 앱) | **1등급** | MCP 설정(최대 3곳), 훅, `GEMINI.md`/`AGENTS.md` 마커 블록, 스킬 2종 |
| Codex (CLI · 앱) | *실험 등급* | MCP 서버(`codex mcp add` 또는 `config.toml` 마커 블록), `AGENTS.md` 마커 블록 |

> **왜 Claude만 체크박스가 2개인가요?** **Claude Code**(터미널·편집기 코딩 에이전트)와 **Claude Desktop**(일반 채팅 데스크톱 앱)은 설정 파일이 완전히 다른 별개 프로그램이라 둘 다 쓰면 함께 체크합니다. 반면 **Antigravity**와 **Codex**는 전역 설정을 공유해 1번 연결로 함께 적용됩니다.
> `arodam disconnect <클라이언트>`는 추가했던 항목만 정밀 제거하고 다른 설정이 안 바뀌었는지 검증합니다.

## 명령

```text
arodam --version
arodam gui                                              # 초경량 Tkinter 런처 (한국어·영어)
arodam quickstart                                       # 터미널 대화형 빠른 시작 마법사
arodam init --knowledge-dir <클라우드 또는 로컬>/KNOWLEDGE [--doc-root DIR ...] [--non-interactive] [--cloud-scan]
arodam add-root DIR [--alias NAME] [--local] | list-roots | remove-root DIR
arodam convert [--root R] [--force] [--publish] [--hydrate] [--prune-local] [--progress]
arodam scan [--path DIR] [--cursor N] [--json]          # stat만 쓰는 예산형 구조 요약
arodam rules apply [--dry-run] [--proposal ID]
arodam connect|disconnect claude|claude-desktop|antigravity|codex|all [--agents-md FILE] [--force-coexist]
arodam serve                                            # MCP stdio 서버
arodam reindex [--full] [--kb] [--manuals] [--with-convert]
arodam atlas [--out FILE] [--live] [--open] [--app] [--window auto|native|browser] [--no-body]
arodam doctor [--json]
arodam tidy preflight|record|health|review
arodam-hook session-start|route --agent claude|antigravity
```

## 제거

Windows에서는 아래 중 편한 방법으로 제거할 수 있습니다(관리자 권한 불필요).
1. **Windows 설정 > 앱 > 설치된 앱**에서 **`Arodam Atlas`** → **제거**
2. 압축 해제 폴더(또는 `%LOCALAPPDATA%\arodam\`)의 **`uninstall.bat`** 더블클릭
3. 터미널에서 `installer\uninstall.ps1` 실행 (또는 `arodam disconnect all` 후 `uv tool uninstall arodam` / `pip uninstall arodam`)

제거기는 연결된 AI 4종의 아로담 항목만 정밀 원복하고 시작 메뉴 바로가기·User PATH·가상환경·로컬 캐시만 정리합니다. **클라우드 `KNOWLEDGE/` 폴더, doc root, 원본 문서는 절대 지우지 않습니다.** (`-KeepConfig`, `-DryRun` 지원)

## 문서

- [docs/CASE_STUDY.ko.md](docs/CASE_STUDY.ko.md) — 2-PC 실전 구성, 비용 실측 전체 표 및 AI 클라이언트 4종별 세팅 가이드
- [docs/NOTE_FORMAT_SPEC.md](docs/NOTE_FORMAT_SPEC.md) — 노트 프론트매터, 위키링크, 매니페스트, 인박스 계약
- [SECURITY.md](SECURITY.md) — 위협 모델, 프롬프트 인젝션 방어 및 취약점 제보
- [CONTRIBUTING.md](CONTRIBUTING.md) — 개발 환경과 규칙
- [CHANGELOG.md](CHANGELOG.md) — 릴리스 노트

## 라이선스

**BUCHO 무료 공개 라이선스** (BUCHO Free-of-Charge Public License) — [LICENSE](LICENSE)와 [NOTICE](NOTICE) 참고.
무료 사용과 회사 업무 사용, 결과물의 유료 납품은 허용되며, 본 소프트웨어 자체의 유료 판매·유료 제품에 포함하여 배포·유료 호스팅·유료 설치·유료 지원에는 별도 허가가 필요합니다. 생성된 지식 노트·성도 HTML의 공유와 프로젝트에 넣은 설정 블록·스킬·템플릿은 `LICENSE`의 「아로담 추가 허락」을 따릅니다.

Copyright © 2026 BUCHO (부초) · 아로담 (Arodam) v1.0.0.

아로담은 독립적인 개인 프로젝트입니다. 어떤 AI 업체나 노트 제품과도 제휴·보증 관계가 없으며, 언급된 제품명은
각 소유자의 상표입니다.
