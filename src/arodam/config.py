"""2계층 설정 (Tier 1 · 표준 라이브러리 전용).

1계층: 클라우드 루트의 ``arodam.manifest.json`` (브레인 공용 · 데이터 전용)
2계층: 로컬 ``~/.arodam/profiles.json`` (기기별 · 신뢰 경계)

- v0.8 매니페스트·프로필과 상위 호환: 알 수 없는 필드는 그대로 보존(pass-through)한다.
- ``domain_plugin``·``secret_providers`` 활성화는 로컬 프로필에서만 허용한다. 클라우드 매니페스트의
  요청은 '희망'으로만 기록하고 경고한다.
- 플러그인 모듈 경로는 ``connect``/``reindex`` 시점에 해석해 프로필 ``plugin_cache``에 저장하며,
  이 모듈은 ``importlib.metadata.entry_points()``를 절대 호출하지 않는다(훅 지연 방지).
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from . import __version__
from . import _paths

APP_VERSION = __version__
CONFIG_SCHEMA = 1
# 이 버전이 읽고 쓸 수 있는 매니페스트 schema 상한. 이보다 크면 열지 않는다(fail-closed).
MAX_SUPPORTED_SCHEMA = 1

MANIFEST_NAME = "arodam.manifest.json"
MANIFEST_CACHE_NAME = "manifest.cache.json"
# v0.9.3 이름 변경 전(구 제품명) 매니페스트: 읽기 호환 폴백 전용. 새 브레인은 항상 MANIFEST_NAME으로 만든다.
LEGACY_MANIFEST_NAME = "saegim.manifest.json"
MARKER_NAME = ".arodam.json"
MARKER_NAMES = (MARKER_NAME, MANIFEST_NAME, LEGACY_MANIFEST_NAME)
PROFILES_NAME = "profiles.json"
ENV_CONFIG = "ARODAM_CONFIG"
ENV_PROFILE = "ARODAM_PROFILE"
MAX_MARKER_DEPTH = 40

DEFAULT_SCOPES: Tuple[Dict[str, Any], ...] = (
    {"id": "work", "label": "work", "color": "#38bdf8", "shared": False},
    {"id": "personal", "label": "personal", "color": "#a78bfa", "shared": False},
    {"id": "common", "label": "common", "color": "#34d399", "shared": True},
)
DEFAULT_SKIP_DIRS: Tuple[str, ...] = (
    ".git", ".obsidian", ".trash", "node_modules", "__pycache__", ".venv",
)

DEFAULT_MANIFEST: Dict[str, Any] = {
    "schema": CONFIG_SCHEMA,
    "app": "arodam",
    "min_reader_version": "0.0.0",
    "min_writer_version": "0.0.0",
    "server_name": "arodam",
    "tool_prefix": "arodam_",
    "knowledge_rel": "KNOWLEDGE",
    "doc_roots": [],
    "constitution_files": [],
    "doc_exts": [".md", ".txt"],
    "index_globs": [],
    "skip_dirs": list(DEFAULT_SKIP_DIRS),
    "scopes": [dict(s) for s in DEFAULT_SCOPES],
}
KNOWN_MANIFEST_KEYS = frozenset(DEFAULT_MANIFEST) | {
    "name", "domain_plugin", "lang", "extra_secret_patterns", "secret_providers",
}
KNOWN_PROFILE_KEYS = frozenset({
    "cloud_root", "index_dir", "writable_canonical", "label", "device_name",
    "domain_plugin", "secret_providers", "plugin_cache",
    "local_doc_roots", "local_constitution_files",
})
LOCAL_DOC_PREFIX = "@local/"
RE_LOCAL_ALIAS = re.compile(r"^[A-Za-z0-9가-힣._-]{1,40}$")
MAX_LOCAL_DOC_ROOTS = 32
MAX_CONSTITUTION_FILES = 32
VALID_LANGS = ("auto", "ko", "en")
BUILTIN_PLUGINS = ("general",)
LOGICAL_TOOLS = ("search", "read", "manual", "reindex", "save", "inbox")

RE_SCOPE_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
RE_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
RE_SERVER_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
RE_TOOL_PREFIX = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,23}$")
RE_PLUGIN_NAME = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
RE_MODULE_PATH = re.compile(r"^[A-Za-z_][\w.]*:[A-Za-z_][\w.]*$")
RE_SEMVER = re.compile(r"^(\d{1,4})\.(\d{1,5})\.(\d{1,6})(?:(?:a|b|rc)\d+|[-+][0-9A-Za-z.-]+)?$")
RE_ABS_LIKE = re.compile(r"^(?:[A-Za-z]:|[\\/]|~)")
RE_CTRL = re.compile(r"[\x00-\x1f\x7f]")
RESERVED_SCOPE_IDS = frozenset({
    "ghost", "handoff", "constructor", "toString", "valueOf", "hasOwnProperty",
    "isPrototypeOf", "propertyIsEnumerable", "toLocaleString", "__proto__",
})
SCOPE_PALETTE = ("#38bdf8", "#a78bfa", "#34d399", "#f472b6", "#fbbf24", "#60a5fa", "#4ade80", "#f87171")
MAX_SCOPES = 16
MAX_LABEL_LEN = 40
MAX_EXTRA_SECRET_PATTERNS = 32
MAX_PATTERN_LEN = 200


class ConfigError(ValueError):
    """설정 파일 형식·값 오류."""


class ConfigVersionError(ConfigError):
    """min_reader_version 미달 또는 지원 범위를 넘는 매니페스트 schema."""


# ---------------------------------------------------------------------------
# 검증 도우미
# ---------------------------------------------------------------------------

def parse_semver(value: Any) -> Tuple[int, int, int]:
    if not isinstance(value, str):
        raise ConfigError(f"버전 문자열이어야 합니다: {value!r}")
    m = RE_SEMVER.match(value.strip())
    if not m:
        raise ConfigError(f"MAJOR.MINOR.PATCH 형식이 아닙니다: {value!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def version_lt(a: str, b: str) -> bool:
    return parse_semver(a) < parse_semver(b)


def check_relative_path(value: Any, field: str, allow_glob: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{field}: 비어 있지 않은 상대경로 문자열이어야 합니다.")
    v = unicodedata.normalize("NFC", value.strip()).replace("\\", "/")
    if RE_ABS_LIKE.match(v) or RE_CTRL.search(v):
        raise ConfigError(f"{field}: 절대경로·제어문자는 허용되지 않습니다(클라우드 루트 기준 상대경로만).")
    parts = [p for p in v.split("/") if p]
    if any(p == ".." for p in parts):
        raise ConfigError(f"{field}: '..'는 허용되지 않습니다.")
    if not allow_glob and any(ch in v for ch in "*?["):
        raise ConfigError(f"{field}: glob 문자는 허용되지 않습니다.")
    return "/".join(parts)


def _reject_abs_strings(obj: Any, field: str, depth: int = 0) -> None:
    """pass-through 필드에 절대경로 문자열이 섞이지 않게 막는다(클라우드 매니페스트는 PC 중립이어야 함)."""
    if depth > 8:
        return
    if isinstance(obj, str):
        if re.match(r"^[A-Za-z]:[\\/]", obj) or obj.startswith("\\\\"):
            raise ConfigError(f"{field}: 매니페스트에는 절대경로를 넣을 수 없습니다.")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _reject_abs_strings(v, f"{field}.{k}", depth + 1)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _reject_abs_strings(v, f"{field}[{i}]", depth + 1)


def validate_scopes(raw: Any) -> Tuple[Dict[str, Any], ...]:
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ConfigError("scopes: 1개 이상의 목록이어야 합니다.")
    if len(raw) > MAX_SCOPES:
        raise ConfigError(f"scopes: 최대 {MAX_SCOPES}개까지 허용됩니다.")
    out: List[Dict[str, Any]] = []
    seen: Dict[str, str] = {}
    for i, item in enumerate(raw):
        if isinstance(item, str):
            item = {"id": item}
        if not isinstance(item, dict):
            raise ConfigError(f"scopes[{i}]: 객체 또는 문자열이어야 합니다.")
        sid = item.get("id")
        if not isinstance(sid, str) or not RE_SCOPE_ID.match(sid):
            raise ConfigError(f"scopes[{i}].id 형식 오류: {sid!r}")
        if sid in RESERVED_SCOPE_IDS:
            raise ConfigError(f"scopes[{i}].id: 예약어는 쓸 수 없습니다: {sid}")
        if sid.lower() in seen:
            raise ConfigError(f"scopes[{i}].id: 대소문자만 다른 중복 id입니다: {sid}")
        seen[sid.lower()] = sid
        label = item.get("label", sid)
        if not isinstance(label, str) or not label.strip() or RE_CTRL.search(label) or len(label.strip()) > MAX_LABEL_LEN:
            raise ConfigError(f"scopes[{i}].label: 1~{MAX_LABEL_LEN}자 문자열이어야 합니다.")
        color = item.get("color", SCOPE_PALETTE[i % len(SCOPE_PALETTE)])
        if not isinstance(color, str) or not RE_COLOR.match(color):
            raise ConfigError(f"scopes[{i}].color: #RRGGBB 형식이어야 합니다.")
        shared = item.get("shared", sid == "common")
        if not isinstance(shared, bool):
            raise ConfigError(f"scopes[{i}].shared: true/false여야 합니다.")
        out.append({"id": sid, "label": label.strip(), "color": color.lower(), "shared": shared})
    return tuple(out)


def validate_secret_patterns(raw: Any, field: str) -> List[str]:
    if not isinstance(raw, list) or len(raw) > MAX_EXTRA_SECRET_PATTERNS:
        raise ConfigError(f"{field}: 최대 {MAX_EXTRA_SECRET_PATTERNS}개의 정규식 목록이어야 합니다.")
    out = []
    for i, pat in enumerate(raw):
        if not isinstance(pat, str) or not pat or len(pat) > MAX_PATTERN_LEN:
            raise ConfigError(f"{field}[{i}]: 1~{MAX_PATTERN_LEN}자 정규식이어야 합니다.")
        try:
            re.compile(pat)
        except re.error as exc:
            raise ConfigError(f"{field}[{i}]: 정규식 오류({exc}).") from None
        out.append(pat)
    return out


def validate_manifest(raw: Any, source: str = "manifest") -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """매니페스트 → (정규화된 알려진 필드, 알 수 없는 필드 pass-through)."""
    if not isinstance(raw, dict):
        raise ConfigError(f"{source}: JSON 객체여야 합니다.")
    known = {k: v for k, v in raw.items() if k in KNOWN_MANIFEST_KEYS}
    extra = {k: v for k, v in raw.items() if k not in KNOWN_MANIFEST_KEYS}
    _reject_abs_strings(extra, source)
    merged: Dict[str, Any] = json.loads(json.dumps(DEFAULT_MANIFEST))
    if "schema" in known:
        if not isinstance(known["schema"], int) or isinstance(known["schema"], bool) or known["schema"] < 1:
            raise ConfigError(f"{source}.schema: 1 이상의 정수여야 합니다.")
        merged["schema"] = known["schema"]
    for key in ("min_reader_version", "min_writer_version"):
        if key in known:
            parse_semver(known[key])
            merged[key] = str(known[key]).strip()
    if "server_name" in known:
        if not isinstance(known["server_name"], str) or not RE_SERVER_NAME.match(known["server_name"]):
            raise ConfigError(f"{source}.server_name 형식 오류.")
        merged["server_name"] = known["server_name"]
    if "tool_prefix" in known:
        if not isinstance(known["tool_prefix"], str) or not RE_TOOL_PREFIX.match(known["tool_prefix"]):
            raise ConfigError(f"{source}.tool_prefix 형식 오류.")
        merged["tool_prefix"] = known["tool_prefix"]
    if "knowledge_rel" in known:
        merged["knowledge_rel"] = check_relative_path(known["knowledge_rel"], f"{source}.knowledge_rel")
    if "doc_roots" in known:
        if not isinstance(known["doc_roots"], list):
            raise ConfigError(f"{source}.doc_roots: 상대경로 목록이어야 합니다.")
        merged["doc_roots"] = [check_relative_path(v, f"{source}.doc_roots[{i}]") for i, v in enumerate(known["doc_roots"])]
    if "constitution_files" in known:
        cf = known["constitution_files"]
        if not isinstance(cf, list) or len(cf) > MAX_CONSTITUTION_FILES:
            raise ConfigError(f"{source}.constitution_files: 최대 {MAX_CONSTITUTION_FILES}개의 상대경로/glob 목록이어야 합니다.")
        merged["constitution_files"] = [
            check_relative_path(v, f"{source}.constitution_files[{i}]", allow_glob=True)
            for i, v in enumerate(cf)
        ]
    if "doc_exts" in known:
        de = known["doc_exts"]
        if (
            not isinstance(de, list)
            or not de
            or len(de) > 10
            or not all(isinstance(x, str) and re.fullmatch(r"\.[A-Za-z0-9_-]{1,12}", x.strip()) for x in de)
        ):
            raise ConfigError(f"{source}.doc_exts: '.md' 형식의 확장자 목록(1~10개)이어야 합니다.")
        merged["doc_exts"] = list(dict.fromkeys(x.strip().lower() for x in de))
    if "index_globs" in known:
        if not isinstance(known["index_globs"], list):
            raise ConfigError(f"{source}.index_globs: 상대 glob 목록이어야 합니다.")
        merged["index_globs"] = [
            check_relative_path(v, f"{source}.index_globs[{i}]", allow_glob=True)
            for i, v in enumerate(known["index_globs"])
        ]
    if "skip_dirs" in known:
        sd = known["skip_dirs"]
        if not isinstance(sd, list) or not all(isinstance(x, str) and x.strip() and "/" not in x and "\\" not in x for x in sd):
            raise ConfigError(f"{source}.skip_dirs: 폴더 이름 목록이어야 합니다.")
        merged["skip_dirs"] = [x.strip() for x in sd]
    merged["scopes"] = [dict(s) for s in validate_scopes(known.get("scopes", merged["scopes"]))]
    for k in ("app", "name"):
        if k in known:
            if not isinstance(known[k], str) or RE_CTRL.search(known[k]):
                raise ConfigError(f"{source}.{k}: 문자열이어야 합니다.")
            merged[k] = known[k]
    if "domain_plugin" in known:
        dp = known["domain_plugin"]
        if not isinstance(dp, str) or not RE_PLUGIN_NAME.match(dp.strip()):
            raise ConfigError(f"{source}.domain_plugin 형식 오류.")
        merged["domain_plugin"] = dp.strip()
    if "lang" in known:
        lg = known["lang"]
        if not isinstance(lg, str) or lg.strip() not in VALID_LANGS:
            raise ConfigError(f"{source}.lang: {'|'.join(VALID_LANGS)} 중 하나여야 합니다.")
        merged["lang"] = lg.strip()
    if "extra_secret_patterns" in known:
        merged["extra_secret_patterns"] = validate_secret_patterns(known["extra_secret_patterns"], f"{source}.extra_secret_patterns")
    if "secret_providers" in known:
        # 클라우드 매니페스트의 시크릿 공급자 지정은 활성화 근거가 아니다(기록만)
        sp = known["secret_providers"]
        if not isinstance(sp, list) or not all(isinstance(x, str) and RE_PLUGIN_NAME.match(x) for x in sp):
            raise ConfigError(f"{source}.secret_providers: 이름 목록이어야 합니다.")
        merged["secret_providers"] = list(sp)
    return merged, extra


def unsupported_schema_message(raw: Any) -> Optional[str]:
    """매니페스트 dict의 schema가 이 버전의 지원 상한을 넘으면 업그레이드 안내문, 아니면 None."""
    schema = raw.get("schema") if isinstance(raw, dict) else None
    if not isinstance(schema, int) or isinstance(schema, bool) or schema <= MAX_SUPPORTED_SCHEMA:
        return None
    return (
        f"이 지식 저장소의 매니페스트 schema {schema}은(는) 현재 Arodam v{APP_VERSION}이 지원하는 "
        f"schema {MAX_SUPPORTED_SCHEMA}보다 새로운 형식입니다. 데이터 보호를 위해 읽기와 쓰기를 모두 막았습니다. "
        "이 PC의 Arodam을 최신 버전으로 업그레이드하세요 "
        f"(Unsupported manifest schema {schema}: please upgrade Arodam on this PC)."
    )


def _read_json(path: Path, what: str) -> Any:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"{what}을(를) 읽을 수 없습니다: {path} ({type(exc).__name__})") from None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{what} JSON 형식 오류: {path} (L{exc.lineno})") from None


def _abs_path_field(val: Any, field: str) -> Path:
    if not isinstance(val, str) or not val.strip():
        raise ConfigError(f"{field}: 절대경로 문자열이어야 합니다.")
    p = Path(val.strip()).expanduser()
    if not p.is_absolute():
        raise ConfigError(f"{field}: 절대경로여야 합니다.")
    return p


# ---------------------------------------------------------------------------
# 프로필
# ---------------------------------------------------------------------------

def normalize_local_alias(raw: str, existing: Optional[Sequence[str]] = None) -> str:
    """외부 로컬 폴더명·별칭을 안전한 1~40자 식별자로 정규화한다."""
    s = unicodedata.normalize("NFC", str(raw or "")).strip()
    cleaned = re.sub(r"[^A-Za-z0-9가-힣._-]+", "-", s).strip("-.")[:40].strip("-.") or "local-docs"
    if not existing:
        return cleaned
    used = {x.lower() for x in existing}
    if cleaned.lower() not in used:
        return cleaned
    for k in range(2, 100):
        cand = f"{cleaned[:36]}-{k}"
        if cand.lower() not in used:
            return cand
    raise ConfigError("local_doc_roots 별칭이 너무 많이 중복됩니다.")


def validate_local_doc_roots(raw: Any, field: str) -> List[Dict[str, str]]:
    """PC 전용 읽기 전용 외부 문서 루트(팀 GitHub 로컬 클론 등) 목록 검증."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_LOCAL_DOC_ROOTS:
        raise ConfigError(f"{field}: 최대 {MAX_LOCAL_DOC_ROOTS}개의 목록이어야 합니다.")
    out: List[Dict[str, str]] = []
    seen_alias: Dict[str, str] = {}
    for i, item in enumerate(raw):
        if isinstance(item, str):
            p = _abs_path_field(item, f"{field}[{i}]")
            alias = normalize_local_alias(p.name, list(seen_alias.values()))
        elif isinstance(item, dict):
            p = _abs_path_field(item.get("path"), f"{field}[{i}].path")
            raw_alias = item.get("alias")
            if raw_alias is None:
                alias = normalize_local_alias(p.name, list(seen_alias.values()))
            else:
                if not isinstance(raw_alias, str):
                    raise ConfigError(f"{field}[{i}].alias: 문자열이어야 합니다.")
                alias = unicodedata.normalize("NFC", raw_alias.strip())
                if not RE_LOCAL_ALIAS.match(alias):
                    raise ConfigError(f"{field}[{i}].alias 형식 오류: {raw_alias!r}")
        else:
            raise ConfigError(f"{field}[{i}]: 문자열 또는 {{alias, path}} 객체여야 합니다.")
        if alias.lower() in seen_alias:
            raise ConfigError(f"{field}[{i}].alias 중복: {alias}")
        seen_alias[alias.lower()] = alias
        out.append({"alias": alias, "path": str(p)})
    return out


