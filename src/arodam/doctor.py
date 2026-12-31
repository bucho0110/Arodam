"""읽기 전용 진단 (Tier 5).

점검 항목: config_version · conflict_copies · unicode_nfc · sync_dir_pollution · hooks_health ·
index_integrity · manual_index_rev · streaming_hint · converted_orphans · suspicious_hidden_text

어떤 점검도 파일을 만들거나 고치지 않는다(SQLite는 ``mode=ro`` URI로만 연다).
파일 순회는 개수·시간 예산 안에서만 하며, 스트리밍(온라인 전용) 파일은 열지 않는다.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import __version__
from . import _paths
from . import config as _config

FILE_BUDGET = 5000
TIME_BUDGET_SEC = 5.0
HIDDEN_SCAN_BYTES = 262_144
POLLUTION_SUFFIXES = (".sqlite", ".sqlite-wal", ".sqlite-shm", ".db-wal", ".db-shm", ".lock", ".tmp", ".pyc")
POLLUTION_DIRS = frozenset({"__pycache__", ".venv", "node_modules"})

CHECK_NAMES = (
    "config_version", "conflict_copies", "unicode_nfc", "sync_dir_pollution", "hooks_health",
    "index_integrity", "manual_index_rev", "streaming_hint", "converted_orphans", "suspicious_hidden_text",
)


def _result(name: str, status: str, summary: str, **detail: Any) -> Dict[str, Any]:
    return {"name": name, "status": status, "summary": summary, "detail": detail}


def _scan_roots(cfg: Any) -> List[Path]:
    roots = [Path(cfg.kb_root)]
    for r in cfg.doc_roots:
        p = _paths.safe_join(cfg.cloud_root, r)
        if p is not None:
            roots.append(p)
    for item in getattr(cfg, "local_doc_roots", ()):
        lp = Path(item["path"])
        if lp.is_dir():
            roots.append(lp)
    return roots


def walk_budgeted(cfg: Any) -> Tuple[List[Tuple[Path, os.stat_result]], List[Path], bool]:
    """(파일, stat) 목록 · 오염 폴더 목록 · 예산 초과 여부. 심볼릭 링크는 따라가지 않는다."""
    files: List[Tuple[Path, os.stat_result]] = []
    bad_dirs: List[Path] = []
    t0 = time.monotonic()
    truncated = False
    seen = set()
    for root in _scan_roots(cfg):
        if not root.is_dir():
            continue
        for dp, dn, fns in os.walk(root, followlinks=False):
            keep = []
            for d in dn:
                if d in POLLUTION_DIRS:
                    bad_dirs.append(Path(dp) / d)
                elif not d.startswith(".") and d.lower() not in cfg.skip_dirs:
                    keep.append(d)
            dn[:] = sorted(keep)
            for fn in fns:
                p = Path(dp) / fn
                key = str(p)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    st = p.lstat()
                except OSError:
                    continue
                files.append((p, st))
                if len(files) >= FILE_BUDGET or time.monotonic() - t0 > TIME_BUDGET_SEC:
                    return files, bad_dirs, True
    return files, bad_dirs, truncated


def check_config_version(cfg: Any) -> Dict[str, Any]:
    if cfg.reader_error:
        return _result("config_version", "fail", cfg.reader_error)
    if cfg.read_only_reason:
        return _result("config_version", "warn", cfg.read_only_reason)
    if cfg.warnings:
        return _result("config_version", "warn", f"설정 경고 {len(cfg.warnings)}건", warnings=list(cfg.warnings))
    return _result("config_version", "ok", f"v{__version__} · 매니페스트 호환", min_reader=cfg.min_reader_version,
                   min_writer=cfg.min_writer_version)


def _sibling_map(files: Sequence[Tuple[Path, os.stat_result]]) -> Dict[Path, frozenset]:
    by_dir: Dict[Path, List[str]] = {}
    for p, _ in files:
        by_dir.setdefault(p.parent, []).append(p.name)
    return {d: _paths.normalize_sibling_names(names) for d, names in by_dir.items()}


def check_conflict_copies(files: Sequence[Tuple[Path, os.stat_result]], truncated: bool) -> Dict[str, Any]:
    sib_map = _sibling_map(files)
    hits = [
        str(p) for p, _ in files
        if _paths.is_conflict_copy(
            p.name,
            # _converted/ 안 파일명은 변환기가 공백·괄호를 모두 치환하므로 숫자 (N)은 원본 유무와 무관하게 충돌 사본이다
            siblings=None if "_converted" in p.parts else sib_map.get(p.parent),
            inbox_ulid_only=("_inbox" in p.parent.parts),
        )
    ]
    status = "warn" if hits else "ok"
    return _result("conflict_copies", status, f"충돌 사본 {len(hits)}건" + (" (예산 내 부분 점검)" if truncated else ""),
                   files=hits[:50])


def check_unicode_nfc(files: Sequence[Tuple[Path, os.stat_result]]) -> Dict[str, Any]:
    bad = [str(p) for p, _ in files if unicodedata.normalize("NFC", p.name) != p.name]
    return _result("unicode_nfc", "warn" if bad else "ok", f"NFC가 아닌 파일명 {len(bad)}건", files=bad[:50])


def check_sync_dir_pollution(cfg: Any, files: Sequence[Tuple[Path, os.stat_result]], bad_dirs: Sequence[Path]) -> Dict[str, Any]:
    # 클라우드 브레인 내부(동기화 폴더)만 오염 대상으로 본다(PC 전용 외부 GitHub 클론의 .venv/node_modules 오탐 방지)
    in_cloud = lambda p: _paths.is_under(p, cfg.cloud_root)
    polluted = [str(p) for p, _ in files if in_cloud(p) and p.name.lower().endswith(POLLUTION_SUFFIXES) and p.name != "_merged.log"]
    cloud_bad_dirs = [d for d in bad_dirs if in_cloud(d)]
    cache_reason = _paths.sync_dir_reason(cfg.cache_dir, (cfg.cloud_root,))
    status = "fail" if cache_reason else ("warn" if polluted or cloud_bad_dirs else "ok")
    summary = f"로컬 전용 파일 {len(polluted)}건 · 폴더 {len(cloud_bad_dirs)}건"
    if cache_reason:
        summary = f"로컬 캐시가 동기화 폴더 안에 있습니다({cache_reason})"
    return _result("sync_dir_pollution", status, summary, files=polluted[:50], dirs=[str(d) for d in cloud_bad_dirs[:50]])


def check_hooks_health(cfg: Any) -> Dict[str, Any]:
    """훅이 읽는 로컬 규칙 캐시와 connect 등록 훅 실행파일의 상태(읽기 전용 비교)."""
    problems: List[str] = []
    detail: Dict[str, Any] = {}
    src = Path(cfg.kb_root) / "routing_rules.json"
    cache = Path(cfg.rules_cache_path)
    from . import router

    if src.is_file():
        try:
            router.validate_rules(json.loads(src.read_text(encoding="utf-8-sig")))
            detail["source"] = "valid"
        except (OSError, ValueError) as exc:
            problems.append(f"원본 규칙 검증 실패({type(exc).__name__})")
    else:
        detail["source"] = "missing"
    if cache.is_file():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            router.validate_rules(data.get("rules"))
            detail["cache_synced_at"] = data.get("synced_at")
            if src.is_file() and data.get("source_mtime_ns") != src.stat().st_mtime_ns:
                problems.append("규칙 캐시가 원본보다 오래되었습니다(다음 세션 시작 때 갱신)")
        except (OSError, ValueError, AttributeError):
            problems.append("규칙 캐시 손상")
    else:
        problems.append("규칙 캐시 없음(세션 시작 훅이 아직 실행되지 않음)")
    if _paths.sync_dir_reason(cache, (cfg.cloud_root,)):
        problems.append("규칙 캐시가 동기화 폴더 안에 있습니다")
    # connect_state.json에 기록된 훅 실행파일 경로 단절 점검(uv/Python 업그레이드 후 깨짐 감지)
    cstate = Path(cfg.home) / "connect_state.json"
    if cstate.is_file():
        try:
            st = json.loads(cstate.read_text(encoding="utf-8"))
            if isinstance(st, dict):
                hook_exe = str(st.get("hook_exe") or "").strip()
                if hook_exe:
                    detail["hook_exe"] = hook_exe
                    if not Path(hook_exe).is_file():
                        problems.append(f"등록된 훅 실행파일 없음({hook_exe}) — arodam connect 재실행 필요")
                stale_clients: List[str] = []
                for cname in ("claude", "claude-desktop", "antigravity", "codex"):
                    cinfo = st.get(cname)
                    if isinstance(cinfo, dict):
                        cver = str(cinfo.get("connected_version") or st.get("connected_version") or "").strip()
                        if cver != __version__:
                            stale_clients.append(f"{cname}({cver or '구버전'})")
                if stale_clients:
                    detail["stale_clients"] = stale_clients
                    problems.append(
                        f"업데이트 후 AI 연동 갱신 권장({', '.join(stale_clients)} → v{__version__}: "
                        f"런처 [AI에 연결] 또는 arodam connect all)"
                    )
        except (OSError, ValueError):
            problems.append("connect_state.json 읽기 실패")
    status = "warn" if problems else "ok"
    return _result("hooks_health", status, "; ".join(problems) or "규칙 캐시 정상", **detail)


def _quick_check_ro(db: Path) -> str:
    if not db.is_file():
        return "missing"
    try:
        conn = sqlite3.connect("file:" + db.resolve().as_posix() + "?mode=ro", uri=True, timeout=1.0)
    except sqlite3.Error as exc:
        return f"open_error:{type(exc).__name__}"
    try:
        r = conn.execute("PRAGMA quick_check").fetchone()
        pending = conn.execute("SELECT value FROM meta WHERE key='fts_pending'").fetchone()
        if r and r[0] == "ok":
            return "fts_pending" if pending and pending[0] == "1" else "ok"
        return "corrupt"
    except sqlite3.Error as exc:
        return f"error:{type(exc).__name__}"
    finally:
        conn.close()


def check_index_integrity(cfg: Any) -> Dict[str, Any]:
    res = {"kb": _quick_check_ro(Path(cfg.db_path)), "manuals": _quick_check_ro(Path(cfg.manual_db_path))}
    if any(v.startswith(("corrupt", "error", "open_error")) for v in res.values()):
        status = "fail"
    elif any(v in ("missing", "fts_pending") for v in res.values()):
        status = "warn"
    else:
        status = "ok"
    return _result("index_integrity", status, " · ".join(f"{k}={v}" for k, v in res.items()), **res)


def check_manual_index_rev(cfg: Any) -> Dict[str, Any]:
    """문서 색인이 옛 분류·분할 방식으로 만들어졌거나 구버전이 덮어썼는지(읽기 전용)."""
    from .manuals import ManualIndex, rev_is_current, rev_is_newer
    from .plugins import plugin_for_config

    db = Path(cfg.manual_db_path)
    if not db.is_file():
        return _result("manual_index_rev", "ok", "문서 색인 없음")
    try:
        conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=2.0)
        try:
            rows = dict(conn.execute(
                "SELECT key, value FROM meta WHERE key IN ('index_rev', 'index_rev_at', 'last_indexed_at', 'domain_plugin')"
            ).fetchall())
        finally:
            conn.close()
        plugin = plugin_for_config(cfg)
        want = ManualIndex.from_config(cfg, plugin)._index_rev()
    except Exception as exc:  # noqa: BLE001
        return _result("manual_index_rev", "warn", f"확인 실패: {type(exc).__name__}")
    if rows.get("last_indexed_at") is None:
        return _result("manual_index_rev", "ok", "문서 색인 비어 있음")
    if rev_is_current(rows, want):
        return _result("manual_index_rev", "ok", f"현재 방식({want})")
    if (rows.get("domain_plugin") or plugin.name) == plugin.name and rev_is_newer(rows, want):
        return _result(
            "manual_index_rev", "warn",
            "더 새 버전에서 만든 문서 색인입니다. 이 PC의 아로담을 업데이트하거나 AI 앱을 재시작하세요",
            have=rows.get("index_rev"), want=want,
        )
    if rows.get("index_rev") == want and rows.get("index_rev_at") != rows.get("last_indexed_at"):
        return _result(
            "manual_index_rev", "warn",
            "구버전이 문서 색인을 덮어쓴 흔적이 있습니다. `arodam reindex --full`을 한 번 실행하세요",
            have=rows.get("index_rev"), want=want,
            index_rev_at=rows.get("index_rev_at"), last_indexed_at=rows.get("last_indexed_at"),
        )
    return _result("manual_index_rev", "warn", "옛 방식의 문서 색인입니다. `arodam reindex --full`을 한 번 실행하세요",
                   have=rows.get("index_rev"), want=want)


def check_streaming_hint(files: Sequence[Tuple[Path, os.stat_result]]) -> Dict[str, Any]:
    online = [str(p) for p, st in files if _paths.is_online_only(st)]
    if online:
        return _result("streaming_hint", "warn", f"오프라인 사용 가능 설정 필요 {len(online)}건(온라인 전용 파일)",
                       files=online[:50])
    return _result("streaming_hint", "ok", "온라인 전용 파일 없음(또는 해당 OS 속성 미지원)")


def check_converted_orphans(cfg: Any, files: Sequence[Tuple[Path, os.stat_result]]) -> Dict[str, Any]:
    """로컬 변환 캐시 · 클라우드 _converted/의 충돌 사본과 원본 없는 변환본을 보고한다."""
    from . import converter

    orphans: List[str] = []
    suspicious: List[str] = []
    skipped_unavail = 0
    ws_ok, unavail = converter.unavailable_doc_roots(cfg)
    conflicts = [
        str(p) for p, _ in files
        if "_converted" in p.parts and _paths.is_conflict_copy(p.name)
    ]
    conv = Path(cfg.converted_dir)
    if conv.is_dir():
        for p in sorted(conv.rglob("*.md"))[:FILE_BUDGET]:
            src_rel = None
            try:
                with open(p, "r", encoding="utf-8", errors="replace") as fp:
                    for ln in fp.read(4096).split("\n")[:40]:
                        if ln.startswith("source_rel:"):
                            src_rel = ln.split(":", 1)[1].strip().strip('"')
                        elif ln.strip() == "suspicious_hidden_text: true":
                            suspicious.append(p.name)
            except OSError:
                continue
            if converter.source_rel_unavailable(src_rel, ws_ok, unavail):
                skipped_unavail += 1
                continue
            src = (cfg.resolve_doc_rel(src_rel) if hasattr(cfg, "resolve_doc_rel") else _paths.safe_join(cfg.cloud_root, src_rel)) if src_rel else None
            if src is None or not src.exists():
                orphans.append(str(p))
    pending_conv = 0
    if getattr(cfg, "has_doc_roots", False):
        try:
            pending_conv = converter.pending_count(cfg)
        except Exception:  # noqa: BLE001 — 읽기 전용 진단이므로 예외 시 0으로 폴백
            pending_conv = 0
    status = "warn" if orphans or conflicts else "ok"
    summary = f"원본 없는 변환본 {len(orphans)}건 · _converted 충돌 사본 {len(conflicts)}건"
    if skipped_unavail:
        summary += f" · 미연결 루트 {skipped_unavail}건 점검 보류"
    if suspicious:
        summary += f" · 숨김 텍스트 의심 변환본 {len(suspicious)}건"
        status = "warn"
    if pending_conv > 0:
        summary += f" · 변환·갱신 대기 {pending_conv}건(런처 [문서 반영] 또는 arodam convert)"
        status = "warn"
    detail: Dict[str, Any] = {
        "orphans": orphans[:50],
        "conflicts": conflicts[:50],
        "suspicious_converted": suspicious[:50],
        "pending_convert": pending_conv,
    }
    if skipped_unavail:
        detail["skipped_unavailable"] = skipped_unavail
    return _result("converted_orphans", status, summary, **detail)


def check_suspicious_hidden_text(files: Sequence[Tuple[Path, os.stat_result]]) -> Dict[str, Any]:
    from .store import RE_HIDDEN_CHARS

    hits = []
    for p, st in files:
        if p.suffix.lower() not in (".md", ".txt") or _paths.is_online_only(st):
            continue
        try:
            with open(p, "rb") as fp:
                text = fp.read(HIDDEN_SCAN_BYTES).decode("utf-8", "replace")
        except OSError:
            continue
        if RE_HIDDEN_CHARS.search(text):
            hits.append(str(p))
    return _result("suspicious_hidden_text", "warn" if hits else "ok",
                   f"숨김 문자(제로폭·BiDi·Unicode Tags) 의심 {len(hits)}건 — 참고용 경고(모든 기법 탐지 보장 안 함)", files=hits[:50])


def run_doctor(cfg: Any) -> Dict[str, Any]:
    files, bad_dirs, truncated = walk_budgeted(cfg)
    checks = [
        check_config_version(cfg),
        check_conflict_copies(files, truncated),
        check_unicode_nfc(files),
        check_sync_dir_pollution(cfg, files, bad_dirs),
        check_hooks_health(cfg),
        check_index_integrity(cfg),
        check_manual_index_rev(cfg),
        check_streaming_hint(files),
        check_converted_orphans(cfg, files),
        check_suspicious_hidden_text(files),
    ]
    worst = "ok"
    for c in checks:
        if c["status"] == "fail":
            worst = "fail"
        elif c["status"] == "warn" and worst == "ok":
            worst = "warn"
    return {"version": __version__, "status": worst, "scanned_files": len(files), "truncated": truncated, "checks": checks}


def format_text(rep: Dict[str, Any], lang: Optional[str] = None) -> str:
    from . import i18n

    mark = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}
    trunc = i18n.t("doctor_trunc", lang) if rep["truncated"] else ""
    lines = [i18n.t("doctor_header", lang, ver=rep["version"], status=rep["status"].upper(),
                    n=rep["scanned_files"], trunc=trunc)]
    for c in rep["checks"]:
        lines.append(f"[{mark[c['status']]}] {c['name']}: {c['summary']}")
    return "\n".join(lines)
