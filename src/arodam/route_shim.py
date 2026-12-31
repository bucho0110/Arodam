"""프롬프트 라우팅 훅 얇은 진입점 (Tier 4).

store · manuals · server는 절대 import하지 않는다. router는 라우팅이 필요한 턴에만 지연 import한다.
어떤 예외가 나도 ``{}``를 출력하고 종료 코드 0으로 끝낸다(fail-open).
"""

from __future__ import annotations

import json
import sys
from typing import Any, Dict, Mapping, Optional, Sequence


def emit(obj: Any) -> None:
    data = json.dumps(obj if isinstance(obj, dict) else {}, ensure_ascii=False)
    out = getattr(sys.stdout, "buffer", None)
    if out is not None:
        out.write(data.encode("utf-8") + b"\n")
        out.flush()
    else:
        sys.stdout.write(data + "\n")
        sys.stdout.flush()


def route(payload: Mapping[str, Any], agent: str, cfg: Any) -> Dict[str, Any]:
    """설정 객체의 로컬 캐시 경로만 써서 라우팅 응답을 만든다."""
    if not payload:
        return {}
    if agent == "antigravity":
        try:
            if int(payload.get("invocationNum", 0) or 0) != 0:
                return {}
        except (TypeError, ValueError):
            return {}
    from . import router  # 지연 import

    return router.build_hook_response(
        payload,
        agent,
        rules_cache=cfg.rules_cache_path,
        manual_db=cfg.manual_db_path,
        kb_db=cfg.db_path,
        state_dir=cfg.state_dir,
        tool_prefix=cfg.tool_prefix,
        lang=getattr(cfg, "lang", None),
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    """단독 실행: ``python -m arodam.route_shim [claude|antigravity]`` (stdin JSON)."""
    args = list(sys.argv[1:] if argv is None else argv)
    agent = args[0].strip().lower() if args else "claude"
    if agent not in ("claude", "antigravity"):
        agent = "claude"
    resp: Dict[str, Any] = {}
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace").strip()
        payload = json.loads(raw) if raw else {}
        if isinstance(payload, dict) and payload:
            from . import config as _config

            cfg = _config.load_config(cwd=str(payload.get("cwd") or "") or None)
            resp = route(payload, agent, cfg)
    except BaseException:  # noqa: BLE001 — 훅은 어떤 경우에도 세션을 막지 않는다
        resp = {}
    try:
        emit(resp)
    except BaseException:  # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