def validate_local_constitution_files(raw: Any, field: str) -> List[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_CONSTITUTION_FILES:
        raise ConfigError(f"{field}: 최대 {MAX_CONSTITUTION_FILES}개의 절대경로 목록이어야 합니다.")
    return [str(_abs_path_field(v, f"{field}[{i}]")) for i, v in enumerate(raw)]


def validate_profile(name: str, prof: Any) -> Dict[str, Any]:
    field = f"profiles.{name}"
    if not isinstance(prof, dict):
        raise ConfigError(f"{field}: 객체여야 합니다.")
    _abs_path_field(prof.get("cloud_root"), f"{field}.cloud_root")
    if prof.get("index_dir") is not None:
        _abs_path_field(prof["index_dir"], f"{field}.index_dir")
    wc = prof.get("writable_canonical")
    if wc is not None and not isinstance(wc, bool):
        raise ConfigError(f"{field}.writable_canonical: true/false/null이어야 합니다.")
    dn = prof.get("device_name")
    if dn is not None and (not isinstance(dn, str) or not is_valid_device_name(dn)):
        raise ConfigError(f"{field}.device_name: 1~32자 영문·숫자·한글·점·하이픈(밑줄 금지)이어야 합니다.")
    dp = prof.get("domain_plugin")
    if dp is not None and (not isinstance(dp, str) or not RE_PLUGIN_NAME.match(dp)):
        raise ConfigError(f"{field}.domain_plugin 형식 오류.")
    sp = prof.get("secret_providers")
    if sp is not None and (not isinstance(sp, list) or not all(isinstance(x, str) and RE_PLUGIN_NAME.match(x) for x in sp)):
        raise ConfigError(f"{field}.secret_providers: 이름 목록이어야 합니다.")
    if prof.get("local_doc_roots") is not None:
        validate_local_doc_roots(prof["local_doc_roots"], f"{field}.local_doc_roots")
    if prof.get("local_constitution_files") is not None:
        validate_local_constitution_files(prof["local_constitution_files"], f"{field}.local_constitution_files")
    pc = prof.get("plugin_cache")
    if pc is not None:
        if not isinstance(pc, dict):
            raise ConfigError(f"{field}.plugin_cache: 객체여야 합니다.")
        for grp in ("plugins", "secret_providers"):
            m = pc.get(grp, {})
            if not isinstance(m, dict) or not all(
                isinstance(k, str) and isinstance(v, str) and RE_MODULE_PATH.match(v) for k, v in m.items()
            ):
                raise ConfigError(f"{field}.plugin_cache.{grp}: '이름: 모듈:속성' 객체여야 합니다.")
    return prof


def load_profiles(home: Path, explicit: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    path = explicit if explicit is not None else home / PROFILES_NAME
    try:
        if not path.is_file():
            return None
    except OSError:
        return None
    data = _read_json(path, "profiles.json")
    if not isinstance(data, dict) or not isinstance(data.get("profiles", {}), dict):
        raise ConfigError(f"profiles.json 형식 오류(profiles 객체 필요): {path}")
    data.setdefault("profiles", {})
    for name, prof in data["profiles"].items():
        validate_profile(name, prof)
    ap = data.get("active_profile")
    if ap is not None and not isinstance(ap, str):
        raise ConfigError("profiles.json active_profile: 문자열 또는 null이어야 합니다.")
    return data


def save_profiles(home: Path, data: Dict[str, Any]) -> Path:
    """로컬 profiles.json을 원자적으로 저장한다(알 수 없는 키 보존 · 동기화 폴더 금지)."""
    for name, prof in (data.get("profiles") or {}).items():
        validate_profile(name, prof)
    path = home / PROFILES_NAME
    _paths.assert_not_in_sync_dir(path, what="profiles.json")
    _paths.atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return path


# ---------------------------------------------------------------------------
# 기기명
# ---------------------------------------------------------------------------

RE_DEVICE_NAME = re.compile(r"^[A-Za-z0-9가-힣.-]{1,32}$")


def is_valid_device_name(name: str) -> bool:
    if not isinstance(name, str):
        return False
    return bool(RE_DEVICE_NAME.match(unicodedata.normalize("NFC", name)))


def default_device_name() -> str:
    """호스트명을 허용 문자로 정리한 기기명(밑줄·공백은 하이픈으로)."""
    import platform

    raw = unicodedata.normalize("NFC", platform.node() or "")
    cleaned = re.sub(r"[^A-Za-z0-9가-힣.-]+", "-", raw).strip("-.")[:32].strip("-.")
    return cleaned or "device"


# ---------------------------------------------------------------------------
# 설정 객체
# ---------------------------------------------------------------------------

class ArodamConfig:
    """해석이 끝난 단일 실행 설정. 모듈들은 이 객체만 받아 쓴다."""

    def __init__(
        self,
        *,
        source: str,
        cloud_root: Path,
        manifest: Dict[str, Any],
        manifest_extra: Optional[Dict[str, Any]] = None,
        manifest_path: Optional[Path] = None,
        profile_name: Optional[str] = None,
        profile: Optional[Dict[str, Any]] = None,
        home: Optional[Path] = None,
        env: Optional[Mapping[str, str]] = None,
        cloud_root_available: bool = True,
        manifest_from_cache: bool = False,
    ) -> None:
        prof = dict(profile or {})
        self.source = source
        self.cloud_root = Path(cloud_root)
        self.cloud_root_available = bool(cloud_root_available)
        self.manifest_from_cache = bool(manifest_from_cache)
        self.manifest = manifest
        self.manifest_extra = dict(manifest_extra or {})
        self.manifest_path = manifest_path
        self.profile_name = profile_name
        self.profile = prof
        self.home = Path(home) if home is not None else _paths.arodam_home(env)
        self.knowledge_rel = str(manifest["knowledge_rel"])
        self.kb_root = self.cloud_root / self.knowledge_rel
        self.brain = _paths.brain_id(self.cloud_root)
        if prof.get("index_dir"):
            self.cache_dir = _abs_path_field(prof["index_dir"], "profile.index_dir")
        else:
            self.cache_dir = _paths.cache_dir(self.brain, env)
        self.db_path = self.cache_dir / "index_v1.sqlite"
        self.manual_db_path = self.cache_dir / "manuals_v1.sqlite"
        self.kb_lock_path = self.cache_dir / "arodam_index.lock"
        self.manuals_lock_path = self.cache_dir / "manuals_index.lock"
        self.rules_cache_path = self.cache_dir / "routing_rules.cache.json"
        self.state_dir = self.cache_dir / "state"
        self.atlas_out = self.cache_dir / "arodam_atlas.html"
        self.converted_dir = self.cache_dir / "converted"
        self.server_name = str(manifest["server_name"])
        self.tool_prefix = str(manifest["tool_prefix"])
        self.doc_roots: Tuple[str, ...] = tuple(manifest["doc_roots"])
        self.constitution_files: Tuple[str, ...] = tuple(manifest.get("constitution_files") or ())
        self.local_doc_roots: Tuple[Dict[str, str], ...] = tuple(
            validate_local_doc_roots(prof.get("local_doc_roots") or [], "profile.local_doc_roots")
        )
        self.local_constitution_files: Tuple[str, ...] = tuple(
            validate_local_constitution_files(prof.get("local_constitution_files") or [], "profile.local_constitution_files")
        )
        self.doc_exts: Tuple[str, ...] = tuple(manifest.get("doc_exts") or (".md", ".txt"))
        self.index_globs: Tuple[str, ...] = tuple(manifest["index_globs"])
        self.skip_dirs = frozenset(s.lower() for s in manifest["skip_dirs"])
        self.scopes: Tuple[Dict[str, Any], ...] = tuple(dict(s) for s in manifest["scopes"])
        self.min_reader_version = str(manifest["min_reader_version"])
        self.min_writer_version = str(manifest["min_writer_version"])
        self.lang = str(manifest.get("lang") or "auto")
        self.extra_secret_patterns: List[str] = list(manifest.get("extra_secret_patterns") or [])
        self.warnings: List[str] = []
        if not self.cloud_root_available:
            if self.manifest_from_cache:
                self.warnings.append(
                    f"클라우드 폴더({self.cloud_root})에 아직 접근할 수 없어 로컬 매니페스트 캐시로 열었습니다. "
                    "드라이브가 연결되면 자동으로 최신화됩니다."
                )
            else:
                self.warnings.append(
                    f"클라우드 폴더({self.cloud_root})에 접근할 수 없고 로컬 매니페스트 캐시도 없습니다. "
                    "드라이브가 연결된 뒤 AI 앱을 재시작하거나 reindex를 실행하세요."
                )

        # 기기명: 로컬 프로필 → 호스트명
        dn = prof.get("device_name")
        self.device_name = unicodedata.normalize("NFC", dn) if isinstance(dn, str) and dn else default_device_name()

        # 도메인 플러그인: 로컬 프로필에서만 활성화
        cache = prof.get("plugin_cache") or {}
        plugin_paths = dict(cache.get("plugins") or {})
        self.requested_domain_plugin: Optional[str] = manifest.get("domain_plugin")
        local_dp = prof.get("domain_plugin") or "general"
        self.domain_plugin = "general"
        self.domain_plugin_path: Optional[str] = None
        if local_dp != "general":
            if local_dp in plugin_paths:
                self.domain_plugin = local_dp
                self.domain_plugin_path = plugin_paths[local_dp]
            else:
                self.warnings.append(
                    f"domain_plugin '{local_dp}'이(가) 이 PC에 설치·캐시되지 않아 'general'로 강등합니다"
                    " (arodam reindex 실행 시 다시 탐색)."
                )
        req = self.requested_domain_plugin
        if req and req != self.domain_plugin and req != local_dp:
            self.warnings.append(
                f"매니페스트가 domain_plugin '{req}'을(를) 요청했지만, 플러그인 활성화는 로컬 profiles.json에서만 허용됩니다."
            )

        # 시크릿 공급자: 로컬 프로필 승인 + 캐시된 모듈 경로가 있어야 활성
        sp_paths = dict(cache.get("secret_providers") or {})
        self.secret_providers: List[Tuple[str, str]] = []
        for nm in prof.get("secret_providers") or []:
            if nm in sp_paths:
                self.secret_providers.append((nm, sp_paths[nm]))
            else:
                self.warnings.append(f"secret_provider '{nm}'이(가) 캐시되지 않아 건너뜁니다.")
        if manifest.get("secret_providers"):
            self.warnings.append("매니페스트의 secret_providers는 무시됩니다(로컬 profiles.json에서만 활성화).")

        self.reader_error: Optional[str] = None
        self.read_only_reason: Optional[str] = None
        self.schema_error: Optional[str] = unsupported_schema_message(manifest)
        if version_lt(APP_VERSION, self.min_reader_version):
            self.reader_error = (
                f"이 지식 저장소는 Arodam v{self.min_reader_version} 이상에서만 읽을 수 있습니다(현재 v{APP_VERSION})."
            )
        wc = prof.get("writable_canonical")
        if version_lt(APP_VERSION, self.min_writer_version):
            self.read_only_reason = (
                f"쓰기에는 Arodam v{self.min_writer_version} 이상이 필요합니다(현재 v{APP_VERSION}) — 읽기 전용."
            )
            wc = False
        if self.schema_error:  # 상위 schema는 min_*_version 값과 무관하게 읽기·쓰기를 모두 막는다
            self.reader_error = self.schema_error
            self.read_only_reason = self.schema_error
            wc = False
        self.writable_canonical: Optional[bool] = wc

    # --- 파생값 ---------------------------------------------------------------
    @property
    def valid_scopes(self) -> frozenset:
        return frozenset(s["id"] for s in self.scopes)

    @property
    def scope_enum(self) -> List[str]:
        return [s["id"] for s in self.scopes if not s["shared"]] + [s["id"] for s in self.scopes if s["shared"]]

    @property
    def write_allowed(self) -> bool:
        return self.read_only_reason is None

    @property
    def sync_roots(self) -> Tuple[Path, ...]:
        return (self.cloud_root,)

    @property
    def has_doc_roots(self) -> bool:
        return bool(self.doc_roots or self.local_doc_roots)

    def tool_name(self, logical: str) -> str:
        return f"{self.tool_prefix}{logical}"

    def doc_root_paths(self) -> List[Path]:
        return [self.cloud_root / r for r in self.doc_roots] + [Path(x["path"]) for x in self.local_doc_roots]

    def resolved_doc_roots(self) -> List[Tuple[str, Path, bool]]:
        """(root_key, 절대경로, is_local). 로컬 외부 폴더는 '@local/<alias>' 키를 쓴다."""
        out: List[Tuple[str, Path, bool]] = [(r, self.cloud_root / r, False) for r in self.doc_roots]
        for item in self.local_doc_roots:
            out.append((f"{LOCAL_DOC_PREFIX}{item['alias']}", Path(item["path"]), True))
        return out

    def resolve_doc_rel(self, rel: str) -> Optional[Path]:
        """색인 상대경로(클라우드 상대경로 또는 '@local/<alias>/...')를 안전한 절대경로로 해석한다."""
        r = unicodedata.normalize("NFC", (rel or "").strip().replace("\\", "/"))
        if not r:
            return None
        if r.startswith(LOCAL_DOC_PREFIX):
            rest = r[len(LOCAL_DOC_PREFIX):]
            if "/" not in rest:
                alias, sub = rest, ""
            else:
                alias, sub = rest.split("/", 1)
            for item in self.local_doc_roots:
                if item["alias"].lower() == alias.lower():
                    base = Path(item["path"])
                    return base if not sub else _paths.safe_join(base, sub)
            return None
        return _paths.safe_join(self.cloud_root, r)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": APP_VERSION,
            "source": self.source,
            "profile": self.profile_name,
            "cloud_root": str(self.cloud_root),
            "cloud_root_available": self.cloud_root_available,
            "manifest_from_cache": self.manifest_from_cache,
            "kb_root": str(self.kb_root),
            "brain": self.brain,
            "cache_dir": str(self.cache_dir),
            "manifest_path": str(self.manifest_path) if self.manifest_path else None,
            "server_name": self.server_name,
            "tool_prefix": self.tool_prefix,
            "tools": [self.tool_name(t) for t in LOGICAL_TOOLS],
            "scopes": [dict(s) for s in self.scopes],
            "doc_roots": list(self.doc_roots),
            "local_doc_roots": [dict(x) for x in self.local_doc_roots],
            "constitution_files": list(self.constitution_files),
            "local_constitution_files": list(self.local_constitution_files),
            "domain_plugin": self.domain_plugin,
            "requested_domain_plugin": self.requested_domain_plugin,
            "secret_providers": [n for n, _ in self.secret_providers],
            "device_name": self.device_name,
            "lang": self.lang,
            "min_reader_version": self.min_reader_version,
            "min_writer_version": self.min_writer_version,
            "reader_error": self.reader_error,
            "read_only_reason": self.read_only_reason,
            "writable_canonical": self.writable_canonical,
            "manifest_extra_keys": sorted(self.manifest_extra),
            "warnings": list(self.warnings),
        }


def assert_reader_compatible(cfg: ArodamConfig) -> None:
    if cfg.reader_error:
        raise ConfigVersionError(cfg.reader_error)


# ---------------------------------------------------------------------------
# 로딩
# ---------------------------------------------------------------------------

def resolve_manifest_path(cloud_root: Path) -> Path:
    """클라우드 루트의 매니페스트 경로. 기본 ``arodam.manifest.json``이 없고 구 ``saegim.manifest.json``만
    있으면 그 파일을 읽기 호환 폴백으로 돌려준다(둘 다 없으면 기본 이름 경로)."""
    primary = Path(cloud_root) / MANIFEST_NAME
    legacy = Path(cloud_root) / LEGACY_MANIFEST_NAME
    try:
        if not primary.is_file() and legacy.is_file():
            return legacy
    except OSError:
        pass
    return primary


def load_manifest_at(cloud_root: Path, explicit: Optional[Path] = None) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[Path]]:
    path = explicit if explicit is not None else resolve_manifest_path(cloud_root)
    try:
        exists = path.is_file()
    except OSError:
        exists = False
    if not exists:
        merged, extra = validate_manifest({}, "default")
        return merged, extra, None
    raw = _read_json(path, MANIFEST_NAME)
    try:
        merged, extra = validate_manifest(raw, MANIFEST_NAME)
    except ConfigError:
        if unsupported_schema_message(raw) is None:
            raise
        # 상위 schema는 기존 키의 형식도 바뀔 수 있다. 형식 오류 대신 업그레이드 안내가 나가도록 기본값으로 대체한다.
        merged, extra = validate_manifest({"schema": raw["schema"]}, MANIFEST_NAME)
    return merged, extra, path


