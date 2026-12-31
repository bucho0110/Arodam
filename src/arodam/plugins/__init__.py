"""도메인 플러그인 로더 (Tier 1).

- 기본 플러그인은 ``general``.
- 외부 플러그인은 로컬 profiles.json ``plugin_cache.plugins``에 저장된 '모듈:속성' 경로로만 불러온다.
- ``discover_plugins()``(entry_points 스캔)는 ``reindex``/``connect`` 명령에서만 호출한다.
"""

from __future__ import annotations

import importlib
from typing import Callable, Dict, List, Optional, Tuple

from .base import API_VERSION, DomainPlugin, base_meta
from .general import GeneralPlugin

ENTRY_POINT_GROUP = "arodam.plugins"

__all__ = [
    "API_VERSION", "DomainPlugin", "GeneralPlugin", "base_meta",
    "ENTRY_POINT_GROUP", "load_plugin", "discover_plugins",
]


def _import_object(path: str) -> object:
    mod_name, attr = path.split(":", 1)
    obj: object = importlib.import_module(mod_name)
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj


def load_plugin(
    name: str = "general",
    module_path: Optional[str] = None,
    warn: Optional[Callable[[str], None]] = None,
) -> DomainPlugin:
    """플러그인을 불러온다. 실패하면 general로 강등하고 1줄 경고를 낸다."""
    if not name or name == "general":
        return GeneralPlugin()
    if not module_path:
        if warn:
            warn(f"domain_plugin '{name}' 모듈 경로가 캐시되지 않아 'general'로 강등합니다.")
        return GeneralPlugin()
    try:
        obj = _import_object(module_path)
        inst = obj() if isinstance(obj, type) else obj
        if not isinstance(inst, DomainPlugin):
            raise TypeError("DomainPlugin 하위 클래스가 아닙니다")
        if getattr(inst, "api_version", None) != API_VERSION:
            raise TypeError(f"api_version 불일치({getattr(inst, 'api_version', None)} != {API_VERSION})")
        return inst
    except Exception as exc:
        if warn:
            warn(f"domain_plugin '{name}'을(를) 불러오지 못해 'general'로 강등합니다({type(exc).__name__}).")
        return GeneralPlugin()


def discover_plugins() -> Dict[str, str]:
    """설치된 ``arodam.plugins`` entry point → {'이름': '모듈:속성'}."""
    from importlib.metadata import entry_points

    return {ep.name: ep.value for ep in entry_points(group=ENTRY_POINT_GROUP)}


def plugin_for_config(cfg: object, warnings: Optional[List[str]] = None) -> DomainPlugin:
    """ArodamConfig에서 활성 플러그인을 만든다(경고는 warnings 목록에 추가)."""
    sink: List[str] = warnings if warnings is not None else []
    return load_plugin(
        getattr(cfg, "domain_plugin", "general"),
        getattr(cfg, "domain_plugin_path", None),
        warn=sink.append,
    )


def builtin_names() -> Tuple[str, ...]:
    return ("general",)
