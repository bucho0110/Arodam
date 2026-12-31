"""장기기억 노트 저장소 (Tier 2 · 표준 라이브러리 전용).

- 색인 대상: ``KNOWLEDGE/01_memory``(정본) · ``02_templates`` · ``_inbox``(append-only 대기열)
  (``KNOWLEDGE/README.md`` 같은 최상단 안내 파일은 색인하지 않는다)
- SQLite FTS5(trigram) 로컬 캐시 · 동기화 폴더 안 DB 생성 거부
- ``arodam_index.lock`` 배타 잠금 + 배치마다 ``os.utime`` heartbeat
- ``fts_pending`` 표식으로 중단된 색인을 다음 실행에서 전체 재구축(재개)
- ``type: handoff``는 ``_inbox/`` 전용 — 정본 폴더의 handoff 노트는 색인 거부
- 시각은 UTC ISO-8601(``Z``)로 저장
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import _paths
from .plugins.base import KO_ASK_WORDS as _KO_ASK_WORDS

SCHEMA_VERSION = "2"
WHITELIST_DIRS: Tuple[Tuple[str, str], ...] = (
    ("01_memory", "memory"),
    ("02_templates", "template"),
    ("_inbox", "inbox"),
)
CANONICAL_DIR_KINDS = frozenset({"memory", "template"})
VALID_TYPES = frozenset({"feedback", "case", "procedure", "reference", "template", "handoff", "rule_proposal"})
VALID_STATUSES = frozenset({"active", "done", "stale"})
REQUIRED_FIELDS = ("name", "description", "scope", "type", "tags", "updated")
EXCLUDED_TOP_FILES = frozenset({"readme.md"})
RETIRED_LOG_RESULTS = frozenset({"merged", "dup", "rejected", "expired"})
MERGED_LOG_NAME = "_merged.log"
MAX_FILE_BYTES = 1_048_576
MAX_CHUNK_CHARS = 1500
MAX_READ_CHARS = 20000
SNIPPET_MAX = 160
BATCH_HEARTBEAT = 25
BATCH_COMMIT = 25
DEFAULT_FRESH_TTL_SEC = 3.0

# 범용 한국어 끝 조사(긴 조사 우선 · 어간이 한글 2글자 이상일 때만 분리)
_KO_PARTICLES = (
    "에서는", "으로는", "에서도", "으로써", "으로서", "에게서", "한테서", "이라고",
    "까지", "부터", "에서", "에게", "한테", "으로", "처럼", "보다", "만큼", "이나", "라고",
    "은", "는", "이", "가", "을", "를", "의", "과", "와", "도", "만", "로", "에",
)
_RE_HANGUL_STEM = re.compile(r"^[가-힣0-9A-Za-z_-]*[가-힣][가-힣0-9A-Za-z_-]*$")
_RE_HANGUL_COUNT = re.compile(r"[가-힣]")

RE_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
RE_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
RE_WIKILINK = re.compile(r"\[\[([^\[\]\r\n|#]+)(?:#[^\[\]\r\n|]*)?(?:\|[^\[\]\r\n]*)?\]\]")
RE_QUERY_TOKEN = re.compile(r'"([^"]+)"|(\S+)')

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS docs (
    doc_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    rel_path TEXT UNIQUE NOT NULL,
    dir_kind TEXT NOT NULL,
    description TEXT NOT NULL,
    scope TEXT NOT NULL,
    type TEXT NOT NULL,
    status TEXT NOT NULL,
    tags_json TEXT NOT NULL,
    canonical_ref TEXT,
    provenance TEXT,
    updated TEXT NOT NULL,
    created_at TEXT,
    source_device TEXT,
    links_json TEXT NOT NULL DEFAULT '[]',
    suspicious_hidden INTEGER NOT NULL DEFAULT 0,
    file_size INTEGER NOT NULL,
    file_mtime_ns INTEGER NOT NULL,
    content_sha12 TEXT NOT NULL,
    indexed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_docs_name ON docs(name);
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id INTEGER PRIMARY KEY,
    doc_id INTEGER NOT NULL REFERENCES docs(doc_id) ON DELETE CASCADE,
    chunk_idx INTEGER NOT NULL,
    heading TEXT NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL,
    body TEXT NOT NULL,
    UNIQUE(doc_id, chunk_idx)
);
CREATE TABLE IF NOT EXISTS errors (rel_path TEXT PRIMARY KEY, reason TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED, name, description, tags_text, heading, body,
    tokenize='trigram case_sensitive 0'
);
"""

# 숨김 문자(제로폭 · BiDi 제어 · Unicode Tags)
RE_HIDDEN_CHARS = re.compile(
    "[\u200b-\u200f\u2060-\u2064\ufeff\u00ad\u180e\u034f\u202a-\u202e\u2066-\u2069"
    "\U000E0000-\U000E007F]"
)


class IndexBusyError(RuntimeError):
    """다른 프로세스가 색인 중."""


