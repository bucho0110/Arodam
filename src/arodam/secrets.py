"""범용 시크릿 스캐너 (Tier 1 · 표준 라이브러리 전용).

1차: 알려진 토큰 형식·할당문·URL 쿼리 정규식
2차: 매니페스트 ``extra_secret_patterns`` (데이터 전용 정규식)
3차: 로컬 프로필에서 승인된 시크릿 공급자(``arodam.secret_providers`` entry point를 ``reindex``/``connect``
     시점에 해석해 캐시한 모듈 경로)가 돌려주는 실제 값 대조

찾은 값·항목명은 절대 출력하지 않는다(규칙 이름 · 필드 · 줄 번호만).
"""

from __future__ import annotations

import importlib
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

MIN_PROVIDER_SECRET_LEN = 8
ENTRY_POINT_GROUP = "arodam.secret_providers"

_TOKEN_RULES: Tuple[Tuple[str, "re.Pattern[str]"], ...] = (
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("llm_api_key", re.compile(r"\bsk-(?:[A-Za-z0-9_-]{2,16}-)?[A-Za-z0-9_-]{24,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{20,}=*")),
    ("basic_auth_url", re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s:/@]+:[^\s@/]{3,}@")),
)

_ASSIGN_EN = re.compile(
    r"(?i)\b(?P<key>password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|token)"
    r"\s*[:=]\s*(?P<val>[\"']?[^\s\"',;]{6,}[\"']?)"
)
_ASSIGN_KO = re.compile(r"(?P<key>비밀번호|비번|암호|토큰|인증키|접속키)\s*[:=은는]\s*(?P<val>\S{6,})")
_URL_QUERY = re.compile(r"(?i)[?&](?:token|key|apikey|api_key|secret|password|sig|signature)=([^&\s#]{8,})")

_SAFE_VALUE = re.compile(
    r"(?i)^[\"']?(?:<[^>]+>|\[[^\]]+\]|\{[^}]+\}|\$\{?[\w.-]+\}?|%[\w.-]+%|\*+|x{3,}|\.{3,}|"
    r"none|null|true|false|example|sample|placeholder|changeme|redacted|your[_-]?\w*|env\.[\w.]+)[\"']?$"
)
_FUNC_CALL = re.compile(r"^[A-Za-z_][\w.]*\(.*\)?$")


def _is_suspicious_value(val: str) -> bool:
    v = val.strip().strip("\"'")
    if len(v) < 6 or _SAFE_VALUE.match(v) or _FUNC_CALL.match(v):
        return False
    # 단순 단어(소문자 영문만)는 설명문일 가능성이 높다
    if re.fullmatch(r"[a-z]+", v):
        return False
    return True


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


class ProviderSet:
    """로컬 승인된 시크릿 공급자 묶음. 공급자는 '실제 시크릿 문자열 목록'을 돌려주는 호출 가능 객체다."""

    def __init__(self, providers: Sequence[Tuple[str, Callable[[], Iterable[str]]]] = ()) -> None:
        self._providers = list(providers)
        self._load_errors: List[str] = []
        self.errors: List[str] = []

    @classmethod
    def from_module_paths(cls, items: Sequence[Tuple[str, str]]) -> "ProviderSet":
        """('이름', '모듈:속성') 목록을 import한다(entry_points 스캔 없음)."""
        loaded: List[Tuple[str, Callable[[], Iterable[str]]]] = []
        errors: List[str] = []
        for name, path in items:
            try:
                mod_name, attr = path.split(":", 1)
                obj: Any = importlib.import_module(mod_name)
                for part in attr.split("."):
                    obj = getattr(obj, part)
                if not callable(obj):
                    raise TypeError("not callable")
                loaded.append((name, obj))
            except Exception as exc:  # 공급자 오류는 저장을 막지 않고 경고로 남긴다
                errors.append(f"{name}: {type(exc).__name__}")
        ps = cls(loaded)
        ps._load_errors = list(errors)
        ps.errors = list(errors)
        return ps

    def values(self) -> List[str]:
        """매 호출 시 공급자에서 최신 시크릿 목록을 조회한다(공급자 자체 mtime 캐시 활용 · 오류 누적 방지)."""
        vals: List[str] = []
        run_errors: List[str] = []
        for name, fn in self._providers:
            try:
                for v in fn() or ():
                    if isinstance(v, str) and len(v) >= MIN_PROVIDER_SECRET_LEN:
                        vals.append(v)
            except Exception as exc:
                run_errors.append(f"{name}: {type(exc).__name__}")
        self.errors = list(self._load_errors) + run_errors
        return vals

    def __len__(self) -> int:
        return len(self._providers)


def discover_secret_providers() -> Dict[str, str]:
    """설치된 ``arodam.secret_providers`` entry point → {'이름': '모듈:속성'} (connect/reindex 전용)."""
    from importlib.metadata import entry_points

    out: Dict[str, str] = {}
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        out[ep.name] = ep.value
    return out


def scan_secrets(
    fields: Sequence[Tuple[str, str]],
    extra_patterns: Sequence[str] = (),
    providers: Optional[ProviderSet] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """(필드명, 텍스트) 목록을 검사해 (발견 목록, 경고 목록)을 돌려준다. 값은 결과에 넣지 않는다."""
    findings: List[Dict[str, Any]] = []
    warnings: List[str] = []
    extra_rx = []
    for i, pat in enumerate(extra_patterns or ()):
        try:
            extra_rx.append((f"extra_{i}", re.compile(pat)))
        except re.error:
            warnings.append(f"extra_secret_patterns[{i}] 컴파일 실패 — 건너뜀")
    prov_vals = providers.values() if providers is not None else []
    if providers is not None and providers.errors:
        warnings.extend(f"secret_provider 오류: {e}" for e in providers.errors)

    for field, text in fields:
        if not isinstance(text, str) or not text:
            continue
        for rule, rx in _TOKEN_RULES:
            for m in rx.finditer(text):
                findings.append({"rule": rule, "field": field, "line": _line_of(text, m.start())})
        for rx, rule in ((_ASSIGN_EN, "assignment"), (_ASSIGN_KO, "assignment_ko")):
            for m in rx.finditer(text):
                if _is_suspicious_value(m.group("val")):
                    findings.append({"rule": rule, "field": field, "line": _line_of(text, m.start())})
        for m in _URL_QUERY.finditer(text):
            if _is_suspicious_value(m.group(1)):
                findings.append({"rule": "url_query_secret", "field": field, "line": _line_of(text, m.start())})
        for rule, rx in extra_rx:
            for m in rx.finditer(text):
                findings.append({"rule": rule, "field": field, "line": _line_of(text, m.start())})
        for v in prov_vals:
            pos = text.find(v)
            if pos != -1:
                findings.append({"rule": "provider_value", "field": field, "line": _line_of(text, pos)})
    return findings, warnings
