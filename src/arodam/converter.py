"""로컬 기본 문서 변환기 ``arodam convert`` (Tier 5 · 코어는 표준 라이브러리 전용).

- 기본 저장 위치는 PC 로컬 캐시 ``<cache>/converted/`` — 클라우드 쓰기 0회 · 충돌 사본 0건 ·
  기존 마크다운 볼트 오염 0건. ``doc_roots`` 원본은 엄격한 읽기 전용이다.
- ``--publish`` 옵트인: ``writable_canonical`` 기기 1대만 ``<doc_root>/_converted/``에 쓴다.
  ``os.replace`` 교체는 쓰지 않는다(파일 ID·소유자 유지). 우리 변환본이면 같은 파일 in-place 다시 쓰기,
  우리 것이 아닌 파일과 이름이 겹치면 ``__<srcsha8>.md`` 버전명 신규 파일을 ``open('xb')``로 만든다.
- 결정적 파일명: 상대경로를 NFC 정규화 + ``/`` 통일 + OS 대소문자 정책 고정 후 SHA-256 앞 8자리,
  슬러그는 최대 80자.
- 스트리밍(온라인 전용) 파일은 기본 건너뛰고 수량만 경고한다(``--hydrate`` 명시 시에만 연다).
- XML/ZIP 방어: ``<!DOCTYPE``/``<!ENTITY`` 즉시 거부, ``ZipInfo.file_size``를 믿지 않고 스트리밍으로
  실제 전개 바이트를 세어 상한(항목당 20MB · 문서당 50MB · 항목 2,000개 · 압축비 100:1)을 강제,
  암호화 항목은 ``unsupported_encrypted``.
- 숨김 텍스트(``w:vanish`` · 숨김 시트/행/열 · 흰 글자)와 숨김 문자(제로폭 · BiDi · Unicode Tags)는
  본문에서 빼고 frontmatter에 ``suspicious_hidden_text: true``와 사유를 남긴다(최선 노력 경고).
- ``.pdf``는 선택 의존성 ``pypdf``(BSD-3-Clause)로만 처리한다.
- 구 ``.hwp``는 기본으로 안내 행만 만든다. 환경변수 ``ARODAM_HWP_TOOL``에 변환 도구(rhwp 호환 실행 파일)의
  절대경로를 적은 PC에서만 임시 폴더에 ``.hwpx``로 바꿔 같은 방어 절차로 읽는다(PATH 자동 탐색 없음).
- 위·아래첨자는 ``<sup>``·``<sub>``, 한글 수식은 입력문 그대로 `` `수식: …` ``, 합쳐진 칸은 ``↑``·``←``,
  띄어쓰기로 칸을 맞춘 글은 간격 그대로 코드 상자에 남긴다.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import sys
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple

from . import _paths

CONVERTER_VERSION = "3"
GENERATOR = "arodam-converter"
SUPPORTED_EXTS = (".docx", ".hwpx", ".xlsx", ".pdf", ".hwp")
UNSUPPORTED_DOC_EXTS = (".pptx", ".ppt", ".doc", ".xls", ".xlsm", ".odt", ".ods", ".odp")
ZIP_FORMATS = (".docx", ".hwpx", ".xlsx")
PUBLISH_DIR = "_converted"
SLUG_MAX = 80

# ZIP 상한
MAX_ZIP_ENTRIES = 2000
MAX_ENTRY_BYTES = 20 * 1024 * 1024
MAX_DOC_BYTES = 50 * 1024 * 1024
MAX_RATIO = 100
# 한글 섹션 XML은 표가 많으면 실제 업무 문서도 100MB를 넘는다. 문단 단위로 흘려 읽으므로 따로 둔다(압축비 상한은 같다).
MAX_HWPX_SECTION_BYTES = 160 * 1024 * 1024
MAX_HWPX_DOC_BYTES = 400 * 1024 * 1024
RATIO_MIN_BYTES = 1024 * 1024  # 이보다 작게 풀리는 항목은 압축비 검사를 하지 않는다(작은 XML 오탐 방지)
MAX_SOURCE_BYTES = 100 * 1024 * 1024

# 표 상한
XLSX_MAX_ROWS = 500
XLSX_MAX_COLS = 50
CELL_MAX_CHARS = 300
# 한글·워드 표는 한 칸에 긴 글이 들어간다(지침 상자, 신구대비표). 엑셀 칸 상한을 그대로 쓰면 본문이 사라진다.
DOC_CELL_MAX_CHARS = 20000
# 배치를 맞추려고 잘게 나눈 표는 실제 문서도 50열을 넘는다. 넘는 칸은 세어서 안내한다.
DOC_TABLE_MAX_COLS = 200
DOC_TABLE_MAX_ROWS = 20000
MAX_TABLE_AREA = 1_000_000  # 문서 전체에서 칸이 차지하는 넓이의 합(실제 888쪽 문서가 26만). 조작된 병합칸의 메모리 폭증 방지
MAX_XML_DEPTH = 256         # XML 중첩 깊이 상한(실제 업무 문서 최대 23). 과도한 중첩으로 인한 RecursionError 방지
MAX_HWPX_PARA_ELEMS = 500_000  # 단일 문단(표 포함) 살아 있는 XML 요소 수 상한(실제 최대 8.2만). 단일 초대형 표 DOM 폭증 방지
MAX_INDEXED_MD_BYTES = 4 * 1_048_576  # manuals 색인 상한(4MiB) 초과 시 변환 요약에 경고

# PDF 상한 · 품질 판정 임계치(로컬 샘플로 보정한 값 — 보정치만 공개)
PDF_MAX_PAGES = 2000
PDF_MAX_SECONDS = 300.0
PDF_SCAN_CHARS_PER_PAGE = 25
PDF_BAD_RATIO = 0.05
PDF_GOOD_RATIO = 0.40

# 대소문자 정책: Windows · macOS 기본 파일시스템은 대소문자를 구분하지 않는다
CASE_INSENSITIVE_FS = os.name == "nt" or sys.platform == "darwin"

# 구 .hwp 선택 변환
HWP_TOOL_ENV = "ARODAM_HWP_TOOL"
HWP_TOOL_SECONDS = 120
HWP_STUB_STATUSES = frozenset({"unsupported_legacy_hwp", "hwp_tool_missing", "hwp_tool_failed"})

# 띄어쓰기로 칸을 맞춘 글
RE_RULE_LINE = re.compile(r"[-─=━–]{10,}")
ALIGNED_MIN_LINES = 3

# 숨김 문자
RE_ZERO_WIDTH = re.compile("[\u200b-\u200f\u2060-\u2064\ufeff\u00ad\u180e\u034f]")
RE_BIDI = re.compile("[\u202a-\u202e\u2066-\u2069]")
RE_TAGS = re.compile("[\U000E0000-\U000E007F]")
RE_DTD = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)", re.I)
RE_SLUG_BAD = re.compile(r"[^0-9A-Za-z가-힣._-]+")
RE_CELL_REF = re.compile(r"^([A-Za-z]{1,3})(\d{1,7})$")


class ConvertStatus(Exception):
    """변환을 끝낼 수 없는 상태(보안 거부 · 미지원 · 의존성 없음)."""

    def __init__(self, status: str, message: str = "") -> None:
        super().__init__(message or status)
        self.status = status
        self.message = message or status


# ---------------------------------------------------------------------------
# 파일명 · 숨김 문자
# ---------------------------------------------------------------------------

def source_key(rel: str) -> str:
    """해시 입력: NFC + '/' 통일 + OS 대소문자 정책."""
    k = unicodedata.normalize("NFC", rel or "").replace("\\", "/").strip("/")
    k = "/".join(p for p in k.split("/") if p not in ("", "."))
    return k.lower() if CASE_INSENSITIVE_FS else k


def converted_name(rel: str) -> str:
    """결정적 변환본 파일명 ``<슬러그 80자 이하>-<sha8>.md``."""
    key = source_key(rel)
    h = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    stem = PurePosixPath(key).name  # 대소문자 정책까지 적용한 키에서 슬러그를 만든다(같은 파일 = 같은 이름)
    slug = RE_SLUG_BAD.sub("-", stem).strip("-.")
    slug = slug[:SLUG_MAX].rstrip("-.") or "doc"
    return f"{slug}-{h}.md"


def scrub_hidden(text: str, reasons: Set[str]) -> str:
    """제로폭 · BiDi · Unicode Tags 문자를 지우고 사유를 기록한다(맨 앞 BOM 1개는 정상으로 본다)."""
    if not text:
        return ""
    if text.startswith("\ufeff"):
        text = text[1:]
    if RE_TAGS.search(text):
        reasons.add("unicode_tags")
        text = RE_TAGS.sub("", text)
    if RE_BIDI.search(text):
        reasons.add("bidi_control")
        text = RE_BIDI.sub("", text)
    if RE_ZERO_WIDTH.search(text):
        reasons.add("zero_width")
        text = RE_ZERO_WIDTH.sub("", text)
    return text


def md_cell(text: str, max_chars: int = CELL_MAX_CHARS) -> str:
    s = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(s) > max_chars:
        s = s[: max_chars - 1] + "…"
    return s.replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br>")


def md_table(rows: Sequence[Sequence[str]], max_cols: int = XLSX_MAX_COLS, max_chars: int = CELL_MAX_CHARS,
             ctx: Optional["Ctx"] = None) -> str:
    rows = [list(r) for r in rows if any((c or "").strip() for c in r)]
    if not rows:
        return ""
    ncol = min(max(len(r) for r in rows), max_cols)
    out = []
    for i, r in enumerate(rows):
        cells = [md_cell(c, max_chars) for c in (r + [""] * ncol)[:ncol]]
        if ctx is not None:  # 잘린 칸은 세어 두었다가 안내한다(조용히 버리지 않는다)
            ctx.cut_cells += sum(1 for c in r[:ncol] if len((c or "").strip()) > max_chars)
            ctx.lost_cells += sum(1 for c in r[ncol:] if (c or "").strip() not in ("", "↑", "←"))
        out.append("| " + " | ".join(cells) + " |")
        if i == 0:
            out.append("|" + "|".join(["---"] * ncol) + "|")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 안전한 ZIP · XML
# ---------------------------------------------------------------------------

def script_wrap(text: str, script: str) -> str:
    """위·아래첨자를 표시한다. 앞뒤 공백은 태그 밖에 둔다(10¹⁴이 1014로 보이는 사고 방지)."""
    core = text.strip()
    if not script or not core:
        return text
    i = text.index(core)
    return f"{text[:i]}<{script}>{core}</{script}>{text[i + len(core):]}"


def is_aligned_line(line: str) -> bool:
    """띄어쓰기로 칸을 맞춘 줄인가: 구분선이거나 두 칸 이상 벌어진 자리가 2곳 이상(낱글자 벌려 쓰기·영문 문장부호 뒤 제외)."""
    if "\t" in line or "\n" in line or "`" in line:
        return False
    if RE_RULE_LINE.fullmatch(re.sub(r"\s", "", line)):
        return True
    # 영문 문장 마침표·물음표·느낌표 뒤 두 칸 띄어쓰기는 칸 경계로 보지 않는다
    cells = [c for c in re.split(r"(?<![A-Za-z][.?!])[ \u3000\u00a0]{2,}", line.strip()) if c]
    return len(cells) >= 3 and not all(len(c) == 1 for c in cells)


def _md_breaks(s: str) -> str:
    p = s.split("\n")
    if len(p) == 1:
        return s
    return "  \n".join([p[0].rstrip(" \t"), *(x.strip(" \t") for x in p[1:-1]), p[-1].lstrip(" \t")])


def join_aligned(items: Sequence[Tuple[str, bool]]) -> List[str]:
    """(글, 문단 원문 여부) 목록에서 연속된 칸 맞춤 줄(3줄 이상)을 간격 그대로 코드 상자로 묶는다."""
    out: List[str] = []
    buf: List[str] = []

    def flush() -> None:
        while buf and not buf[-1].strip():
            buf.pop()
        if sum(1 for x in buf if x.strip()) >= ALIGNED_MIN_LINES:
            ind = min(len(x) - len(x.lstrip(" ")) for x in buf if x.strip())
            out.append("```text\n" + "\n".join(x[ind:].rstrip() for x in buf) + "\n```")
        else:
            out.extend(x.strip() for x in buf if x.strip())
        buf.clear()

    for text, raw in items:
        if raw and is_aligned_line(text):
            buf.append(text.replace("\u00a0", " "))
        elif raw and not text.strip() and buf:
            buf.append("")
        else:
            flush()
            if text.strip():
                out.append(_md_breaks(text.strip()) if raw else text)
    flush()
    return out


def _ln(tag: Any) -> str:
    """XML 로컬명(네임스페이스 접두 제거)."""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _attr(el: Any, name: str, default: Optional[str] = None) -> Optional[str]:
    for k, v in el.attrib.items():
        if k == name or k.endswith("}" + name):
            return v
    return default


def _children(el: Any, name: str) -> List[Any]:
    return [c for c in el if _ln(c.tag) == name]


def _child(el: Any, name: str) -> Optional[Any]:
    for c in el:
        if _ln(c.tag) == name:
            return c
    return None


def _dtd_probe(data: bytes) -> bytes:
    """DTD 선언을 찾을 바이트열. 표준 파서는 BOM이 없는 UTF-16도 읽으므로, 글자 사이의 NUL을 빼고 찾는다."""
    return data.replace(b"\0", b"") if b"\0" in data[:64] else data


def safe_xml(data: bytes) -> Any:
    """DTD·엔티티 선언이 있으면 파싱 전에 거부하고, 없으면 ElementTree로 읽는다."""
    import xml.etree.ElementTree as ET

    probe = _dtd_probe(data)
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            probe = data.decode("utf-16").encode("utf-8")
        except UnicodeDecodeError:
            raise ConvertStatus("rejected_xml", "XML 인코딩을 해석할 수 없습니다.") from None
    if RE_DTD.search(probe):
        raise ConvertStatus("rejected_xml_dtd", "XML에 DOCTYPE/ENTITY 선언이 있어 거부했습니다.")
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise ConvertStatus("rejected_xml", "XML 형식 오류.") from None


def iter_xml_children(data: bytes, name: str) -> Iterator[Any]:
    """큰 섹션 XML에서 구역(``sec``) 바로 아래의 ``name`` 요소를 하나씩 읽고 바로 비운다(메모리 상한).

    구역이 최상위가 아니라 다른 요소에 싸여 있어도 읽는다. DTD·엔티티·과도한 중첩/요소 수는 거부한다.
    """
    import io
    import xml.etree.ElementTree as ET

    if RE_DTD.search(_dtd_probe(data)):
        raise ConvertStatus("rejected_xml_dtd", "XML에 DOCTYPE/ENTITY 선언이 있어 거부했습니다.")
    parents: List[Any] = []
    live_elems = 0
    try:
        for ev, el in ET.iterparse(io.BytesIO(data), events=("start", "end")):
            if ev == "start":
                parents.append(el)
                if len(parents) > MAX_XML_DEPTH:
                    raise ConvertStatus("rejected_xml", "XML 중첩 깊이가 상한을 넘습니다.")
                if len(parents) >= 2:
                    live_elems += 1
                    if live_elems > MAX_HWPX_PARA_ELEMS:
                        raise ConvertStatus("rejected_zip_limits", "단일 문단의 XML 요소 수가 상한을 넘습니다.")
                continue
            parents.pop()
            if parents and (len(parents) == 1 or (len(parents) == 2 and _ln(parents[-1].tag) == "sec")):
                if _ln(el.tag) == name:
                    yield el
                el.clear()
                parents[-1].clear()
                live_elems = 0
    except ET.ParseError:
        raise ConvertStatus("rejected_xml", "XML 형식 오류.") from None


class SafeZip:
    """``ZipInfo.file_size``를 믿지 않고 실제 전개 바이트를 세며 읽는 ZIP 래퍼."""

    def __init__(self, path: Path) -> None:
        import zipfile

        try:
            self.zf = zipfile.ZipFile(str(path))
        except (zipfile.BadZipFile, OSError, ValueError):
            raise ConvertStatus("rejected_zip", "ZIP 형식이 아닙니다.") from None
        infos = self.zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            self.zf.close()
            raise ConvertStatus("rejected_zip_limits", f"ZIP 항목이 {MAX_ZIP_ENTRIES}개를 넘습니다.")
        self.infos = {i.filename: i for i in infos}
        self.total = 0

    @property
    def names(self) -> List[str]:
        return list(self.infos)

    def has(self, name: str) -> bool:
        return name in self.infos

    def read(self, name: str, max_entry: int = MAX_ENTRY_BYTES, max_total: int = MAX_DOC_BYTES) -> bytes:
        info = self.infos.get(name)
        if info is None:
            raise KeyError(name)
        if info.flag_bits & 0x1:
            raise ConvertStatus("unsupported_encrypted", "암호화된 ZIP 항목이 있습니다.")
        buf = bytearray()
        try:
            with self.zf.open(info) as fp:
                while True:
                    chunk = fp.read(65536)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    self.total += len(chunk)
                    if len(buf) > max_entry:
                        raise ConvertStatus("rejected_zip_limits", f"ZIP 항목 전개 크기가 상한({max_entry // 1048576}MB)을 넘습니다.")
                    if self.total > max_total:
                        raise ConvertStatus("rejected_zip_limits", f"문서 전체 전개 크기가 상한({max_total // 1048576}MB)을 넘습니다.")
                    if len(buf) > RATIO_MIN_BYTES and len(buf) > MAX_RATIO * max(1, info.compress_size):
                        raise ConvertStatus("rejected_zip_limits", "압축비가 상한(100:1)을 넘습니다.")
        except ConvertStatus:
            raise
        except RuntimeError:
            # zipfile은 암호가 필요한 항목에서 RuntimeError를 낸다
            raise ConvertStatus("unsupported_encrypted", "암호화된 ZIP 항목이 있습니다.") from None
        except Exception:  # noqa: BLE001 — 손상 압축(zlib.error · BadZipFile 등)
            raise ConvertStatus("rejected_zip", "ZIP 항목을 풀 수 없습니다.") from None
        return bytes(buf)

    def xml(self, name: str) -> Any:
        return safe_xml(self.read(name))

    def close(self) -> None:
        self.zf.close()


class Ctx:
    """변환 1건의 누적 상태."""

    def __init__(self) -> None:
        self.hidden: Set[str] = set()
        self.notes: List[str] = []
        self.truncated = False
        self.cut_cells = 0   # 글이 길어 뒤를 자른 칸
        self.lost_cells = 0  # 표가 너무 커서 옮기지 못한 칸
        self.table_area = 0
        self.pictures = 0    # 옮기지 않은 그림
        self.fallback_nums = 0  # 지원하지 않는 자동 번호 모양을 숫자로 대신 적은 횟수
        self.skipped_decor = 0  # 옮기지 않은 글맵시·덧말
        self.title = ""
        self.metrics: Dict[str, Any] = {}


def _natural_num(name: str) -> int:
    m = re.search(r"(\d+)\D*$", name)
    return int(m.group(1)) if m else 0


# ---------------------------------------------------------------------------
# .docx
# ---------------------------------------------------------------------------

_DOCX_HIDE_TAGS = {"vanish": "w:vanish", "webHidden": "w:webHidden", "specVanish": "w:specVanish"}
_FALSE_VALS = ("0", "false", "off", "none")


def _docx_styles(root: Any) -> Dict[str, int]:
    """styleId → 헤딩 수준. ``w:name``(heading N) · ``w:outlineLvl`` · ``basedOn`` 상속으로 판정."""
    raw: Dict[str, Tuple[str, Optional[int], Optional[str]]] = {}
    for st in root.iter():
        if _ln(st.tag) != "style" or (_attr(st, "type") or "paragraph") != "paragraph":
            continue
        sid = _attr(st, "styleId")
        if not sid:
            continue
        name, outline, based = "", None, None
        for ch in st:
            t = _ln(ch.tag)
            if t == "name":
                name = (_attr(ch, "val") or "").strip().lower()
            elif t == "basedOn":
                based = _attr(ch, "val")
            elif t == "pPr":
                ol = _child(ch, "outlineLvl")
                if ol is not None and (_attr(ol, "val") or "").isdigit():
                    outline = int(_attr(ol, "val") or "9")
        raw[sid] = (name, outline, based)

    def level(sid: str, depth: int = 0) -> int:
        if depth > 10 or sid not in raw:
            return 0
        name, outline, based = raw[sid]
        m = re.match(r"^(?:heading|제목)\s*([1-9])$", name)
        if m:
            return int(m.group(1))
        if name == "title":
            return 1
        if outline is not None and 0 <= outline <= 8:
            return outline + 1
        return level(based, depth + 1) if based else 0

    return {sid: lv for sid in raw if (lv := level(sid)) > 0}


def _is_near_white_rgb(hex_val: str) -> bool:
    """6자리 RGB 16진수 색상이 사실상 흰색(상대 휘도 > 240, 예: FEFEFE/FDFDFD)이면 True."""
    if len(hex_val) != 6:
        return False
    try:
        r, g, b = int(hex_val[0:2], 16), int(hex_val[2:4], 16), int(hex_val[4:6], 16)
    except ValueError:
        return False
    return (0.299 * r + 0.587 * g + 0.114 * b) > 240.0


def _shd_state(pr: Any) -> Optional[bool]:
    """``w:shd`` 배경 음영 판정: True=비흰색 음영, False=명시적 흰색(또는 근접 흰색)/없음, None=지정 안 됨(상속 유지)."""
    if pr is None:
        return None
    shd = _child(pr, "shd")
    if shd is None:
        return None
    val = (_attr(shd, "val") or "").strip().lower()
    if val == "nil":
        return False
    fill = (_attr(shd, "fill") or "").strip().upper()
    if fill and fill != "AUTO":
        if fill == "FFFFFF" or _is_near_white_rgb(fill):
            return False
        return True
    if val and val not in ("clear", "nil"):
        col = (_attr(shd, "color") or "").strip().upper()
        if col != "FFFFFF" and not _is_near_white_rgb(col):
            return True
    return None


def _docx_shaded_styles(root: Any) -> Tuple[Set[str], Set[str], Set[str]]:
    """styles.xml에서 비흰색 배경 음영이 지정된 (문단 스타일, 표 전체 스타일, 표 첫행 스타일) ID 집합."""
    p_shaded: Set[str] = set()
    t_shaded: Set[str] = set()
    t_first_row: Set[str] = set()
    for st in root.iter():
        if _ln(st.tag) != "style":
            continue
        sid = _attr(st, "styleId")
        if not sid:
            continue
        stype = (_attr(st, "type") or "paragraph").lower()
        if stype == "paragraph":
            if _shd_state(_child(st, "pPr")) is True:
                p_shaded.add(sid)
        elif stype == "table":
            if _shd_state(_child(st, "tblPr")) is True or _shd_state(_child(st, "tcPr")) is True:
                t_shaded.add(sid)
            for tsp in _children(st, "tblStylePr"):
                if (_attr(tsp, "type") or "").lower() == "firstrow":
                    if _shd_state(_child(tsp, "tcPr")) is True or _shd_state(_child(tsp, "pPr")) is True:
                        t_first_row.add(sid)
    return p_shaded, t_shaded, t_first_row


def _docx_run_hidden(run: Any, *, shaded: bool = False) -> Optional[str]:
    rpr = _child(run, "rPr")
    if rpr is None:
        return None
    color = None
    for ch in rpr:
        t = _ln(ch.tag)
        if t in _DOCX_HIDE_TAGS and (_attr(ch, "val") or "true").lower() not in _FALSE_VALS:
            return _DOCX_HIDE_TAGS[t]
        if t == "color":
            color = (_attr(ch, "val") or "").upper()
        if t == "sz" and (_attr(ch, "val") or "") in ("1", "2"):
            return "tiny_text"
    if color == "FFFFFF":
        hl = _child(rpr, "highlight")
        has_hl = hl is not None and (_attr(hl, "val") or "").strip().lower() not in ("none", "white")
        run_shd = _shd_state(rpr)
        eff_shaded = run_shd if run_shd is not None else shaded
        if not has_hl and not eff_shaded:
            return "white_text"
    return None


class _Docx:
    def __init__(
        self,
        ctx: Ctx,
        styles: Dict[str, int],
        shaded_styles: Tuple[Set[str], Set[str], Set[str]] = (set(), set(), set()),
    ) -> None:
        self.ctx = ctx
        self.styles = styles
        self.p_shaded_styles, self.t_shaded_styles, self.t_first_row_styles = shaded_styles
        self._shaded = False

    def inline(self, el: Any, boxes: List[str]) -> str:
        t = _ln(el.tag)
        if t == "AlternateContent":
            choice = _child(el, "Choice")  # mc:Fallback은 같은 내용의 사본이라 버린다
            return "".join(self.inline(c, boxes) for c in choice) if choice is not None else ""
        if t in ("del", "moveFrom", "delText", "instrText", "rPr", "pPr", "sectPr", "fldChar"):
            return ""
        if t in ("blip", "imagedata", "chart"):
            self.ctx.pictures += 1
            return ""
        if t == "r":
            reason = _docx_run_hidden(el, shaded=self._shaded)
            if reason:
                if "".join(x.text or "" for x in el.iter() if _ln(x.tag) == "t").strip():
                    self.ctx.hidden.add(reason)
                return ""
            rpr = _child(el, "rPr")
            va = _child(rpr, "vertAlign") if rpr is not None else None
            script = {"superscript": "sup", "subscript": "sub"}.get((_attr(va, "val") or "") if va is not None else "", "")
            if script:
                return script_wrap("".join(self.inline(c, boxes) for c in el), script)
        if t == "t":
            return el.text or ""
        if t == "tab":
            return "\t"
        if t in ("br", "cr"):
            return "\n"
        if t == "noBreakHyphen":
            return "-"
        if t == "footnoteReference":
            return f"[^fn{_attr(el, 'id') or ''}]"
        if t == "endnoteReference":
            return f"[^en{_attr(el, 'id') or ''}]"
        if t == "txbxContent":
            parts = [self.para_text(p, boxes) for p in el.iter() if _ln(p.tag) == "p"]
            txt = " ".join(x for x in parts if x.strip())
            if txt.strip():
                boxes.append(txt.strip())
            return ""
        return "".join(self.inline(c, boxes) for c in el)

    def para_text(self, p: Any, boxes: List[str]) -> str:
        return "".join(self.inline(c, boxes) for c in p if _ln(c.tag) != "pPr")

    def paragraph(self, p: Any) -> List[str]:
        boxes: List[str] = []
        level, is_list = 0, False
        ppr = _child(p, "pPr")
        p_style_id = ""
        if ppr is not None:
            ps = _child(ppr, "pStyle")
            if ps is not None:
                p_style_id = _attr(ps, "val") or ""
                level = self.styles.get(p_style_id, 0)
            ol = _child(ppr, "outlineLvl")
            if not level and ol is not None and (_attr(ol, "val") or "").isdigit() and int(_attr(ol, "val") or 9) <= 8:
                level = int(_attr(ol, "val") or 0) + 1
            is_list = _child(ppr, "numPr") is not None
        prev_shaded = self._shaded
        p_shd = _shd_state(ppr)
        if p_shd is not None:
            self._shaded = p_shd
        elif p_style_id in self.p_shaded_styles:
            self._shaded = True
        try:
            text = self.para_text(p, boxes).strip()
        finally:
            self._shaded = prev_shaded
        out: List[str] = []
        if text:
            text = _md_breaks(text)
            if level:
                head = re.sub(r"\s+", " ", text)
                out.append("#" * min(level + 1, 6) + " " + head)
                if not self.ctx.title and level == 1:
                    self.ctx.title = head[:200]
            elif is_list:
                out.append("- " + text)
            else:
                out.append(text)
        out.extend("> " + b for b in boxes)
        return out

    def cell_text(self, tc: Any) -> str:
        parts: List[str] = []
        for ch in tc:
            t = _ln(ch.tag)
            if t == "p":
                parts.extend(x for x in self.paragraph(ch) if x.strip())
            elif t == "tbl":
                nested = self.table_rows(ch)
                parts.append(" / ".join(" · ".join(c for c in r if c) for r in nested if any(r)))
            elif t == "sdt":
                content = _child(ch, "sdtContent")
                if content is not None:
                    parts.append(self.cell_text(content))
        return "\n".join(x.lstrip("#").strip() if x.startswith("#") else x for x in parts if x)

    def table_rows(self, tbl: Any) -> List[List[str]]:
        rows: List[List[str]] = []
        tblpr = _child(tbl, "tblPr")
        t_shd = _shd_state(tblpr)
        ts_el = _child(tblpr, "tblStyle") if tblpr is not None else None
        t_style_id = (_attr(ts_el, "val") or "") if ts_el is not None else ""
        t_look = _child(tblpr, "tblLook") if tblpr is not None else None
        first_row_on = True
        if t_look is not None:
            fr_attr = (_attr(t_look, "firstRow") or "").strip().lower()
            if fr_attr in _FALSE_VALS:
                first_row_on = False
            elif not fr_attr and _attr(t_look, "val"):
                try:
                    first_row_on = bool(int(_attr(t_look, "val") or "0", 16) & 0x0020)
                except ValueError:
                    pass
        tbl_shaded = t_shd if t_shd is not None else (self._shaded or t_style_id in self.t_shaded_styles)
        for r_idx, tr in enumerate(_children(tbl, "tr")):
            row_shaded = tbl_shaded or (r_idx == 0 and first_row_on and t_style_id in self.t_first_row_styles)
            row: List[str] = []
            for tc in [c for c in tr if _ln(c.tag) in ("tc", "sdt")]:
                if _ln(tc.tag) == "sdt":
                    content = _child(tc, "sdtContent")
                    tc = _child(content, "tc") if content is not None else None
                    if tc is None:
                        continue
                span, vmerge = 1, None
                tcpr = _child(tc, "tcPr")
                if tcpr is not None:
                    gs = _child(tcpr, "gridSpan")
                    if gs is not None and (_attr(gs, "val") or "").isdigit():
                        span = max(1, min(int(_attr(gs, "val") or 1), 64))
                    vm = _child(tcpr, "vMerge")
                    if vm is not None:
                        vmerge = _attr(vm, "val") or "continue"
                prev_shaded = self._shaded
                tc_shd = _shd_state(tcpr)
                self._shaded = tc_shd if tc_shd is not None else row_shaded
                try:
                    text = "" if vmerge == "continue" else self.cell_text(tc)
                finally:
                    self._shaded = prev_shaded
                row.append(text)
                row.extend([""] * (span - 1))
            rows.append(row)
        return rows

    def blocks(self, container: Any) -> List[str]:
        out: List[str] = []
        for el in container:
            t = _ln(el.tag)
            if t == "p":
                out.extend(self.paragraph(el))
            elif t == "tbl":
                tbl = md_table(self.table_rows(el), DOC_TABLE_MAX_COLS, DOC_CELL_MAX_CHARS, self.ctx)
                if tbl:
                    out.append(tbl)
            elif t == "sdt":
                content = _child(el, "sdtContent")
                if content is not None:
                    out.extend(self.blocks(content))
            elif t == "AlternateContent":
                choice = _child(el, "Choice")
                if choice is not None:
                    out.extend(self.blocks(choice))
        return out


def convert_docx(z: SafeZip, ctx: Ctx) -> List[str]:
    if not z.has("word/document.xml"):
        raise ConvertStatus("rejected_zip", "word/document.xml이 없습니다.")
    styles_root = z.xml("word/styles.xml") if z.has("word/styles.xml") else None
    styles = _docx_styles(styles_root) if styles_root is not None else {}
    shaded_styles = _docx_shaded_styles(styles_root) if styles_root is not None else (set(), set(), set())
    d = _Docx(ctx, styles, shaded_styles)
    root = z.xml("word/document.xml")
    body = _child(root, "body")
    blocks = d.blocks(body) if body is not None else []
    for part, label, prefix in (("word/footnotes.xml", "Footnotes", "fn"), ("word/endnotes.xml", "Endnotes", "en")):
        if not z.has(part):
            continue
        notes = []
        for fn in z.xml(part):
            if _ln(fn.tag) not in ("footnote", "endnote"):
                continue
            if (_attr(fn, "type") or "normal") in ("separator", "continuationSeparator", "continuationNotice"):
                continue
            txt = " ".join(x for p in fn if _ln(p.tag) == "p" for x in d.paragraph(p)).strip()
            if txt:
                notes.append(f"[^{prefix}{_attr(fn, 'id') or ''}]: {txt}")
        if notes:
            blocks.append(f"## {label}")
            blocks.extend(notes)
    hf: List[str] = []
    for nm in sorted((n for n in z.names if re.fullmatch(r"word/(?:header|footer)\d*\.xml", n)), key=lambda n: (n[5:11], _natural_num(n))):
        for p in z.xml(nm).iter():
            if _ln(p.tag) == "p":
                txt = " ".join(d.paragraph(p)).strip()
                if txt and txt not in hf:
                    hf.append(txt)
    if hf:
        blocks.append("## Header / Footer")
        blocks.extend(hf)
    return blocks


# ---------------------------------------------------------------------------
# .hwpx
# ---------------------------------------------------------------------------

def hwpx_section_order(z: SafeZip) -> List[str]:
    """``Contents/content.hpf`` 스파인 순서. 없으면 섹션 번호의 숫자 순서(문자열 정렬 함정 방지)."""
    secs = [n for n in z.names if re.fullmatch(r"Contents/section\d+\.xml", n)]
    hpf = "Contents/content.hpf"
    if z.has(hpf):
        root = z.xml(hpf)
        items: Dict[str, str] = {}
        for el in root.iter():
            if _ln(el.tag) == "item" and _attr(el, "id") and _attr(el, "href"):
                items[_attr(el, "id") or ""] = _attr(el, "href") or ""
        ordered: List[str] = []
        for el in root.iter():
            if _ln(el.tag) != "itemref":
                continue
            href = items.get(_attr(el, "idref") or "", "")
            for cand in (href, posixpath.normpath("Contents/" + href) if href else ""):
                if cand and cand in z.infos and re.search(r"section\d+\.xml$", cand) and cand not in ordered:
                    ordered.append(cand)
                    break
        if ordered:
            return ordered
    return sorted(secs, key=_natural_num)


_KNOWN_NUM_FORMATS = frozenset({
    "", "DIGIT", "HANGUL_SYLLABLE", "HANGUL_JAMO", "LATIN_SMALL", "LATIN_CAPITAL",
    "ROMAN_SMALL", "ROMAN_CAPITAL", "CIRCLED_DIGIT", "CIRCLED_HANGUL_SYLLABLE", "CIRCLED_LATIN_SMALL",
})


def number_text(n: int, fmt: str, ctx: Optional[Ctx] = None) -> str:
    """문단 번호 하나를 모양대로: 1 · 가 · ㄱ · a · Ⅰ · ① · ㉮."""
    n = max(1, n)
    if fmt == "HANGUL_SYLLABLE" and n <= 14 * 6:
        return chr(ord("가나다라마바사아자차카타파하"[(n - 1) % 14]) + 28 * (0, 4, 8, 13, 18, 20)[(n - 1) // 14])
    if fmt == "HANGUL_JAMO" and n <= 14:
        return "ㄱㄴㄷㄹㅁㅂㅅㅇㅈㅊㅋㅌㅍㅎ"[n - 1]
    if fmt in ("LATIN_SMALL", "LATIN_CAPITAL") and n <= 26:
        return chr((97 if fmt == "LATIN_SMALL" else 65) + n - 1)
    if fmt in ("ROMAN_SMALL", "ROMAN_CAPITAL") and n < 40:
        r = "X" * (n // 10) + ("", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX")[n % 10]
        return r.lower() if fmt == "ROMAN_SMALL" else r
    if fmt == "CIRCLED_DIGIT" and n <= 20:
        return chr(0x2460 + n - 1)
    if fmt == "CIRCLED_HANGUL_SYLLABLE" and n <= 14:
        return chr(0x326E + n - 1)
    if fmt == "CIRCLED_LATIN_SMALL" and n <= 26:
        return chr(0x24D0 + n - 1)
    if ctx is not None and fmt not in _KNOWN_NUM_FORMATS:
        ctx.fallback_nums += 1
    return str(n)


class _HwpxHeader:
    """header.xml에서 쓰는 것만: 헤딩 스타일 · 첨자 글자모양 · 자동 번호 틀 · 글머리표."""

    def __init__(self) -> None:
        self.styles: Dict[str, int] = {}
        self.scripts: Dict[str, str] = {}
        self.heads: Dict[str, Tuple[str, str, int]] = {}             # 문단모양 id → (종류, 번호 틀 id, 수준)
        self.numbering: Dict[str, List[Tuple[int, str, str]]] = {}  # 번호 틀 id → 수준별 (시작 번호, 숫자 모양, 틀)
        self.bullets: Dict[str, str] = {}


def _int(v: Optional[str], default: int = 0) -> int:
    try:
        return int(v or "")
    except ValueError:
        return default


def _hwpx_header(z: SafeZip) -> _HwpxHeader:
    out = _HwpxHeader()
    styles, scripts = out.styles, out.scripts
    if not z.has("Contents/header.xml"):
        return out
    for st in z.xml("Contents/header.xml").iter():
        t = _ln(st.tag)
        if t == "style":
            sid = _attr(st, "id")
            nm = f"{_attr(st, 'engName') or ''}|{_attr(st, 'name') or ''}"
            m = re.search(r"(?:Outline|개요)\s*([1-9])", nm)
            if sid is not None and m:
                styles[sid] = int(m.group(1))
        elif t == "charPr":
            kids = {_ln(c.tag) for c in st}
            if "supscript" in kids or "subscript" in kids:
                scripts[_attr(st, "id") or ""] = "sup" if "supscript" in kids else "sub"
        elif t == "paraPr":
            hd = next((c for c in st.iter() if _ln(c.tag) == "heading"), None)
            if hd is not None and _attr(hd, "type") in ("OUTLINE", "NUMBER", "BULLET"):
                out.heads[_attr(st, "id") or ""] = (_attr(hd, "type") or "", _attr(hd, "idRef") or "0", _int(_attr(hd, "level")))
        elif t == "numbering":
            raw_heads = [
                (_int(_attr(c, "level"), i + 1), i, _int(_attr(c, "start"), 1), _attr(c, "numFormat") or "DIGIT", c.text or "")
                for i, c in enumerate(c for c in st if _ln(c.tag) == "paraHead")
            ]
            raw_heads.sort(key=lambda x: (x[0], x[1]))
            out.numbering[_attr(st, "id") or ""] = [(start, fmt, tmpl) for _lv, _i, start, fmt, tmpl in raw_heads]
        elif t == "bullet":
            ch = _attr(st, "char") or "•"
            out.bullets[_attr(st, "id") or ""] = "•" if "\ue000" <= ch[0] <= "\uf8ff" else ch  # 기호 글꼴 전용 문자
    return out


class _HwpxTable:
    """표 하나: 제목(캡션) · 제목이 표 아래에 있는가 · 칸 · 한 칸짜리 상자의 내용 · 칸 밖으로 꺼낸 안쪽 표."""
    __slots__ = ("caption", "below", "rows", "box", "inner")

    def __init__(self) -> None:
        self.caption = ""
        self.below = False
        self.rows: List[List[str]] = []
        self.box: Optional[List[str]] = None
        self.inner: List[Tuple[int, "_HwpxTable"]] = []

    def flat(self) -> str:
        """각주·머리말·칸 안에 놓인 표를 한 줄로(안쪽 표와 한 칸 상자 안의 표도 내용 유지)."""
        if self.box is not None:
            parts: List[str] = []
            for b in self.box:
                is_tbl = re.search(r"(?m)^(?:> ?)?\|(?:\s*:?-{2,}:?\s*\|)+\s*$", b) is not None
                for x in b.split("\n"):
                    s = re.sub(r"^> ?", "", x).strip()
                    if not s or re.fullmatch(r"\|(?:\s*:?-{2,}:?\s*\|)+", s):
                        continue
                    if is_tbl and s.startswith("|") and s.endswith("|"):
                        cells = [re.sub(r"\\([\\|])", r"\1", c.strip()) for c in re.split(r"(?<!\\)\|", s[1:-1])]
                        s = " · ".join(c for c in cells if c)
                    if s:
                        parts.append(s)
            body = "\n".join(parts)
        else:
            body = " / ".join(" · ".join(c for c in r if c) for r in self.rows if any(r))
        for no, sub in self.inner:
            tag = f"[안쪽 표 {no}]"
            rep = sub.flat()
            if tag in body:
                body = body.replace(tag, rep)
            elif rep:
                body = f"{body} / {rep}" if body else rep
        return " ".join(x for x in (self.caption, body) if x)


def _new_line(text: List[str]) -> None:
    last = next((x for x in reversed(text) if x), "")
    if last and not last.endswith("\n"):
        text.append("\n")


class _Hwpx:
    def __init__(self, ctx: Ctx, head: _HwpxHeader) -> None:
        self.ctx = ctx
        self.styles = head.styles
        self.scripts = head.scripts
        self.head = head
        self.outline = "0"                        # 지금 구역의 개요 번호 틀
        self.counters: Dict[str, List[int]] = {}  # 번호 틀 id → 수준별 현재 번호
        self.notes: List[str] = []
        self.margins: List[str] = []   # 머리말·꼬리말
        self.merged = False
        self.inner_no = 0              # 칸 밖으로 꺼낸 안쪽 표 번호

    def _sub_text(self, el: Any) -> str:
        """각주·머리말처럼 본문 밖에 놓인 문단들의 글."""
        parts: List[str] = []
        for sub in el.iter():
            if _ln(sub.tag) == "subList":
                for p in _children(sub, "p"):
                    text: List[str] = []
                    tables: List[_HwpxTable] = []
                    for ch in p:
                        self.walk(ch, text, tables)
                    parts.append("".join(text).strip())
                    parts.extend(tb.flat() for tb in tables)
                break
        return re.sub(r"\s+", " ", " ".join(x for x in parts if x))

    def walk(self, el: Any, text: List[str], tables: List[_HwpxTable], script: str = "") -> None:
        t = _ln(el.tag)
        if t == "t":
            buf = [el.text or ""]
            for ch in el:
                ct = _ln(ch.tag)
                if ct == "tab":
                    buf.append("\t")
                elif ct == "lineBreak":
                    buf.append("\n")
                elif ct in ("nbSpace", "fwSpace"):
                    buf.append(" ")
                elif ct == "hyphen":
                    buf.append("-")
                buf.append(ch.tail or "")
            text.append(script_wrap("".join(buf), script))
            return
        if t == "run":
            script = self.scripts.get(_attr(el, "charPrIDRef") or "", "")
        elif t == "equation":
            src = " ".join("".join(x.text or "" for x in el if _ln(x.tag) == "script").replace("`", " ").split())
            if src:
                text.append(f" `수식: {src}` ")
            return
        elif t in ("footNote", "endNote"):
            n = len(self.notes) + 1
            self.notes.append("")
            self.notes[n - 1] = f"[^{n}]: {self._sub_text(el)}"
            text.append(f"[^{n}]")
            return
        elif t in ("header", "footer"):
            s = self._sub_text(el)
            if s and s not in self.margins:
                self.margins.append(s)
            return
        elif t == "hiddenComment":
            if self._sub_text(el):
                self.ctx.hidden.add("hwpx:hiddenComment")
            return
        elif t == "tbl":
            tables.append(self.table(el))
            return
        elif t == "autoNum":  # '표 1'처럼 한글이 매긴 번호. 쪽·각주 번호는 본문 글이 아니다
            if _attr(el, "numType") in ("TABLE", "PICTURE", "EQUATION"):
                text.append(_attr(el, "num") or "")
            return
        elif t == "p":  # 글상자·그림 제목 안의 문단은 앞뒤 글에 붙지 않게 줄을 바꾼다
            _new_line(text)
            for ch in el:
                self.walk(ch, text, tables)
            _new_line(text)
            return
        elif t in ("pic", "ole", "chart"):
            self.ctx.pictures += 1
        elif t in ("textart", "dutmal"):
            self.ctx.skipped_decor += 1
        elif t == "compose":  # 글자 겹치기(원문자 등)
            text.append(_attr(el, "composeText") or "")
            return
        elif t in ("linesegarray", "secPr", "colPr"):
            return
        for ch in el:
            self.walk(ch, text, tables, script)

    def mark(self, p: Any) -> str:
        """한글이 자동으로 붙인 문단 머리(1.1, (1), 가., •). 글자로 저장돼 있지 않아 직접 세어 만든다."""
        for run in p:
            for ch in run:
                if _ln(ch.tag) == "secPr":
                    self.outline = _attr(ch, "outlineShapeIDRef") or "0"
        kind, ref, lv = self.head.heads.get(_attr(p, "paraPrIDRef") or "", ("", "", 0))
        if kind == "BULLET":
            return self.head.bullets.get(ref, "•")
        ref = self.outline if kind == "OUTLINE" else ref
        levels = self.head.numbering.get(ref) if kind else None
        if kind == "OUTLINE" and not levels:
            levels = [(1, "DIGIT", "^N")] * 10  # 번호 틀을 따로 정하지 않은 구역은 1. / 1.1. / 1.1.1. 모양으로 찍힌다
        if not levels or lv >= len(levels):
            return ""
        cnt = self.counters.setdefault(ref, [0] * len(levels))
        cnt[lv] = cnt[lv] + 1 if cnt[lv] else max(1, levels[lv][0])
        cnt[lv + 1:] = [0] * (len(levels) - lv - 1)
        path = ".".join(number_text(cnt[i], levels[i][1], self.ctx) for i in range(lv + 1))
        s = levels[lv][2].replace("^N", path + ".").replace("^n", path)
        return re.sub(r"\^(\d+)", lambda m: number_text(cnt[int(m[1]) - 1], levels[int(m[1]) - 1][1], self.ctx) if 0 < int(m[1]) <= len(levels) else "", s).strip()

    def para(self, p: Any) -> List[Tuple[str, bool]]:
        """문단 → [(글, 칸 맞춤 판정 대상인 문단 원문인가)]."""
        text: List[str] = []
        tables: List[_HwpxTable] = []
        mark = self.mark(p)
        for ch in p:
            self.walk(ch, text, tables)
        raw = "".join(text)
        if mark and raw.strip():
            raw = f"{mark} {raw.lstrip()}"
        s = raw.strip()
        out: List[Tuple[str, bool]] = []
        lv = self.styles.get(_attr(p, "styleIDRef") or "", 0) if s else 0
        if lv:
            head = re.sub(r"\s+", " ", s)
            out.append(("#" * min(lv + 1, 6) + " " + head, False))
            if not self.ctx.title and lv == 1:
                self.ctx.title = head[:200]
        elif s or not tables:
            out.append((raw, True))
        for tb in tables:
            out.extend((b, False) for b in self.table_blocks(tb))
        return out

    def table_blocks(self, tb: _HwpxTable) -> List[str]:
        """표 → md 블록들. 제목(캡션)은 원본처럼 표 위나 아래에, 안쪽 표는 바깥 표 바로 뒤에 놓는다."""
        if tb.box is not None:
            body = list(tb.box)
        else:
            tbl = md_table(tb.rows, DOC_TABLE_MAX_COLS, DOC_CELL_MAX_CHARS, self.ctx)
            body = [tbl] if tbl else []
        for no, sub in tb.inner:
            blocks = self.table_blocks(sub)
            if blocks:
                body.append(f"**[안쪽 표 {no}]**")
                body.extend(blocks)
        if tb.caption:
            cap = f"**{tb.caption}**"
            body = body + [cap] if tb.below else [cap] + body
        return body

    def table(self, tbl: Any) -> _HwpxTable:
        out = _HwpxTable()
        cap = _child(tbl, "caption")
        if cap is not None:
            out.caption = self._sub_text(cap)
            out.below = (_attr(cap, "side") or "").upper() == "BOTTOM"
        cells = [tc for tr in _children(tbl, "tr") for tc in _children(tr, "tc")]
        if len(cells) == 1:
            out.box = self.box_blocks(cells[0])
        else:
            out.rows = self.table_rows(tbl, out)
        return out

    def box_blocks(self, tc: Any) -> List[str]:
        """한 칸짜리 표(글상자처럼 쓴 표) → 인용 상자. 안의 표·칸 맞춤 글·제목은 제 모양대로 둔다."""
        items: List[Tuple[str, bool]] = []
        for sub in _children(tc, "subList"):
            for p in _children(sub, "p"):
                items.extend(self.para(p))
        out: List[str] = []
        for b in join_aligned(items):
            if b.startswith(("| ", "```", "#", "> ", "**")):
                out.append(b)
                continue
            q = "\n".join("> " + x for x in b.split("\n"))
            if out and out[-1].startswith("> "):
                out[-1] += "\n>\n" + q
            else:
                out.append(q)
        return out

    def cell_text(self, tc: Any, outer: Optional[_HwpxTable] = None) -> str:
        parts: List[str] = []
        for sub in tc.iter():
            if _ln(sub.tag) != "subList":
                continue
            for p in _children(sub, "p"):
                text: List[str] = []
                tables: List[_HwpxTable] = []
                mark = self.mark(p)
                for ch in p:
                    self.walk(ch, text, tables)
                if "".join(text).strip():
                    parts.append(" ".join(x for x in (mark, "".join(text).strip()) if x))
                for tb in tables:
                    rows = [r for r in tb.rows if any(r)]
                    if outer is not None and len(rows) > 1 and any(sum(1 for c in r if c) > 1 for r in rows):
                        self.inner_no += 1  # 행·열이 있는 안쪽 표는 칸에 눌러 담지 않고 바깥 표 뒤에 따로 둔다
                        outer.inner.append((self.inner_no, tb))
                        parts.append(f"[안쪽 표 {self.inner_no}]")
                    else:
                        parts.append(tb.flat())
            break
        return "\n".join(parts)

    def table_rows(self, tbl: Any, outer: Optional[_HwpxTable] = None) -> List[List[str]]:
        grid: Dict[Tuple[int, int], str] = {}
        covered: Set[Tuple[int, int]] = set()
        ncol = 0
        for r_i, tr in enumerate(_children(tbl, "tr")):
            c_auto = 0
            for tc in _children(tr, "tc"):
                addr = _child(tc, "cellAddr")
                span = _child(tc, "cellSpan")
                try:
                    row = int(_attr(addr, "rowAddr") or r_i) if addr is not None else r_i
                    col = int(_attr(addr, "colAddr") or c_auto) if addr is not None else c_auto
                    cs = int(_attr(span, "colSpan") or 1) if span is not None else 1
                    rs = int(_attr(span, "rowSpan") or 1) if span is not None else 1
                except ValueError:
                    row, col, cs, rs = r_i, c_auto, 1, 1
                while addr is None and (row, col) in covered:
                    col += 1
                cs, rs = max(1, min(cs, DOC_TABLE_MAX_COLS)), max(1, min(rs, 512))
                self.ctx.table_area += cs * rs
                if self.ctx.table_area > MAX_TABLE_AREA:
                    raise ConvertStatus("rejected_zip_limits", "표의 칸 수가 상한을 넘습니다.")
                text = self.cell_text(tc, outer)
                grid[(row, col)] = text
                for dr in range(rs):
                    for dc in range(cs):
                        if dr or dc:
                            covered.add((row + dr, col + dc))
                            if text.strip():  # 빈 칸끼리의 병합은 표시하지 않는다
                                grid.setdefault((row + dr, col + dc), "↑" if dr else "←")
                                self.merged = True
                ncol = max(ncol, col + cs)
                c_auto = col + cs
        self.ctx.lost_cells += sum(1 for (r, c), v in grid.items()
                                   if (r >= DOC_TABLE_MAX_ROWS or c >= DOC_TABLE_MAX_COLS) and v.strip() not in ("", "↑", "←"))
        cols = range(min(ncol, DOC_TABLE_MAX_COLS))
        self.ctx.out_cells = getattr(self.ctx, "out_cells", 0) + len({r for r, _ in grid}) * len(cols)
        if self.ctx.out_cells > MAX_TABLE_AREA:
            raise ConvertStatus("rejected_zip_limits", "표의 칸 수가 상한을 넘습니다.")
        return [[grid.get((r, c), "") for c in cols] for r in sorted({r for r, _ in grid}) if 0 <= r < DOC_TABLE_MAX_ROWS]


def convert_hwpx(z: SafeZip, ctx: Ctx) -> List[str]:
    if z.has("META-INF/manifest.xml") and b"encryption-data" in z.read("META-INF/manifest.xml"):
        raise ConvertStatus("unsupported_encrypted", "배포용(암호화) 한글 문서입니다.")
    order = hwpx_section_order(z)
    if not order:
        raise ConvertStatus("rejected_zip", "HWPX 섹션이 없습니다.")
    h = _Hwpx(ctx, _hwpx_header(z))
    items: List[Tuple[str, bool]] = []
    for sec in order:
        data = z.read(sec, MAX_HWPX_SECTION_BYTES, MAX_HWPX_DOC_BYTES)
        if not data.lstrip()[:1] == b"<":
            raise ConvertStatus("unsupported_encrypted", "배포용(암호화) 한글 문서입니다.")
        for p in iter_xml_children(data, "p"):
            items.extend(h.para(p))
        del data
    blocks = join_aligned(items)
    if h.notes:
        blocks.append("## Footnotes")
        blocks.extend(h.notes)
    if h.margins:
        blocks.append("## Header / Footer")
        blocks.extend(h.margins)
    if h.merged:
        ctx.notes.append("표의 `↑`는 위 칸, `←`는 왼쪽 칸과 합쳐진 칸입니다. 빈칸은 원본도 빈칸입니다.")
    return blocks


def _hwp_tool_path() -> Optional[str]:
    """유효한 ``ARODAM_HWP_TOOL`` 경로를 돌려준다(미설정·무효·Windows 비-.exe면 None)."""
    tool = os.environ.get(HWP_TOOL_ENV, "").strip()
    if not tool or not os.path.isabs(tool) or not os.path.isfile(tool):
        return None
    if os.name == "nt" and Path(tool).suffix.lower() != ".exe":
        return None
    return tool


def convert_legacy_hwp(path: Path, ctx: Ctx) -> List[str]:
    """구 .hwp(3.0·5.0) → 임시 .hwpx → :func:`convert_hwpx`. 사용자가 도구 절대경로를 직접 지정한 PC에서만 쓴다."""
    import subprocess
    import tempfile

    tool = os.environ.get(HWP_TOOL_ENV, "").strip()
    if not tool:
        raise ConvertStatus("unsupported_legacy_hwp", "구 .hwp 형식은 지원하지 않습니다. 한글에서 .hwpx 또는 .pdf로 저장해 주세요.")
    if not os.path.isabs(tool) or not os.path.isfile(tool):
        raise ConvertStatus("hwp_tool_missing", f"{HWP_TOOL_ENV}에 적은 변환 도구를 찾을 수 없습니다.")
    if os.name == "nt" and Path(tool).suffix.lower() != ".exe":
        raise ConvertStatus("hwp_tool_missing", f"Windows에서는 {HWP_TOOL_ENV}에 .exe 실행 파일만 지정할 수 있습니다.")
    with tempfile.TemporaryDirectory(prefix="arodam_hwp_", ignore_cleanup_errors=True) as td:
        out = Path(td) / "out.hwpx"
        try:
            r = subprocess.run([tool, "export-hwpx", str(path), str(out)], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=HWP_TOOL_SECONDS,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise ConvertStatus("hwp_tool_failed", f"구 .hwp 변환이 {HWP_TOOL_SECONDS}초 안에 끝나지 않았습니다.") from None
        except OSError:
            raise ConvertStatus("hwp_tool_failed", "구 .hwp 변환 도구를 실행할 수 없습니다.") from None
        if r.returncode != 0 or not out.is_file():
            raise ConvertStatus("hwp_tool_failed", "구 .hwp 변환 도구가 문서를 열지 못했습니다.")
        z = SafeZip(out)
        try:
            blocks = convert_hwpx(z, ctx)
        finally:
            z.close()
    ctx.notes.append("구 .hwp를 외부 도구로 바꿔 읽은 변환본입니다. 수치와 표·그림 번호는 원본에서 확인하세요.")
    return blocks


# ---------------------------------------------------------------------------
# .xlsx
# ---------------------------------------------------------------------------

_BUILTIN_DATE_FMTS = set(range(14, 23)) | {45, 46, 47}


def col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def col_letters(idx: int) -> str:
    s = ""
    idx += 1
    while idx:
        idx, r = divmod(idx - 1, 26)
        s = chr(65 + r) + s
    return s


def _is_date_format(code: str) -> bool:
    c = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code or "").lower()
    return bool(re.search(r"[dmyhs]", c)) and "general" not in c


def excel_serial_to_text(value: str, date1904: bool) -> str:
    try:
        f = float(value)
    except ValueError:
        return value
    if f < 0 or f > 2958465:
        return value
    base = datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 30)
    dt = base + timedelta(days=f)
    if abs(f - round(f)) < 1e-9:
        return dt.strftime("%Y-%m-%d")
    return dt.strftime("%Y-%m-%d %H:%M:%S" if dt.second else "%Y-%m-%d %H:%M")


def _num_text(v: str) -> str:
    try:
        f = float(v)
    except ValueError:
        return v
    if f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    return repr(round(f, 10)) if "e" not in v.lower() else v


def _xlsx_texts(el: Any) -> str:
    """공유 문자열 ``si``/``is``: 직접 ``t`` 또는 서식 런(``r/t``) 연결, 발음(``rPh``)은 제외."""
    parts: List[str] = []
    for ch in el:
        t = _ln(ch.tag)
        if t == "t":
            parts.append(ch.text or "")
        elif t == "r":
            for x in ch:
                if _ln(x.tag) == "t":
                    parts.append(x.text or "")
    return "".join(parts)


def _compact_ranges(nums: Sequence[int], fmt: Any = str, limit: int = 8) -> str:
    """정렬된 정수 목록을 ``2-4, 7`` 또는 ``C-E, H`` 같은 짧은 범위 문자열로 묶는다."""
    if not nums:
        return ""
    ordered = sorted(set(nums))
    runs: List[Tuple[int, int]] = []
    lo = hi = ordered[0]
    for n in ordered[1:]:
        if n == hi + 1:
            hi = n
        else:
            runs.append((lo, hi))
            lo = hi = n
    runs.append((lo, hi))
    parts = [fmt(a) if a == b else f"{fmt(a)}-{fmt(b)}" for a, b in runs[:limit]]
    if len(runs) > limit:
        parts.append(f"외 {len(runs) - limit}구간")
    return ", ".join(parts)


def convert_xlsx(z: SafeZip, ctx: Ctx) -> List[str]:
    if not z.has("xl/workbook.xml"):
        raise ConvertStatus("rejected_zip", "xl/workbook.xml이 없습니다.")
    wb = z.xml("xl/workbook.xml")
    date1904 = False
    sheets: List[Tuple[str, str, str]] = []
    for el in wb.iter():
        t = _ln(el.tag)
        if t == "workbookPr":
            date1904 = (_attr(el, "date1904") or "").lower() in ("1", "true")
        elif t == "sheet":
            sheets.append((_attr(el, "name") or "Sheet", _attr(el, "id") or "", (_attr(el, "state") or "visible")))
    rels: Dict[str, str] = {}
    if z.has("xl/_rels/workbook.xml.rels"):
        for el in z.xml("xl/_rels/workbook.xml.rels").iter():
            if _ln(el.tag) == "Relationship":
                tgt = _attr(el, "Target") or ""
                tgt = tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath("xl/" + tgt)
                rels[_attr(el, "Id") or ""] = tgt
    shared: List[str] = []
    if z.has("xl/sharedStrings.xml"):
        shared = [_xlsx_texts(si) for si in z.xml("xl/sharedStrings.xml") if _ln(si.tag) == "si"]
    date_styles: Set[int] = set()
    if z.has("xl/styles.xml"):
        st = z.xml("xl/styles.xml")
        custom = {}
        for el in st.iter():
            if _ln(el.tag) == "numFmt":
                try:
                    custom[int(_attr(el, "numFmtId") or -1)] = _attr(el, "formatCode") or ""
                except ValueError:
                    pass
        xfs = _child(st, "cellXfs")
        for i, xf in enumerate(_children(xfs, "xf") if xfs is not None else []):
            try:
                fid = int(_attr(xf, "numFmtId") or 0)
            except ValueError:
                continue
            if fid in _BUILTIN_DATE_FMTS or (fid in custom and _is_date_format(custom[fid])):
                date_styles.add(i)
    blocks: List[str] = []
    for name, rid, state in sheets:
        if state.lower() in ("hidden", "veryhidden"):
            ctx.hidden.add("hidden_sheet")
            ctx.notes.append(f"숨김 시트 제외: {name[:60]}")
            continue
        path = rels.get(rid)
        if not path or not z.has(path):
            continue
        root = z.xml(path)
        hidden_cols: Set[int] = set()
        cols_el = _child(root, "cols")
        for c in _children(cols_el, "col") if cols_el is not None else []:
            c_hid = (_attr(c, "hidden") or "").lower() in ("1", "true")
            if not c_hid and (_attr(c, "customWidth") or "").lower() in ("1", "true"):
                try:
                    c_hid = float(_attr(c, "width") or "1") <= 0.0
                except ValueError:
                    pass
            if c_hid:
                try:
                    lo, hi = int(_attr(c, "min") or 1), int(_attr(c, "max") or 1)
                except ValueError:
                    continue
                hidden_cols.update(range(lo - 1, min(hi, lo + 16384)))
        data: Dict[int, Dict[int, str]] = {}
        sd = _child(root, "sheetData")
        nrows = 0
        hidden_row_nums: Set[int] = set()
        hidden_col_idxs: Set[int] = set()
        uncached_formulas = 0
        for r_i, row in enumerate(_children(sd, "row") if sd is not None else []):
            try:
                rnum = int(_attr(row, "r") or (r_i + 1)) - 1
            except ValueError:
                rnum = r_i
            row_hidden = (_attr(row, "hidden") or "").lower() in ("1", "true")
            if not row_hidden and (_attr(row, "customHeight") or "").lower() in ("1", "true"):
                try:
                    row_hidden = float(_attr(row, "ht") or "1") <= 0.0
                except ValueError:
                    pass
            c_auto = 0
            vals: Dict[int, str] = {}
            for c in _children(row, "c"):
                ref = _attr(c, "r") or ""
                m = RE_CELL_REF.match(ref)
                ci = col_index(m.group(1)) if m else c_auto
                c_auto = ci + 1
                t = _attr(c, "t") or "n"
                v_el = _child(c, "v")
                f_el = _child(c, "f")
                v = (v_el.text or "") if v_el is not None else ""
                if t == "s":
                    try:
                        val = shared[int(v)]
                    except (ValueError, IndexError):
                        val = ""
                elif t == "inlineStr":
                    is_el = _child(c, "is")
                    val = _xlsx_texts(is_el) if is_el is not None else ""
                elif t == "b":
                    val = "TRUE" if v.strip() == "1" else "FALSE"
                elif t in ("e", "str"):
                    val = v
                else:
                    try:
                        s_i = int(_attr(c, "s") or -1)
                    except ValueError:
                        s_i = -1
                    val = excel_serial_to_text(v, date1904) if (v and s_i in date_styles) else _num_text(v)
                # Excel이 빈 문자열 결과(=IF(...,"",...))를 t="str" + 빈 <v/>로 저장하는 정상 수식은 빈칸으로 건너뛴다
                if not val.strip() and (f_el is None or t == "str"):
                    continue
                if row_hidden or ci in hidden_cols:
                    if row_hidden:
                        hidden_row_nums.add(rnum + 1)
                    if ci in hidden_cols:
                        hidden_col_idxs.add(ci)
                    continue
                if not val.strip() and f_el is not None:
                    ftxt = re.sub(r"\s+", " ", (f_el.text or "").strip())
                    if ftxt:
                        clip = ftxt if len(ftxt) <= 80 else ftxt[:79] + "…"
                        val = f"(계산값 없음: ={clip})"
                    else:
                        val = "(계산값 없음: 수식)"
                    uncached_formulas += 1
                vals[ci] = val
            if vals:
                nrows += 1
                if nrows > XLSX_MAX_ROWS:
                    ctx.truncated = True
                    ctx.notes.append(f"시트 '{name[:60]}' {XLSX_MAX_ROWS}행 초과분 생략")
                    break
                data[rnum] = vals
        if uncached_formulas:
            ctx.notes.append(f"시트 '{name[:60]}' 캐시 없는 수식 {uncached_formulas}건 — Excel 저장값 또는 원본 확인 필요")
        blocks.append(f"## {name}")
        if hidden_row_nums:
            ctx.hidden.add("hidden_row")
            blocks.append(f"> [숨은 행 {len(hidden_row_nums)}개 제외: {_compact_ranges(sorted(hidden_row_nums))}행 — 원본 확인 필요]")
        if hidden_col_idxs:
            ctx.hidden.add("hidden_col")
            blocks.append(f"> [숨은 열 {len(hidden_col_idxs)}개 제외: {_compact_ranges(sorted(hidden_col_idxs), col_letters)}열 — 원본 확인 필요]")
        if not data:
            blocks.append("(빈 시트)")
            continue
        used = sorted({ci for vals in data.values() for ci in vals})
        lo, hi = used[0], min(used[-1], used[0] + XLSX_MAX_COLS - 1)
        if used[-1] > hi:
            ctx.truncated = True
        rows = [[col_letters(ci) for ci in range(lo, hi + 1)]]
        rows[0].insert(0, "#")
        for rnum in sorted(data):
            rows.append([str(rnum + 1)] + [data[rnum].get(ci, "") for ci in range(lo, hi + 1)])
        blocks.append(md_table(rows, max_cols=XLSX_MAX_COLS + 1, ctx=ctx))
        merges = _child(root, "mergeCells")
        if merges is not None and len(merges):
            refs = [_attr(m, "ref") or "" for m in _children(merges, "mergeCell")][:20]
            blocks.append("병합 셀: " + ", ".join(r for r in refs if r))
    return blocks


# ---------------------------------------------------------------------------
# .pdf (선택 의존성 pypdf)
# ---------------------------------------------------------------------------

def judge_pdf_text(page_texts: Sequence[str]) -> Tuple[str, Dict[str, Any]]:
    """페이지당 글자 수(스캔) · (PUA + 제어문자 + U+FFFD) 비율 · 한글/영숫자 비율로 품질을 판정한다."""
    joined = "".join(page_texts)
    chars = [ch for ch in joined if not ch.isspace()]
    total = len(chars)
    pages = max(1, len(page_texts))
    bad = sum(1 for ch in chars if 0xE000 <= ord(ch) <= 0xF8FF or ch == "\ufffd" or (ord(ch) < 32) or 0x7F <= ord(ch) <= 0x9F)
    good = sum(1 for ch in chars if ch.isalnum() and not (0xE000 <= ord(ch) <= 0xF8FF))
    m = {
        "pages": len(page_texts), "chars": total, "chars_per_page": round(total / pages, 1),
        "bad_ratio": round(bad / total, 4) if total else 0.0, "good_ratio": round(good / total, 4) if total else 0.0,
    }
    if total / pages < PDF_SCAN_CHARS_PER_PAGE:
        return "scan_only", m
    if m["bad_ratio"] > PDF_BAD_RATIO or m["good_ratio"] < PDF_GOOD_RATIO:
        return "low_quality", m
    return "ok", m


def pdf_install_hint() -> str:
    """현재 실행 환경에 맞는 pypdf 선택 설치 안내(PyPI 미등록 상태의 arodam[pdf] 대신 pypdf 직접 안내)."""
    py = sys.executable or "python"
    if py.lower().endswith("pythonw.exe"):
        py = py[:-len("pythonw.exe")] + "python.exe"
    norm = py.replace("\\", "/").lower()
    if "/uv/tools/" in norm:
        return 'PDF 변환에는 선택 패키지 pypdf가 필요합니다: uv tool install --with "pypdf>=7.0,<8" arodam'
    return f'PDF 변환에는 선택 패키지 pypdf가 필요합니다: "{py}" -m pip install "pypdf>=7.0,<8"'


def convert_pdf(path: Path, ctx: Ctx, max_pages: int = PDF_MAX_PAGES, max_seconds: float = PDF_MAX_SECONDS) -> Tuple[List[str], str]:
    try:
        import pypdf  # BSD-3-Clause 선택 의존성
    except ImportError:
        raise ConvertStatus("needs_pdf_extra", pdf_install_hint()) from None
    import logging

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = pypdf.PdfReader(str(path))
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    raise ConvertStatus("unsupported_encrypted", "암호가 걸린 PDF입니다.")
            except ConvertStatus:
                raise
            except Exception:  # noqa: BLE001
                raise ConvertStatus("unsupported_encrypted", "암호가 걸린 PDF입니다.") from None
        n = len(reader.pages)
    except ConvertStatus:
        raise
    except Exception:  # noqa: BLE001 — 손상 PDF
        raise ConvertStatus("rejected_pdf", "PDF를 읽을 수 없습니다.") from None
    if n > max_pages:
        ctx.truncated = True
        ctx.notes.append(f"{max_pages}쪽 초과분 생략(전체 {n}쪽)")
    t0 = time.monotonic()
    texts: List[str] = []
    for i in range(min(n, max_pages)):
        if time.monotonic() - t0 > max_seconds:
            ctx.truncated = True
            ctx.notes.append(f"시간 상한({int(max_seconds)}초)으로 {i}쪽까지만 변환")
            break
        try:
            texts.append(reader.pages[i].extract_text() or "")
        except Exception:  # noqa: BLE001
            texts.append("")
    status, metrics = judge_pdf_text(texts)
    ctx.metrics.update(metrics)
    blocks: List[str] = []
    for i, tx in enumerate(texts, start=1):
        tx = tx.strip()
        if tx:
            blocks.append(f"## p.{i}")
            blocks.append(tx)
    return blocks, status


# ---------------------------------------------------------------------------
# 변환 1건
# ---------------------------------------------------------------------------

def convert_file(path: Path) -> Dict[str, Any]:
    """원본 1건 → {'status', 'title', 'body', 'hidden', 'notes', 'truncated', 'metrics'}."""
    ext = path.suffix.lower()
    ctx = Ctx()
    status = "ok"
    blocks: List[str] = []
    message = ""
    try:
        if ext == ".hwp":
            blocks = convert_legacy_hwp(path, ctx)
        elif ext in ZIP_FORMATS:
            z = SafeZip(path)
            try:
                if ext == ".docx":
                    blocks = convert_docx(z, ctx)
                elif ext == ".hwpx":
                    blocks = convert_hwpx(z, ctx)
                else:
                    blocks = convert_xlsx(z, ctx)
            finally:
                z.close()
        elif ext == ".pdf":
            blocks, status = convert_pdf(path, ctx)
        else:
            raise ConvertStatus("unsupported", "지원하지 않는 형식입니다.")
    except ConvertStatus as cs:
        status, message, blocks = cs.status, cs.message, []
    except RecursionError:
        status, message, blocks = "rejected_xml", "XML 중첩 깊이가 상한을 넘습니다.", []
    except MemoryError:
        status, message, blocks = "rejected_zip_limits", "문서 변환 중 메모리 상한을 넘습니다.", []
    if ctx.cut_cells:
        ctx.truncated = True
        ctx.notes.append(f"표 칸 {ctx.cut_cells}개는 글이 길어 뒤를 잘랐습니다(칸 끝의 …). 전체 글은 원본에서 확인하세요.")
    if ctx.lost_cells:
        ctx.truncated = True
        ctx.notes.append(f"표가 너무 넓거나 길어 칸 {ctx.lost_cells}개를 옮기지 못했습니다. 전체 글은 원본에서 확인하세요.")
    if ctx.pictures and status == "ok":
        ctx.notes.append(f"그림 {ctx.pictures}개는 옮기지 않았습니다. 그림 속 글과 그래프 값은 원본에서 확인하세요.")
    if ctx.fallback_nums and status == "ok":
        ctx.notes.append(f"지원하지 않는 자동 번호 모양 {ctx.fallback_nums}곳은 숫자로 대신 적었습니다.")
    if ctx.skipped_decor and status == "ok":
        ctx.notes.append(f"글맵시·덧말 {ctx.skipped_decor}개는 옮기지 않았습니다. 원본에서 확인하세요.")
    body = scrub_hidden("\n\n".join(b for b in blocks if b.strip()), ctx.hidden)
    title = scrub_hidden(ctx.title, ctx.hidden).strip() or path.stem
    return {
        "status": status, "message": message, "title": title[:200], "body": body,
        "hidden": sorted(ctx.hidden), "notes": ctx.notes, "truncated": ctx.truncated, "metrics": ctx.metrics,
    }


def _q(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)


def render_markdown(res: Dict[str, Any], *, rel: str, src_sha: str, st: os.stat_result) -> str:
    fm = [
        "---",
        f"title: {_q(res['title'])}",
        f"source_rel: {_q(rel)}",
        f"source_sha256: {_q(src_sha)}",
        f"source_size: {st.st_size}",
        f"source_mtime_ns: {st.st_mtime_ns}",
        f"format: {_q(Path(rel).suffix.lower().lstrip('.'))}",
        f"status: {_q(res['status'])}",
        f"generator: {_q(GENERATOR)}",
        f"converter_version: {_q(CONVERTER_VERSION)}",
        "provenance: external_doc",
        f"converted_at: {_q(_paths.utc_now_iso())}",
    ]
    if res["hidden"]:
        fm.append("suspicious_hidden_text: true")
        fm.append("hidden_reasons: [" + ", ".join(_q(r) for r in res["hidden"]) + "]")
    if res["truncated"]:
        fm.append("truncated: true")
    for k, v in sorted(res.get("metrics", {}).items()):
        fm.append(f"pdf_{k}: {v}")
    fm.append("---")
    lines = fm + ["", f"# {res['title'].replace(chr(10), ' ')}", ""]
    if res["status"] not in ("ok",):
        lines.append(f"> 변환 상태: {res['status']}" + (f" — {res['message']}" if res["message"] else ""))
        lines.append("")
    for n in res["notes"]:
        lines.append(f"> {n}")
    if res["notes"]:
        lines.append("")
    if res["body"]:
        lines.append(res["body"])
    return "\n".join(lines).rstrip() + "\n"


def read_meta(path: Path, max_bytes: int = 4096) -> Dict[str, str]:
    """변환본 frontmatter(앞 4KB)만 읽어 단순 key: value로 돌려준다."""
    try:
        with open(path, "rb") as fp:
            head = fp.read(max_bytes).decode("utf-8", "replace")
    except OSError:
        return {}
    lines = head.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return {}
    out: Dict[str, str] = {}
    for ln in lines[1:80]:
        if ln.strip() == "---":
            break
        if ":" in ln:
            k, v = ln.split(":", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] == '"':
                try:
                    v = json.loads(v)
                except ValueError:
                    v = v[1:-1]
            out[k.strip()] = v
    return out


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 출력 쓰기
# ---------------------------------------------------------------------------

def _write_inplace(path: Path, data: bytes) -> None:
    """os.replace 없이 같은 파일을 다시 쓴다(파일 ID·소유자 유지)."""
    with open(path, "r+b") as fp:
        fp.seek(0)
        fp.write(data)
        fp.truncate()
        fp.flush()
        os.fsync(fp.fileno())


def _write_exclusive(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "xb") as fp:
        fp.write(data)
        fp.flush()
        os.fsync(fp.fileno())


def publish_write(target: Path, text: str, src_sha: str, force: bool = False,
                  status: Optional[str] = None) -> Tuple[str, Path]:
    """클라우드 ``_converted/`` 쓰기 규칙: 신규는 'xb', 우리 변환본은 in-place, 남의 파일은 버전명 신규."""
    data = text.encode("utf-8")

    def settled(m: Mapping[str, str]) -> bool:
        if m.get("source_sha256") != src_sha:
            return False
        if status in HWP_STUB_STATUSES and m.get("status") == "ok":
            return True
        return m.get("converter_version") == CONVERTER_VERSION and status in (None, m.get("status")) and not force

    if not target.exists():
        _write_exclusive(target, data)
        return "created", target
    meta = read_meta(target)
    if meta.get("generator") == GENERATOR:
        if settled(meta):
            return "unchanged", target
        _write_inplace(target, data)
        return "rewritten", target
    alt = target.with_name(f"{target.stem}__{src_sha[:8]}.md")
    if alt.exists():
        am = read_meta(alt)
        if am.get("generator") == GENERATOR and settled(am):
            return "unchanged", alt
        if am.get("generator") == GENERATOR:
            _write_inplace(alt, data)
            return "rewritten", alt
        raise ConvertStatus("publish_conflict", f"버전명 파일도 우리 변환본이 아닙니다: {alt.name}")
    _write_exclusive(alt, data)
    return "versioned", alt


# ---------------------------------------------------------------------------
# 원본 순회 · 일괄 변환
# ---------------------------------------------------------------------------

LOCAL_DOC_PREFIX = "@local/"


def _root_entries(cfg: Any) -> List[Tuple[str, Optional[Path], bool]]:
    if hasattr(cfg, "resolved_doc_roots"):
        return [(k, (p if is_loc else _paths.safe_join(cfg.cloud_root, k)), is_loc)
                for k, p, is_loc in cfg.resolved_doc_roots()]
    return [(r, _paths.safe_join(cfg.cloud_root, r), False) for r in cfg.doc_roots]


def unavailable_doc_roots(cfg: Any) -> Tuple[bool, Set[str]]:
    """(cloud_root_ok, 미연결 doc_root 키 집합)."""
    ws_ok = _paths._is_dir(Path(cfg.cloud_root))
    unavail: Set[str] = set()
    for root_key, base, is_local in _root_entries(cfg):
        if (not is_local and not ws_ok) or base is None or not _paths._is_dir(base):
            unavail.add(root_key)
    return ws_ok, unavail


def source_rel_unavailable(source_rel: Optional[str], ws_ok: bool, unavail: Set[str]) -> bool:
    """변환본의 source_rel이 미연결/읽기오류 루트에 속하면 True(고아 삭제·경고 보류)."""
    rel = unicodedata.normalize("NFC", (source_rel or "").strip().replace("\\", "/"))
    if not rel:
        return not ws_ok
    if rel.startswith(LOCAL_DOC_PREFIX):
        rest = rel[len(LOCAL_DOC_PREFIX):]
        alias = rest.split("/", 1)[0]
        rk = (LOCAL_DOC_PREFIX + alias).lower()
        rel_l = rel.lower()
        return any(
            u.rstrip("/").lower() == rk or rel_l.startswith(u.rstrip("/").lower() + "/")
            for u in unavail
        )
    if not ws_ok:
        return True
    rel_l = rel.lower()
    for u in unavail:
        if not u.startswith(LOCAL_DOC_PREFIX):
            ul = u.rstrip("/").lower()
            if rel_l == ul or rel_l.startswith(ul + "/"):
                return True
    return False


def iter_sources(
    cfg: Any,
    root: Optional[str] = None,
    *,
    walk_err_roots: Optional[Set[str]] = None,
    unsupported_counter: Optional[List[int]] = None,
) -> Iterator[Tuple[str, str, Path, os.stat_result]]:
    """(rel_path, doc_root_key, 절대경로, lstat). 클라우드 doc_roots + PC 전용 local_doc_roots 모두 순회."""
    entries = _root_entries(cfg)
    if root:
        want = unicodedata.normalize("NFC", root.replace("\\", "/").strip("/"))
        matched = [
            e for e in entries
            if e[0] == want or (e[2] and e[0] == f"{LOCAL_DOC_PREFIX}{want}")
        ]
        if not matched:
            raise ValueError(f"등록되지 않은 doc_root입니다: {root}")
        entries = matched
    ws_ok = _paths._is_dir(Path(cfg.cloud_root))
    for root_key, base, is_local in entries:
        if (not is_local and not ws_ok) or base is None or not _paths._is_dir(base):
            continue

        def _on_err(exc: OSError, _rk: str = root_key, _b: Path = base) -> None:
            if walk_err_roots is not None:
                walk_err_roots.add(_paths.walk_error_prefix(exc, _b, _rk))

        for dp, dn, fns in os.walk(base, followlinks=False, onerror=_on_err):
            dn[:] = sorted(
                d for d in dn
                if not d.startswith(".") and d.lower() not in cfg.skip_dirs and d != PUBLISH_DIR
                and not _paths.is_conflict_copy(d, is_dir=True)
            )
            sibs = _paths.normalize_sibling_names(fns)
            for fn in sorted(fns):
                if fn.startswith((".", "~$")):
                    continue
                low = fn.lower()
                if low.endswith(UNSUPPORTED_DOC_EXTS):
                    if unsupported_counter is not None and not _paths.is_conflict_copy(fn, siblings=sibs):
                        unsupported_counter[0] += 1
                    continue
                if not low.endswith(SUPPORTED_EXTS) or _paths.is_conflict_copy(fn, siblings=sibs):
                    continue
                p = Path(dp) / fn
                try:
                    st = p.lstat()
                except OSError:
                    continue
                if _paths.is_symlink(p):
                    continue
                if is_local:
                    sub = unicodedata.normalize("NFC", p.relative_to(base).as_posix())
                    rel = f"{root_key}/{sub}"
                else:
                    rel = unicodedata.normalize("NFC", p.relative_to(cfg.cloud_root).as_posix())
                yield rel, root_key, p, st


def prune_local_cache(cfg: Any) -> Dict[str, Any]:
    """원본이 사라진 PC 로컬 converted/ 고아 캐시만 안전 정리한다(클라우드·doc_roots 불접촉 · 미연결 루트 보존)."""
    out_dir = Path(cfg.converted_dir)
    _paths.assert_not_in_sync_dir(out_dir, (cfg.cloud_root,), what="로컬 변환 캐시")
    ws_ok, unavail = unavailable_doc_roots(cfg)
    werr: Set[str] = set()
    expected = {converted_name(rel) for rel, _r, _p, _st in iter_sources(cfg, walk_err_roots=werr)}
    protected = unavail | werr
    pruned_files: List[str] = []
    kept = 0
    preserved_unavailable = 0
    if out_dir.is_dir():
        for p in sorted(out_dir.glob("*.md")):
            meta = read_meta(p)
            if meta.get("generator") != GENERATOR:
                continue
            if p.name in expected:
                kept += 1
            elif source_rel_unavailable(meta.get("source_rel"), ws_ok, protected):
                kept += 1
                preserved_unavailable += 1
            else:
                try:
                    p.unlink()
                    pruned_files.append(p.name)
                except OSError:
                    pass
    out: Dict[str, Any] = {
        "mode": "prune_local",
        "out_dir": str(out_dir),
        "pruned": len(pruned_files),
        "kept": kept,
        "pruned_files": pruned_files[:100],
        "cloud_writes": 0,
    }
    if preserved_unavailable:
        out["preserved_unavailable"] = preserved_unavailable
    return out


STUB_STATUSES = frozenset({
    "hwp_tool_missing", "hwp_tool_failed",
    "unsupported_legacy_hwp", "unsupported_encrypted", "rejected_zip", "rejected_zip_limits",
    "rejected_xml", "rejected_xml_dtd", "rejected_pdf", "too_large",
})


def convert_roots(
    cfg: Any,
    *,
    root: Optional[str] = None,
    force: bool = False,
    publish: bool = False,
    hydrate: bool = False,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> Dict[str, Any]:
    """doc_roots·local_doc_roots의 비-마크다운 문서를 변환한다. 기본은 로컬 캐시(클라우드 쓰기 0회)."""
    if publish and cfg.writable_canonical is not True:
        raise ValueError("--publish는 profiles.json에서 writable_canonical: true로 지정한 기기 1대에서만 쓸 수 있습니다.")
    if publish and not cfg.write_allowed:
        raise ValueError(cfg.read_only_reason or "쓰기 금지 상태입니다.")
    out_dir = Path(cfg.converted_dir)
    _paths.assert_not_in_sync_dir(out_dir, (cfg.cloud_root,), what="로컬 변환 캐시")
    ws_ok, unavail = unavailable_doc_roots(cfg)
    werr: Set[str] = set()
    unsup_cnt = [0]
    sources = list(iter_sources(cfg, root, walk_err_roots=werr, unsupported_counter=unsup_cnt))
    protected = unavail | werr
    total = len(sources)
    summary: Dict[str, Any] = {
        "mode": "publish" if publish else "local",
        "out_dir": str(out_dir) if not publish else f"<doc_root>/{PUBLISH_DIR}",
        "total_sources": total,
        "converted": 0, "unchanged": 0, "stubs": 0, "skipped_online": 0, "skipped_local_publish": 0,
        "needs_pdf_extra": 0, "unsupported_skipped": unsup_cnt[0], "cloud_writes": 0, "pruned": 0,
        "errors": [], "suspicious": [], "oversized_md": [], "statuses": {}, "published": {},
    }
    hwp_tool_ready = _hwp_tool_path() is not None
    expected_local: Set[str] = set()
    for idx, (rel, droot, path, st) in enumerate(sources, start=1):
        if progress_cb is not None:
            progress_cb(idx, total, rel)
        name = converted_name(rel)
        expected_local.add(name)
        if publish:
            if droot.startswith(LOCAL_DOC_PREFIX):
                # PC 전용 외부 로컬 폴더(예: 팀 GitHub 로컬 클론)에는 절대 _converted/를 생성하지 않는다
                summary["skipped_local_publish"] += 1
                continue
            base = _paths.safe_join(cfg.cloud_root, droot)
            assert base is not None
            target = base / PUBLISH_DIR / name
        else:
            target = out_dir / name
        meta = read_meta(target) if target.exists() else {}
        is_hwp = path.suffix.lower() == ".hwp"
        same_src = (
            meta.get("generator") == GENERATOR
            and meta.get("source_size") == str(st.st_size)
            and meta.get("source_mtime_ns") == str(st.st_mtime_ns)
        )
        # 구 .hwp는 유효한 도구가 없을 때 기존 정상 변환본을 안내문으로 덮어쓰지 않는다
        if is_hwp and not hwp_tool_ready and same_src and meta.get("status") == "ok":
            summary["unchanged"] += 1
            continue
        retry_hwp_stub = is_hwp and hwp_tool_ready and meta.get("status") in HWP_STUB_STATUSES
        if (
            not force and not retry_hwp_stub and same_src
            and meta.get("converter_version") == CONVERTER_VERSION
        ):
            summary["unchanged"] += 1
            continue
        if _paths.is_online_only(st) and not hydrate:
            summary["skipped_online"] += 1
            continue
        try:
            if st.st_size > MAX_SOURCE_BYTES:
                res = {"status": "too_large", "message": "원본이 너무 큽니다.", "title": path.stem, "body": "",
                       "hidden": [], "notes": [], "truncated": False, "metrics": {}}
                src_sha = ""
            else:
                src_sha = _sha256_file(path)
                res = convert_file(path)
            summary["statuses"][res["status"]] = summary["statuses"].get(res["status"], 0) + 1
            if res["status"] == "needs_pdf_extra":
                summary["needs_pdf_extra"] += 1
                continue
            if res["hidden"]:
                summary["suspicious"].append({"rel": rel, "reasons": res["hidden"]})
            # 짝 없는 서로게이트 등으로 단일 문서 쓰기가 전체 변환을 중단시키지 않도록 쓰기 전 정화
            text = render_markdown(res, rel=rel, src_sha=src_sha, st=st).encode("utf-8", "replace").decode("utf-8")
            if len(text.encode("utf-8")) > MAX_INDEXED_MD_BYTES:
                summary["oversized_md"].append(rel)
            if publish:
                act, written = publish_write(target, text, src_sha, force=force, status=res["status"])
                summary["published"][act] = summary["published"].get(act, 0) + 1
                if act != "unchanged":
                    summary["cloud_writes"] += 1
            else:
                _paths.atomic_write_text(target, text)
        except ConvertStatus as cs:
            summary["errors"].append(f"{rel}: {cs.status}")
            continue
        except Exception as exc:  # noqa: BLE001 — 단일 문서 오류가 나머지 문서 변환을 막지 않게 격리
            summary["errors"].append(f"{rel}: {type(exc).__name__}")
            continue
        if res["status"] in STUB_STATUSES:
            summary["stubs"] += 1
        else:
            summary["converted"] += 1
    if not publish and root is None and out_dir.is_dir():
        # 로컬 캐시 정리: 원본이 사라진 우리 변환본만 지운다(클라우드·미연결 루트는 보존)
        for p in sorted(out_dir.glob("*.md")):
            if p.name in expected_local:
                continue
            meta = read_meta(p)
            if meta.get("generator") != GENERATOR:
                continue
            if source_rel_unavailable(meta.get("source_rel"), ws_ok, protected):
                continue
            try:
                p.unlink()
                summary["pruned"] += 1
            except OSError:
                pass
    if summary["skipped_online"]:
        summary["hydrate_hint"] = (
            f"온라인 전용(스트리밍) 파일 {summary['skipped_online']}건을 건너뛰었습니다. "
            "변환하려면 해당 폴더를 '오프라인 사용 가능'으로 설정하거나 --hydrate를 지정하세요(다운로드 발생)."
        )
    if summary["needs_pdf_extra"]:
        summary["pdf_hint"] = pdf_install_hint()
    if summary["oversized_md"]:
        summary["oversized_hint"] = (
            f"변환본 크기가 색인 상한(4MiB)을 넘는 문서 {len(summary['oversized_md'])}건은 검색 색인에서 제외됩니다."
        )
    if summary["unsupported_skipped"]:
        summary["unsupported_hint"] = (
            f"자동 변환 미지원 문서 형식(.pptx·.doc·.xls 등) {summary['unsupported_skipped']}건은 건너뛰었습니다. "
            "필요하면 해당 폴더에 .md로 변환해 두세요."
        )
    return summary


def pending_count(cfg: Any) -> int:
    """변환이 필요해 보이는 원본 수(stat만 사용 · 원본 미열람)."""
    out_dir = Path(cfg.converted_dir)
    hwp_tool_ready = _hwp_tool_path() is not None
    n = 0
    for rel, _r, p, st in iter_sources(cfg):
        meta = read_meta(out_dir / converted_name(rel))
        is_hwp = p.suffix.lower() == ".hwp"
        same_src = (
            meta.get("generator") == GENERATOR
            and meta.get("source_size") == str(st.st_size)
            and meta.get("source_mtime_ns") == str(st.st_mtime_ns)
        )
        if is_hwp and not hwp_tool_ready and same_src and meta.get("status") == "ok":
            continue
        if is_hwp and hwp_tool_ready and meta.get("status") in HWP_STUB_STATUSES:
            n += 1
            continue
        if not same_src or meta.get("converter_version") != CONVERTER_VERSION:
            n += 1
    return n
