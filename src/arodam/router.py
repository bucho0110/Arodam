"""2단 프롬프트 라우터 (Tier 3 · 표준 라이브러리 전용).

- 1단: 로컬 검증 캐시 ``routing_rules.cache.json``의 규칙으로 프롬프트 의도를 점수화
- 2단: 로컬 매뉴얼 색인(읽기 전용)에서 포인터(제목 · breadcrumb · 상대경로)만 뽑아 안내
- 클라우드(드라이브) 파일은 읽지 않는다. 캐시 동기화는 hooks 세션 시작 단계가 맡는다.
- 외부 문서 본문은 절대 주입하지 않는다. 포인터 문자열도 60자 절단 + 제어·제로폭·Unicode Tags·
  마크다운 명령 패턴 제거 후 출력한다.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

RULES_SCHEMA_VERSION = 2
MAX_ROUTES = 64
MAX_TERMS_PER_ROUTE = 200
MAX_TERM_LEN = 60
MAX_PATTERNS_PER_ROUTE = 16
MAX_PATTERN_LEN = 200
MAX_RULES_BYTES = 512 * 1024
MAX_PROMPT_SCAN_CHARS = 600
POINTER_MAX = 60
SEEN_TTL_SEC = 7 * 86400
SEEN_MAX_SESSIONS = 200
MAX_ROUTES_SHOWN = 2
MAX_POINTERS = 3
MIN_POINTER_SCORE = 25.0  # 질문과 거의 겹치지 않는 절은 가리키지 않는다(엉뚱한 포인터는 읽는 비용만 늘린다)
POINTER_RELATIVE_CUT = 0.75  # 첫 포인터보다 한참 못 미치는 것도 뺀다
MAX_SEEDS = 3
RE_ROUTE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
MAX_HOW_TO_LEN = 400
MAX_WEIGHT = 20.0

# 포인터 위생
_RE_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_RE_INVISIBLE = re.compile(
    "[\u200b-\u200f\u2028-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u00ad\u180e\u034f\ufff9-\ufffb"
    "\U000E0000-\U000E007F]"
)
_RE_MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_RE_HTML_TAG = re.compile(r"<[^>]{0,200}>")
_RE_MD_CMD = re.compile(r"(?:^|\s)(?:#{1,6}|>+|[-*+]\s|\d+\.\s)")
_RE_BRACKETS = re.compile(r"[`()\[\]{}<>|*~#\\$!]")
_RE_SPACES = re.compile(r"\s+")
_RE_PASTE_BLOCK = re.compile(
    r"<(pasted_content|system_message|context_summary|system-reminder)\b[^>]*>[\s\S]*?</\1>", re.I
)
_RE_CODE_FENCE = re.compile(r"```[\s\S]*?```")
_RE_TOKEN = re.compile(r"[가-힣A-Za-z0-9._-]+")


class RulesError(ValueError):
    """routing_rules.json 스키마 위반."""


# ---------------------------------------------------------------------------
# 규칙 검증
# ---------------------------------------------------------------------------

def _str_list(val: Any, field: str, max_items: int = MAX_TERMS_PER_ROUTE, max_len: int = MAX_TERM_LEN) -> List[str]:
    if val is None:
        return []
    if not isinstance(val, list) or len(val) > max_items:
        raise RulesError(f"{field}: 최대 {max_items}개의 문자열 목록이어야 합니다.")
    out = []
    for i, x in enumerate(val):
        if not isinstance(x, str) or not x.strip() or len(x) > max_len or _RE_CTRL.search(x):
            raise RulesError(f"{field}[{i}]: 1~{max_len}자 문자열이어야 합니다.")
        out.append(unicodedata.normalize("NFC", x.strip()))
    return out


def _weighted_terms(val: Any, field: str, default_weight: float = 1.0) -> Dict[str, float]:
    """문자열 목록(가중치 기본값) 또는 {용어: 가중치} 객체 → {용어: 가중치}(0~MAX_WEIGHT로 자름)."""
    if val is None:
        return {}
    if isinstance(val, list):
        return {t: float(default_weight) for t in _str_list(val, field)}
    if not isinstance(val, dict) or len(val) > MAX_TERMS_PER_ROUTE:
        raise RulesError(f"{field}: 문자열 목록 또는 최대 {MAX_TERMS_PER_ROUTE}개 {{용어: 가중치}} 객체여야 합니다.")
    out: Dict[str, float] = {}
    for k, v in val.items():
        term = _str_list([k], f"{field}.key")[0]
        try:
            w = float(v)
        except (TypeError, ValueError):
            raise RulesError(f"{field}[{k!r}]: 가중치는 숫자여야 합니다.") from None
        if not math.isfinite(w):
            raise RulesError(f"{field}[{k!r}]: 가중치는 유한한 숫자여야 합니다.")
        out[term] = max(0.0, min(w, MAX_WEIGHT))
    return out


def _opt_str(val: Any, max_len: int) -> Optional[str]:
    if not isinstance(val, str) or not val.strip():
        return None
    s = _RE_CTRL.sub(" ", unicodedata.normalize("NFC", val)).strip()
    return s[:max_len]


def validate_rules(obj: Any) -> Dict[str, Any]:
    """데이터 전용 규칙 파일 검증(schema_version==2 · 규칙 수 · 정규식 길이 상한) → 정규화본.

    기본 필드(keywords 목록 · domain_terms · patterns · intents · tools …)에 더해, 풍부한 도메인 규칙 파일의
    선택 필드도 받는다: keywords/phrase_keywords/negative_keywords의 {용어: 가중치} 객체, strong_lookup_words,
    intent_bonus, veto_object_words, require_context_for_cleanup, how_to_search, preferred_mode, description.
    모르는 키는 무시한다(fail-open이 아니라 '선택 필드 관용').
    """
    if not isinstance(obj, dict):
        raise RulesError("규칙 파일 최상위는 객체여야 합니다.")
    sv = obj.get("schema_version")
    if isinstance(sv, str) and sv.strip().isdigit():
        sv = int(sv.strip())
    if sv != RULES_SCHEMA_VERSION:
        raise RulesError(f"schema_version은 {RULES_SCHEMA_VERSION}이어야 합니다.")
    routes = obj.get("routes")
    if not isinstance(routes, list) or not routes or len(routes) > MAX_ROUTES:
        raise RulesError(f"routes: 1~{MAX_ROUTES}개의 목록이어야 합니다.")
    intent_groups: Dict[str, List[str]] = {}
    ig = obj.get("intent_groups") or {}
    if not isinstance(ig, dict) or len(ig) > 16:
        raise RulesError("intent_groups: 최대 16개 그룹의 객체여야 합니다.")
    for k, v in ig.items():
        if not RE_ROUTE_ID.match(str(k)):
            raise RulesError(f"intent_groups 키 형식 오류: {k!r}")
        intent_groups[str(k)] = _str_list(v, f"intent_groups.{k}")
    norm_routes: List[Dict[str, Any]] = []
    seen_ids = set()
    for i, r in enumerate(routes):
        f = f"routes[{i}]"
        if not isinstance(r, dict):
            raise RulesError(f"{f}: 객체여야 합니다.")
        rid = r.get("id")
        if not isinstance(rid, str) or not RE_ROUTE_ID.match(rid) or rid in seen_ids:
            raise RulesError(f"{f}.id: 고유한 1~40자 식별자여야 합니다.")
        seen_ids.add(rid)
        title = r.get("title", rid)
        if not isinstance(title, str) or len(title) > 120:
            raise RulesError(f"{f}.title: 120자 이하 문자열이어야 합니다.")
        patterns = _str_list(r.get("patterns"), f"{f}.patterns", MAX_PATTERNS_PER_ROUTE, MAX_PATTERN_LEN)
        for j, pat in enumerate(patterns):
            try:
                re.compile(pat)
            except re.error:
                raise RulesError(f"{f}.patterns[{j}]: 정규식 오류.") from None
        try:
            threshold = float(r.get("threshold", 2.0))
            weight = float(r.get("domain_weight", 1.0))
            if not (math.isfinite(threshold) and math.isfinite(weight)):
                raise ValueError("finite")
        except (TypeError, ValueError):
            raise RulesError(f"{f}: threshold/domain_weight는 숫자여야 합니다.") from None
        intents = _str_list(r.get("intents"), f"{f}.intents", 8, 40)
        for it in intents:
            if it not in intent_groups:
                raise RulesError(f"{f}.intents: 정의되지 않은 의도 그룹 {it!r}")
        # 정규화본(캐시)을 다시 검증해도 가중치가 유지되도록 keyword_weights를 우선한다(멱등)
        from_cache = isinstance(r.get("keyword_weights"), dict)
        kw_raw = r.get("keyword_weights") if from_cache else r.get("keywords")
        kw_weights = _weighted_terms(kw_raw, f"{f}.keywords")
        weighted = (r.get("weighted") is True) if from_cache else isinstance(kw_raw, dict)
        ib_raw = r.get("intent_bonus") or {}
        if not isinstance(ib_raw, dict) or len(ib_raw) > 16:
            raise RulesError(f"{f}.intent_bonus: 최대 16개 {{의도: 가산점}} 객체여야 합니다.")
        intent_bonus: Dict[str, float] = {}
        for k, v in ib_raw.items():
            try:
                bonus = float(v)
                if not math.isfinite(bonus):
                    raise ValueError("finite")
                intent_bonus[str(k)] = max(-MAX_WEIGHT, min(bonus, MAX_WEIGHT))
            except (TypeError, ValueError):
                raise RulesError(f"{f}.intent_bonus[{k!r}]: 숫자여야 합니다.") from None
        tools_raw = r.get("tools")
        tools = [t for t in _str_list(tools_raw, f"{f}.tools", 4, 20) if t in ("search", "manual", "read", "inbox")]
        if not tools:
            tools = ["manual", "search"] if (tools_raw is None and isinstance(r.get("manual_category"), str)
                                             and weighted) else ["search"]
        norm_routes.append({
            "id": rid,
            "title": title,
            "threshold": max(0.5, min(threshold, 50.0)),
            "keywords": list(kw_weights),
            "keyword_weights": kw_weights,
            "weighted": weighted,
            "phrase_keywords": _weighted_terms(r.get("phrase_keywords"), f"{f}.phrase_keywords", 1.5),
            "negative_keywords": _weighted_terms(r.get("negative_keywords"), f"{f}.negative_keywords"),
            "strong_lookup_words": _str_list(r.get("strong_lookup_words"), f"{f}.strong_lookup_words"),
            "veto_object_words": _str_list(r.get("veto_object_words"), f"{f}.veto_object_words"),
            "require_context_for_cleanup": _str_list(r.get("require_context_for_cleanup"), f"{f}.require_context_for_cleanup"),
            "intent_bonus": intent_bonus,
            "how_to_search": _opt_str(r.get("how_to_search"), MAX_HOW_TO_LEN),
            "preferred_mode": _opt_str(r.get("preferred_mode"), 40),
            "domain_terms": _str_list(r.get("domain_terms"), f"{f}.domain_terms"),
            "domain_weight": max(0.0, min(weight, 10.0)),
            "patterns": patterns,
            "intents": intents,
            "kb_scope": r.get("kb_scope") if isinstance(r.get("kb_scope"), str) else None,
            "manual_category": r.get("manual_category") if isinstance(r.get("manual_category"), str) else None,
            "primary_paths": _str_list(r.get("primary_paths"), f"{f}.primary_paths", 32, 200),
            "seed_memories": _str_list(r.get("seed_memories"), f"{f}.seed_memories", 32, 120),
            "tools": tools,
        })
    return {
        "schema_version": RULES_SCHEMA_VERSION,
        "stopwords_exact": _str_list(obj.get("stopwords_exact"), "stopwords_exact", 400, 40),
        "intent_groups": intent_groups,
        "routes": norm_routes,
    }


def load_rules_cache(cache_path: Path) -> Optional[Dict[str, Any]]:
    """로컬 캐시만 읽는다(캐시 파일은 hooks가 검증 후 기록한 {'rules': ..., 'source_sha256': ...})."""
    try:
        st = cache_path.stat()
        if st.st_size > MAX_RULES_BYTES * 2:
            return None
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rules = data.get("rules") if isinstance(data, dict) else None
    try:
        return validate_rules(rules)
    except RulesError:
        return None


# ---------------------------------------------------------------------------
# 포인터 위생
# ---------------------------------------------------------------------------

def sanitize_pointer(text: Any, max_chars: int = POINTER_MAX) -> str:
    """외부 문서 유래 문자열(제목·breadcrumb·경로)을 안전한 한 줄 포인터로 만든다."""
    s = unicodedata.normalize("NFC", str(text or ""))
    s = _RE_INVISIBLE.sub("", s)
    s = _RE_CTRL.sub(" ", s)
    s = _RE_MD_LINK.sub(lambda m: m.group(1), s)
    s = _RE_HTML_TAG.sub(" ", s)
    s = _RE_MD_CMD.sub(" ", s)
    s = _RE_BRACKETS.sub(" ", s)
    s = _RE_SPACES.sub(" ", s).strip()
    if len(s) > max_chars:
        s = s[: max_chars - 1].rstrip() + "…"
    return s


def sanitize_guide(text: Any, max_chars: int) -> str:
    """규칙 파일에 사용자가 직접 쓴 안내문. 폴더 표기([YYMMDD])·괄호 설명은 보존하고 위험 문자만 뺀다."""
    s = _RE_CTRL.sub(" ", _RE_INVISIBLE.sub("", unicodedata.normalize("NFC", str(text or ""))))
    s = _RE_HTML_TAG.sub(" ", _RE_MD_LINK.sub(lambda m: m.group(1), s))
    s = _RE_SPACES.sub(" ", re.sub(r"[`<>|]", " ", s)).strip()
    return s if len(s) <= max_chars else s[: max_chars - 1].rstrip() + "…"


def sanitize_rel_path(rel: Any, max_chars: int = 240) -> str:
    """경로를 그대로 열 수 있게 돌려준다. 안전하게 보여줄 수 없는 경로는 고치지 않고 빈 문자열로 버린다.

    괄호·대괄호는 실제 파일명에 흔하므로 보존한다(지우면 존재하지 않는 경로가 된다). 제어·제로폭 문자,
    백틱·꺾쇠·파이프, 마크다운 링크 꼴, 상한을 넘는 길이는 버린다.
    """
    s = str(rel or "")
    if (not s or len(s) > max_chars or _RE_CTRL.search(s) or _RE_INVISIBLE.search(s)
            or re.search(r"[`<>|*\"]", s) or _RE_MD_LINK.search(s)):
        return ""
    return s


# ---------------------------------------------------------------------------
# 평가
# ---------------------------------------------------------------------------

def sanitize_prompt(raw: str) -> str:
    p = _RE_PASTE_BLOCK.sub(" ", raw or "")
    p = _RE_CODE_FENCE.sub(" ", p)
    return unicodedata.normalize("NFC", p)[:MAX_PROMPT_SCAN_CHARS]


_RE_COMPARE_PROMPT = re.compile(
    r"비교\s*검토|신구|대비표|구\s*기준|구\s*버전|종전\s*(?:기준|지침|규정)|(?:이전|옛날?|예전|과거)\s*(?:판|기준|지침|규정)|"
    r"개정\s*(?:전|이전|내용|사항)|(?:바뀐|달라진)\s*(?:점|부분|내용)|기준\S*\s*비교|\b(?:diff|previous version|compare)\b", re.I)


def is_compare_prompt(text: str) -> bool:
    """신·구판을 나란히 봐야 하는 질문인지(일상적인 '이전에', '비교해서 골라줘'는 제외)."""
    return _RE_COMPARE_PROMPT.search(text or "") is not None


_KO_SPACED_PARTICLES = frozenset({
    "", "은", "는", "이", "가", "을", "를", "의", "에", "에서", "에게", "로", "으로",
    "와", "과", "도", "만", "까지", "부터", "이나", "나", "랑", "이랑", "처럼", "보다",
    "이다", "입니다", "인가", "인가요", "인지", "야", "이야",
})
_RE_KO_SPACED_VERB_TAIL = re.compile(
    r"^(?:(?:하|해|했|되|돼|됐)[가-힣]{0,3}|(?:할|될)[가-힣]{0,2}|함|됨|합[가-힣]{1,2}|됩[가-힣]{1,2})$"
)


def _term_hit(term: str, text_low: str, tokens: Sequence[str]) -> bool:
    t = term.lower()
    if re.fullmatch(r"[a-z0-9._-]+", t):
        return any(t in (x, x.rstrip(".")) for x in tokens)  # 문장 끝의 'manual.'도 'manual'로 본다
    if t in text_low:
        return True
    # '파일삭제' 규칙이 '파일 삭제(를/해도/해줘)'에도 맞도록, 3자 이상 한글 용어는 띄어쓰기 한 칸만 다른 경우를 인정한다.
    # 단, 뒤 어절이 용어의 나머지 + 조사(또는 2자 이상 나머지 + 하다/되다 활용)인 경우로 한정해 '회로 도착'→'회로도' 같은 오발화를 막는다.
    if len(t) >= 3 and re.fullmatch(r"[가-힣]+", t):
        for x, y in zip(tokens, tokens[1:]):
            if 1 <= len(x) < len(t) and t.startswith(x):
                rem = t[len(x):]
                if y.startswith(rem):
                    tail = y[len(rem):]
                    if tail in _KO_SPACED_PARTICLES or (len(rem) >= 2 and _RE_KO_SPACED_VERB_TAIL.match(tail)):
                        return True
    return False


def evaluate_prompt(raw_prompt: str, rules: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """규칙 점수화 → threshold 이상 경로 목록(점수 내림차순)."""
    text = sanitize_prompt(raw_prompt)
    stripped = text.strip().lower()
    if not stripped or stripped in {s.lower() for s in rules.get("stopwords_exact", [])}:
        return []
    low = text.lower()
    tokens = [t.lower() for t in _RE_TOKEN.findall(text)]
    intents_hit = {
        g for g, words in (rules.get("intent_groups") or {}).items() if any(_term_hit(w, low, tokens) for w in words)
    }
    out = []

    def hit(term: str) -> bool:
        return _term_hit(term, low, tokens)

    for r in rules.get("routes", []):
        # 삭제·정리 문맥 보호: 거부 대상어(veto)가 있고 필요한 문맥어가 없으면 이 경로는 건너뛴다
        req_ctx = r.get("require_context_for_cleanup") or []
        has_ctx = any(hit(c) for c in req_ctx) if req_ctx else True
        if (r.get("veto_object_words") or []) and any(hit(v) for v in r["veto_object_words"]) and not has_ctx:
            continue
        weights = r.get("keyword_weights") or {k: 1.0 for k in r["keywords"]}
        kw = [k for k in r["keywords"] if hit(k)]
        score = sum(float(weights.get(k, 1.0)) for k in kw)
        dt = [d for d in r["domain_terms"] if hit(d)]
        strong_words = r.get("strong_lookup_words") or []
        if dt and strong_words:
            # 순수 도메인 명사 게이트: 실행·제작 의도가 아니고 (강한 조회어 | 명사 2개 이상 | 키워드 동반)일 때만 가산
            acting = bool(intents_hit.intersection({"execute", "build"}))
            strong = any(hit(w) for w in strong_words)
            if acting or not (strong or len(dt) >= 2 or kw):
                dt = []
        dom_factor = 1.0 if (r.get("weighted") or strong_words) else 0.5
        score += len(dt) * dom_factor * r["domain_weight"]
        pt = [p for p in r["patterns"] if re.search(p, text, re.I)]
        score += len(pt) * 1.5
        ph = [p for p in (r.get("phrase_keywords") or {}) if p.lower() in low]
        score += sum(float(r["phrase_keywords"][p]) for p in ph)
        if r["intents"]:
            if not intents_hit.intersection(r["intents"]):
                continue
            score += 0.5
        if not (kw or dt or pt or ph) and (r.get("weighted") or r.get("intent_bonus") or r.get("negative_keywords")):
            continue  # 풍부한 규칙: 도메인 신호 없이 의도 가산만으로는 발화하지 않는다
        for iname, ibonus in (r.get("intent_bonus") or {}).items():
            if iname in intents_hit:
                score += float(ibonus)
        for nkw, npen in (r.get("negative_keywords") or {}).items():
            if hit(nkw):
                score -= float(npen)
        if score >= r["threshold"]:
            item = {
                "id": r["id"], "title": r["title"], "score": round(score, 2), "keywords": (kw + ph + dt)[:6],
                "kb_scope": r["kb_scope"], "manual_category": r["manual_category"], "tools": r["tools"],
            }
            if r.get("how_to_search"):
                item["how_to_search"] = r["how_to_search"]
            if r.get("seed_memories"):
                item["seed_memories"] = list(r["seed_memories"])
            out.append(item)
    out.sort(key=lambda x: (-x["score"], x["id"]))
    return out[:MAX_ROUTES_SHOWN]


def pointer_crumb(crumb: Any, title: Any) -> str:
    """절 위치 표시: 문서 제목과 겹치는 앞부분은 빼고, 길면 절 이름이 있는 뒤쪽을 남긴다."""
    parts = [x for x in (sanitize_pointer(p, 200) for p in str(crumb or "").split(" > ")) if x]
    if parts and parts[0] == sanitize_pointer(title, 200):
        del parts[0]
    while len(parts) > 1 and len(" › ".join(parts)) > POINTER_MAX:
        del parts[0]
    return " › ".join(parts) if len(parts) > 1 else sanitize_pointer(parts[0] if parts else "")


def manual_pointers(manual_db: Optional[Path], keywords: Sequence[str], category: Optional[str] = None,
                    limit: int = MAX_POINTERS, compare: bool = False, question: str = "") -> List[Dict[str, Any]]:
    """로컬 매뉴얼 색인(읽기 전용)에서 제목·breadcrumb·경로 포인터만 가져온다(본문 미반환).

    규칙 키워드에 질문의 말을 더해 매뉴얼 검색과 같은 기준으로 순위를 매기고, 문서마다 가장 가까운 절의 줄
    번호를 준다. 구판(``prior_ref``)은 비교 질문일 때만 현행 뒤에 붙이고, 부록(gate)은 내지 않는다.
    """
    if not manual_db or not keywords:
        return []
    from . import manual_search  # 경로가 발화한 턴에만 불러온다
    from .plugins.general import GeneralPlugin

    conn = manual_search.open_readonly(Path(manual_db), timeout=0.05)
    if conn is None:
        return []
    try:
        hits = manual_search.question_hits(conn, question, GeneralPlugin(), category, limit * 3,
                                           keywords=keywords, include_prior=compare)
        floor = max([MIN_POINTER_SCORE, *(POINTER_RELATIVE_CUT * h["score"] for h in hits[:1])])
        hits = [h for h in hits if h["score"] >= floor]
        hits.sort(key=lambda h: h["version_role"] == "prior_ref")  # 안정 정렬: 현행이 항상 앞
        out: List[Dict[str, Any]] = []
        for h in hits:
            safe = sanitize_rel_path(h["rel_path"])
            if safe and len(out) < limit:
                out.append({
                    "title": sanitize_pointer(h["title"]),
                    "breadcrumb": pointer_crumb(h["breadcrumb"], h["title"]),
                    "rel_path": safe,
                    "line_start": int(h["line_start"] or 1),
                    "prior": h["version_role"] == "prior_ref",
                    "badge": sanitize_pointer(h["badge"], 24),
                })
        if compare and out and not any(x["prior"] for x in out):
            _append_prior(conn, out, limit)
        return out
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def _append_prior(conn: sqlite3.Connection, out: List[Dict[str, Any]], limit: int) -> None:
    """비교 질문인데 현행만 뽑혔으면, 현행과 짝(pair_key)인 구판 1건을 마지막 자리에 넣는다."""
    r = None
    for x in out:
        r = conn.execute(
            "SELECT o.rel_path, o.title, o.badge FROM docs c JOIN docs o ON o.pair_key = c.pair_key"
            " WHERE c.rel_path = ? AND c.pair_key != '' AND o.version_role = 'prior_ref' ORDER BY o.rel_path LIMIT 1",
            (x["rel_path"],)).fetchone()
        if r and sanitize_rel_path(r[0]):
            break
        r = None
    if r:
        del out[max(1, limit - 1):]
        out.append({"title": sanitize_pointer(r[1]), "breadcrumb": "", "rel_path": sanitize_rel_path(r[0]),
                    "line_start": 1, "prior": True, "badge": sanitize_pointer(r[2], 24)})


def active_seeds(kb_db: Optional[Path], seeds: Sequence[str], keywords: Sequence[str],
                 limit: int = MAX_SEEDS) -> List[str]:
    """규칙이 지정한 기억 중 로컬 색인에 active로 있는 것만, 질문 키워드와 맞는 순서로 고른다.

    자동 전문검색으로 기억을 덧붙이지는 않는다(오발화 방지를 위해 폐지한 방식). 색인이 없으면 빈 목록.
    """
    if not kb_db or not seeds or not Path(kb_db).is_file():
        return []
    try:
        conn = sqlite3.connect("file:" + Path(kb_db).resolve().as_posix() + "?mode=ro", uri=True, timeout=0.05)
    except sqlite3.Error:
        return []
    try:
        rows = conn.execute(
            "SELECT name, name || ' ' || description || ' ' || tags_json FROM docs WHERE status = 'active'"
            " AND dir_kind IN ('memory', 'template') AND name IN (" + ",".join("?" * len(seeds)) + ")",
            list(seeds)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    text = {str(n): str(t).lower() for n, t in rows}
    known = [s for s in seeds if s in text and s == sanitize_pointer(s, 120)]
    known.sort(key=lambda s: -sum(k.lower() in text[s] for k in keywords))  # 안정 정렬: 동점은 규칙 순서
    return known[:limit]


def route_fingerprint(route: Mapping[str, Any]) -> str:
    """세션 안 중복 판단용 지문. 같은 문서라도 가리키는 절(줄 번호)이 다르면 다른 안내로 본다."""
    key = route["id"] + "|" + "|".join(f"{p['rel_path']}:{int(p.get('line_start') or 1)}" for p in route.get("pointers", []))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def format_directive(routes: Sequence[Mapping[str, Any]], tool_prefix: str = "arodam_",
                     lang: Optional[str] = None) -> str:
    """안내문. 이 세션에 이미 안내한 규칙(``brief``)은 도구·키워드 설명을 되풀이하지 않고 새로 알릴 것만 낸다."""
    if not routes:
        return ""
    from . import i18n

    lines = [i18n.t("route_head_brief" if all(r.get("brief") for r in routes) else "route_head", lang, p=tool_prefix)]
    kw_label = i18n.t("route_kw", lang)
    ptr_label = i18n.t("route_pointer", lang)
    seed_label = i18n.t("route_seed", lang)
    prior_label = i18n.t("route_prior", lang)
    for r in routes:
        if not r.get("brief"):
            tools = ", ".join(f"{tool_prefix}{t}" for t in r["tools"])
            kw = ", ".join(sanitize_pointer(k, 20) for k in r["keywords"])
            scope = f" scope={r['kb_scope']}" if r.get("kb_scope") else ""
            lines.append(f"- {sanitize_pointer(r['title'])} → {tools}{scope} · {kw_label}: {kw}")
            if r.get("how_to_search"):
                lines.append(f"  · {sanitize_guide(r['how_to_search'], 260)}")
        for p in r.get("pointers", []):
            crumb = f" › {p['breadcrumb']}" if p["breadcrumb"] and p["breadcrumb"] != p["title"] else ""
            tag = f"[{prior_label}] " if p.get("prior") else ""
            # 경로는 따옴표 안의 값으로만 낸다: 파일명에 괄호가 있어도 안내문 밖으로 새지 않는다(경로에 "는 허용 안 함)
            # 줄 번호는 첫 줄이라도 붙인다: 없으면 읽기가 절이 아니라 문서 앞부분 전체를 돌려준다
            lines.append(f"  · {ptr_label}: {tag}{p['title']}{crumb} · doc_path=\"{p['rel_path']}\" line={int(p.get('line_start') or 1)}")
        if r.get("seeds"):
            lines.append(f"  · {seed_label}: {', '.join(r['seeds'])} ({tool_prefix}read name=…)")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 세션 중복 억제
# ---------------------------------------------------------------------------

def _seen_path(state_dir: Path) -> Path:
    return Path(state_dir) / "route_seen.json"


def check_and_mark_seen(state_dir: Path, session_key: str, fingerprints: Sequence[str], now: Optional[float] = None) -> List[bool]:
    """이미 이 세션에 안내한 지문이면 True. 상태 파일은 로컬 캐시에만 둔다(7일 만료)."""
    now_v = time.time() if now is None else now
    path = _seen_path(state_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data = {k: v for k, v in data.items() if isinstance(v, dict) and now_v - float(v.get("t", 0)) < SEEN_TTL_SEC}
    sess = data.get(session_key) or {"t": now_v, "fp": []}
    seen = [str(fp) for fp in sess.get("fp") or []]
    result = [fp in seen for fp in fingerprints]
    # 절마다 지문이 생기므로 긴 세션에서는 상한을 넘는다 → 오래된 것부터 버린다
    sess["fp"] = [*(fp for fp in seen if fp not in fingerprints), *dict.fromkeys(fingerprints)][-200:]
    sess["t"] = now_v
    data[session_key] = sess
    if len(data) > SEEN_MAX_SESSIONS:
        data = dict(sorted(data.items(), key=lambda kv: kv[1].get("t", 0))[-SEEN_MAX_SESSIONS:])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass
    return result


# ---------------------------------------------------------------------------
# 훅 응답
# ---------------------------------------------------------------------------

def extract_prompt(payload: Mapping[str, Any], agent: str) -> Tuple[str, str]:
    """(프롬프트, 세션 키)."""
    if agent == "antigravity":
        sid = str(payload.get("conversationId") or "")
        return str(payload.get("lastUserInput") or ""), (f"agy:{sid}" if sid else "")
    sid = str(payload.get("session_id") or payload.get("sessionId") or "")
    return str(payload.get("prompt") or payload.get("user_prompt") or ""), (f"claude:{sid}" if sid else "")


def build_hook_response(
    payload: Mapping[str, Any],
    agent: str,
    *,
    rules_cache: Path,
    manual_db: Optional[Path],
    state_dir: Path,
    tool_prefix: str = "arodam_",
    lang: Optional[str] = None,
    kb_db: Optional[Path] = None,
) -> Dict[str, Any]:
    """Claude UserPromptSubmit / Antigravity PreInvocation 응답. 실패·무매칭은 {}."""
    if agent == "antigravity":
        try:
            if int(payload.get("invocationNum", 0) or 0) != 0:
                return {}
        except (TypeError, ValueError):
            return {}
    prompt, session_key = extract_prompt(payload, agent)
    if not prompt.strip():
        return {}
    rules = load_rules_cache(Path(rules_cache))
    if rules is None:
        return {}
    routes = evaluate_prompt(prompt, rules)
    if not routes:
        return {}
    text = sanitize_prompt(prompt)
    compare = is_compare_prompt(text)
    for r in routes:
        if "manual" in r["tools"]:
            r["pointers"] = manual_pointers(manual_db, r["keywords"], r.get("manual_category"),
                                            compare=compare, question=text)
        else:
            r["pointers"] = []
    if session_key:
        seen = check_and_mark_seen(state_dir, session_key,
                                   [route_fingerprint(r) for r in routes] + ["id:" + r["id"] for r in routes])
        for r, old in zip(routes, seen[len(routes):]):
            r["brief"] = old
        routes = [r for r, dup in zip(routes, seen) if not dup]
    for r in routes:
        r["seeds"] = active_seeds(kb_db, r.get("seed_memories") or [], r["keywords"])
    names = ["seed:" + s for r in routes for s in r["seeds"]]
    if session_key and names:
        # 실제로 안내하는 기억만 기록한다. 이미 안내한 규칙에는 아직 안 알린 기억만 붙인다
        told = dict(zip(names, check_and_mark_seen(state_dir, session_key, names)))
        for r in routes:
            if r["brief"]:
                r["seeds"] = [s for s in r["seeds"] if not told["seed:" + s]]
    # 이미 안내한 규칙은 새로 알릴 절이나 기억이 있을 때만 다시 낸다
    routes = [r for r in routes if r["pointers"] or r["seeds"] or not r.get("brief")]
    if not routes:
        return {}
    text = format_directive(routes, tool_prefix, lang=lang)
    if not text:
        return {}
    if agent == "antigravity":
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}], "terminationBehavior": ""}
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}
