"""참고 문서(doc_roots) 색인기 (Tier 3 · 표준 라이브러리 전용).

- ``doc_roots``는 엄격한 읽기 전용(원본 불변) · 색인 DB는 로컬 캐시에만 생성
- ``manuals_index.lock``(노트 색인 잠금과 분리) + heartbeat
- ``fts_pending`` 중단/재개 · ``domain_plugin`` 이름이 바뀌면 전체 재색인
- 동기화 클라이언트 충돌 사본(``_converted/`` 포함)은 무시
- 로컬 변환 캐시(``<cache>/converted/``)의 변환본은 ``@converted/<파일명>`` 상대경로로 함께 색인한다
  (converter 모듈은 import하지 않는다 — 폴더만 읽는다). ``--publish``로 만든 ``_converted/``는 doc_roots
  순회에 그대로 포함된다.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import sqlite3
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from . import _paths
from . import manual_search
from .plugins.base import DomainPlugin
from .plugins.general import GeneralPlugin
from .store import RE_FENCE, RE_HEADING, has_hidden_chars


def _utc_now_iso_us() -> str:
    """마이크로초 정밀도 UTC ISO-8601. 구버전(초 단위)이 last_indexed_at을 덮어쓰면 같은 초라도 즉시 구분된다."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def rev_is_current(meta: Mapping[str, Optional[str]], want_rev: str) -> bool:
    """색인이 최신 분할·분류 방식(want_rev)으로 만들어졌고 구버전이 덮어쓰지 않았는지 판정한다."""
    last_at = meta.get("last_indexed_at")
    if last_at is None:
        return True
    return meta.get("index_rev") == want_rev and meta.get("index_rev_at") == last_at


def _parse_rev(rev: Optional[str]) -> Optional[Tuple[int, Optional[int]]]:
    """``"<INDEX_REV>|<classify_version>"`` 문자열을 비교 가능한 튜플로 파싱한다."""
    if not rev or "|" not in rev:
        return None
    a, b = rev.split("|", 1)
    try:
        ia = int(a.strip())
    except ValueError:
        return None
    bs = b.strip()
    try:
        ib: Optional[int] = int(bs) if bs else None
    except ValueError:
        ib = None
    return (ia, ib)


def rev_is_newer(meta: Mapping[str, Optional[str]], want_rev: str) -> bool:
    """색인이 현재 프로세스(want_rev)보다 더 새 버전으로 만들어졌는지 판정한다."""
    if meta.get("last_indexed_at") is None:
        return False
    have = _parse_rev(meta.get("index_rev"))
    want = _parse_rev(want_rev)
    if have is None or want is None:
        return False
    if have[0] != want[0]:
        return have[0] > want[0]
    if have[1] is not None and want[1] is not None:
        return have[1] > want[1]
    return False


RE_SUP_SUB_TAG = re.compile(r"</?su[bp]>", re.I)
RE_FM_TRUNCATED = re.compile(r"^truncated:\s*true\s*$", re.M)
RE_FM_HIDDEN_REASONS = re.compile(r"^hidden_reasons:\s*\[([^\r\n]*)\]\s*$", re.M)


def strip_script_tags(text: str) -> str:
    """전문검색(FTS5) 색인용으로 위·아래첨자 HTML 태그(``<sup>``/``<sub>``)만 제거한다."""
    return RE_SUP_SUB_TAG.sub("", text or "")

SCHEMA_VERSION = "2"
# 색인 내용 판 번호. 분할·분류 방식이 바뀌면 올린다 → 다음 색인 때 한 번 전체를 다시 읽는다(DB 스키마는 그대로).
INDEX_REV = "5"
DOC_EXTS = (".md", ".txt")
MAX_FILE_BYTES = 4 * 1_048_576
MAX_CHUNK_CHARS = 1800
LINE_READ_CHARS = 6000
BATCH_HEARTBEAT = 25
BATCH_COMMIT = 25
DEFAULT_FRESH_TTL_SEC = 60.0  # 폴더 전체 순회(스트리밍 드라이브에서 0.5초 안팎)를 연속 호출마다 하지 않게
LOCAL_CONVERTED_PREFIX = "@converted/"
LOCAL_DOC_PREFIX = "@local/"
RE_SUSPICIOUS_FM = re.compile(r"^suspicious_hidden_text:\s*true\s*$", re.M)
PDF_HEADER_MARK = "PDF -> MD"
PDF_HEADER_LINES = 8
RE_FM_SOURCE_REL = re.compile(r'^source_rel:\s*"([^"\r\n]{1,400})"\s*$', re.M)
RE_FM_STATUS = re.compile(r'^status:\s*"?([a-z_]{1,40})"?\s*$', re.M)
# 본문 없이 안내문만 든 변환본 상태: 목록에는 남기고 검색 본문은 넣지 않는다
EMPTY_CONVERT_STATUS = ("unsupported", "rejected", "hwp_tool", "scan_only", "too_large")
RE_TABLE_RULE = re.compile(r"^\s*\|(?:\s*:?-{2,}:?\s*\|)+\s*$")
RE_TABLE_NOTE = re.compile(r"^\s*(?:주\s*\d*\s*[)):.]|※|비고\s*[):])")
MAX_TABLE_HEAD_CHARS = 500
MAX_TABLE_NOTE_CHARS = 600
RE_FM_FORMAT_PDF = re.compile(r"^format:\s*[\"']?pdf[\"']?\s*$", re.M | re.I)
# 다음 줄이 새 블록(목록·번호 항목·각주·표·인용·헤딩·코드 울타리·HTML)으로 시작하면 잇지 않는다
RE_PDF_NO_JOIN_NEXT = re.compile(
    r"^(?:[-*+•▪○●]\s|\d+[.)]\s|\(\d+\)|[①-⑳]|[가-하][.)]\s|\([가-하]\)|주\s*\d*\)|다만|비고"
    r"|제\s*\d+\s*[조장절편]|>|\||#|```|~~~|<|\d+(?:\.\d+)+\s)"
)
# 짧은 번호 제목(예: "4.1.3 여유고")은 다음 줄과 잇지 않는다
RE_PDF_SHORT_NUM_PREV = re.compile(r"^\d+(?:\.\d+)+\s")
PDF_SHORT_NUM_MAX = 40
# 앞 줄이 문장 중간에서 끊겼다고 볼 수 있는 끝 글자(한글·영숫자·쉼표·여는 괄호·가운뎃점·하이픈)
RE_PDF_OPEN_END = re.compile(r"[가-힣A-Za-z0-9,(\[·\-]$")
RE_PDF_OPEN_START = re.compile(r"^[가-힣A-Za-z0-9(\[]")

FTS_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED, title, breadcrumb, body, aliases,
    tokenize='trigram case_sensitive 0'
);
"""
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS docs (
    doc_id INTEGER PRIMARY KEY,
    rel_path TEXT UNIQUE NOT NULL,
    root TEXT NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    tier INTEGER NOT NULL,
    version_role TEXT NOT NULL,
    badge TEXT NOT NULL,
    pair_key TEXT NOT NULL,
    gate TEXT NOT NULL,
    code TEXT NOT NULL,
    suspicious_hidden INTEGER NOT NULL DEFAULT 0,
    file_size INTEGER NOT NULL,
    file_mtime_ns INTEGER NOT NULL,
    content_sha12 TEXT NOT NULL,
    indexed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id INTEGER PRIMARY KEY,
    doc_id INTEGER NOT NULL REFERENCES docs(doc_id) ON DELETE CASCADE,
    chunk_idx INTEGER NOT NULL,
    heading TEXT NOT NULL,
    breadcrumb TEXT NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL,
    body TEXT NOT NULL
);
""" + FTS_SQL