# ---------------------------------------------------------------------------
# 노트 파싱
# ---------------------------------------------------------------------------

def _unquote(val: str) -> str:
    v = val.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        try:
            return json.loads(v)
        except ValueError:
            return v[1:-1]
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    return v


def _parse_list(val: str) -> List[str]:
    v = val.strip()
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1]
        return [_unquote(x) for x in inner.split(",") if x.strip()]
    return [_unquote(v)] if v else []


def parse_note(text: str) -> Tuple[Dict[str, Any], str, int, List[str]]:
    """'---' frontmatter 노트 → (frontmatter, body, body 시작 줄 번호(1-based), 오류 목록)."""
    errors: List[str] = []
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    if t.startswith("\ufeff"):
        t = t[1:]
    if not t.startswith("---\n"):
        return {}, t, 1, ["frontmatter 없음"]
    end = t.find("\n---\n", 3)
    if end == -1:
        if t.endswith("\n---"):
            end = len(t) - 4
        else:
            return {}, t, 1, ["frontmatter 종료 표식 없음"]
    head = t[4:end]
    body = t[end + 5:]
    fm: Dict[str, Any] = {}
    for ln in head.split("\n"):
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if ":" not in ln:
            errors.append(f"frontmatter 줄 형식 오류: {ln[:40]!r}")
            continue
        k, v = ln.split(":", 1)
        k = k.strip()
        if k == "tags":
            fm[k] = _parse_list(v)
        else:
            fm[k] = _unquote(v)
    body_line = head.count("\n") + 4
    if body.startswith("\n"):
        body = body[1:]
        body_line += 1
    return fm, body, body_line, errors


def extract_wikilinks(body: str) -> List[str]:
    out: List[str] = []
    for m in RE_WIKILINK.finditer(body or ""):
        tgt = unicodedata.normalize("NFC", m.group(1).strip())
        if tgt and tgt not in out:
            out.append(tgt)
    return out[:200]


def chunk_body(body: str, base_line: int = 1, max_chars: int = MAX_CHUNK_CHARS) -> List[Dict[str, Any]]:
    """헤딩(코드 펜스 밖) 단위로 나누고, 긴 구역은 문단 경계로 다시 나눈다."""
    lines = body.split("\n")
    sections: List[Tuple[str, int, List[str]]] = []
    cur_head, cur_start, cur_lines = "", base_line, []
    fence: Optional[str] = None
    for i, ln in enumerate(lines):
        fm = RE_FENCE.match(ln)
        if fm:
            mark = fm.group(1)[0]
            fence = None if fence == mark else (fence or mark)
        hm = RE_HEADING.match(ln) if fence is None else None
        if hm and cur_lines and any(x.strip() for x in cur_lines):
            sections.append((cur_head, cur_start, cur_lines))
            cur_lines = []
        if hm:
            cur_head = hm.group(2).strip()
            if not cur_lines:
                cur_start = base_line + i
        if not cur_lines:
            cur_start = base_line + i
        cur_lines.append(ln)
    if cur_lines and any(x.strip() for x in cur_lines):
        sections.append((cur_head, cur_start, cur_lines))
    chunks: List[Dict[str, Any]] = []
    for head, start, sl in sections:
        buf: List[str] = []
        buf_start = start
        size = 0
        for j, ln in enumerate(sl):
            # 상한을 넘기기 직전에 잘라 새 청크를 시작한다(한 줄이 상한보다 길면 그 줄 단독 청크)
            if buf and size + len(ln) + 1 > max_chars:
                chunks.append({"heading": head, "line_start": buf_start, "line_end": start + j - 1,
                               "body": "\n".join(buf).strip()})
                buf, size, buf_start = [], 0, start + j
            buf.append(ln)
            size += len(ln) + 1
        if buf and "\n".join(buf).strip():
            chunks.append({"heading": head, "line_start": buf_start, "line_end": start + len(sl) - 1,
                           "body": "\n".join(buf).strip()})
    return chunks


def strip_ko_particle(token: str) -> str:
    """한국어 끝 조사를 제거해 검색 어간을 돌려준다(어간 한글 2자 이상일 때만 적용)."""
    if not token or len(token) < 3:
        return token
    for part in _KO_PARTICLES:
        if token.endswith(part):
            stem = token[: -len(part)]
            if len(stem) >= 2 and len(_RE_HANGUL_COUNT.findall(stem)) >= 2 and _RE_HANGUL_STEM.match(stem):
                return stem
    return token


def tokenize_query(query: str, max_terms: int = 12, strip_particles: bool = True) -> List[str]:
    out: List[str] = []
    for m in RE_QUERY_TOKEN.finditer(query or ""):
        quoted = m.group(1)
        raw_tok = quoted if quoted is not None else (m.group(2) or "")
        tok = unicodedata.normalize("NFC", raw_tok.strip())
        if quoted is None:
            tok = tok.strip(".,?!~…·:;()[]'")
            tok = strip_ko_particle(tok) if strip_particles else tok
        if tok and tok.lower() not in (x.lower() for x in out):
            out.append(tok)
        if len(out) >= max_terms:
            break
    return out


