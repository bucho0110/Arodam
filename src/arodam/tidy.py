"""아로담 정돈(tidy · 인박스→정본 병합·점검) 도우미 (Tier 5).

- preflight: 미병합 _inbox 현황(유형 · 인계 · 만료 인계 · external_doc 출처) 요약
- record: ``KNOWLEDGE/_merged.log``에 처리 결과 1줄 추가(append-only · merged|dup|rejected|expired|kept|approved)
- health: 정본 노트 건강검진(필수 필드 · 중복 이름 · 깨진 위키링크 · 정본 handoff · 숨김 문자 · 출처 검토 대기)
- review: ``provenance: external_doc`` 노트 목록. 출처 표시 해제는 ``--approve``로 사용자 승인 기록만 남긴다.
- 병합용 frontmatter 생성 시 ``provenance``를 보존한다.
- ``KNOWLEDGE/README.md``는 색인·정리 대상에서 제외한다.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import _paths
from .store import EXCLUDED_TOP_FILES, REQUIRED_FIELDS, WHITELIST_DIRS, extract_wikilinks, has_hidden_chars, parse_note
from .writer import merged_filenames

RECORD_RESULTS = ("merged", "dup", "rejected", "expired", "kept", "approved")
HANDOFF_EXPIRE_SEC = 7 * 86400
MAX_NOTE_BYTES = 1_048_576
# 병합 시 정본 frontmatter로 옮기는 키(순서 고정) — provenance는 반드시 보존
MERGE_KEYS = ("name", "description", "scope", "type", "status", "tags", "canonical_ref", "provenance", "updated")


def _iter_notes(kb_root: Path, dirs: Sequence[str]) -> List[Path]:
    out = []
    for sub in dirs:
        base = kb_root / sub
        if not base.is_dir():
            continue
        for dp, dn, fns in os.walk(base):
            dn[:] = sorted(d for d in dn if not d.startswith("."))
            for fn in sorted(fns):
                if fn.lower().endswith(".md") and not fn.startswith("."):
                    p = Path(dp) / fn
                    if p.relative_to(kb_root).as_posix().lower() not in EXCLUDED_TOP_FILES:
                        out.append(p)
    return out


def _read_note(p: Path) -> Optional[Dict[str, Any]]:
    try:
        if p.stat().st_size > MAX_NOTE_BYTES:
            return None
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    fm, body, _ln, errors = parse_note(text)
    return {"fm": fm, "body": body, "errors": errors, "hidden": has_hidden_chars(text)}


def preflight(cfg: Any, now: Optional[float] = None) -> Dict[str, Any]:
    kb = Path(cfg.kb_root)
    now_v = time.time() if now is None else now
    merged = merged_filenames(kb / "_merged.log")
    items: List[Dict[str, Any]] = []
    for p in _iter_notes(kb, ("_inbox",)):
        if p.name.lower() in merged:
            continue
        info = _paths.parse_inbox_filename(p.name)
        note = _read_note(p) or {"fm": {}, "errors": ["읽기 실패"], "hidden": False}
        fm = note["fm"]
        ep = _paths.ulid_epoch(info["ulid"]) if info else None
        is_handoff = fm.get("type") == "handoff" or bool(info and info["topic"].startswith(_paths.HANDOFF_TOPIC_PREFIX))
        items.append({
            "filename": p.name,
            "type": fm.get("type"),
            "scope": fm.get("scope"),
            "provenance": fm.get("provenance") or "agent",
            "device": info["device"] if info else None,
            "handoff": is_handoff,
            "expired": bool(is_handoff and ep is not None and now_v - ep > HANDOFF_EXPIRE_SEC),
            "suspicious_hidden_text": note["hidden"],
            "valid_name": info is not None,
        })
    by_type: Dict[str, int] = {}
    for it in items:
        by_type[str(it["type"])] = by_type.get(str(it["type"]), 0) + 1
    return {
        "pending": len(items),
        "by_type": by_type,
        "handoffs": sum(1 for i in items if i["handoff"]),
        "expired_handoffs": [i["filename"] for i in items if i["expired"]],
        "external_doc": [i["filename"] for i in items if i["provenance"] == "external_doc"],
        "suspicious_hidden_text": [i["filename"] for i in items if i["suspicious_hidden_text"]],
        "items": items,
    }


def record(cfg: Any, filename: str, result: str, target: str = "-", note: str = "") -> Dict[str, Any]:
    """_merged.log에 처리 결과를 1줄 추가한다(기존 줄은 절대 고치지 않는다)."""
    if not cfg.write_allowed:
        raise ValueError(f"읽기 전용 모드입니다: {cfg.read_only_reason}")
    if result not in RECORD_RESULTS:
        raise ValueError("result는 " + "|".join(RECORD_RESULTS) + " 중 하나여야 합니다.")
    fn = unicodedata.normalize("NFC", (filename or "").strip())
    if not fn or "/" in fn or "\\" in fn or "\t" in fn:
        raise ValueError("filename은 _inbox 파일 이름이어야 합니다.")
    kb = Path(cfg.kb_root)
    src = kb / "_inbox" / fn
    if not src.is_file() and result == "approved":
        # 출처 승인은 정본 노트에도 기록할 수 있다(파일 자체는 고치지 않음)
        src = next((p for p in _iter_notes(kb, [d for d, _k in WHITELIST_DIRS]) if p.name == fn), src)
    if not src.is_file():
        raise ValueError("해당 노트 파일이 없습니다.")
    prov = "agent"
    n = _read_note(src)
    if n:
        prov = str(n["fm"].get("provenance") or "agent")
    clean = lambda s: re.sub(r"[\t\r\n]+", " ", str(s or ""))[:200]  # noqa: E731
    line = "\t".join([_paths.utc_now_iso(), fn, result, clean(target) or "-", f"provenance={prov}", clean(note)]) + "\n"
    log = kb / "_merged.log"
    with open(log, "a", encoding="utf-8", newline="\n") as fp:
        fp.write(line)
        fp.flush()
        os.fsync(fp.fileno())
    return {"logged": True, "filename": fn, "result": result, "provenance": prov}


def build_merge_frontmatter(fm: Mapping[str, Any], *, updated: Optional[str] = None) -> str:
    """_inbox 노트를 정본으로 옮길 때 쓸 frontmatter. provenance 등 출처 정보를 잃지 않는다."""
    lines = ["---"]
    for k in MERGE_KEYS:
        if k == "updated":
            v: Any = updated or fm.get("updated") or _paths.utc_now_iso()[:10]
        else:
            v = fm.get(k)
        if v in (None, "", []):
            continue
        if k == "type" and v == "handoff":
            raise ValueError("handoff 카드는 정본으로 병합하지 않습니다(expired로 기록).")
        if isinstance(v, list):
            lines.append(f"{k}: [{', '.join(str(x) for x in v)}]")
        elif k == "description" or k == "canonical_ref":
            import json

            lines.append(f"{k}: {json.dumps(str(v), ensure_ascii=False)}")
        else:
            lines.append(f"{k}: {v}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def health(cfg: Any) -> Dict[str, Any]:
    kb = Path(cfg.kb_root)
    canon_dirs = [d for d, kind in WHITELIST_DIRS if kind != "inbox"]
    notes = _iter_notes(kb, canon_dirs)
    names: Dict[str, List[str]] = {}
    issues: List[Dict[str, str]] = []
    link_targets: List[tuple] = []
    stems = set()
    for p in notes:
        rel = p.relative_to(kb).as_posix()
        stems.add(unicodedata.normalize("NFC", p.stem).lower())
        n = _read_note(p)
        if n is None:
            issues.append({"rel_path": rel, "issue": "read_failed"})
            continue
        fm = n["fm"]
        miss = [f for f in REQUIRED_FIELDS if not fm.get(f)]
        if miss:
            issues.append({"rel_path": rel, "issue": "missing_fields:" + ",".join(miss)})
        if fm.get("scope") and fm.get("scope") not in cfg.valid_scopes:
            issues.append({"rel_path": rel, "issue": "unknown_scope"})
        if fm.get("type") == "handoff":
            issues.append({"rel_path": rel, "issue": "canonical_handoff"})
        if n["hidden"]:
            issues.append({"rel_path": rel, "issue": "suspicious_hidden_text"})
        if fm.get("provenance") == "external_doc":
            issues.append({"rel_path": rel, "issue": "provenance_external_doc"})
        if fm.get("name"):
            names.setdefault(str(fm["name"]), []).append(rel)
            stems.add(str(fm["name"]).lower())
        for t in extract_wikilinks(n["body"]):
            link_targets.append((rel, t))
    for nm, rels in names.items():
        if len(rels) > 1:
            issues.append({"rel_path": ", ".join(rels), "issue": "duplicate_name"})
    for rel, t in link_targets:
        key = unicodedata.normalize("NFC", t.split("/")[-1]).lower()
        if key.endswith(".md"):
            key = key[:-3]
        if key not in stems:
            issues.append({"rel_path": rel, "issue": "broken_wikilink"})
    return {"notes": len(notes), "issues": issues, "ok": not issues}


def review(cfg: Any) -> Dict[str, Any]:
    kb = Path(cfg.kb_root)
    approved = set()
    try:
        with open(kb / "_merged.log", "r", encoding="utf-8", errors="replace") as fp:
            for ln in fp:
                parts = ln.rstrip("\n").split("\t")
                if len(parts) >= 3 and parts[2] == "approved":
                    approved.add(parts[1].lower())
    except OSError:
        pass
    out = []
    for p in _iter_notes(kb, [d for d, _k in WHITELIST_DIRS]):
        n = _read_note(p)
        if n and n["fm"].get("provenance") == "external_doc":
            out.append({
                "rel_path": p.relative_to(kb).as_posix(),
                "description": str(n["fm"].get("description") or "")[:120],
                "approved": p.name.lower() in approved,
            })
    return {"external_doc": out, "pending_review": sum(1 for x in out if not x["approved"])}