def chunk_markdown(text: str, max_chars: int = MAX_CHUNK_CHARS) -> List[Dict[str, Any]]:
    """헤딩 계층(breadcrumb)을 유지하며 나눈다."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    stack: List[Tuple[int, str]] = []
    chunks: List[Dict[str, Any]] = []
    buf: List[str] = []
    start = 1
    head = ""
    crumb = ""
    fence: Optional[str] = None

    def flush(end_line: int) -> None:
        body = "\n".join(buf).strip()
        if body:
            chunks.append({"heading": head, "breadcrumb": crumb, "line_start": start, "line_end": end_line, "body": body})

    size = 0
    table_head: List[str] = []  # 지금 지나는 표의 머리행(머리글 + 구분선)
    prev_row = in_note = False
    for i, ln in enumerate(lines, start=1):
        fm = RE_FENCE.match(ln)
        if fm:
            mark = fm.group(1)[0]
            fence = None if fence == mark else (fence or mark)
        hm = RE_HEADING.match(ln) if fence is None else None
        is_row = fence is None and ln.lstrip().startswith("|")
        rule = is_row and prev_row and RE_TABLE_RULE.match(ln) is not None and not RE_TABLE_RULE.match(lines[i - 2])
        heads_next = is_row and i < len(lines) and RE_TABLE_RULE.match(lines[i]) is not None and RE_TABLE_RULE.match(ln) is None
        if is_row and (not prev_row or heads_next):
            table_head = []  # 새 표: 앞 표의 머리행을 물려주지 않는다
        elif rule and buf:
            table_head = [buf[-1], ln]
        # 표 아래 단서('주)' 줄과 바로 이어지는 줄)
        in_note = bool(table_head) and hm is None and not is_row and bool(ln.strip()) and (
            RE_TABLE_NOTE.match(ln) is not None or (in_note and not RE_NEW_ITEM.match(ln)))
        if not is_row and ln.strip() and not in_note:
            table_head = []
        prev_row = is_row
        over = bool(buf) and size + len(ln) + 1 > max_chars
        if over and in_note and size + len(ln) + 1 <= max_chars + MAX_TABLE_NOTE_CHARS:
            over = False  # 표 바로 아래 단서는 표와 떼어 놓지 않는다
        if over and rule and table_head:
            # 머리글과 구분선 사이에서는 자르지 않는다: 머리글을 다음 덩어리로 함께 넘긴다
            top = buf.pop()
            flush(i - 2)
            buf, size, start, over = [top], len(top) + 1, i - 1, False
        if hm or over:
            flush(i - 1)
            buf, size, start = [], 0, i
            # 표 중간에서 잘리면 다음 덩어리에도 머리행을 붙여 열 뜻을 잃지 않게 한다(줄 번호는 원문 그대로)
            if over and is_row and table_head and sum(map(len, table_head)) <= MAX_TABLE_HEAD_CHARS:
                buf = list(table_head)
                size = sum(len(x) + 1 for x in buf)
        if hm:
            level = len(hm.group(1))
            title = hm.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            head = title
            crumb = " > ".join(t for _, t in stack)
        buf.append(ln)
        size += len(ln) + 1
    flush(len(lines))
    return chunks


def is_pdf_derived(text: str, meta: Mapping[str, Any], converted: bool = False) -> bool:
    """PDF에서 옮긴 마크다운인지: 플러그인 메타 ``pdf_source`` · 머리 8줄의 ``PDF -> MD`` 표식 · 변환본 ``format: pdf``."""
    if bool(meta.get("pdf_source")):
        return True
    head = "\n".join(text.replace("\r\n", "\n").split("\n", PDF_HEADER_LINES)[:PDF_HEADER_LINES])
    if PDF_HEADER_MARK in head:
        return True
    return bool(converted and text.startswith("---") and RE_FM_FORMAT_PDF.search(text[:4096]))


def _pdf_line_kind(line: str) -> str:
    s = line.strip()
    if not s:
        return "blank"
    if s.startswith("|"):
        return "table"
    if RE_HEADING.match(line):
        return "heading"
    return "text"


def join_pdf_lines(body: str) -> Tuple[str, List[str]]:
    """PDF 줄바꿈으로 끊긴 문장을 한 줄로 잇는다(청크 본문만 · 원본 파일 불변).

    - 표 행 · 헤딩 · 코드 울타리 안 · 빈 줄 · 새 블록(목록·번호 항목·각주·인용) 시작 줄은 잇지 않는다.
    - 짧은 번호 제목(``4.1.3 여유고``)은 잇지 않고, 긴 번호 항목 문장의 이어지는 줄은 잇는다.
    - 이은 자리는 공백 1칸으로 합치고, 한글 음절 사이 경계는 ±6자 결합 조각(예: ``여유`` + ``고`` → ``여유고``)을
      돌려줘 검색 별칭에 넣는다(단어 중간 줄바꿈도 찾히도록).
    """
    lines = body.split("\n")
    out: List[str] = []
    frags: List[str] = []
    seen: set = set()
    fence: Optional[str] = None
    prev_joinable = False
    for ln in lines:
        fm = RE_FENCE.match(ln)
        if fm:
            mark = fm.group(1)[0]
            fence = None if fence == mark else (fence or mark)
            out.append(ln)
            prev_joinable = False
            continue
        if fence is not None:
            out.append(ln)
            prev_joinable = False
            continue
        kind = _pdf_line_kind(ln)
        nxt = ln.strip()
        if (prev_joinable and kind == "text" and out and RE_PDF_OPEN_START.match(nxt)
                and not RE_PDF_NO_JOIN_NEXT.match(nxt)):
            prev_s = out[-1].rstrip()
            if "\uac00" <= prev_s[-1] <= "\ud7a3" and "\uac00" <= nxt[0] <= "\ud7a3":
                left = re.findall(r"[가-힣]{1,6}$", prev_s)
                right = re.findall(r"^[가-힣]{1,6}", nxt)
                if left and right:
                    frag = left[0] + right[0]
                    if len(frag) >= 3 and frag not in seen:
                        seen.add(frag)
                        frags.append(frag)
            out[-1] = prev_s + " " + nxt
        else:
            out.append(ln)
        last = out[-1].strip()
        prev_joinable = (
            kind == "text" and bool(last) and bool(RE_PDF_OPEN_END.search(last))
            and not (RE_PDF_SHORT_NUM_PREV.match(last) and len(last) < PDF_SHORT_NUM_MAX)
        )
    return "\n".join(out), frags


def strip_frontmatter(text: str) -> str:
    """변환본 앞의 YAML frontmatter를 떼어 낸다(줄 수는 빈 줄로 보존해 줄 번호를 유지)."""
    if not text.startswith("---"):
        return text
    lines = text.split("\n")
    for i in range(1, min(len(lines), 120)):
        if lines[i].strip() == "---":
            return "\n" * (i + 1) + "\n".join(lines[i + 1:])
    return text


# 단서 아래에 빈 줄 없이 시작하는 다음 항·목: (2) · 2. · 가. · ①
RE_NEW_ITEM = re.compile(r"^\s*(?:\(\d+\)|\d+[.)]\s|\(?[가-하][.)]\s|[①-⑳])")
MAX_LINE_CHARS = 20000


# 절 경계로 보지 않는 제목: PDF 변환본의 쪽 표식(## p.12) · 앞 절이 이어진다는 제목(… (계속))
RE_SOFT_HEADING = re.compile(r"^#{1,6}\s+(?:p\.\d+\b|.*\((?:계속|cont(?:inued|'d|\.)?)\)?\s*#*\s*$)", re.I)
SECTION_MIN_CHARS = 400  # 제목뿐이거나 한두 줄짜리 절은 뒤 절까지 이어 읽는다(보통 절은 제 크기대로)
# 절이 LINE_READ_CHARS 안에 끝나지 않을 때 싣는 양: 검색이 찾는 단위(청크 + 표 단서)의 최대 크기라 찾은 내용은 늘 다 들어간다
OPEN_SECTION_CHARS = MAX_CHUNK_CHARS + MAX_TABLE_NOTE_CHARS
# '다음과 같다.' · 쌍점으로 끝나면 이어지는 제목들이 그 목록이다 → 거기서 끊지 않는다
RE_LEAD_IN = re.compile(r"(?:[:：]|(?:다음|아래)[^.]{0,12}[과와]\s*같(?:다|음|습니다)\.?|as follows\.?)[*_`\s]*$", re.I)


def _heading_level(ln: str) -> int:
    """절 경계가 되는 제목의 수준(1~6). 제목이 아니면 0."""
    m = RE_HEADING.match(ln) if ln.startswith("#") else None
    return len(m.group(1)) if m and not RE_SOFT_HEADING.match(ln) else 0


def _is_body(ln: str) -> bool:
    return bool(ln.strip()) and not RE_HEADING.match(ln)


def _fence_after(ln: str, fence: Tuple[str, str]) -> Tuple[str, str]:
    """코드 울타리 상태를 한 줄 진행한다: (표준 규칙으로 본 여는 기호열, 청크 분할이 보는 여는 기호). 밖이면 빈 문자열.

    표준에서는 같은 기호가 같은 길이 이상이고 뒤에 글자가 없어야 닫히지만 ``chunk_markdown``은 기호만 본다. 둘 다
    밖일 때만 제목을 절 경계로 쓴다: 코드 주석을 제목으로 보면 본문이 잘리고, 찾은 청크 중간에서 끊길 수도 있다.
    """
    m = RE_FENCE.match(ln) if "```" in ln or "~~~" in ln else None
    if m is None:
        return fence
    mark, rest = m.group(1), ln[m.end():]
    strict, loose = fence
    if not strict:
        strict = "" if mark[0] == "`" and "`" in rest else mark
    elif mark[0] == strict[0] and len(mark) >= len(strict) and not rest.strip():
        strict = ""
    return strict, "" if loose == mark[0] else loose or mark[0]


def section_stop(lines: Sequence[str], start: int, max_chars: int = LINE_READ_CHARS) -> int:
    """``start``(1부터)줄이 든 절이 끝난 다음 줄 번호(문서 끝이면 마지막 줄 + 1). ``max_chars`` 안에 끝나지 않으면 0.

    같은 수준이나 더 높은 수준의 제목에서 끊고 하위 절은 함께 담는다. 본문 없이 제목뿐이거나 ``SECTION_MIN_CHARS``가
    안 되거나 '다음과 같다'로 끝나면 다음 경계까지 잇는다. 쪽 표식은 경계가 아니다(PDF 조문은 쪽을 넘어 이어진다).
    """
    fence, level = ("", ""), 0
    for ln in lines[:start]:
        if not any(fence):
            level = _heading_level(ln) or level
        fence = _fence_after(ln, fence)
    size, last, body = len(lines[start - 1]) + 1, lines[start - 1], _is_body(lines[start - 1])
    for no in range(start + 1, len(lines) + 1):
        ln = lines[no - 1]
        if size > max_chars:
            return 0
        if (not any(fence) and body and size >= SECTION_MIN_CHARS and 0 < _heading_level(ln) <= level
                and not RE_LEAD_IN.search(last)):
            return no
        fence = _fence_after(ln, fence)
        size += len(ln) + 1
        body = body or _is_body(ln)
        last = ln if ln.strip() else last
    return len(lines) + 1 if size <= max_chars else 0


def _is_row(ln: str) -> bool:
    return ln.lstrip().startswith("|")


def table_head(lines: Sequence[str], start: int) -> str:
    """``start``(1부터)줄이 표 중간이면 그 표의 머리행(머리글 + 구분선). 없거나 너무 길면 빈 문자열."""
    i = start - 2
    while 1 <= i and _is_row(lines[start - 1]) and _is_row(lines[i]):
        if RE_TABLE_RULE.match(lines[i]) and _is_row(lines[i - 1]) and not RE_TABLE_RULE.match(lines[i - 1]):
            head = lines[i - 1] + "\n" + lines[i]
            return head if len(head) <= MAX_TABLE_HEAD_CHARS else ""
        i -= 1
    return ""


def read_window(text: str, line: int, max_chars: int = LINE_READ_CHARS, *, section: bool = False) -> Dict[str, Any]:
    """원문의 ``line``번째 줄부터 ``max_chars``까지 줄 단위로 잘라 준다(검색 결과의 L번호와 같은 기준).

    ``section=True``면 그 줄이 든 절이 끝나는 곳에서 멈춘다(``section_end``). 절이 상한 안에 끝나지 않으면(제목이
    없는 PDF 변환본·아주 긴 표) 어차피 중간에서 끊기므로 ``OPEN_SECTION_CHARS``까지만 싣고 이어 읽게 한다.
    표 중간에서 시작하면 열 뜻을 알 수 있도록 머리행을 ``table_head``로 함께 준다(``text``는 항상 원문 그대로).
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start = max(1, min(int(line), len(lines)))
    line_cap = MAX_LINE_CHARS if max_chars >= LINE_READ_CHARS else max(1, max_chars)
    stop = section_stop(lines, start, max_chars) if section else 0
    if section and not stop:
        max_chars = min(max_chars, OPEN_SECTION_CHARS)
    out: List[str] = []
    size = 0
    cut = body = False
    last = ""
    for ln in lines[start - 1:stop - 1 if stop else None]:
        if out and size + len(ln) + 1 > max_chars:
            # 제목 바로 아래 본문이 한 줄로 길거나(표·병합 문단) 표 바로 아래 단서('주)')면 상한을 넘겨서라도 싣는다
            note = _is_row(last) and RE_TABLE_NOTE.match(ln) and size + len(ln) < LINE_READ_CHARS
            if not section or size > LINE_READ_CHARS or (body and not note):
                break
        # 한 줄이 매우 길면(PDF 병합 문단) 상한을 늘려 싣고, 그래도 넘치면 잘렸다고 알린다
        out.append(ln[:line_cap])
        cut = cut or len(ln) > line_cap
        body = body or _is_body(ln)
        size += len(ln) + 1
        last = ln if ln.strip() else last
    end = start + len(out) - 1
    return {"text": "\n".join(out), "line_start": start, "line_end": end, "line_total": len(lines),
            "truncated": cut, "section_end": bool(stop) and end == stop - 1,
            "table_head": table_head(lines, start) if section else ""}


