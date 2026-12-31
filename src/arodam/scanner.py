"""비하이드레이션 예산형 구조 스캔 ``arodam scan`` (Tier 5 · 표준 라이브러리 전용).

- 오직 ``stat`` 메타데이터만 쓴다(원본 파일 열기 0회 — 줄 수도 세지 않는다).
- Windows 온라인 전용(스트리밍) 파일은 열지 않고 "오프라인 사용 가능 설정 필요 N건"으로 따로 센다.
- 기본 출력 예산 약 3k 토큰(문자 12,000자) · 200줄 상한, 깊이 2 폴더 집계, ``--path`` 드릴다운,
  ``--cursor`` 페이지네이션, 예산을 넘기면 ``truncated: true``.
- 심볼릭 링크·정션을 따라가지 않고, 이미 방문한 폴더(장치·inode)는 다시 들어가지 않는다.
- ``.git`` · ``node_modules`` · ``.obsidian`` · ``.trash`` · ``_converted`` 등은 자동 제외.
- 키워드 후보는 파일명과 이미 로컬에 색인된 헤딩(로컬 SQLite 읽기 전용)에서만 뽑는다.
"""

from __future__ import annotations

import os
import re
import sqlite3
import stat as _stat
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import _paths

DEFAULT_MAX_LINES = 200
DEFAULT_MAX_CHARS = 12_000  # 약 3k 토큰
AGG_DEPTH = 2
MAX_ENTRIES = 200_000
AUTO_EXCLUDE = frozenset({
    ".git", "node_modules", ".obsidian", ".trash", "_converted", "__pycache__", ".venv", "$recycle.bin",
})
BINARY_DOC_EXTS = (".docx", ".hwpx", ".xlsx", ".pdf", ".hwp")
NOTE_EXTS = (".md", ".txt")
RE_WORD = re.compile(r"[가-힣]{2,}|[A-Za-z][A-Za-z0-9]{2,}")
STOP_WORDS = frozenset({
    "the", "and", "for", "with", "from", "copy", "final", "draft", "new", "old", "readme", "index", "file",
    "docx", "xlsx", "hwpx", "pdf", "hwp", "md", "txt", "사본", "최종", "수정", "복사본",
})


def _is_link_or_junction(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        # 정션만 막는다. 클라우드 placeholder도 reparse point라서 속성 비트(0x400)로 거르면 안 된다.
        is_j = getattr(entry, "is_junction", None)  # Python 3.12+
        if is_j is not None:
            return bool(is_j())
        # Python 3.11 Windows: MOUNT_POINT(0xA0000003) · SYMLINK(0xA000000C) reparse tag만 정션/링크로 차단
        if os.name == "nt":
            tag = getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0)
            return tag in (0xA0000003, 0xA000000C)
        return False
    except OSError:
        return True


def _resolve_target(cfg: Any, path: Optional[str]) -> List[Tuple[str, Path, bool]]:
    """(표시 라벨, 절대경로, is_local) 목록. 지정이 없으면 KNOWLEDGE + doc_roots + local_doc_roots."""
    if path:
        raw = path.strip()
        if raw.replace("\\", "/").startswith("@local/") and hasattr(cfg, "resolve_doc_rel"):
            p = cfg.resolve_doc_rel(raw)
            if p is None or not p.is_dir():
                raise ValueError(f"폴더가 아닙니다: {raw}")
            return [(raw.replace("\\", "/").rstrip("/"), p, True)]
        p = Path(raw).expanduser()
        if not p.is_absolute():
            j = _paths.safe_join(cfg.cloud_root, raw)
            if j is None:
                raise ValueError("허용되지 않은 경로입니다(.. 또는 잘못된 상대경로).")
            p = j
        if not p.is_dir():
            raise ValueError(f"폴더가 아닙니다: {raw}")
        return [(raw.replace("\\", "/"), p, False)]
    out: List[Tuple[str, Path, bool]] = [(cfg.knowledge_rel, Path(cfg.kb_root), False)]
    for r in cfg.doc_roots:
        j = _paths.safe_join(cfg.cloud_root, r)
        if j is not None and j.is_dir():
            out.append((r, j, False))
    for item in getattr(cfg, "local_doc_roots", ()):
        lp = Path(item["path"])
        if lp.is_dir():
            out.append((f"@local/{item['alias']}", lp, True))
    return out


