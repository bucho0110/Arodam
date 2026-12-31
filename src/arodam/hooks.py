"""경량 훅 진입점 ``arodam-hook`` (Tier 4).

사용: ``arodam-hook <session-start|route> [--agent claude|antigravity] [--profile 이름]`` (stdin = 클라이언트 JSON)

- session-start: ① 클라우드 ``KNOWLEDGE/routing_rules.json``을 스키마 검증 후 로컬 캐시
  ``routing_rules.cache.json``으로 동기화(데이터 전용 · 코드 복사 없음) ② 다른 기기가 7일 이내에 남긴
  미열람 인계 카드(``_inbox/*_handoff-*.md``)를 파일명 파싱 + 앞 1KB만 읽어 1줄씩 안내
  (Claude는 ``hookSpecificOutput.additionalContext``, Antigravity는 ``injectSteps.systemMessage``로 안내)
- route: ``route_shim``에 위임(로컬 캐시만 사용 · 클라우드 I/O 0회)

이 모듈은 store · manuals · server를 import하지 않으며 ``importlib.metadata.entry_points()``도
호출하지 않는다. 모든 예외는 ``{}`` 출력 + 종료 코드 0(fail-open)으로 끝낸다.
"""

from __future__ import annotations

import json
import os
import sys
import time

# 훅 콜드 스타트를 줄이기 위해 pathlib · hashlib · typing · _paths는 필요한 함수 안에서만 import한다
# (타입 표기는 from __future__ annotations로 문자열 처리되어 실행 시 평가되지 않는다)

HANDOFF_MAX_AGE_SEC = 7 * 86400
HANDOFF_SHOW_MAX = 5
HANDOFF_SEEN_MAX = 500
HANDOFF_PEEK_BYTES = 1024
RULES_FILE = "routing_rules.json"
LOG_MAX_BYTES = 262_144
EVENTS = ("session-start", "route")


# ---------------------------------------------------------------------------
# 상태·로그 (로컬 캐시 전용)
# ---------------------------------------------------------------------------

