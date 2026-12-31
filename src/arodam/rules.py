"""라우팅 규칙 제안 반영 ``arodam rules apply`` (Tier 5 · 표준 라이브러리 전용).

AI는 ``routing_rules.json``을 직접 고치지 않는다. ``KNOWLEDGE/_inbox/``에 ``type: rule_proposal`` 카드만
남기고, 사용자가 이 명령을 실행해야 반영된다.

절차(제안 1건씩):
  ① ``applied_proposals``(규칙 파일 메타 + 로컬 기록) 멱등성 확인
  ② 변경 적용 → ``schema_version==2`` · 규칙 수 · 정규식 컴파일 · 패턴 길이 상한 검증(router.validate_rules)
  ③ 내장 + 파일의 골든/부정 회귀 테스트(``regression_cases``) 통과
전부 끝나면: 로컬 백업 → ``writable_canonical`` 확인 → ``os.replace`` 대신 in-place 다시 쓰기
(파일 ID·소유자 유지) + 전후 SHA-256 검증 → 로컬 ``routing_rules.cache.json`` 동기화.

제안 카드 본문의 첫 ```json 블록 형식::

    {"changes": [
      {"op": "add_keywords", "route_id": "R01_PROCEDURE", "field": "keywords", "values": ["runbook"]},
      {"op": "add_route", "route": {"id": "R10_X", "title": "...", "keywords": ["..."]}},
      {"op": "update_route", "route_id": "R10_X", "set": {"threshold": 2.0}},
      {"op": "remove_keywords", "route_id": "R10_X", "field": "keywords", "values": ["..."]},
      {"op": "remove_route", "route_id": "R10_X"},
      {"op": "add_stopwords", "values": ["..."]},
      {"op": "add_regression_case", "case": {"prompt": "...", "expect": "R10_X"}}
    ]}
"""

from __future__ import annotations

import copy
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import _paths
from . import router
from .store import RE_HIDDEN_CHARS, parse_note, read_retired_inbox

RULES_FILE = "routing_rules.json"
MAX_PROPOSALS_PER_RUN = 20
MAX_CHANGES_PER_PROPOSAL = 50
MAX_REGRESSION_CASES = 200
MAX_APPLIED_KEPT = 500
MAX_CARD_BYTES = 262_144
RE_PROPOSAL_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
RE_JSON_BLOCK = re.compile(r"```json\s*\n(.*?)\n```", re.S)
LIST_FIELDS = ("keywords", "domain_terms", "patterns", "intents", "tools", "primary_paths", "seed_memories")
SETTABLE_FIELDS = ("title", "threshold", "keywords", "domain_terms", "domain_weight", "patterns", "intents",
                   "kb_scope", "manual_category", "tools", "primary_paths", "seed_memories")
BUILTIN_CASES = (
    {"prompt": "", "expect_none": True, "builtin": True},
    {"prompt": "   ", "expect_none": True, "builtin": True},
)


class ProposalError(ValueError):
    """제안 카드 형식 · 검증 · 회귀 실패."""


# ---------------------------------------------------------------------------
# 제안 카드
# ---------------------------------------------------------------------------

def find_proposals(kb_root: Path, *, include_retired: bool = False) -> List[Dict[str, Any]]:
    """``_inbox/``의 rule_proposal 카드 목록(파일명순 = 시간순 · 충돌 사본 제외, 기본은 미처리 카드만)."""
    inbox = Path(kb_root) / "_inbox"
    out: List[Dict[str, Any]] = []
    if not inbox.is_dir():
        return out
    retired = read_retired_inbox(kb_root)
    files = sorted(inbox.glob("*.md"))
    sibs = _paths.normalize_sibling_names(p.name for p in files)
    for p in files:
        if _paths.is_conflict_copy(p.name, siblings=sibs, inbox_ulid_only=True):
            continue
        is_retired = unicodedata.normalize("NFC", p.name).lower() in retired
        if is_retired and not include_retired:
            continue
        try:
            if p.stat().st_size > MAX_CARD_BYTES or p.is_symlink():
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        fm, body, _line, _err = parse_note(text)
        if str(fm.get("type") or "") != "rule_proposal":
            continue
        pid = str(fm.get("proposal_id") or "").strip()
        if not RE_PROPOSAL_ID.match(pid):
            info = _paths.parse_inbox_filename(p.name)
            pid = info["ulid"] if info else re.sub(r"[^A-Za-z0-9_.-]", "-", p.stem)[:64]
        out.append({
            "file": p.name, "proposal_id": pid, "fm": fm, "body": body,
            "provenance": str(fm.get("provenance") or "agent").strip(),
            "hidden_chars": bool(RE_HIDDEN_CHARS.search(text)),
            "retired": is_retired,
        })
    return out