class _Agg:
    __slots__ = ("files", "bytes", "exts", "online", "binaries", "unconverted", "notes", "dirs", "newest")

    def __init__(self) -> None:
        self.files = 0
        self.bytes = 0
        self.exts: Counter = Counter()
        self.online = 0
        self.binaries = 0
        self.unconverted = 0
        self.notes = 0
        self.dirs = 0
        self.newest = 0.0


def walk_stat(
    label: str,
    base: Path,
    *,
    cloud_root: Path,
    converted_names: Optional[set] = None,
    skip_dirs: Iterable[str] = (),
    rel_prefix: Optional[str] = None,
) -> Tuple[Dict[str, _Agg], Dict[str, Any], Counter]:
    """stat만으로 폴더를 집계한다. (깊이 2 집계, 전체 합계, 파일명 키워드 카운터)."""
    from .converter import converted_name  # 이름 계산만 쓴다(변환기 실행 없음)

    excl = AUTO_EXCLUDE | {s.lower() for s in skip_dirs}
    aggs: Dict[str, _Agg] = {}
    totals = {"files": 0, "bytes": 0, "dirs": 0, "online_only": 0, "binaries": 0, "unconverted": 0,
              "notes": 0, "skipped_links": 0, "loops_blocked": 0, "excluded_dirs": 0, "entry_budget_hit": False}
    words: Counter = Counter()
    visited: set = set()
    stack: List[Tuple[Path, Tuple[str, ...]]] = [(base, ())]
    n_entries = 0
    while stack:
        cur, parts = stack.pop()
        try:
            dst = os.stat(cur)  # 폴더 stat은 하이드레이션을 일으키지 않는다
            key = (dst.st_dev, dst.st_ino)
            if dst.st_ino and key in visited:
                totals["loops_blocked"] += 1
                continue
            visited.add(key)
        except OSError:
            continue
        group = "/".join(parts[:AGG_DEPTH]) or "."
        agg = aggs.setdefault(group, _Agg())
        try:
            it = list(os.scandir(cur))
        except OSError:
            continue
        for e in sorted(it, key=lambda x: x.name):
            n_entries += 1
            if n_entries > MAX_ENTRIES:
                totals["entry_budget_hit"] = True
                stack.clear()
                break
            name = unicodedata.normalize("NFC", e.name)
            try:
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if e.is_symlink() or (is_dir and _is_link_or_junction(e)):
                totals["skipped_links"] += 1
                continue
            if is_dir:
                if name.lower() in excl or name.startswith("."):
                    totals["excluded_dirs"] += 1
                    continue
                agg.dirs += 1
                totals["dirs"] += 1
                stack.append((Path(e.path), parts + (name,)))
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if not _stat.S_ISREG(st.st_mode):
                continue
            ext = Path(name).suffix.lower() or "(none)"
            agg.files += 1
            agg.bytes += st.st_size
            agg.exts[ext] += 1
            agg.newest = max(agg.newest, st.st_mtime)
            totals["files"] += 1
            totals["bytes"] += st.st_size
            if _paths.is_online_only(st):
                agg.online += 1
                totals["online_only"] += 1
            if ext in NOTE_EXTS:
                agg.notes += 1
                totals["notes"] += 1
            if ext in BINARY_DOC_EXTS and not name.startswith("~$"):
                agg.binaries += 1
                totals["binaries"] += 1
                if converted_names is not None:
                    try:
                        if rel_prefix:
                            sub = Path(e.path).relative_to(base).as_posix()
                            rel = f"{rel_prefix.rstrip('/')}/{sub}"
                        else:
                            rel = Path(e.path).relative_to(cloud_root).as_posix()
                    except ValueError:
                        rel = None
                    if rel is None or converted_name(unicodedata.normalize("NFC", rel)) not in converted_names:
                        agg.unconverted += 1
                        totals["unconverted"] += 1
            for w in RE_WORD.findall(Path(name).stem):
                lw = w.lower()
                if lw not in STOP_WORDS:
                    words[lw] += 1
    return aggs, totals, words