def assert_schema_supported(cloud_root: Path) -> None:
    """클라우드 루트의 매니페스트가 상위 schema면 ConfigVersionError(파일을 만들거나 고치기 전 사전 점검용)."""
    manifest, _extra, _path = load_manifest_at(cloud_root)
    msg = unsupported_schema_message(manifest)
    if msg:
        raise ConfigVersionError(msg)


def manifest_cache_path(cache_dir: Path) -> Path:
    return Path(cache_dir) / MANIFEST_CACHE_NAME


def _resolve_cache_dir(
    cloud_root: Path,
    profile: Optional[Mapping[str, Any]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Path:
    prof = profile or {}
    if prof.get("index_dir"):
        return _abs_path_field(prof["index_dir"], "profile.index_dir")
    return _paths.cache_dir(_paths.brain_id(cloud_root), env)


def _load_manifest_cache(
    cache_dir: Path,
    cloud_root: Path,
) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """클라우드 드라이브 미연결 시 로컬 cache_dir의 매니페스트 캐시 사본을 재검증해 돌려준다."""
    cpath = manifest_cache_path(cache_dir)
    try:
        if not cpath.is_file() or cpath.stat().st_size > 262_144:
            return None
        data = json.loads(cpath.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    cached_root = data.get("cloud_root")
    raw = data.get("manifest")
    if not isinstance(cached_root, str) or not isinstance(raw, dict):
        return None
    if _paths.norm_path(cached_root) != _paths.norm_path(cloud_root):
        return None
    try:
        return validate_manifest(raw, MANIFEST_CACHE_NAME)
    except ConfigError:
        if unsupported_schema_message(raw) is None:
            return None
        return validate_manifest({"schema": raw["schema"]}, MANIFEST_CACHE_NAME)


def save_manifest_cache(cfg: ArodamConfig) -> bool:
    """매니페스트를 정상 로드했을 때 로컬 cache_dir에 사본을 저장한다(doctor 등 읽기 전용 경로에서는 호출 금지)."""
    if (
        not getattr(cfg, "cloud_root_available", True)
        or getattr(cfg, "manifest_from_cache", False)
        or getattr(cfg, "schema_error", None) is not None
    ):
        return False
    if getattr(cfg, "manifest_path", None) is None or getattr(cfg, "cache_dir", None) is None:
        return False
    target = manifest_cache_path(cfg.cache_dir)
    try:
        _paths.assert_not_in_sync_dir(target, cfg.sync_roots, what="매니페스트 캐시")
        raw_manifest: Dict[str, Any] = {**cfg.manifest, **cfg.manifest_extra}
        if target.is_file():
            try:
                old = json.loads(target.read_text(encoding="utf-8-sig"))
                if (
                    isinstance(old, dict)
                    and old.get("cloud_root") == str(cfg.cloud_root)
                    and old.get("manifest") == raw_manifest
                ):
                    return True
            except (OSError, ValueError):
                pass
        payload = {
            "schema": 1,
            "cached_at": _paths.utc_now_iso(),
            "cloud_root": str(cfg.cloud_root),
            "manifest": raw_manifest,
        }
        _paths.atomic_write_text(target, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return True
    except (OSError, ValueError, _paths.SyncDirError):
        return False


def build_config(
    cloud_root: Path,
    *,
    source: str,
    home: Path,
    profile_name: Optional[str] = None,
    profile: Optional[Dict[str, Any]] = None,
    manifest_path: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> ArodamConfig:
    cloud_ok = _paths._is_dir(Path(cloud_root))
    manifest_from_cache = False
    if cloud_ok or manifest_path is not None:
        manifest, extra, mpath = load_manifest_at(cloud_root, manifest_path)
        if mpath is None and manifest_path is None and not _paths._is_dir(Path(cloud_root) / manifest["knowledge_rel"]):
            cached = _load_manifest_cache(_resolve_cache_dir(cloud_root, profile, env), cloud_root)
            if cached is not None:
                manifest, extra = cached
                manifest_from_cache = True
                cloud_ok = False
    else:
        cached = _load_manifest_cache(_resolve_cache_dir(cloud_root, profile, env), cloud_root)
        if cached is not None:
            manifest, extra = cached
            manifest_from_cache = True
            mpath = None
        else:
            manifest, extra = validate_manifest({}, "default")
            mpath = None
    return ArodamConfig(
        source=source,
        cloud_root=cloud_root,
        manifest=manifest,
        manifest_extra=extra,
        manifest_path=mpath,
        profile_name=profile_name,
        profile=profile,
        home=home,
        env=env,
        cloud_root_available=cloud_ok,
        manifest_from_cache=manifest_from_cache,
    )


def _from_profile(data: Dict[str, Any], name: str, home: Path, source: str, env: Optional[Mapping[str, str]]) -> ArodamConfig:
    prof = data["profiles"].get(name)
    if prof is None:
        raise ConfigError(f"profiles.json에 '{name}' 프로필이 없습니다.")
    root = _abs_path_field(prof.get("cloud_root"), f"profiles.{name}.cloud_root")
    return build_config(root, source=source, home=home, profile_name=name, profile=prof, env=env)


def find_marker(start: Union[str, Path]) -> Optional[Path]:
    try:
        cur = Path(start).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    for _ in range(MAX_MARKER_DEPTH):
        for nm in MARKER_NAMES:
            cand = cur / nm
            try:
                if cand.is_file():
                    return cand
            except OSError:
                continue
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def load_config(
    config_path: Optional[Union[str, Path]] = None,
    profile: Optional[str] = None,
    cwd: Optional[Union[str, Path]] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
    allow_reader_error: bool = False,
) -> ArodamConfig:
    """우선순위: ① 명시 설정 파일/프로필 ② cwd 상향 마커 ③ active_profile. 없으면 ConfigError.

    매니페스트 schema가 ``MAX_SUPPORTED_SCHEMA``보다 크면 ConfigVersionError를 낸다. 진단(``arodam doctor``)만
    ``allow_reader_error=True``로 열어 ``reader_error``를 보고한다. ``min_reader_version`` 미달은 종전대로
    예외 없이 ``reader_error``에 기록되며 ``assert_reader_compatible``이 막는다.
    """
    cfg = _resolve_config(config_path, profile, cwd, env)
    if cfg.schema_error and not allow_reader_error:
        raise ConfigVersionError(cfg.schema_error)
    return cfg


def _resolve_config(
    config_path: Optional[Union[str, Path]],
    profile: Optional[str],
    cwd: Optional[Union[str, Path]],
    env: Optional[Mapping[str, str]],
) -> ArodamConfig:
    e = os.environ if env is None else env
    home = _paths.arodam_home(e)
    cfg_src = str(config_path).strip() if config_path else (e.get(ENV_CONFIG) or "").strip()
    prof_name = (profile or e.get(ENV_PROFILE) or "").strip() or None

    if cfg_src:
        p = Path(cfg_src).expanduser()
        data = _read_json(p, "설정 파일")
        if isinstance(data, dict) and isinstance(data.get("profiles"), dict):
            prof_data = load_profiles(home, explicit=p)
            assert prof_data is not None
            name = prof_name or prof_data.get("active_profile")
            if not name:
                raise ConfigError(f"설정 파일에 사용할 프로필이 지정되지 않았습니다: {p}")
            return _from_profile(prof_data, name, home, "explicit", e)
        return build_config(p.parent, source="explicit", home=home, manifest_path=p, env=e)

    profiles = load_profiles(home)
    if prof_name:
        if profiles is None:
            raise ConfigError(f"프로필 '{prof_name}'을(를) 찾을 수 없습니다(profiles.json 없음).")
        return _from_profile(profiles, prof_name, home, "explicit", e)

    marker = find_marker(cwd if cwd is not None else os.getcwd())
    if marker is not None:
        root = marker.parent
        wanted: Optional[str] = None
        if marker.name == MARKER_NAME:
            try:
                mk = _read_json(marker, MARKER_NAME)
                if isinstance(mk, dict) and isinstance(mk.get("profile"), str):
                    wanted = mk["profile"].strip() or None
            except ConfigError:
                wanted = None
        if profiles is not None:
            if wanted and wanted in profiles["profiles"]:
                return _from_profile(profiles, wanted, home, "marker_profile", e)
            root_n = _paths.norm_path(root)
            for name in sorted(profiles["profiles"]):
                if _paths.norm_path(profiles["profiles"][name]["cloud_root"]) == root_n:
                    return _from_profile(profiles, name, home, "marker_profile", e)
        return build_config(root, source="marker", home=home, env=e)

    if profiles is not None and profiles.get("active_profile"):
        return _from_profile(profiles, str(profiles["active_profile"]), home, "active_profile", e)

    raise ConfigError(
        "Arodam 브레인을 찾지 못했습니다. profiles.json의 active_profile, ARODAM_PROFILE, "
        "또는 클라우드 루트의 arodam.manifest.json 마커가 필요합니다."
    )