def _preview_changes(changes: Sequence[Mapping[str, Any]]) -> List[str]:
    """보류 제안 검토용 변경 요약 목록(op · 대상 route · 값 미리보기)."""
    out: List[str] = []
    for c in changes[:10]:
        op = str(c.get("op") or "?")
        if op == "add_route" and isinstance(c.get("route"), dict):
            r = c["route"]
            out.append(f"add_route {r.get('id', '?')} ({str(r.get('title') or '')[:40]})")
        elif op in ("add_keywords", "remove_keywords"):
            vals = ", ".join(str(v) for v in (c.get("values") or [])[:6])
            out.append(f"{op} {c.get('route_id', '?')}.{c.get('field', 'keywords')}: [{vals}]")
        elif op == "update_route" and isinstance(c.get("set"), dict):
            out.append(f"update_route {c.get('route_id', '?')}: {', '.join(sorted(c['set'].keys()))}")
        elif op == "remove_route":
            out.append(f"remove_route {c.get('route_id', '?')}")
        elif op == "add_stopwords":
            vals = ", ".join(str(v) for v in (c.get("values") or [])[:6])
            out.append(f"add_stopwords: [{vals}]")
        elif op == "add_regression_case" and isinstance(c.get("case"), dict):
            out.append(f"add_regression_case: {str(c['case'].get('prompt') or '')[:40]}")
        else:
            out.append(op)
    return out


def _preview_guides(changes: Sequence[Mapping[str, Any]]) -> List[str]:
    """add_route/update_route에 포함된 안내 문구(how_to_search) 미리보기."""
    guides: List[str] = []
    for c in changes:
        op = c.get("op")
        if op == "add_route" and isinstance(c.get("route"), dict):
            hts = str(c["route"].get("how_to_search") or "").strip()
            if hts:
                guides.append(f"{c['route'].get('id', '?')}: {hts[:200]}")
        elif op == "update_route" and isinstance(c.get("set"), dict):
            hts = str(c["set"].get("how_to_search") or "").strip()
            if hts:
                guides.append(f"{c.get('route_id', '?')}: {hts[:200]}")
    return guides


def parse_changes(body: str) -> List[Dict[str, Any]]:
    m = RE_JSON_BLOCK.search(body or "")
    if not m:
        raise ProposalError("본문에 ```json 변경 블록이 없습니다.")
    try:
        data = json.loads(m.group(1))
    except ValueError as exc:
        raise ProposalError(f"JSON 형식 오류: {exc}") from None
    changes = data.get("changes") if isinstance(data, dict) else None
    if not isinstance(changes, list) or not changes or len(changes) > MAX_CHANGES_PER_PROPOSAL:
        raise ProposalError(f"changes는 1~{MAX_CHANGES_PER_PROPOSAL}개의 목록이어야 합니다.")
    for i, c in enumerate(changes):
        if not isinstance(c, dict) or not isinstance(c.get("op"), str):
            raise ProposalError(f"changes[{i}]: op가 있는 객체여야 합니다.")
    return changes


def _route(rules: Dict[str, Any], rid: Any) -> Dict[str, Any]:
    for r in rules.get("routes", []):
        if isinstance(r, dict) and r.get("id") == rid:
            return r
    raise ProposalError(f"없는 route_id: {rid!r}")


def _values(c: Mapping[str, Any]) -> List[str]:
    vals = c.get("values")
    if not isinstance(vals, list) or not vals or not all(isinstance(v, str) for v in vals):
        raise ProposalError("values는 문자열 목록이어야 합니다.")
    return [unicodedata.normalize("NFC", v.strip()) for v in vals if v.strip()]