_KO_ENDINGS = (
    "했더니", "하세요", "했는데", "하는데", "하려면", "해야", "해줘", "해도", "하면", "하는", "하고", "하기", "해서", "하자", "할까",
    "할지", "했어", "한다", "이랑", "더니", "랑",
)
RE_ALL_HANGUL = re.compile(r"^[가-힣]{3,12}$")
MIN_COVERAGE = 0.4
MIN_COVERAGE_LONG = 0.22
RELATIVE_CUT = 0.6
SPLIT_EXACTNESS = 0.7
WIDEN_BELOW = 3


def core_terms(terms: Sequence[str]) -> List[str]:
    """요청어·한 글자 말을 뺀 실질 검색어(전부 빠지면 원래 목록)."""
    core = [t for t in terms if not {t.lower(), strip_ko_particle(t).lower()} & _KO_ASK_WORDS]
    # 한 글자 말(표·선·축·관)은 그것뿐일 때만 쓴다
    return [t for t in core if len(t) >= 2] or core or [t for t in terms if len(t) >= 2] or list(terms)


def term_variants(term: str) -> List[Tuple[str, float]]:
    """(찾을 문자열, 정확도) 목록: 원형이 항상 첫째, 이어서 조사·어미를 뗀 어간."""
    out = [(term, 1.0)]
    stem = strip_ko_particle(term)
    if stem != term:
        out.append((stem, 1.0))
    for e in _KO_ENDINGS:
        if term.endswith(e) and len(term) - len(e) >= 2 and _RE_HANGUL_STEM.match(term[: -len(e)]):
            if term[: -len(e)] != stem:
                out.append((term[: -len(e)], 0.9))
            break
    return out


def compound_splits(term: str) -> List[Tuple[str, str]]:
    """붙여 쓴 한글 복합어의 두 조각 후보(가운데에서 가까운 순서, 양쪽 2자 이상)."""
    n = len(term)
    return [(term[:c], term[c:]) for c in sorted(range(2, n - 1), key=lambda c: (abs(n - 2 * c), -c))]


def read_retired_inbox(kb_root: Path) -> frozenset[str]:
    """KNOWLEDGE/_merged.log에서 처리 완료(merged/dup/rejected/expired)된 _inbox 파일명 집합."""
    out = set()
    log_path = Path(kb_root) / MERGED_LOG_NAME
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as fp:
            for ln in fp:
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                parts = ln.split("\t")
                if len(parts) >= 3 and parts[2].strip().lower() in RETIRED_LOG_RESULTS:
                    out.add(unicodedata.normalize("NFC", parts[1].strip()).lower())
    except OSError:
        pass
    return frozenset(out)


