"""기본 도메인 플러그인 ``general`` (Tier 1 · 특정 업무 도메인 지식 없음).

폴더·파일명만으로 문서를 분류한다.
- 목차: README.md · INDEX.md · 00_INDEX_*.md · 00_목차.md → version_role="toc", tier=3
- 구버전·보관본(prior_ref): ``is_prior_ref_path()`` — 도메인 플러그인도 폴백으로 재사용할 수 있는 공개 함수
  · 한글 표식(구버전·구기준·구판·이전버전·폐기·개정전)은 앞뒤가 한글·영문자가 아닌 경계(폴더명 전체 ·
    괄호 태그 ``(구버전)`` · ``_구판`` 같은 구분자 토큰)에서만 인정한다.
  · 영문 표식(archive·archived·deprecated·legacy·obsolete)은 구분자(``_ - . 공백 괄호 /``)로 둘러싸인 단어,
    ``old``는 세그먼트 전체 · 끝 토큰(``_old`` · ``-old``) · 괄호 태그 ``(old)``에서만 인정한다.
  · ``이전설치`` · ``폐기물`` · ``folder_old_style`` · ``threshold`` · ``golden`` · ``bold`` 같은 단어 속 부분
    일치는 오탐으로 보고 제외한다.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any, Dict, FrozenSet, Sequence, Tuple

from .base import DomainPlugin, base_meta

TOC_FILENAMES = frozenset({"readme.md", "index.md", "00_목차.md"})
RE_TOC_INDEX = re.compile(r"^00_index_.*\.md$", re.I)

PRIOR_KO_WORDS: Tuple[str, ...] = ("이전버전", "구버전", "구기준", "개정전", "구판", "폐기")
PRIOR_EN_WORDS: Tuple[str, ...] = ("archived", "archive", "deprecated", "legacy", "obsolete")
PRIOR_EN_SUFFIX_ONLY: Tuple[str, ...] = ("old",)

_KO_ALT = "|".join(PRIOR_KO_WORDS)
_EN_ALT = "|".join(PRIOR_EN_WORDS)
_OLD_ALT = "|".join(PRIOR_EN_SUFFIX_ONLY)
# 한글: 앞뒤가 한글·영문자가 아니어야 한다(숫자·구분자·괄호·세그먼트 경계는 허용 — '2018구판' · '(구버전)')
RE_PRIOR_KO = re.compile(r"(?<![가-힣A-Za-z])(?:" + _KO_ALT + r")(?![가-힣A-Za-z])")
# 영문(소문자로 비교): 영숫자가 붙지 않은 독립 단어
RE_PRIOR_EN = re.compile(r"(?<![a-z0-9])(?:" + _EN_ALT + r")(?![a-z0-9])")
# old: 세그먼트 전체 · 괄호 태그 · 구분자 뒤 끝 토큰만
RE_PRIOR_OLD = re.compile(
    r"^(?:" + _OLD_ALT + r")$"
    r"|[\(\[](?:" + _OLD_ALT + r")[\)\]]"
    r"|[_\-\s.](?:" + _OLD_ALT + r")$"
)
RE_FILE_EXT = re.compile(r"\.[A-Za-z0-9]{1,8}$")


def _segment_is_prior(seg: str, is_dir: bool) -> bool:
    stem = seg if is_dir else RE_FILE_EXT.sub("", seg)
    if not stem:
        return False
    if RE_PRIOR_KO.search(stem):
        return True
    low = stem.lower()
    return bool(RE_PRIOR_EN.search(low) or RE_PRIOR_OLD.search(low))


def is_prior_ref_path(rel_path: str) -> bool:
    """경로(폴더·파일명)에 엄격한 구버전·보관본 표식이 있으면 True (도메인 중립 공개 함수)."""
    parts = [p for p in str(rel_path or "").replace("\\", "/").split("/") if p]
    return any(_segment_is_prior(seg, is_dir=(i < len(parts) - 1)) for i, seg in enumerate(parts))


def is_toc_file(rel_path: str) -> bool:
    low = PurePosixPath(str(rel_path).replace("\\", "/")).name.lower()
    return low in TOC_FILENAMES or bool(RE_TOC_INDEX.match(low))


class GeneralPlugin(DomainPlugin):
    """도메인 중립 범용 분류."""

    name = "general"
    title = "General"
    categories: Tuple[str, ...] = ("docs",)
    asymmetric_terms: FrozenSet[str] = frozenset()

    def classify(self, rel_path: str) -> Dict[str, Any]:
        if is_toc_file(rel_path):
            return base_meta("docs", tier=3, version_role="toc", badge="TOC")
        if is_prior_ref_path(rel_path):
            return base_meta("docs", tier=2, version_role="prior_ref", badge="PRIOR")
        return base_meta("docs", tier=2, version_role="current")

    def toc_names(self) -> Sequence[str]:
        return tuple(sorted(TOC_FILENAMES))
