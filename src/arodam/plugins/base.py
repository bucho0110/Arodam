"""도메인 플러그인 안정 인터페이스 (Tier 1 · 표준 라이브러리 전용).

매뉴얼 색인(manuals)과 검색(manual_search)은 도메인 지식을 하드코딩하지 않고 이 인터페이스로 위임한다.
외부 플러그인은 ``arodam.plugins`` entry point로 ``DomainPlugin`` 하위 클래스(또는 인스턴스)를 노출한다.

API_VERSION이 바뀌지 않는 한 아래 메서드 이름·인자·반환 형식은 호환을 유지한다.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Collection, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

API_VERSION = 1

# 한국어 조사·어미(언어 공통 규칙이므로 기본값으로 둔다 · 긴 것부터 검사)
DEFAULT_PARTICLES: Tuple[str, ...] = (
    "에서는", "으로는", "에게서", "이라는", "까지는", "부터는",
    "에서", "으로", "에게", "까지", "부터", "보다", "처럼", "이라", "라는", "하고",
    "은", "는", "이", "가", "을", "를", "의", "에", "와", "과", "도", "로", "만",
)
# 요청·질문에만 쓰이고 문서·노트를 가르는 힘이 없는 말(검색어가 이것뿐이면 그대로 쓴다)
KO_ASK_WORDS = frozenset((
    "방법 어떻게 어떡해 어디 어디서 언제 왜 뭐 뭘 뭐야 무엇 얼마 얼마나 얼마야 몇 이유 해 해줘 해도 해야 하는 하는데 하면 돼 되나 되나요 될까 "
    "안돼 안되는 있어 있나 있는 없나 알려줘 찾아줘 보여줘 봐줘 정리해줘 확인해줘 좀 것 거 걸 때 할 수 그 이 저 및 더 다시 "
    "how what when where why which the a an to of in is do does can i"
).split())
_RE_HANGUL_END = re.compile(r"[가-힣]$")
_RE_COMPARE = re.compile(r"(?i)(?:\b(?:compare|comparison|previous|prior|old(?:er)?|diff)\b|비교|이전|구버전|개정\s*전|달라진)")


def base_meta(
    category: str,
    tier: int = 2,
    version_role: str = "current",
    badge: str = "",
    pair_key: str = "",
    gate: str = "",
    code: str = "",
) -> Dict[str, Any]:
    """분류 결과 dict(키 순서 고정)."""
    return {
        "category": category,
        "tier": int(tier),
        "version_role": version_role,
        "badge": badge,
        "pair_key": pair_key,
        "gate": gate,
        "code": code,
    }


class DomainPlugin:
    """도메인 플러그인 공통 기반. 하위 클래스는 classify()를 반드시 구현한다."""

    api_version: int = API_VERSION
    name: str = "base"
    title: str = "base"
    categories: Tuple[str, ...] = ()
    asymmetric_terms: FrozenSet[str] = frozenset()
    particles: Tuple[str, ...] = DEFAULT_PARTICLES

    # --- 색인 ---------------------------------------------------------------
    def classify(self, rel_path: str) -> Dict[str, Any]:
        """클라우드 루트 기준 posix 상대경로 → base_meta() 형식 dict."""
        raise NotImplementedError

    def special_chunks(self, rel_path: str, text: str, meta: Mapping[str, Any]) -> Optional[List[Dict[str, Any]]]:
        """기본 파서 대신 쓸 청크 목록 [{heading, breadcrumb, line_start, line_end, body}] (없으면 None)."""
        return None

    def code_aliases(self, code: str) -> str:
        """문서 코드별 검색 보조 별칭(없으면 빈 문자열)."""
        return ""

    def canonicalize_code(self, code: str) -> str:
        return " ".join((code or "").strip().split())

    def virtual_scan_entries(self, ws_root: Path) -> List[Dict[str, Any]]:
        """본문 없는 원본(스캔본 등)에 대한 가상 안내 행 [{rel_path, title, body, category, badge}]."""
        return []

    def toc_names(self) -> Sequence[str]:
        """목차 문서로 볼 파일 이름(소문자)."""
        return ()

    def toc_parent(self, rel_path: str, existing_paths: Collection[str]) -> Optional[str]:
        """(선택 훅) 성도 목차 계층에서 rel_path의 상위 목차 문서 경로.

        ``existing_paths``(색인된 참고 문서 rel_path 모음) 안의 경로를 돌려주면 그 문서 아래로 잇는다.
        None이면 코어가 같은 폴더 → 상위 폴더의 목차 문서(``toc_names()`` · ``00_INDEX_*.md`` 등)로 폴백한다.
        """
        return None

    # --- 검색 ---------------------------------------------------------------
    def extract_codes(self, query: str) -> List[str]:
        """질의에서 도메인 문서 코드(조문 번호 등)를 뽑는다(기본: 없음)."""
        return []

    def want_prior_comparison(self, query: str) -> bool:
        """질의가 이전 판·구버전 비교를 원하는지."""
        return bool(_RE_COMPARE.search(query or ""))

    def is_compare_query(self, query: str) -> bool:
        """prior_ref 문서를 기본 검색에 자동 노출할지(비교 동사 또는 ``prior_pairs()``에 등록된 판 식별자)."""
        q = query or ""
        if self.want_prior_comparison(q):
            return True
        try:
            pairs = self.prior_pairs() or {}
        except Exception:  # noqa: BLE001 — 플러그인 오류는 비교 아님으로
            return False
        for ident in pairs:
            s = str(ident or "").strip()
            if s and re.search(r"(?<![0-9A-Za-z])" + re.escape(s) + r"(?![0-9A-Za-z])", q):
                return True
        return False

    def prior_pairs(self) -> Mapping[str, str]:
        """연도·판 식별자 → 짝 문서 키(구버전 대조용 · 기본 없음)."""
        return {}

    def gate_patterns(self) -> Sequence[Tuple[str, "re.Pattern[str]"]]:
        """(게이트 이름, 정규식) — 질의가 맞으면 해당 gate 값 문서를 우선한다(기본 없음)."""
        return ()

    def strip_particles(self, token: str) -> str:
        """한국어 조사를 떼어 낸 검색어(2글자 미만이 되면 원형 유지)."""
        if not _RE_HANGUL_END.search(token or ""):
            return token
        for p in self.particles:
            if token.endswith(p) and len(token) - len(p) >= 2:
                return token[: -len(p)]
        return token

    def describe(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "api_version": self.api_version,
            "categories": list(self.categories),
            "asymmetric_terms": sorted(self.asymmetric_terms),
        }