def fts_phrase(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_snippet(text: str, terms: Sequence[str], max_len: int = SNIPPET_MAX) -> str:
    flat = re.sub(r"\s+", " ", text or "").strip()
    low = flat.lower()
    pos = -1
    for t in terms:
        pos = low.find(t.lower())
        if pos != -1:
            break
    start = max(0, pos - max_len // 3) if pos != -1 else 0
    snip = flat[start:start + max_len]
    return ("…" if start > 0 else "") + snip + ("…" if start + max_len < len(flat) else "")


def has_hidden_chars(text: str) -> bool:
    return bool(RE_HIDDEN_CHARS.search(text or ""))


# ---------------------------------------------------------------------------
# 저장소
# ---------------------------------------------------------------------------

class KnowledgeStore:
    """KNOWLEDGE 폴더의 로컬 FTS5 색인."""

    def __init__(
        self,
        kb_root: Path,
        db_path: Path,
        lock_path: Optional[Path] = None,
        *,
        sync_roots: Iterable[Path] = (),
        valid_scopes: Optional[Iterable[str]] = None,
        shared_scopes: Iterable[str] = (),
    ) -> None:
        self.kb_root = Path(kb_root)
        self.db_path = Path(db_path)
        self.lock_path = Path(lock_path) if lock_path else self.db_path.with_name("arodam_index.lock")
        self.sync_roots = tuple(sync_roots)
        self.valid_scopes = frozenset(valid_scopes) if valid_scopes is not None else None
        self.shared_scopes = tuple(shared_scopes)
        self._conn: Optional[sqlite3.Connection] = None
        self._last_fresh_mono: float = 0.0

    @classmethod
    def from_config(cls, cfg: Any) -> "KnowledgeStore":
        return cls(cfg.kb_root, cfg.db_path, cfg.kb_lock_path, sync_roots=cfg.sync_roots, valid_scopes=cfg.valid_scopes,
                   shared_scopes=[x["id"] for x in getattr(cfg, "scopes", ()) if x.get("shared")])

    # --- 연결 -----------------------------------------------------------------
    def open(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        # 동기화 폴더 안 SQLite 생성 거부(충돌 사본·WAL 손상 방지)
        _paths.assert_not_in_sync_dir(self.db_path, self.sync_roots + (self.kb_root,), what="SQLite 색인")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA_SQL)
        conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)", (SCHEMA_VERSION,))
        conn.commit()
        self._conn = conn
        return conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    def _meta(self, key: str) -> Optional[str]:
        row = self.open().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def _set_meta(self, key: str, value: str) -> None:
        self.open().execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, value))

    # --- 파일 목록 --------------------------------------------------------------
    def _merged_log_sig(self) -> str:
        lp = self.kb_root / MERGED_LOG_NAME
        try:
            st = lp.stat()
            return f"{st.st_size}:{st.st_mtime_ns}"
        except OSError:
            return "none"

    def _scan_files_checked(self) -> Tuple[List[Tuple[str, str, Path]], Set[str]]:
        """(rel_path, dir_kind, 절대경로) 목록과 os.walk 오류가 난 하위 폴더 접두어 집합을 돌려준다."""
        retired = read_retired_inbox(self.kb_root)
        out: List[Tuple[str, str, Path]] = []
        seen_rel: Set[str] = set()
        walk_err: Set[str] = set()

        for sub, kind in WHITELIST_DIRS:
            base = self.kb_root / sub
            if not _paths._is_dir(base):
                continue

            def _on_err(exc: OSError, _b: Path = base, _k: str = sub) -> None:
                walk_err.add(_paths.walk_error_prefix(exc, _b, _k))

            for dirpath, dirnames, filenames in os.walk(base, onerror=_on_err):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d != "__pycache__")
                sibs = _paths.normalize_sibling_names(filenames)
                for fn in sorted(filenames):
                    if (
                        not fn.lower().endswith(".md")
                        or fn.startswith(".")
                        or _paths.is_conflict_copy(fn, siblings=sibs, inbox_ulid_only=(kind == "inbox"))
                    ):
                        continue
                    if kind == "inbox" and unicodedata.normalize("NFC", fn).lower() in retired:
                        continue
                    p = Path(dirpath) / fn
                    rel = p.relative_to(self.kb_root).as_posix()
                    if rel.lower() in EXCLUDED_TOP_FILES:
                        continue
                    rel_nfc = unicodedata.normalize("NFC", rel)
                    if rel_nfc in seen_rel:
                        continue
                    seen_rel.add(rel_nfc)
                    out.append((rel_nfc, kind, p))
        return out, walk_err

    def scan_files(self) -> List[Tuple[str, str, Path]]:
        """(rel_path, dir_kind, 절대경로) 목록 — 화이트리스트 폴더의 .md만(_merged.log 완료 _inbox 제외)."""
        files, _walk_err = self._scan_files_checked()
        return files

    def ensure_fresh(self, ttl_sec: float = DEFAULT_FRESH_TTL_SEC) -> Optional[Dict[str, Any]]:
        """TTL 경과 시 파일·_merged.log 변경 여부를 stat으로 확인해 변경이 있으면 증분 색인한다."""
        now = time.monotonic()
        if ttl_sec > 0 and self._last_fresh_mono > 0 and (now - self._last_fresh_mono) < ttl_sec:
            return None
        conn = self.open()
        if not _paths._is_dir(self.kb_root):
            self._last_fresh_mono = time.monotonic()
            return {
                "skipped_locked": False, "skipped_unavailable": True,
                "added": 0, "updated": 0, "removed": 0, "errors": [],
                "total": conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0],
            }
        if self._meta("fts_pending") == "1":
            res = self.reindex()
            if not res.get("skipped_locked"):
                self._last_fresh_mono = time.monotonic()
            return res
        need = self._meta("merged_log_sig") != self._merged_log_sig()
        if not need:
            existing = {
                r["rel_path"]: (r["file_size"], r["file_mtime_ns"])
                for r in conn.execute("SELECT rel_path, file_size, file_mtime_ns FROM docs")
            }
            files, walk_err = self._scan_files_checked()
            if walk_err:
                existing = {k: v for k, v in existing.items() if not any(k.startswith(w + "/") for w in walk_err)}
                files = [f for f in files if not any(f[0].startswith(w + "/") for w in walk_err)]
            if len(files) != len(existing):
                need = True
            else:
                for rel, _kind, p in files:
                    prev = existing.get(rel)
                    if prev is None:
                        need = True
                        break
                    try:
                        st = p.stat()
                    except OSError:
                        need = True
                        break
                    if prev[0] != st.st_size or prev[1] != st.st_mtime_ns:
                        need = True
                        break
        if not need:
            self._last_fresh_mono = time.monotonic()
            return None
        res = self.reindex()
        if not res.get("skipped_locked"):
            self._last_fresh_mono = time.monotonic()
        return res

    # --- 색인 -------------------------------------------------------------------
    def reindex(self, full: bool = False, lock_timeout: float = 2.0, batch_commit: int = BATCH_COMMIT) -> Dict[str, Any]:
        conn = self.open()
        lock = _paths.FileLock(self.lock_path)
        if not lock.try_acquire(lock_timeout):
            return {"skipped_locked": True, "added": 0, "updated": 0, "removed": 0, "errors": []}
        try:
            # 드라이브 미연결(스트리밍 G: 지연 등) 시 DELETE·fts_pending 전에 즉시 보존 반환
            if not _paths._is_dir(self.kb_root):
                self._last_fresh_mono = time.monotonic()
                return {
                    "skipped_locked": False, "skipped_unavailable": True,
                    "resumed": False, "full": False,
                    "added": 0, "updated": 0, "removed": 0, "errors": [],
                    "total": conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0],
                }
            resumed = self._meta("fts_pending") == "1"
            if resumed:
                full = True
            files, walk_err = self._scan_files_checked()
            rels = [r[0] for r in conn.execute("SELECT rel_path FROM docs")] if walk_err else []
            walk_err = {w for w in walk_err if any(r.startswith(w + "/") for r in rels)}  # 지킬 기존 행이 있는 폴더만
            if walk_err and full:
                # 폴더 읽기 오류가 난 회차에는 전체 재구축(DELETE)을 막고 기존 색인을 보존한다
                self._last_fresh_mono = time.monotonic()
                return {
                    "skipped_locked": False, "skipped_unavailable": True, "walk_errors": True,
                    "resumed": resumed, "full": False,
                    "added": 0, "updated": 0, "removed": 0, "errors": [],
                    "total": conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0],
                }
            self._set_meta("fts_pending", "1")
            conn.commit()
            if full:
                conn.execute("DELETE FROM chunks_fts")
                conn.execute("DELETE FROM chunks")
                conn.execute("DELETE FROM docs")
                conn.execute("DELETE FROM errors")
                conn.commit()
            existing = {
                r["rel_path"]: (r["doc_id"], r["file_size"], r["file_mtime_ns"])
                for r in conn.execute("SELECT doc_id, rel_path, file_size, file_mtime_ns FROM docs")
            }
            seen = set()
            added = updated = 0
            dirty_since_commit = 0
            errors: List[Dict[str, str]] = []
            for i, (rel, kind, path) in enumerate(files):
                if i and i % BATCH_HEARTBEAT == 0:
                    lock.heartbeat()
                seen.add(rel)
                try:
                    st = path.stat()
                except OSError:
                    continue
                prev = existing.get(rel)
                if prev and prev[1] == st.st_size and prev[2] == st.st_mtime_ns:
                    continue
                res = self._index_file(rel, kind, path, st, prev[0] if prev else None)
                if res is None:
                    continue
                if isinstance(res, str):
                    errors.append({"rel_path": rel, "reason": res})
                    conn.execute("INSERT OR REPLACE INTO errors(rel_path, reason) VALUES(?, ?)", (rel, res))
                    if prev:
                        self._delete_doc(prev[0])
                    dirty_since_commit += 1
                else:
                    conn.execute("DELETE FROM errors WHERE rel_path=?", (rel,))
                    if prev:
                        updated += 1
                    else:
                        added += 1
                    dirty_since_commit += 1
                if batch_commit > 0 and dirty_since_commit >= batch_commit:
                    conn.commit()
                    lock.heartbeat()
                    dirty_since_commit = 0
            removed = 0
            for rel, (doc_id, _s, _m) in existing.items():
                if rel not in seen and not any(rel.startswith(w + "/") for w in walk_err):
                    self._delete_doc(doc_id)
                    removed += 1
            if resumed:
                c_cnt = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
                f_cnt = conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0]
                if c_cnt != f_cnt:
                    conn.execute("DELETE FROM chunks_fts")
                    conn.execute(
                        "INSERT INTO chunks_fts(chunk_id, name, description, tags_text, heading, body) "
                        "SELECT c.chunk_id, d.name, d.description, d.tags_json, c.heading, c.body "
                        "FROM chunks c JOIN docs d ON d.doc_id = c.doc_id"
                    )
            self._set_meta("merged_log_sig", self._merged_log_sig())
            self._set_meta("last_indexed_at", _paths.utc_now_iso())
            self._set_meta("fts_pending", "0")
            conn.commit()
            self._last_fresh_mono = time.monotonic()
            out_res: Dict[str, Any] = {
                "skipped_locked": False, "resumed": resumed, "full": full,
                "added": added, "updated": updated, "removed": removed,
                "errors": errors, "total": conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0],
            }
            if walk_err:
                out_res["walk_errors"] = True
            return out_res
        finally:
            lock.release()

    def _delete_doc(self, doc_id: int) -> None:
        conn = self.open()
        ids = [r[0] for r in conn.execute("SELECT chunk_id FROM chunks WHERE doc_id=?", (doc_id,))]
        for cid in ids:
            conn.execute("DELETE FROM chunks_fts WHERE chunk_id=?", (cid,))
        conn.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
        conn.execute("DELETE FROM docs WHERE doc_id=?", (doc_id,))

    def _index_file(self, rel: str, kind: str, path: Path, st: os.stat_result, prev_id: Optional[int]) -> Any:
        if st.st_size > MAX_FILE_BYTES:
            return "파일이 1MB를 넘습니다"
        try:
            raw = path.read_bytes()
        except OSError as exc:
            return f"읽기 실패({type(exc).__name__})"
        text = raw.decode("utf-8", errors="replace")
        fm, body, body_line, perr = parse_note(text)
        if perr and not fm:
            return perr[0]
        missing = [f for f in REQUIRED_FIELDS if not fm.get(f)]
        if missing:
            return "필수 필드 누락: " + ",".join(missing)
        ntype = str(fm.get("type"))
        if ntype not in VALID_TYPES:
            return f"알 수 없는 type: {ntype[:20]}"
        # 정본 폴더의 handoff는 거부(인계 카드는 _inbox 전용)
        if ntype == "handoff" and kind in CANONICAL_DIR_KINDS:
            return "type=handoff는 _inbox/ 전용입니다(정본 handoff 거부)"
        scope = str(fm.get("scope"))
        if self.valid_scopes is not None and scope not in self.valid_scopes:
            return f"알 수 없는 scope: {scope[:20]}"
        status = str(fm.get("status") or "active")
        if status not in VALID_STATUSES:
            status = "active"
        tags = fm.get("tags") if isinstance(fm.get("tags"), list) else [str(fm.get("tags"))]
        created = _paths.to_utc_iso(fm.get("created_at") or fm.get("inbox_created_at") or "")
        conn = self.open()
        if prev_id is not None:
            self._delete_doc(prev_id)
        cur = conn.execute(
            "INSERT INTO docs(name, rel_path, dir_kind, description, scope, type, status, tags_json, canonical_ref,"
            " provenance, updated, created_at, source_device, links_json, suspicious_hidden, file_size,"
            " file_mtime_ns, content_sha12, indexed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                str(fm["name"]), rel, kind, str(fm["description"]), scope, ntype, status,
                json.dumps(tags, ensure_ascii=False), fm.get("canonical_ref") or None,
                fm.get("provenance") or None, str(fm["updated"]), created,
                fm.get("source_device") or fm.get("source_pc") or None,
                json.dumps(extract_wikilinks(body), ensure_ascii=False),
                1 if has_hidden_chars(text) else 0,
                st.st_size, st.st_mtime_ns, hashlib.sha256(raw).hexdigest()[:12], _paths.utc_now_iso(),
            ),
        )
        doc_id = cur.lastrowid
        tags_text = " ".join(tags)
        for idx, ch in enumerate(chunk_body(body, body_line) or [{"heading": "", "line_start": body_line,
                                                                     "line_end": body_line, "body": ""}]):
            c = conn.execute(
                "INSERT INTO chunks(doc_id, chunk_idx, heading, line_start, line_end, body) VALUES(?,?,?,?,?,?)",
                (doc_id, idx, ch["heading"], ch["line_start"], ch["line_end"], ch["body"]),
            )
            conn.execute(
                "INSERT INTO chunks_fts(chunk_id, name, description, tags_text, heading, body) VALUES(?,?,?,?,?,?)",
                (c.lastrowid, str(fm["name"]), str(fm["description"]), tags_text, ch["heading"], ch["body"]),
            )
        return True

    # --- 조회 -------------------------------------------------------------------
    def search(
        self,
        query: str,
        scope: Optional[str] = None,
        note_type: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 8,
        include_inbox: bool = True,
    ) -> List[Dict[str, Any]]:
        """노트 검색: 문서 단위 부분 일치 + 희소도(IDF) 가중 덮개율(coverage) 순위.

        - 모든 검색어가 맞는 노트가 항상 앞에 온다(``match="all"``). 일부만 맞으면 ``match="partial"``.
        - 색인에 없는 말은 가장 드문 말로 쳐서 덮개율을 낮춘다 → 관련 없는 질문은 0건을 유지한다.
        - ``status``를 지정하지 않으면 ``stale`` 노트는 뺀다(``status="stale"``로 명시하면 조회).
        """
        conn = self.open()
        terms = core_terms(tokenize_query(query, strip_particles=False))
        if not terms:
            return []
        where, params = [], []
        if not include_inbox:
            where.append("d.dir_kind != 'inbox'")
        if scope:
            # 공유 범위(예: common)의 노트는 어느 범위를 지정해도 함께 찾는다
            allowed = [scope, *(x for x in self.shared_scopes if x != scope)]
            where.append("d.scope IN (" + ",".join("?" * len(allowed)) + ")")
            params.extend(allowed)
        for col, val in (("type", note_type), ("status", status)):
            if val:
                where.append(f"d.{col} = ?")
                params.append(val)
        if not note_type:
            where.append("d.type NOT IN ('handoff', 'rule_proposal')")  # 인계·규칙 제안은 지식이 아니다(type 지정 시만)
        if not status:
            where.append("d.status != 'stale'")
        flt = (" AND " + " AND ".join(where)) if where else ""
        total = conn.execute("SELECT COUNT(*) FROM docs d WHERE 1=1" + flt, params).fetchone()[0]
        if not total:
            return []

        # 검색어별 {doc_id: {chunk_id: (품질, 정확도)}}
        per_term = [self._match_term(conn, t, flt, params) for t in terms]
        idf = [math.log(1.0 + total / (1.0 + len(h))) for h in per_term]
        idf_sum = sum(idf) or 1.0
        # 매우 긴 노트는 아무 말에나 걸리므로 평균 길이를 넘는 만큼 완만하게 깎는다
        n_chunks = dict(conn.execute("SELECT doc_id, COUNT(*) FROM chunks GROUP BY doc_id"))
        avg_chunks = sum(n_chunks.values()) / max(1, len(n_chunks))
        ranked = []
        for doc_id in set().union(*per_term):
            cover = 0.0
            votes: Dict[int, List[float]] = {}
            for w, h in zip(idf, per_term):
                got = h.get(doc_id)
                if not got:
                    continue
                cover += w * max(x for _q, x in got.values())
                for cid, (q, x) in got.items():
                    v = votes.setdefault(cid, [0.0, 0.0, 0])
                    v[0] += w * x
                    v[1] += w * q
                    v[2] += x >= SPLIT_EXACTNESS
            cid = max(votes, key=lambda c: (votes[c][0] + 0.25 * votes[c][1], -c))
            # 노트 전체 덮개율과 가장 좋은 한 덩어리의 덮개율을 반씩 본다(긴 노트의 우연 일치 억제)
            cover = 0.5 * (cover + votes[cid][0]) / idf_sum
            cover /= 1.0 + 0.2 * math.log(max(1.0, n_chunks.get(doc_id, 1) / avg_chunks))
            together = max(v[2] for v in votes.values())
            full = any(v[2] == len(terms) for v in votes.values())  # 한 자리에서 모두 일치(0.9.x의 AND 검색과 같은 뜻)
            # 긴 문장은 덮개율이 낮아지므로, 한 자리에서 세 단어 이상 함께 맞고
            # 그중 하나라도 노트의 이름·설명·태그에 있으면 더 낮은 덮개율도 받는다
            on_topic = together >= 3 and any(q >= 0.7 for h in per_term for q, _x in h.get(doc_id, {}).values())
            if not full and cover < (MIN_COVERAGE_LONG if on_topic else MIN_COVERAGE):
                continue
            ranked.append((full, cover + 0.25 * votes[cid][1] / idf_sum, doc_id, cid))
        if not ranked:
            return []
        ranked.sort(key=lambda x: (not x[0], -x[1], x[2]))
        best = max(x[1] for x in ranked)
        ranked = [x for x in ranked if x[0] or x[1] >= best * RELATIVE_CUT]
        hits: List[Dict[str, Any]] = []
        for full, score, _doc, cid in ranked[: max(1, int(limit))]:
            r = conn.execute(
                "SELECT c.heading, c.line_start, c.body, d.name, d.rel_path, d.scope, d.type, d.status,"
                " d.description, d.provenance, d.dir_kind FROM chunks c JOIN docs d ON d.doc_id = c.doc_id"
                " WHERE c.chunk_id = ?", (cid,)).fetchone()
            hits.append({
                "name": r["name"], "rel_path": r["rel_path"], "scope": r["scope"], "type": r["type"],
                "status": r["status"], "description": r["description"], "heading": r["heading"],
                "line_start": r["line_start"], "provenance": r["provenance"], "dir_kind": r["dir_kind"],
                "snippet": build_snippet(r["body"], [v for t in terms for v, _x in term_variants(t)]), "score": round(score, 3),
                "match": "all" if full else "partial",
            })
        return hits

    @staticmethod
    def _match_variant(conn: sqlite3.Connection, v: str, flt: str, params: Sequence[Any]) -> Dict[int, Dict[int, float]]:
        """문자열 하나가 들어 있는 자리 → {doc_id: {chunk_id: 필드 가중 품질}}."""
        like = f"%{escape_like(v)}%"
        e = " LIKE ? ESCAPE '\\'"
        meta = f"(d.name{e} OR d.description{e} OR d.tags_json{e})"
        sql = (f"SELECT d.doc_id, c.chunk_id, {meta} AS m, c.heading{e} AS h, c.body{e} AS b"
               " FROM chunks c JOIN docs d ON d.doc_id = c.doc_id WHERE ")
        args: List[Any] = [like] * 5
        if len(v) >= 3:
            sql += "c.chunk_id IN (SELECT chunk_id FROM chunks_fts WHERE chunks_fts MATCH ?)"
            args.append(fts_phrase(v))
        else:
            sql += f"({meta} OR c.heading{e} OR c.body{e})"
            args.extend([like] * 5)
        out: Dict[int, Dict[int, float]] = {}
        for doc_id, cid, m, h, b in conn.execute(sql + flt, [*args, *params]):
            out.setdefault(doc_id, {})[cid] = (1.0 if m else 0.0) + (0.6 if h else 0.0) + (0.4 if b else 0.0)
        return out

    def _match_term(self, conn: sqlite3.Connection, term: str, flt: str,
                    params: Sequence[Any]) -> Dict[int, Dict[int, Tuple[float, float]]]:
        """검색어 하나 → {doc_id: {chunk_id: (품질, 정확도)}}. 원형이 드물 때만 복합어 분할·어간으로 넓힌다."""
        out: Dict[int, Dict[int, Tuple[float, float]]] = {}

        def add(hits: Dict[int, Dict[int, float]], exactness: float) -> None:
            for doc_id, by_chunk in hits.items():
                slot = out.setdefault(doc_id, {})
                for cid, q in by_chunk.items():
                    slot.setdefault(cid, (q * exactness, exactness))

        for i, (v, exactness) in enumerate(term_variants(term)):
            # '회로도'·'구성도'의 '도'는 조사가 아닐 수 있다 → 원형이 색인에 있으면 자르지 않는다
            if i and out and term.endswith("도"):
                continue
            add(self._match_variant(conn, v, flt, params), exactness)
        if len(out) >= WIDEN_BELOW or not RE_ALL_HANGUL.match(term):
            return out
        for left, right in compound_splits(term):
            a = self._match_variant(conn, left, flt, params)
            b = self._match_variant(conn, right, flt, params)
            both = {d: {c: min(a[d][c], b[d][c]) for c in a[d].keys() & b[d].keys()} for d in a.keys() & b.keys()}
            add({d: m for d, m in both.items() if m}, SPLIT_EXACTNESS)
        if not out:
            add(self._match_variant(conn, term[:-1], flt, params), 0.6)  # 끝 글자를 뗀 추측: '모두 일치'로 치지 않는다
        return out

    def read(self, name_or_path: str, max_chars: int = MAX_READ_CHARS) -> Dict[str, Any]:
        """노트 이름 또는 KNOWLEDGE 기준 상대경로로 원문을 읽는다."""
        conn = self.open()
        key = unicodedata.normalize("NFC", (name_or_path or "").strip())
        if not key:
            raise ValueError("name 또는 path가 필요합니다.")
        row = conn.execute("SELECT * FROM docs WHERE rel_path = ? OR name = ? ORDER BY dir_kind != 'memory' LIMIT 1",
                           (key.replace("\\", "/"), key)).fetchone()
        if row is None:
            raise ValueError("해당 노트를 찾지 못했습니다(먼저 reindex가 필요할 수 있습니다).")
        p = _paths.safe_join(self.kb_root, row["rel_path"])
        if p is None:
            raise ValueError("허용되지 않은 경로입니다.")
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            raise ValueError("노트 파일을 읽을 수 없습니다(이동·삭제되었을 수 있습니다).") from None
        truncated = len(text) > max_chars
        return {
            "name": row["name"], "rel_path": row["rel_path"], "scope": row["scope"], "type": row["type"],
            "status": row["status"], "provenance": row["provenance"], "text": text[:max_chars],
            "truncated": truncated,
        }

    def list_notes(self) -> List[Dict[str, Any]]:
        conn = self.open()
        out = []
        for r in conn.execute("SELECT * FROM docs ORDER BY rel_path"):
            first = conn.execute("SELECT body FROM chunks WHERE doc_id=? ORDER BY chunk_idx LIMIT 1",
                                 (r["doc_id"],)).fetchone()
            out.append({
                "name": r["name"], "rel_path": r["rel_path"], "dir_kind": r["dir_kind"], "scope": r["scope"],
                "type": r["type"], "status": r["status"], "description": r["description"],
                "tags": json.loads(r["tags_json"] or "[]"), "links": json.loads(r["links_json"] or "[]"),
                "canonical_ref": r["canonical_ref"],
                "updated": r["updated"], "created_at": r["created_at"], "provenance": r["provenance"],
                "source_device": r["source_device"], "excerpt": (first[0] if first else "")[:400],
            })
        return out

    def stats(self) -> Dict[str, Any]:
        conn = self.open()
        return {
            "docs": conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0],
            "chunks": conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
            "errors": [dict(r) for r in conn.execute("SELECT rel_path, reason FROM errors ORDER BY rel_path")],
            "fts_pending": self._meta("fts_pending"),
            "last_indexed_at": self._meta("last_indexed_at"),
        }