def apply_changes(raw: Dict[str, Any], changes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """원본 JSON(알 수 없는 키 보존)에 변경을 적용한 새 객체를 돌려준다."""
    new = copy.deepcopy(raw)
    new.setdefault("routes", [])
    for i, c in enumerate(changes):
        op = c["op"]
        if op == "add_route":
            r = c.get("route")
            if not isinstance(r, dict) or not isinstance(r.get("id"), str):
                raise ProposalError(f"changes[{i}]: route 객체(id 포함)가 필요합니다.")
            if any(isinstance(x, dict) and x.get("id") == r["id"] for x in new["routes"]):
                raise ProposalError(f"changes[{i}]: 이미 있는 route_id: {r['id']}")
            new["routes"].append(copy.deepcopy(r))
        elif op == "update_route":
            r = _route(new, c.get("route_id"))
            sets = c.get("set")
            if not isinstance(sets, dict) or not sets:
                raise ProposalError(f"changes[{i}]: set 객체가 필요합니다.")
            for k, v in sets.items():
                if k not in SETTABLE_FIELDS:
                    raise ProposalError(f"changes[{i}]: 바꿀 수 없는 필드 {k!r}")
                r[k] = copy.deepcopy(v)
        elif op in ("add_keywords", "remove_keywords"):
            r = _route(new, c.get("route_id"))
            field = c.get("field", "keywords")
            if field not in LIST_FIELDS:
                raise ProposalError(f"changes[{i}]: field는 {LIST_FIELDS} 중 하나여야 합니다.")
            vals = _values(c)
            weights = r.get(field)
            if isinstance(weights, dict):
                # {용어: 가중치} 형식은 형식과 기존 가중치를 지킨다. 새 용어는 weight(없으면 기존 중앙값)를 쓴다
                if op == "add_keywords":
                    known = sorted(float(x) for x in weights.values()) or [1.0]
                    try:
                        w = float(c.get("weight", known[len(known) // 2]))
                    except (TypeError, ValueError):
                        raise ProposalError(f"changes[{i}]: weight는 숫자여야 합니다.") from None
                    if not 0 <= w <= 20:  # NaN·무한대도 여기서 걸린다
                        raise ProposalError(f"changes[{i}]: weight는 0~20이어야 합니다.")
                    r[field] = {**weights, **{v: w for v in vals if v not in weights}}
                else:
                    r[field] = {k: v for k, v in weights.items() if k not in vals}
                continue
            cur = list(weights or [])
            if op == "add_keywords":
                cur.extend(v for v in vals if v not in cur)
            else:
                cur = [v for v in cur if v not in vals]
            r[field] = cur
        elif op == "remove_route":
            rid = c.get("route_id")
            _route(new, rid)
            new["routes"] = [x for x in new["routes"] if not (isinstance(x, dict) and x.get("id") == rid)]
        elif op == "add_stopwords":
            cur = list(new.get("stopwords_exact") or [])
            cur.extend(v for v in _values(c) if v not in cur)
            new["stopwords_exact"] = cur
        elif op == "add_regression_case":
            case = c.get("case")
            _check_case(case, f"changes[{i}].case")
            cases = list(new.get("regression_cases") or [])
            cases.append(copy.deepcopy(case))
            new["regression_cases"] = cases
        else:
            raise ProposalError(f"changes[{i}]: 알 수 없는 op {op!r}")
    return new


def _check_case(case: Any, field: str) -> None:
    if not isinstance(case, dict) or not isinstance(case.get("prompt"), str) or len(case["prompt"]) > 600:
        raise ProposalError(f"{field}: prompt(600자 이하)가 있는 객체여야 합니다.")
    kinds = [k for k in ("expect", "expect_none", "not") if k in case]
    if len(kinds) != 1:
        raise ProposalError(f"{field}: expect · expect_none · not 중 정확히 하나가 필요합니다.")


# ---------------------------------------------------------------------------
# 검증 · 회귀
# ---------------------------------------------------------------------------

def run_regression(raw: Dict[str, Any], validated: Dict[str, Any]) -> List[str]:
    """골든(expect) · 부정(expect_none · not) 회귀 테스트. 실패 메시지 목록."""
    cases = list(raw.get("regression_cases") or [])
    if len(cases) > MAX_REGRESSION_CASES:
        return [f"regression_cases는 최대 {MAX_REGRESSION_CASES}개입니다."]
    stop = list(validated.get("stopwords_exact") or [])
    builtin = list(BUILTIN_CASES) + [{"prompt": s, "expect_none": True, "builtin": True} for s in stop[:5]]
    fails: List[str] = []
    for i, case in enumerate(builtin + cases):
        label = "builtin" if case.get("builtin") else f"regression_cases[{i - len(builtin)}]"
        try:
            _check_case(case, label)
        except ProposalError as exc:
            fails.append(str(exc))
            continue
        hits = [r["id"] for r in router.evaluate_prompt(case["prompt"], validated)]
        if "expect" in case and case["expect"] not in hits:
            fails.append(f"{label}: '{case['prompt'][:40]}' → {case['expect']} 기대, 실제 {hits or '없음'}")
        elif case.get("expect_none") and hits:
            fails.append(f"{label}: '{case['prompt'][:40]}' → 매칭 없음 기대, 실제 {hits}")
        elif "not" in case and case["not"] in hits:
            fails.append(f"{label}: '{case['prompt'][:40]}' → {case['not']} 매칭 금지, 실제 매칭")
    return fails


def validate_candidate(raw: Dict[str, Any]) -> Dict[str, Any]:
    try:
        validated = router.validate_rules(raw)
    except router.RulesError as exc:
        raise ProposalError(f"스키마 검증 실패: {exc}") from None
    size = len(json.dumps(raw, ensure_ascii=False).encode("utf-8"))
    if size > router.MAX_RULES_BYTES:
        raise ProposalError("규칙 파일이 크기 상한을 넘습니다.")
    fails = run_regression(raw, validated)
    if fails:
        raise ProposalError("회귀 테스트 실패: " + " | ".join(fails[:5]))
    return validated


# ---------------------------------------------------------------------------
# 로컬 기록
# ---------------------------------------------------------------------------

def _local_record_path(cfg: Any) -> Path:
    return Path(cfg.state_dir) / "applied_proposals.json"


def load_local_applied(cfg: Any) -> List[str]:
    try:
        data = json.loads(_local_record_path(cfg).read_text(encoding="utf-8"))
        return [str(x) for x in data] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save_local_applied(cfg: Any, ids: List[str]) -> None:
    p = _local_record_path(cfg)
    _paths.assert_not_in_sync_dir(p, (cfg.cloud_root,), what="로컬 적용 기록")
    _paths.atomic_write_text(p, json.dumps(ids[-MAX_APPLIED_KEPT:], ensure_ascii=False))


# ---------------------------------------------------------------------------
# 반영
# ---------------------------------------------------------------------------

def apply(cfg: Any, *, dry_run: bool = False, allow_proposals: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    kb = Path(cfg.kb_root)
    src = kb / RULES_FILE
    try:
        orig_bytes = src.read_bytes()
        raw = json.loads(orig_bytes.decode("utf-8-sig"))
    except OSError:
        raise ValueError(f"{RULES_FILE}을(를) 찾을 수 없습니다: {src}") from None
    except ValueError:
        raise ValueError(f"{RULES_FILE} JSON 형식 오류 — 먼저 손으로 고쳐야 합니다.") from None
    if not isinstance(raw, dict):
        raise ValueError(f"{RULES_FILE} 최상위는 객체여야 합니다.")
    orig_sha = _paths.sha256_bytes(orig_bytes)
    applied_meta = [str(x) for x in (raw.get("applied_proposals") or []) if isinstance(x, (str, int))]
    applied_local = load_local_applied(cfg)
    done = set(applied_meta) | set(applied_local)
    allow_set = {str(x).strip() for x in (allow_proposals or ()) if str(x).strip()}

    report: Dict[str, Any] = {
        "dry_run": dry_run, "applied": [], "skipped_already_applied": [], "held_external_doc": [], "rejected": [],
        "written": False,
    }
    current = raw
    newly: List[Tuple[str, str]] = []
    for prop in find_proposals(kb, include_retired=True):
        pid = prop["proposal_id"]
        if pid in done:
            report["skipped_already_applied"].append(pid)
            continue
        if prop.get("retired"):
            continue  # _merged.log에서 rejected/dup/expired 등으로 이미 종료된 제안은 재적용하지 않는다
        if len(newly) >= MAX_PROPOSALS_PER_RUN:
            break
        try:
            changes = parse_changes(prop["body"])
        except ProposalError as exc:
            report["rejected"].append({"proposal_id": pid, "file": prop["file"], "reason": str(exc)[:400]})
            continue
        guides = _preview_guides(changes)
        prov = prop.get("provenance") or "agent"
        needs_explicit = prov in ("external_doc", "import") or bool(prop.get("hidden_chars"))
        explicitly_ok = pid in allow_set or prop["file"] in allow_set
        if needs_explicit and not explicitly_ok:
            report["held_external_doc"].append({
                "proposal_id": pid, "file": prop["file"], "provenance": prov,
                "hidden_chars": bool(prop.get("hidden_chars")),
                "summary": _preview_changes(changes),
                "guides": guides,
                "reason": f"외부 문서 유래/숨김 문자 제안은 내용을 확인한 뒤 --proposal {pid} 로 직접 지정해 반영하세요.",
            })
            continue
        try:
            candidate = apply_changes(current, changes)
            validate_candidate(candidate)
        except ProposalError as exc:
            report["rejected"].append({"proposal_id": pid, "file": prop["file"], "reason": str(exc)[:400]})
            continue
        current = candidate
        newly.append((pid, prop["file"]))
        done.add(pid)
        entry: Dict[str, Any] = {"proposal_id": pid, "file": prop["file"], "provenance": prov}
        if guides:
            entry["guides"] = guides
        report["applied"].append(entry)
    if not newly:
        held = len(report["held_external_doc"])
        report["message"] = (
            f"확인이 필요한 제안 {held}건을 보류했습니다 — 내용을 확인한 뒤 --proposal <ID>로 지정해 반영하세요."
            if held else "반영할 새 제안이 없습니다."
        )
        return report
    refuse = None
    if cfg.writable_canonical is not True:
        refuse = "규칙 반영은 profiles.json에서 writable_canonical: true로 지정한 기기에서만 할 수 있습니다."
    elif not cfg.write_allowed:
        refuse = cfg.read_only_reason or "읽기 전용"
    if refuse and not dry_run:
        report["applied"] = []
        report["refused"] = refuse
        return report
    if refuse:
        report["would_refuse"] = refuse
    final = copy.deepcopy(current)
    final["applied_proposals"] = (applied_meta + [p for p, _f in newly])[-MAX_APPLIED_KEPT:]
    validate_candidate(final)
    new_bytes = (json.dumps(final, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    report["new_sha256"] = _paths.sha256_bytes(new_bytes)
    report["old_sha256"] = orig_sha
    if dry_run:
        report["message"] = f"검증 통과 {len(newly)}건 — --dry-run이라 쓰지 않았습니다."
        return report
    # 로컬 백업(원본 그대로)
    stamp = _paths.utc_now_iso().replace(":", "").replace("-", "")
    backup = Path(cfg.cache_dir) / "backups" / f"routing_rules.{stamp}.json"
    _paths.assert_not_in_sync_dir(backup, (cfg.cloud_root,), what="규칙 백업")
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_bytes(orig_bytes)
    report["backup"] = str(backup)
    res = _paths.inplace_rewrite(src, new_bytes, expected_sha256=orig_sha)
    report.update(res)
    report["written"] = True
    save_local_applied(cfg, applied_local + [p for p, _f in newly])
    from .hooks import sync_rules_cache

    report["cache"] = sync_rules_cache(kb, Path(cfg.rules_cache_path))
    from . import tidy

    for pid, fn in newly:
        try:
            tidy.record(cfg, fn, "merged", RULES_FILE, f"rules apply {pid}")
        except (ValueError, OSError):
            pass
    report["message"] = f"{len(newly)}건 반영 완료(in-place · 파일 ID 유지={res['same_file_id']})."
    return report