def _heading_keywords(manual_db: Path, kb_db: Path, limit: int = 15) -> List[str]:
    """이미 로컬 색인된 헤딩에서만 키워드를 뽑는다(원본 본문 미열람)."""
    c: Counter = Counter()
    for db, sql in ((manual_db, "SELECT heading FROM chunks WHERE heading != '' LIMIT 5000"),
                    (kb_db, "SELECT heading FROM chunks WHERE heading != '' LIMIT 5000")):
        if not Path(db).is_file():
            continue
        try:
            conn = sqlite3.connect("file:" + Path(db).resolve().as_posix() + "?mode=ro", uri=True, timeout=0.5)
        except sqlite3.Error:
            continue
        try:
            for (h,) in conn.execute(sql):
                for w in RE_WORD.findall(str(h)):
                    if w.lower() not in STOP_WORDS:
                        c[w.lower()] += 1
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    return [w for w, _ in c.most_common(limit)]


def orphan_summary(kb_db: Path, sample: int = 8) -> Dict[str, Any]:
    """로컬 노트 색인에서 링크가 없고 아무도 가리키지 않는 고립 노트 수(읽기 전용)."""
    p = Path(kb_db)
    if not p.is_file():
        return {"available": False}
    try:
        conn = sqlite3.connect("file:" + p.resolve().as_posix() + "?mode=ro", uri=True, timeout=0.5)
    except sqlite3.Error:
        return {"available": False}
    try:
        import json

        rows = conn.execute("SELECT name, rel_path, links_json FROM docs WHERE dir_kind != 'template'").fetchall()
    except sqlite3.Error:
        return {"available": False}
    finally:
        conn.close()
    targets = set()
    linked = set()
    for name, rel, links in rows:
        try:
            ls = json.loads(links or "[]")
        except ValueError:
            ls = []
        if ls:
            linked.add(rel)
        for t in ls:
            targets.add(str(t).split("/")[-1].lower())
    orphans = [rel for name, rel, links in rows
               if rel not in linked and str(name).lower() not in targets and Path(rel).stem.lower() not in targets]
    return {"available": True, "notes": len(rows), "orphans": len(orphans), "sample": orphans[:sample]}


def _fmt_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024.0
    return f"{n}B"