def _log(state_dir: Path, event: str, message: str) -> None:
    from . import _paths

    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        lp = state_dir / "hook.log"
        if lp.is_file() and lp.stat().st_size > LOG_MAX_BYTES:
            # 전체 삭제 대신 최근 절반(tail)을 줄 경계에 맞춰 보존한다
            data = lp.read_bytes()[-(LOG_MAX_BYTES // 2):]
            nl = data.find(b"\n")
            kept = data[nl + 1:] if nl != -1 else data
            lp.write_bytes(kept)
        with open(lp, "a", encoding="utf-8") as fp:
            fp.write(f"{_paths.utc_now_iso()}\t{event}\t{message[:300]}\n")
    except OSError:
        pass


def _read_json(path: Path) -> Any:
    from pathlib import Path

    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 규칙 캐시 동기화 (데이터 전용)
# ---------------------------------------------------------------------------

def sync_rules_cache(kb_root: Path, cache_path: Path) -> Dict[str, Any]:
    """클라우드 규칙 파일을 검증해 로컬 캐시에 복사한다. 검증 실패 시 기존 캐시를 유지한다."""
    import hashlib
    from pathlib import Path

    from . import _paths

    src = Path(kb_root) / RULES_FILE
    try:
        st = src.stat()
    except OSError:
        return {"status": "no_source"}
    from . import router  # Tier 3 · store/manuals를 import하지 않는다

    if st.st_size > router.MAX_RULES_BYTES:
        return {"status": "rejected", "reason": "too_large"}
    cached = _read_json(cache_path)
    if isinstance(cached, dict) and cached.get("source_mtime_ns") == st.st_mtime_ns and cached.get("source_size") == st.st_size:
        return {"status": "unchanged"}
    try:
        raw = src.read_bytes()
        rules = router.validate_rules(json.loads(raw.decode("utf-8-sig")))
    except (OSError, ValueError) as exc:
        return {"status": "rejected", "reason": type(exc).__name__ + ": " + str(exc)[:160]}
    payload = {
        "schema": 1,
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "source_size": st.st_size,
        "source_mtime_ns": st.st_mtime_ns,
        "synced_at": _paths.utc_now_iso(),
        "rules": rules,
    }
    _paths.assert_not_in_sync_dir(cache_path, (kb_root,), what="규칙 캐시")
    _paths.atomic_write_text(cache_path, json.dumps(payload, ensure_ascii=False))
    return {"status": "synced", "routes": len(rules["routes"])}


# ---------------------------------------------------------------------------
# 파생 인계 안내
# ---------------------------------------------------------------------------

def _merged_names(log_path: Path) -> set:
    out = set()
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as fp:
            for ln in fp:
                parts = ln.split("\t")
                if len(parts) >= 3 and parts[2].strip() in ("merged", "dup", "rejected", "expired"):
                    out.add(parts[1].strip().lower())
    except OSError:
        pass
    return out


def _handoff_summary(path: Path) -> str:
    """앞 1KB에서 description만 꺼내 60자 포인터로 정리한다."""
    try:
        with open(path, "rb") as fp:
            head = fp.read(HANDOFF_PEEK_BYTES).decode("utf-8", "replace")
    except OSError:
        return ""
    for ln in head.replace("\r\n", "\n").split("\n")[1:40]:
        if ln.startswith("description:"):
            val = ln.split(":", 1)[1].strip()
            if len(val) >= 2 and val[0] == val[-1] == '"':
                try:
                    val = json.loads(val)
                except ValueError:
                    val = val[1:-1]
            from .router import sanitize_pointer

            return sanitize_pointer(val)
        if ln.strip() == "---":
            break
    return ""


def find_pending_handoffs(
    kb_root: Path,
    current_device: str,
    seen: Mapping[str, Any],
    now: Optional[float] = None,
) -> List[Dict[str, str]]:
    from pathlib import Path

    from . import _paths

    if not current_device:
        return []
    inbox = Path(kb_root) / "_inbox"
    now_v = time.time() if now is None else now
    cands: List[Tuple[str, Dict[str, str], float]] = []
    try:
        with os.scandir(inbox) as it:
            for e in it:
                info = _paths.parse_inbox_filename(e.name)
                if info is None or not info["topic"].startswith(_paths.HANDOFF_TOPIC_PREFIX):
                    continue
                if info["device"] == current_device or e.name.lower() in seen:
                    continue
                ep = _paths.ulid_epoch(info["ulid"])
                if ep is None or now_v - ep > HANDOFF_MAX_AGE_SEC or ep - now_v > 86400:
                    continue
                cands.append((e.name, info, ep))
    except OSError:
        return []
    if not cands:
        return []
    merged = _merged_names(Path(kb_root) / "_merged.log")
    cands = [c for c in cands if c[0].lower() not in merged]
    cands.sort(key=lambda c: c[0], reverse=True)
    out = []
    for nm, info, ep in cands[:HANDOFF_SHOW_MAX]:
        out.append({
            "filename": nm,
            "device": info["device"],
            "agent": info["agent"],
            "created_local": _paths.format_local(_paths.utc_now_iso(ep)),
            "summary": _handoff_summary(inbox / nm),
        })
    return out


def find_pending_memories(
    kb_root: Path,
    current_device: str,
    seen: Mapping[str, Any],
    now: Optional[float] = None,
) -> List[Dict[str, str]]:
    """다른 기기가 7일 이내에 _inbox/에 남긴 미열람·미병합 일반 새 기억(handoff 제외) 목록."""
    from pathlib import Path

    from . import _paths

    if not current_device:
        return []
    inbox = Path(kb_root) / "_inbox"
    now_v = time.time() if now is None else now
    cands: List[Tuple[str, Dict[str, str], float]] = []
    try:
        with os.scandir(inbox) as it:
            for e in it:
                info = _paths.parse_inbox_filename(e.name)
                if info is None or info["topic"].startswith(_paths.HANDOFF_TOPIC_PREFIX):
                    continue
                if info["device"] == current_device or e.name.lower() in seen:
                    continue
                ep = _paths.ulid_epoch(info["ulid"])
                if ep is None or now_v - ep > HANDOFF_MAX_AGE_SEC or ep - now_v > 86400:
                    continue
                cands.append((e.name, info, ep))
    except OSError:
        return []
    if not cands:
        return []
    merged = _merged_names(Path(kb_root) / "_merged.log")
    cands = [c for c in cands if c[0].lower() not in merged]
    cands.sort(key=lambda c: c[0], reverse=True)
    return [
        {"filename": nm, "device": info["device"], "agent": info["agent"]}
        for nm, info, _ep in cands[:50]
    ]


def handoff_text(
    items: Sequence[Mapping[str, str]],
    tool_prefix: str,
    *,
    memories: Sequence[Mapping[str, str]] = (),
    lang: Optional[str] = None,
) -> str:
    if not items and not memories:
        return ""
    from . import i18n

    h_cnt = len(items)
    m_cnt = len(memories)
    if h_cnt and m_cnt:
        head = i18n.t("handoff_head_both", lang, h=h_cnt, m=m_cnt)
    elif h_cnt:
        head = i18n.t("handoff_head_only", lang, h=h_cnt)
    else:
        head = i18n.t("handoff_head_mem", lang, m=m_cnt)
    no_sum = i18n.t("handoff_no_summary", lang)
    rows = [
        f"- {it['device']}/{it['agent']} {it['created_local']} — {it['summary'] or no_sum} (_inbox/{it['filename']})"
        for it in items
    ]
    if m_cnt:
        devs = ", ".join(sorted({str(m.get("device") or "?") for m in memories}))
        rows.append(i18n.t("handoff_mem_line", lang, m=m_cnt, devices=devs, p=tool_prefix))
    if h_cnt:
        rows.append(i18n.t("handoff_tail", lang, p=tool_prefix))
    return "\n".join([head] + rows)


def load_seen(state_dir: Path) -> Dict[str, Any]:
    from pathlib import Path

    data = _read_json(Path(state_dir) / "handoff_seen.json")
    return data if isinstance(data, dict) else {}


def mark_seen(state_dir: Path, items: Sequence[Mapping[str, str]], now: Optional[float] = None) -> None:
    from . import _paths

    seen = load_seen(state_dir)
    t = time.time() if now is None else now
    for it in items:
        seen[it["filename"].lower()] = t
    if len(seen) > HANDOFF_SEEN_MAX:
        seen = dict(sorted(seen.items(), key=lambda kv: float(kv[1]) if isinstance(kv[1], (int, float)) else 0.0)[-HANDOFF_SEEN_MAX:])
    try:
        _paths.atomic_write_text(state_dir / "handoff_seen.json", json.dumps(seen))
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 이벤트 처리
# ---------------------------------------------------------------------------

def session_start(payload: Mapping[str, Any], agent: str, cfg: Any) -> Dict[str, Any]:
    from pathlib import Path

    state_dir = Path(cfg.state_dir)
    try:
        res = sync_rules_cache(cfg.kb_root, cfg.rules_cache_path)
        if res.get("status") not in ("unchanged", "synced", "no_source"):
            _log(state_dir, "rules_cache", json.dumps(res, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001
        _log(state_dir, "rules_cache", f"error {type(exc).__name__}")
    seen = load_seen(state_dir)
    items = find_pending_handoffs(cfg.kb_root, cfg.device_name, seen)
    memories = find_pending_memories(cfg.kb_root, cfg.device_name, seen)
    if not items and not memories:
        return {}
    text = handoff_text(items, cfg.tool_prefix, memories=memories, lang=getattr(cfg, "lang", None))
    mark_seen(state_dir, list(items) + list(memories))
    if agent == "antigravity":
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}


def _parse_args(argv: Sequence[str]) -> Tuple[str, str, Optional[str], Optional[str]]:
    event, agent, profile, config_path = "", "claude", None, None
    it = iter(argv)
    for a in it:
        if a == "--agent":
            agent = next(it, "claude")
        elif a == "--profile":
            profile = next(it, None)
        elif a == "--config":
            config_path = next(it, None)
        elif not event and not a.startswith("-"):
            event = a
    agent = agent.strip().lower()
    if agent not in ("claude", "antigravity"):
        agent = "claude"
    return event.strip().lower(), agent, profile, config_path


def dispatch(event: str, payload: Mapping[str, Any], agent: str, cfg: Any) -> Dict[str, Any]:
    if event == "session-start":
        return session_start(payload, agent, cfg)
    if event == "route":
        from . import route_shim

        return route_shim.route(payload, agent, cfg)
    return {}


_STDIN_EVENT_MAP = {
    "SessionStart": "session-start",
    "UserPromptSubmit": "route",
    "PreInvocation": "route",
}


def main(argv: Optional[Sequence[str]] = None) -> int:
    from .route_shim import emit

    args = list(sys.argv[1:] if argv is None else argv)
    resp: Dict[str, Any] = {}
    try:
        event, agent, profile, config_path = _parse_args(args)
        raw = sys.stdin.buffer.read().decode("utf-8", "replace").strip()
        payload = json.loads(raw) if raw else {}
        if not isinstance(payload, dict):
            payload = {}
        if not event:
            # Claude Code 2.1.139 미만은 exec 형식의 args를 무시할 수 있어 stdin hook_event_name으로 보완한다
            event = _STDIN_EVENT_MAP.get(str(payload.get("hook_event_name") or ""), "")
        if event in EVENTS:
            from . import config as _config

            cwd = str(payload.get("cwd") or "") or None
            cfg = _config.load_config(config_path, profile, cwd)
            resp = dispatch(event, payload, agent, cfg)
    except BaseException:  # noqa: BLE001 — fail-open
        resp = {}
    try:
        emit(resp)
    except BaseException:  # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