def doc_title(rel_path: str, text: str) -> str:
    for ln in text.split("\n")[:60]:
        m = RE_HEADING.match(ln)
        if m and len(m.group(1)) == 1:
            return m.group(2).strip()[:200]
    return Path(rel_path).stem[:200]


class ManualIndex:
    """doc_roots 전용 로컬 색인."""

    def __init__(
        self,
        ws_root: Path,
        doc_roots: Sequence[str],
        db_path: Path,
        lock_path: Optional[Path] = None,
        *,
        index_globs: Sequence[str] = (),
        skip_dirs: Iterable[str] = (),
        plugin: Optional[DomainPlugin] = None,
        sync_roots: Iterable[Path] = (),
        converted_dir: Optional[Path] = None,
        local_doc_roots: Sequence[Mapping[str, str]] = (),
        doc_exts: Sequence[str] = DOC_EXTS,
    ) -> None:
        self.ws_root = Path(ws_root)
        self.converted_dir = Path(converted_dir) if converted_dir else None
        self.doc_roots = tuple(doc_roots)
        self.doc_exts: Tuple[str, ...] = tuple(e.lower() for e in (doc_exts or DOC_EXTS))
        self.local_doc_roots: Tuple[Dict[str, str], ...] = tuple(
            {"alias": str(x["alias"]), "path": str(x["path"])} for x in local_doc_roots
        )
        self.index_globs = tuple(index_globs)
        self.skip_dirs = frozenset(s.lower() for s in skip_dirs)
        self.db_path = Path(db_path)
        self.lock_path = Path(lock_path) if lock_path else self.db_path.with_name("manuals_index.lock")
        self.plugin = plugin or GeneralPlugin()
        self.sync_roots = tuple(sync_roots)
        self._conn: Optional[sqlite3.Connection] = None
        self._last_fresh_mono: float = 0.0

    @classmethod
    def from_config(cls, cfg: Any, plugin: Optional[DomainPlugin] = None) -> "ManualIndex":
        mi = cls(
            cfg.cloud_root, cfg.doc_roots, cfg.manual_db_path, cfg.manuals_lock_path,
            index_globs=cfg.index_globs, skip_dirs=cfg.skip_dirs, plugin=plugin, sync_roots=cfg.sync_roots,
            converted_dir=getattr(cfg, "converted_dir", None),
            local_doc_roots=getattr(cfg, "local_doc_roots", ()),
            doc_exts=getattr(cfg, "doc_exts", DOC_EXTS),
        )
        # 미연결 + 매니페스트 사본 없음 = doc_roots를 모르는 채 시작한 프로세스 → 연결돼도 클라우드 행은 재시작 전까지 지킨다
        mi.hold_cloud = not getattr(cfg, "cloud_root_available", True) and not getattr(cfg, "manifest_from_cache", False)
        return mi

    def open(self) -> sqlite3.Connection:
        if self._conn is None:
            _paths.assert_not_in_sync_dir(self.db_path, self.sync_roots + (self.ws_root,), what="SQLite 매뉴얼 색인")
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.db_path), timeout=5.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            # 이미 만들어진 색인이면 아무것도 쓰지 않는다(다른 프로세스가 재색인 중이어도 바로 열려야 한다)
            ready = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('meta','docs','chunks','chunks_fts')").fetchone()[0] == 4
            if not (ready and conn.execute("SELECT 1 FROM meta WHERE key='schema_version'").fetchone()):
                conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript(SCHEMA_SQL)
                conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)", (SCHEMA_VERSION,))
                conn.commit()
            self._conn = conn
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _meta(self, key: str) -> Optional[str]:
        r = self.open().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r[0] if r else None

    def _set_meta(self, key: str, value: str) -> None:
        self.open().execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, value))

    @staticmethod
    def _is_protected_row(row_root: str, ws_ok: bool, protected_roots: Set[str], rel: str = "") -> bool:
        if row_root in protected_roots or any(rel.startswith(k + "/") for k in protected_roots):
            return True
        if not ws_ok and not row_root.startswith(LOCAL_DOC_PREFIX) and row_root != "converted":
            return True
        return False

    # --- 파일 목록 ------------------------------------------------------------
    def _scan_files_checked(self) -> Tuple[List[Tuple[str, str, Path]], Set[str], Set[str], bool]:
        """(files, unavailable_roots, walk_err_roots, ws_ok). 미연결·읽기오류 폴더만 삭제에서 보호한다."""
        out: List[Tuple[str, str, Path]] = []
        seen: Set[str] = set()
        unavailable: Set[str] = set()
        walk_err_roots: Set[str] = set()
        ws_ok = _paths._is_dir(self.ws_root) and not getattr(self, "hold_cloud", False)

        for root in self.doc_roots:
            base = _paths.safe_join(self.ws_root, root)
            if not ws_ok or base is None or not _paths._is_dir(base):
                unavailable.add(root)
                continue

            def _on_cloud_err(exc: OSError, _b: Path = base, _k: str = root) -> None:
                walk_err_roots.add(_paths.walk_error_prefix(exc, _b, _k))

            for dirpath, dirnames, filenames in os.walk(base, followlinks=False, onerror=_on_cloud_err):
                dirnames[:] = sorted(
                    d for d in dirnames
                    if not d.startswith(".") and d.lower() not in self.skip_dirs and not _paths.is_conflict_copy(d, is_dir=True)
                )
                in_conv = "_converted" in Path(dirpath).parts
                sibs = None if in_conv else _paths.normalize_sibling_names(filenames)
                for fn in sorted(filenames):
                    if not fn.lower().endswith(self.doc_exts) or fn.startswith(".") or _paths.is_conflict_copy(fn, siblings=sibs):
                        continue
                    p = Path(dirpath) / fn
                    if _paths.is_symlink(p):
                        continue
                    rel = unicodedata.normalize("NFC", p.relative_to(self.ws_root).as_posix())
                    if rel not in seen:
                        seen.add(rel)
                        out.append((rel, root, p))

        for item in self.local_doc_roots:
            alias = item["alias"]
            base = Path(item["path"])
            root_key = LOCAL_DOC_PREFIX + alias
            if not _paths._is_dir(base):
                unavailable.add(root_key)
                continue

            def _on_local_err(exc: OSError, _b: Path = base, _k: str = root_key) -> None:
                walk_err_roots.add(_paths.walk_error_prefix(exc, _b, _k))

            for dirpath, dirnames, filenames in os.walk(base, followlinks=False, onerror=_on_local_err):
                dirnames[:] = sorted(
                    d for d in dirnames
                    if not d.startswith(".") and d.lower() not in self.skip_dirs and not _paths.is_conflict_copy(d, is_dir=True)
                )
                in_conv = "_converted" in Path(dirpath).parts
                sibs = None if in_conv else _paths.normalize_sibling_names(filenames)
                for fn in sorted(filenames):
                    if not fn.lower().endswith(self.doc_exts) or fn.startswith(".") or _paths.is_conflict_copy(fn, siblings=sibs):
                        continue
                    p = Path(dirpath) / fn
                    if _paths.is_symlink(p):
                        continue
                    sub = unicodedata.normalize("NFC", p.relative_to(base).as_posix())
                    rel = f"{root_key}/{sub}"
                    if rel not in seen:
                        seen.add(rel)
                        out.append((rel, root_key, p))

        if self.converted_dir is not None and _paths._is_dir(self.converted_dir):
            for p in sorted(self.converted_dir.glob("*.md")):
                if p.is_file() and not p.is_symlink() and not _paths.is_conflict_copy(p.name):
                    rel = LOCAL_CONVERTED_PREFIX + unicodedata.normalize("NFC", p.name)
                    if rel not in seen:
                        seen.add(rel)
                        out.append((rel, "converted", p))

        if self.index_globs:
            if not ws_ok:
                unavailable.add("index_globs")
            else:
                glob_sibs_cache: Dict[Path, frozenset] = {}
                for pat in self.index_globs:
                    for p in sorted(self.ws_root.glob(pat)):
                        if not (p.is_file() and p.suffix.lower() in self.doc_exts):
                            continue
                        par = p.parent
                        sibs = glob_sibs_cache.get(par)
                        if sibs is None:
                            try:
                                sibs = _paths.normalize_sibling_names(e.name for e in par.iterdir())
                            except OSError:
                                sibs = _paths.normalize_sibling_names(())
                            glob_sibs_cache[par] = sibs
                        if _paths.is_conflict_copy(p.name, siblings=sibs):
                            continue
                        rel = unicodedata.normalize("NFC", p.relative_to(self.ws_root).as_posix())
                        if rel not in seen:
                            seen.add(rel)
                            out.append((rel, "index_globs", p))
        return out, unavailable, walk_err_roots, ws_ok

    def scan_files(self) -> List[Tuple[str, str, Path]]:
        """(rel_path, root, 절대경로). 심볼릭 링크·숨김·skip_dirs·충돌 사본 제외."""
        files, _unavail, _werr, _ws_ok = self._scan_files_checked()
        return files

    def ensure_fresh(self, ttl_sec: float = DEFAULT_FRESH_TTL_SEC) -> Optional[Dict[str, Any]]:
        """TTL 경과 시 doc_roots·로컬 변환 캐시 변경 여부를 stat으로 확인해 변경이 있으면 증분 색인한다."""
        now = time.monotonic()
        if ttl_sec > 0 and self._last_fresh_mono > 0 and (now - self._last_fresh_mono) < ttl_sec:
            return None
        conn = self.open()
        if self._meta("fts_pending") == "1" or (self._meta("domain_plugin") or self.plugin.name) != self.plugin.name:
            res = self.reindex(auto=True)
            if not res.get("skipped_locked"):
                self._last_fresh_mono = time.monotonic()
            return res
        files, unavail, werr, ws_ok = self._scan_files_checked()
        protected = unavail | werr
        existing = {
            r["rel_path"]: (r["file_size"], r["file_mtime_ns"])
            for r in conn.execute("SELECT rel_path, root, file_size, file_mtime_ns FROM docs WHERE root != 'virtual'")
            if not self._is_protected_row(r["root"], ws_ok, protected, r["rel_path"])
        }
        need = False
        active_cnt = 0
        for rel, root, p in files:
            if self._is_protected_row(root, ws_ok, protected, rel):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if _paths.is_online_only(st) or st.st_size > MAX_FILE_BYTES:
                continue
            active_cnt += 1
            prev = existing.get(rel)
            if prev is None or prev[0] != st.st_size or prev[1] != st.st_mtime_ns:
                need = True
                break
        if not need and active_cnt != len(existing):
            need = True
        if not need:
            self._last_fresh_mono = time.monotonic()
            return None
        res = self.reindex(auto=True)
        if not res.get("skipped_locked"):
            self._last_fresh_mono = time.monotonic()
        return res

    # --- 색인 ----------------------------------------------------------------
    def reindex(self, full: bool = False, lock_timeout: float = 2.0, batch_commit: int = BATCH_COMMIT,
                auto: bool = False, *, allow_downgrade: bool = False) -> Dict[str, Any]:
        """색인 갱신. ``auto``(검색 중 자동 갱신)는 옛 방식 색인을 통째로 다시 만들지 않고 바뀐 파일만 고친다."""
        conn = self.open()
        lock = _paths.FileLock(self.lock_path)
        if not lock.try_acquire(lock_timeout):
            return {"skipped_locked": True, "added": 0, "updated": 0, "removed": 0}
        try:
            resumed = self._meta("fts_pending") == "1"
            plugin_changed = (self._meta("domain_plugin") or self.plugin.name) != self.plugin.name
            index_rev = self._index_rev()
            if not plugin_changed and not allow_downgrade and rev_is_newer(self._meta_rev_dict(), index_rev):
                # 켜져 있던 구 MCP 서버 등이 더 새 버전 색인을 옛 규칙으로 되돌리는 사고를 막는다
                self._last_fresh_mono = time.monotonic()
                return {
                    "skipped_locked": False, "skipped_newer_index": True,
                    "have_rev": self._meta("index_rev"), "want_rev": index_rev,
                    "added": 0, "updated": 0, "removed": 0,
                    "total": conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0],
                }
            files, unavail, werr, ws_ok = self._scan_files_checked()
            rels = [r[0] for r in conn.execute("SELECT rel_path FROM docs")] if werr else []
            werr = {k for k in werr if any(r.startswith(k + "/") for r in rels)}  # 지킬 기존 행이 있는 폴더만
            protected = unavail | werr
            has_docs = conn.execute("SELECT 1 FROM docs LIMIT 1").fetchone() is not None
            has_protected_cloud = (not ws_ok) and (
                bool(self.doc_roots)
                or conn.execute(
                    "SELECT 1 FROM docs WHERE root NOT LIKE '@local/%' AND root != 'converted' LIMIT 1"
                ).fetchone() is not None
            )
            unavail_list = sorted(protected | ({"<cloud_root>"} if has_protected_cloud else set()))
            any_unavail = bool(unavail_list)

            if plugin_changed:
                full = True
            rev_changed = not rev_is_current(self._meta_rev_dict(), index_rev)
            keep_rev = False
            if rev_changed and not full and has_docs:
                if auto or any_unavail:
                    rev_changed, keep_rev = False, True  # 몇 분 걸리는 재분류는 사용자가 reindex를 실행할 때만
                elif not self._has_offline():
                    full = True  # 문서마다 지우고 넣으면 전문검색 색인이 1.5배로 붓는다 → 비우고 새로 만든다
            if full and any_unavail and has_docs:
                # 누락/읽기오류 루트가 있는 상태에서 전체 재구축(_reset_fts)은 기존 행을 보존할 수 없으므로 거부한다
                self._last_fresh_mono = time.monotonic()
                return {
                    "skipped_locked": False, "skipped_unavailable": True,
                    "skipped_unavailable_roots": unavail_list,
                    "resumed": resumed, "plugin_changed": plugin_changed, "full": False,
                    "added": 0, "updated": 0, "removed": 0, "skipped_offline": 0,
                    "batches_committed": 0,
                    "total": conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0],
                }
            # 이미 쓰던 색인을 통째로 다시 만들 때는 한 트랜잭션으로 묶는다: 다른 프로세스는 끝날 때까지 옛 색인을
            # 그대로 검색하고, 도중에 꺼져도 옛 색인이 남는다(비운 채 멈추지 않는다)
            atomic = full and has_docs
            if atomic:
                conn.commit()
                conn.execute("BEGIN IMMEDIATE")
            else:
                if not has_docs:
                    self._set_meta("index_rev", index_rev)  # 처음 만드는 색인: 도중에 멈춰도 이어서 채우면 된다
                self._set_meta("fts_pending", "1")
                conn.commit()
            if rev_changed and not full:
                self._realign_fts()
            if full:
                self._reset_fts()
                conn.execute("DELETE FROM chunks")
                conn.execute("DELETE FROM docs")
            existing = {r["rel_path"]: (r["doc_id"], r["root"], r["file_size"], r["file_mtime_ns"])
                        for r in conn.execute("SELECT doc_id, rel_path, root, file_size, file_mtime_ns FROM docs")}
            seen = set()
            added = updated = 0
            skipped_offline = 0
            dirty_since_commit = 0
            batches_committed = 0
            for i, (rel, root, path) in enumerate(files):
                if i and i % BATCH_HEARTBEAT == 0:
                    lock.heartbeat()
                try:
                    st = path.stat()
                except OSError:
                    seen.add(rel)  # 방금 목록에 있던 파일이다 — 도중에 끊긴 것으로 보고 기존 행을 지키고 다음 회차에 다시 본다
                    continue
                if st.st_size > MAX_FILE_BYTES:
                    # 4MiB 초과로 색인 대상에서 빠진 파일은 seen에 넣지 않아 옛 색인 행을 깔끔히 정리한다
                    continue
                seen.add(rel)
                prev = existing.get(rel)
                if prev and not rev_changed and prev[2] == st.st_size and prev[3] == st.st_mtime_ns:
                    continue
                if _paths.is_online_only(st):
                    # 스트리밍 placeholder는 열지 않는다(하이드레이션 방지)
                    skipped_offline += 1
                    continue
                try:
                    raw = path.read_bytes()
                except OSError:
                    continue
                if prev:
                    self._delete_doc(prev[0])
                self._insert_doc(rel, root, raw, st)
                if prev:
                    updated += 1
                else:
                    added += 1
                dirty_since_commit += 1
                if batch_commit > 0 and dirty_since_commit >= batch_commit:
                    if not atomic:
                        conn.commit()
                    lock.heartbeat()
                    dirty_since_commit = 0
                    batches_committed += not atomic
            removed = 0
            for rel, (doc_id, row_root, _s, _m) in existing.items():
                if rel not in seen and not self._is_protected_row(row_root, ws_ok, protected, rel):
                    self._delete_doc(doc_id)
                    removed += 1
            if ws_ok:
                for ent in self.plugin.virtual_scan_entries(self.ws_root):
                    rel = str(ent.get("rel_path") or "")
                    if rel and rel not in seen and conn.execute("SELECT 1 FROM docs WHERE rel_path=?", (rel,)).fetchone() is None:
                        self._insert_virtual(ent)
            if resumed:
                # 행 수가 같아도 짝이 어긋날 수 있으므로(옛 판과 오간 색인) 양쪽을 맞대어 본다
                bad = conn.execute("SELECT 1 FROM chunks WHERE chunk_id NOT IN (SELECT chunk_id FROM chunks_fts)"
                                   " UNION ALL SELECT 1 FROM chunks_fts WHERE chunk_id NOT IN (SELECT chunk_id FROM chunks) LIMIT 1").fetchone()
                if bad:
                    # 멀쩡한 줄(별칭 포함)은 두고, 짝 없는 줄만 지우고 빠진 줄만 채운다
                    self._realign_fts()
                    conn.execute("DELETE FROM chunks_fts WHERE rowid NOT IN (SELECT chunk_id FROM chunks)")
                    for cid, title, crumb, body, code in conn.execute(
                        "SELECT c.chunk_id, d.title, c.breadcrumb, c.body, d.code FROM chunks c JOIN docs d ON d.doc_id = c.doc_id"
                        " WHERE c.chunk_id NOT IN (SELECT rowid FROM chunks_fts)").fetchall():
                        conn.execute(
                            "INSERT INTO chunks_fts(rowid, chunk_id, title, breadcrumb, body, aliases) VALUES(?,?,?,?,?,?)",
                            (cid, cid, title, crumb, strip_script_tags(body), self.plugin.code_aliases(code) if code else ""))
            now_iso = _utc_now_iso_us()
            self._set_meta("domain_plugin", self.plugin.name)
            if not keep_rev and not (rev_changed and skipped_offline):
                self._set_meta("index_rev", index_rev)  # 아직 못 읽은 온라인 전용 파일이 있으면 다음에 이어서 갱신
                self._set_meta("index_rev_at", now_iso)
            self._set_meta("last_indexed_at", now_iso)
            self._set_meta("fts_pending", "0")
            conn.commit()
            if full:
                self._shrink()
            self._last_fresh_mono = time.monotonic()
            out_res: Dict[str, Any] = {
                "skipped_locked": False, "resumed": resumed, "plugin_changed": plugin_changed, "full": full,
                "added": added, "updated": updated, "removed": removed, "skipped_offline": skipped_offline,
                "batches_committed": batches_committed,
                "total": conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0],
            }
            if unavail_list:
                out_res["skipped_unavailable_roots"] = unavail_list
            return out_res
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            lock.release()

    def _index_rev(self) -> str:
        return f"{INDEX_REV}|{getattr(self.plugin, 'classify_version', '')}"

    def _meta_rev_dict(self) -> Dict[str, Optional[str]]:
        return {k: self._meta(k) for k in ("index_rev", "index_rev_at", "last_indexed_at")}

    def newer_index(self) -> bool:
        """문서 색인이 현재 프로세스보다 더 새 버전으로 만들어졌는지."""
        if (self._meta("domain_plugin") or self.plugin.name) != self.plugin.name:
            return False
        return rev_is_newer(self._meta_rev_dict(), self._index_rev())

    def outdated(self) -> bool:
        """분할·분류 방식이 옛 판이거나 구버전이 덮어쓴 색인인지. 재색인은 검색 중에 자동으로 돌리지 않고 알리기만 한다."""
        m = self._meta_rev_dict()
        if m["last_indexed_at"] is None:
            return False
        if self.newer_index():
            return False
        return not rev_is_current(m, self._index_rev())

    def _converted_frontmatter(self, rel_path: str) -> str:
        """변환본 앞 4KB의 frontmatter 본문(없거나 변환본이 아니면 빈 문자열)."""
        rel = unicodedata.normalize("NFC", (rel_path or "").strip().replace("\\", "/"))
        p: Optional[Path] = None
        if rel.startswith(LOCAL_CONVERTED_PREFIX):
            name = rel[len(LOCAL_CONVERTED_PREFIX):]
            if self.converted_dir is not None and re.fullmatch(r"[^/\\:]{1,200}\.md", name) and not name.startswith("."):
                p = self.converted_dir / name
        elif "/_converted/" in "/" + rel:
            if rel.startswith(LOCAL_DOC_PREFIX):
                rest = rel[len(LOCAL_DOC_PREFIX):]
                if "/" in rest:
                    alias, sub = rest.split("/", 1)
                    base = next((Path(x["path"]) for x in self.local_doc_roots if x["alias"].lower() == alias.lower()), None)
                    if base is not None:
                        p = _paths.safe_join(base, sub)
            else:
                p = _paths.safe_join(self.ws_root, rel)
        if p is None:
            return ""
        try:
            st = p.stat()
            if _paths.is_online_only(st):
                return ""
            with open(p, "rb") as fp:
                head = fp.read(4096).decode("utf-8", errors="replace")
        except OSError:
            return ""
        head = head.replace("\r\n", "\n")
        if not head.startswith("---\n"):
            return ""
        end = head.find("\n---", 4)
        return head[4:end] if end != -1 else head[4:]

    def is_converted_truncated(self, rel_path: str) -> bool:
        """변환본 frontmatter에 ``truncated: true``가 있는지 앞 4KB만 읽어 확인한다(검색 결과 표시용)."""
        fm = self._converted_frontmatter(rel_path)
        return bool(fm and RE_FM_TRUNCATED.search(fm))

    def converted_hidden_reasons(self, rel_path: str) -> List[str]:
        """변환본 frontmatter에 숨은 내용 제외 사유가 있으면 목록으로 돌려준다."""
        fm = self._converted_frontmatter(rel_path)
        if not fm:
            return []
        m = RE_FM_HIDDEN_REASONS.search(fm)
        if m:
            raw = [x.strip().strip('"').strip("'") for x in m.group(1).split(",") if x.strip()]
            if raw:
                return raw
        if RE_SUSPICIOUS_FM.search(fm):
            return ["hidden_text"]
        return []

    def count_excluded_prior(
        self,
        query: str,
        category: str = "all",
        *,
        include_appendix: bool = False,
    ) -> int:
        """기본 검색에서 제외된 구판·보관(``prior_ref``) 일치 문서 건수."""
        from . import manual_search

        conn = self.open()
        return manual_search.count_excluded_prior_conn(
            conn, query, self.plugin, category=category, include_appendix=include_appendix,
        )

    def _shrink(self) -> None:
        """빈 페이지가 1/4을 넘으면 파일을 줄인다. 다른 프로세스가 쓰는 중이면 건너뛴다(빈 자리는 다음에 재사용된다)."""
        conn = self.open()
        free, total = (conn.execute(f"PRAGMA {k}").fetchone()[0] for k in ("freelist_count", "page_count"))
        if free * 4 > total:
            try:
                conn.execute("VACUUM")
            except sqlite3.Error:
                pass

    def _reset_fts(self) -> None:
        """전문검색 표를 비운다. FTS5의 DELETE는 삭제 표식을 쌓아 파일이 1.5배로 붓기 때문에 표를 새로 만든다."""
        conn = self.open()
        conn.execute("DROP TABLE IF EXISTS chunks_fts")
        conn.execute(FTS_SQL)

    def _realign_fts(self) -> None:
        """옛 색인의 전문검색 rowid를 chunk_id와 맞춘다(별칭 보존). 이후 삭제는 rowid로 바로 찾는다."""
        conn = self.open()
        bad = conn.execute("SELECT 1 FROM chunks_fts WHERE rowid != chunk_id LIMIT 1").fetchone()
        if bad is None:
            return
        own = not conn.in_transaction
        if own:
            conn.execute("BEGIN IMMEDIATE")  # 표가 없는 순간을 다른 프로세스에 보이지 않는다
        try:
            conn.execute("CREATE TEMP TABLE fts_copy AS SELECT chunk_id, title, breadcrumb, body, aliases FROM chunks_fts")
            self._reset_fts()
            conn.execute("INSERT INTO chunks_fts(rowid, chunk_id, title, breadcrumb, body, aliases)"
                         " SELECT chunk_id, chunk_id, title, breadcrumb, body, aliases FROM fts_copy")
            conn.execute("DROP TABLE fts_copy")
        except BaseException:
            if own:
                conn.rollback()
            raise
        if own:
            conn.commit()

    def _has_offline(self) -> bool:
        for _rel, _root, path in self.scan_files():
            try:
                if _paths.is_online_only(path.stat()):
                    return True
            except OSError:
                continue
        return False

    def _insert_fts(self, cid: int, title: str, crumb: str, body: str, aliases: str) -> None:
        conn = self.open()
        # 보통 rowid = chunk_id. 옛 색인에서 그 자리가 이미 쓰였으면 빈 rowid에 넣는다(_delete_doc이 구분한다)
        used = conn.execute("SELECT 1 FROM chunks_fts WHERE rowid=?", (cid,)).fetchone()
        conn.execute("INSERT INTO chunks_fts(rowid, chunk_id, title, breadcrumb, body, aliases) VALUES(?,?,?,?,?,?)",
                     (None if used else cid, cid, title, crumb, strip_script_tags(body), aliases))

    def _delete_doc(self, doc_id: int) -> None:
        conn = self.open()
        stray = []
        for (cid,) in conn.execute("SELECT chunk_id FROM chunks WHERE doc_id=?", (doc_id,)).fetchall():
            # 옛 판이 만든 색인은 rowid와 chunk_id가 다를 수 있다. 확인 없이 지우면 다른 문서의 줄이 사라진다
            row = conn.execute("SELECT chunk_id FROM chunks_fts WHERE rowid=?", (cid,)).fetchone()
            if row is not None and row[0] == cid:
                conn.execute("DELETE FROM chunks_fts WHERE rowid=?", (cid,))
            else:
                stray.append(cid)
        for k in range(0, len(stray), 500):
            part = stray[k:k + 500]
            conn.execute("DELETE FROM chunks_fts WHERE chunk_id IN (" + ",".join("?" * len(part)) + ")", part)
        conn.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
        conn.execute("DELETE FROM docs WHERE doc_id=?", (doc_id,))

    def _insert_doc(self, rel: str, root: str, raw: bytes, st: os.stat_result) -> None:
        conn = self.open()
        text = raw.decode("utf-8", errors="replace")
        converted = rel.startswith(LOCAL_CONVERTED_PREFIX) or "/_converted/" in "/" + rel
        # 변환본은 파일명이 납작해져 폴더 정보(구버전·프로그램 등)를 잃는다 → 원본 경로로 분류한다
        src = RE_FM_SOURCE_REL.search(text[:4096]) if converted and text.startswith("---") else None
        meta = self.plugin.classify(src.group(1) if src else rel)
        st_m = RE_FM_STATUS.search(text[:4096]) if src else None
        no_body = bool(st_m and st_m.group(1).startswith(EMPTY_CONVERT_STATUS))
        pdf_src = is_pdf_derived(text, meta, converted)
        suspicious = has_hidden_chars(text)
        if converted:
            suspicious = suspicious or bool(RE_SUSPICIOUS_FM.search(text[:4096]))
            text = strip_frontmatter(text)
        title = doc_title(rel, text)
        code = self.plugin.canonicalize_code(meta.get("code") or meta.get("kds_code", "") or "")
        cur = conn.execute(
            "INSERT INTO docs(rel_path, root, title, category, tier, version_role, badge, pair_key, gate, code,"
            " suspicious_hidden, file_size, file_mtime_ns, content_sha12, indexed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rel, root, title, meta.get("category") or "docs", int(meta.get("tier") or 2),
             meta.get("version_role") or "current", meta.get("badge") or "", meta.get("pair_key") or "",
             meta.get("gate") or "", code, 1 if suspicious else 0, st.st_size, st.st_mtime_ns,
             hashlib.sha256(raw).hexdigest()[:12], _paths.utc_now_iso()),
        )
        doc_id = cur.lastrowid
        chunks = [] if no_body else (self.plugin.special_chunks(rel, text, meta) or chunk_markdown(text))
        base_aliases = self.plugin.code_aliases(code) if code else ""
        for idx, ch in enumerate(chunks):
            aliases = base_aliases
            if pdf_src:
                joined, frags = join_pdf_lines(str(ch.get("body", "")))
                ch = dict(ch, body=joined)
                if frags:
                    aliases = (aliases + " " + " ".join(frags)).strip()
            c = conn.execute(
                "INSERT INTO chunks(doc_id, chunk_idx, heading, breadcrumb, line_start, line_end, body) VALUES(?,?,?,?,?,?,?)",
                (doc_id, idx, ch.get("heading", ""), ch.get("breadcrumb", ""), int(ch.get("line_start", 1)),
                 int(ch.get("line_end", 1)), ch.get("body", "")),
            )
            self._insert_fts(c.lastrowid, title, ch.get("breadcrumb", ""), ch.get("body", ""), aliases)

    def _insert_virtual(self, ent: Dict[str, Any]) -> None:
        conn = self.open()
        cur = conn.execute(
            "INSERT INTO docs(rel_path, root, title, category, tier, version_role, badge, pair_key, gate, code,"
            " suspicious_hidden, file_size, file_mtime_ns, content_sha12, indexed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ent["rel_path"], "virtual", str(ent.get("title") or ent["rel_path"]), str(ent.get("category") or "docs"),
             3, "virtual", str(ent.get("badge") or "VIRTUAL"), "", "", "", 0, 0, 0, "virtual", _paths.utc_now_iso()),
        )
        body = str(ent.get("body") or "")
        c = conn.execute(
            "INSERT INTO chunks(doc_id, chunk_idx, heading, breadcrumb, line_start, line_end, body) VALUES(?,?,?,?,?,?,?)",
            (cur.lastrowid, 0, "", "", 1, 1, body),
        )
        self._insert_fts(c.lastrowid, str(ent.get("title") or ""), "", body, "")

    # --- 조회 ----------------------------------------------------------------
    def search(
        self,
        query: str,
        category: str = "all",
        limit: int = 8,
        *,
        include_prior: bool = False,
        include_appendix: bool = False,
    ) -> List[Dict[str, Any]]:
        return manual_search.search_manual_conn(
            self.open(), query, self.plugin, category, limit,
            include_prior=include_prior, include_appendix=include_appendix,
        )

    def read_doc(self, rel_path: str, max_chars: int = 20000, line: Optional[int] = None) -> Dict[str, Any]:
        """doc_roots 안 문서 원문(읽기 전용). doc_roots 밖 경로는 거부."""
        rel = unicodedata.normalize("NFC", (rel_path or "").strip().replace("\\", "/"))
        if rel.startswith(LOCAL_CONVERTED_PREFIX):
            return self._read_local_converted(rel, max_chars, line)
        if rel.startswith(LOCAL_DOC_PREFIX):
            return self._read_local_root_doc(rel, max_chars, line)
        p = _paths.safe_join(self.ws_root, rel)
        if p is None:
            raise ValueError("허용되지 않은 경로입니다.")
        allowed = any(
            _paths.is_under(p, self.ws_root / r) for r in self.doc_roots
        ) or any(fnmatch.fnmatch(rel, g) for g in self.index_globs)
        if not allowed or p.suffix.lower() not in self.doc_exts:
            raise ValueError("doc_roots 안의 문서만 읽을 수 있습니다.")
        try:
            st = p.stat()
            if _paths.is_online_only(st):
                raise ValueError("온라인 전용(스트리밍) 파일이라 열지 않았습니다. 오프라인 사용 가능으로 설정하세요.")
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            raise ValueError("문서를 읽을 수 없습니다.") from None
        if line:
            return {"rel_path": rel, "title": doc_title(rel, text), **read_window(text, line, min(max_chars, LINE_READ_CHARS), section=True)}
        return {"rel_path": rel, "title": doc_title(rel, text), "text": text[:max_chars], "truncated": len(text) > max_chars}

    def _read_local_root_doc(self, rel: str, max_chars: int, line: Optional[int] = None) -> Dict[str, Any]:
        """PC 전용 읽기 전용 외부 문서 루트(@local/<alias>/...) 원문 읽기."""
        rest = rel[len(LOCAL_DOC_PREFIX):]
        if "/" not in rest:
            raise ValueError("허용되지 않은 외부 문서 경로입니다.")
        alias, sub = rest.split("/", 1)
        base = next((Path(x["path"]) for x in self.local_doc_roots if x["alias"].lower() == alias.lower()), None)
        if base is None:
            raise ValueError("등록되지 않은 로컬 문서 루트입니다.")
        p = _paths.safe_join(base, sub)
        if p is None or p.suffix.lower() not in self.doc_exts:
            raise ValueError("허용되지 않은 외부 문서 경로입니다.")
        try:
            st = p.stat()
            if _paths.is_online_only(st):
                raise ValueError("온라인 전용(스트리밍) 파일이라 열지 않았습니다. 오프라인 사용 가능으로 설정하세요.")
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            raise ValueError("문서를 읽을 수 없습니다.") from None
        if line:
            return {"rel_path": rel, "title": doc_title(rel, text), **read_window(text, line, min(max_chars, LINE_READ_CHARS), section=True)}
        return {"rel_path": rel, "title": doc_title(rel, text), "text": text[:max_chars], "truncated": len(text) > max_chars}

    def _read_local_converted(self, rel: str, max_chars: int, line: Optional[int] = None) -> Dict[str, Any]:
        name = rel[len(LOCAL_CONVERTED_PREFIX):]
        if self.converted_dir is None or not re.fullmatch(r"[^/\\:]{1,200}\.md", name) or name.startswith("."):
            raise ValueError("허용되지 않은 변환본 경로입니다.")
        p = self.converted_dir / name
        try:
            text = strip_frontmatter(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            raise ValueError("변환본을 읽을 수 없습니다.") from None
        if not line:
            text = text.lstrip("\n")  # 줄 지정 읽기는 색인과 같은 줄 번호를 써야 하므로 그대로 둔다
        if line:
            return {"rel_path": rel, "title": doc_title(rel, text), **read_window(text, line, min(max_chars, LINE_READ_CHARS), section=True)}
        return {"rel_path": rel, "title": doc_title(rel, text), "text": text[:max_chars], "truncated": len(text) > max_chars}

    def list_docs(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.open().execute(
            "SELECT rel_path, root, title, category, version_role, badge, pair_key, suspicious_hidden FROM docs ORDER BY rel_path")]

    def stats(self) -> Dict[str, Any]:
        conn = self.open()
        return {
            "docs": conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0],
            "chunks": conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
            "domain_plugin": self._meta("domain_plugin"),
            "fts_pending": self._meta("fts_pending"),
            "last_indexed_at": self._meta("last_indexed_at"),
        }