def scan(
    cfg: Any,
    *,
    path: Optional[str] = None,
    cursor: Optional[int] = None,
    max_lines: int = DEFAULT_MAX_LINES,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> Dict[str, Any]:
    """구조 요약 보고서(JSON 직렬화 가능). 원본 파일은 열지 않는다."""
    max_lines = max(10, min(int(max_lines or DEFAULT_MAX_LINES), 2000))
    start = max(0, int(cursor or 0))
    conv_dir = Path(cfg.converted_dir)
    converted = set()
    if conv_dir.is_dir():
        converted = {p.name for p in conv_dir.glob("*.md")}
    rows: List[Dict[str, Any]] = []
    grand: Dict[str, Any] = {}
    words: Counter = Counter()
    for label, base, is_local in _resolve_target(cfg, path):
        aggs, totals, w = walk_stat(
            label, base, cloud_root=Path(cfg.cloud_root), converted_names=converted,
            skip_dirs=cfg.skip_dirs, rel_prefix=(label if is_local else None),
        )
        words.update(w)
        for k, v in totals.items():
            if isinstance(v, bool):
                grand[k] = grand.get(k, False) or v
            else:
                grand[k] = grand.get(k, 0) + v
        for grp in sorted(aggs):
            a = aggs[grp]
            if not a.files and not a.dirs:
                continue
            rows.append({
                "root": label, "dir": grp, "files": a.files, "subdirs": a.dirs, "bytes": a.bytes,
                "notes": a.notes, "binaries": a.binaries, "unconverted": a.unconverted, "online_only": a.online,
                "top_exts": dict(a.exts.most_common(4)),
                "newest": _paths.utc_now_iso(a.newest) if a.newest else None,
            })
    page: List[Dict[str, Any]] = []
    used = 0
    i = start
    while i < len(rows) and len(page) < max_lines:
        cost = len(str(rows[i])) + 2
        if page and used + cost > max_chars:
            break
        page.append(rows[i])
        used += cost
        i += 1
    truncated = i < len(rows)
    report: Dict[str, Any] = {
        "target": path or "(knowledge + doc_roots)",
        "opened_files": 0,
        "totals": grand,
        "rows": page,
        "row_count": len(rows),
        "cursor": start,
        "next_cursor": i if truncated else None,
        "truncated": truncated,
        "keywords_filenames": [x for x, _ in words.most_common(15)],
        "keywords_headings": _heading_keywords(Path(cfg.manual_db_path), Path(cfg.db_path)),
        "orphans": orphan_summary(Path(cfg.db_path)),
    }
    if grand.get("online_only"):
        report["streaming_notice"] = f"오프라인 사용 가능 설정 필요 {grand['online_only']}건(온라인 전용 파일 — 열지 않음)"
    if grand.get("unconverted"):
        report["convert_hint"] = f"미변환 문서 {grand['unconverted']}건 — arodam convert로 로컬 변환할 수 있습니다."
    return report


def format_text(rep: Dict[str, Any]) -> str:
    t = rep["totals"]
    lines = [
        f"arodam scan — {rep['target']}",
        f"파일 {t.get('files', 0)}개 · 폴더 {t.get('dirs', 0)}개 · {_fmt_bytes(int(t.get('bytes', 0)))} · "
        f"노트 {t.get('notes', 0)} · 문서(바이너리) {t.get('binaries', 0)} · 미변환 {t.get('unconverted', 0)} · "
        f"온라인 전용 {t.get('online_only', 0)} · 열어 본 파일 {rep['opened_files']}",
    ]
    for r in rep["rows"]:
        exts = ",".join(f"{k}:{v}" for k, v in r["top_exts"].items())
        extra = []
        if r["unconverted"]:
            extra.append(f"미변환 {r['unconverted']}")
        if r["online_only"]:
            extra.append(f"온라인전용 {r['online_only']}")
        lines.append(f"- {r['root']}/{r['dir']}: 파일 {r['files']} · 하위폴더 {r['subdirs']} · {_fmt_bytes(r['bytes'])}"
                     f" [{exts}]" + (" · " + " · ".join(extra) if extra else ""))
    if rep["keywords_filenames"]:
        lines.append("키워드(파일명): " + ", ".join(rep["keywords_filenames"]))
    if rep["keywords_headings"]:
        lines.append("키워드(색인 헤딩): " + ", ".join(rep["keywords_headings"]))
    o = rep.get("orphans") or {}
    if o.get("available"):
        lines.append(f"고립 노트 {o['orphans']}/{o['notes']}" + (f" (예: {', '.join(o['sample'][:3])})" if o["sample"] else ""))
    for k in ("streaming_notice", "convert_hint"):
        if rep.get(k):
            lines.append(rep[k])
    if rep["truncated"]:
        lines.append(f"(truncated: 다음 페이지는 --cursor {rep['next_cursor']})")
    return "\n".join(lines)
