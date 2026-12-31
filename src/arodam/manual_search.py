"""읽기 전용 매뉴얼 검색 엔진 (Tier 2 · 표준 라이브러리 전용).

도메인 규칙(문서 코드 · 구버전 짝 · 게이트 · 비대칭 용어 · 조사)은 전부 ``DomainPlugin``에 위임한다.
이 모듈은 DB에 쓰지 않는다.
"""

from __future__ import annotations

import math
import re
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .plugins.base import KO_ASK_WORDS, DomainPlugin

MAX_TERMS = 10
SNIPPET_MAX = 180
MAX_COMPANIONS = 4
RE_TOKEN = re.compile(r'"([^"]+)"|([^\s,;]+)')
RE_HANGUL = re.compile(r"[가-힣]")
RE_SUP_SUB_TAG = re.compile(r"</?su[bp]>", re.I)
_SQL_BODY_PLAIN = "REPLACE(REPLACE(REPLACE(REPLACE(LOWER(c.body), '<sup>', ''), '</sup>', ''), '<sub>', ''), '</sub>', '')"


def open_readonly(db_path: Path, timeout: float = 0.5) -> Optional[sqlite3.Connection]:
    """mode=ro URI로 연다(파일이 없으면 None · 절대 새로 만들지 않는다)."""
    p = Path(db_path)
    if not p.is_file():
        return None
    uri = "file:" + p.resolve().as_posix() + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=timeout)
    except sqlite3.Error:
        return None
    conn.row_factory = sqlite3.Row
    return conn


def query_terms(query: str, plugin: DomainPlugin) -> List[str]:
    out: List[str] = []
    for m in RE_TOKEN.finditer(unicodedata.normalize("NFC", RE_SUP_SUB_TAG.sub("", query or ""))):
        tok = (m.group(1) or m.group(2) or "").strip().strip(".?!~")
        if not tok:
            continue
        tok = plugin.strip_particles(tok)
        if tok and tok.lower() not in (x.lower() for x in out):
            out.append(tok)
        if len(out) >= MAX_TERMS:
            break
    return out


def _phrase(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def _like(term: str) -> str:
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _find_term_pos(flat_low: str, term_low: str) -> int:
    pos = flat_low.find(term_low)
    if pos != -1 or not term_low:
        return pos
    # 첨자 태그(<sup>/<sub>)를 가로지르는 단위(m3/s, km2, CO2)도 원문 스니펫에서 정확히 찾아낸다
    pat = "".join(re.escape(ch) + r"(?:</?su[bp]>)*" for ch in term_low)
    m = re.search(pat, flat_low, re.I)
    return m.start() if m else -1


def _snippet(text: str, terms: Sequence[str]) -> str:
    flat = re.sub(r"\s+", " ", text or "").strip()
    low = flat.lower()
    pos = next((p for t in terms if (p := _find_term_pos(low, t.lower())) != -1), -1)
    start = max(0, pos - SNIPPET_MAX // 3) if pos != -1 else 0
    s = flat[start:start + SNIPPET_MAX]
    return ("…" if start else "") + s + ("…" if start + SNIPPET_MAX < len(flat) else "")


def _asymmetric_only(text: str, term: str, plugin: DomainPlugin, query: str) -> bool:
    """term이 '접두 1글자 + term' 형태의 비대칭 용어 안에서만 나타나면 True(가산 제외)."""
    for big in plugin.asymmetric_terms:
        if big.endswith(term) and big != term and big not in query:
            stripped = text.replace(big, "")
            if term not in stripped:
                return True
    return False


def _rank(rows: Sequence[sqlite3.Row], terms: Sequence[str], idf: Dict[str, float], plugin: DomainPlugin, query: str,
          codes: Sequence[str] = (), gates: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """후보 청크에 점수를 매겨 높은 순서로 돌려준다(매뉴얼 검색과 훅 포인터가 같은 기준을 쓴다)."""
    idf_sum = sum(idf.values()) or 1.0
    scored: List[Dict[str, Any]] = []
    for rank, r in enumerate(rows):
        title, heading, crumb, body_raw = (str(r[k] or "").lower() for k in ("title", "heading", "breadcrumb", "body"))
        body = RE_SUP_SUB_TAG.sub("", body_raw)
        text = f"{r['title']}\n{r['breadcrumb']}\n{r['heading']}\n{RE_SUP_SUB_TAG.sub('', str(r['body'] or ''))}"
        compact = re.sub(r"\s+", "", body)
        got = local = named = 0.0
        hit_terms = 0
        for t in terms:
            tl = t.lower()
            # PDF 줄바꿈 결합(공백으로 이은 단어 중간 경계)도 찾도록 한글 3자 이상은 공백 제거 본문에서도 인정
            in_body = tl in body or (len(tl) >= 3 and RE_HANGUL.search(tl) is not None and tl in compact)
            in_title, in_head, in_crumb = tl in title, tl in heading, tl in crumb
            if not (in_body or in_title or in_head or in_crumb) or _asymmetric_only(text, t, plugin, query):
                continue
            hit_terms += 1
            found = idf[t] * (0.5 * in_body + 0.2 * min(3, body.count(tl)) / 3
                              + max(0.6 * in_title, 0.5 * in_head, 0.35 * in_crumb) + 0.15 * (in_title and in_head))
            got += found
            if not in_title:
                local += found
            elif in_head:
                named = max(named, 0.5 * idf[t])
        score = 100.0 * got / idf_sum - rank * 0.02
        code_hit = bool(codes and r["code"] and plugin.canonicalize_code(r["code"]) in codes)
        if terms and hit_terms == 0 and not code_hit:
            continue
        if code_hit:
            score += 40
        if r["version_role"] == "prior_ref":
            score += 5
        elif r["version_role"] == "toc":
            score -= 15
        elif r["version_role"] == "alt_src":
            score -= 25  # 정리본이 따로 있는 자동 변환본: 정리본에 없는 내용일 때만 앞에 온다
        if r["gate"] and r["gate"] in gates:
            score += 15
        # '세부규격'처럼 따로 규율되는 대상을 물었는데 그 말이 전혀 없는 문서(일반 규격)는 뒤로 보낸다
        if any(big in (query or "") and big not in text for big in plugin.asymmetric_terms):
            score -= 40
        # 반대로 그 대상을 묻지 않았으면 그 전용 문서(세부규격)를 일반 규격보다 조금 뒤에 둔다
        elif any(big in title and big not in (query or "") for big in plugin.asymmetric_terms):
            score -= 12
        score -= (int(r["tier"] or 2) - 1) * 10
        scored.append({
            "rel_path": r["rel_path"], "title": r["title"], "heading": r["heading"],
            "breadcrumb": r["breadcrumb"], "line_start": r["line_start"], "category": r["category"],
            "version_role": r["version_role"], "badge": r["badge"], "pair_key": r["pair_key"] or "",
            "suspicious_hidden": bool(r["suspicious_hidden"]) if "suspicious_hidden" in r.keys() else False,
            "score": round(score, 2),
            # 같은 문서 안에서 절을 고르는 점수: 문서 이름에도 있는 말은 절을 가르지 못하므로 절 제목에 있을 때 한 번만 친다
            "local": local + named,
            "snippet": _snippet(r["body"], terms),
        })
    scored.sort(key=lambda h: (-h["score"], h["rel_path"], h["line_start"]))
    return scored


def _limit_per_doc(scored: Sequence[Dict[str, Any]], limit: int, cap: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    per_doc: Dict[str, int] = {}
    for h in scored:
        if per_doc.get(h["rel_path"], 0) >= cap:
            continue
        per_doc[h["rel_path"]] = per_doc.get(h["rel_path"], 0) + 1
        out.append(h)
        if len(out) >= limit:
            break
    return out


def search_manual_conn(
    conn: sqlite3.Connection,
    query: str,
    plugin: DomainPlugin,
    category: str = "all",
    limit: int = 8,
    *,
    include_prior: bool = False,
    include_appendix: bool = False,
) -> List[Dict[str, Any]]:
    """참고 문서 검색.

    - ``version_role == "prior_ref"``(구버전·보관본)는 기본 제외한다. ``include_prior=True``이거나 질의가
      ``plugin.is_compare_query()``(비교·이전·구버전·compare·prior·diff · 플러그인 판 식별자)이면 함께 낸다.
    - gate가 있는 문서(부록·특수 자료 등)는 질의가 그 gate 패턴과 맞거나 ``include_appendix=True``일 때만 낸다.
    - 결과의 현행(current) 문서와 같은 ``pair_key``를 가진 prior_ref 문서가 있으면 ``prior_companions``로 알린다.
    """
    terms = query_terms(query, plugin)
    # 요청어(기준·얼마야·찾아줘 …)는 후보를 흐리므로 뺀다(그것뿐이면 그대로 쓴다)
    stop = plugin.stop_meta() if callable(getattr(plugin, "stop_meta", None)) else frozenset()
    terms = [t for t in terms if t.lower() not in stop and t.lower() not in KO_ASK_WORDS] or terms
    codes = [plugin.canonicalize_code(c) for c in plugin.extract_codes(query or "")]
    if not terms and not codes:
        return []
    is_cmp = getattr(plugin, "is_compare_query", None) or plugin.want_prior_comparison
    compare = bool(include_prior) or bool(is_cmp(query or ""))
    all_gates = [name for name, _rx in plugin.gate_patterns()]
    gates = list(all_gates) if include_appendix else [name for name, rx in plugin.gate_patterns() if rx.search(query or "")]

    long_terms = [t for t in terms if len(t) >= 3]
    short_terms = [t for t in terms if len(t) < 3]
    cols = (
        "SELECT c.chunk_id, c.heading, c.breadcrumb, c.line_start, c.body, d.rel_path, d.title, d.category,"
        " d.tier, d.version_role, d.badge, d.gate, d.code, d.pair_key, d.suspicious_hidden"
        " FROM chunks c JOIN docs d ON d.doc_id = c.doc_id"
    )
    # 후보를 자르기 전에 낼 수 없는 문서(구판·잠긴 부록)를 먼저 뺀다(상한을 차지해 현행이 밀리지 않도록)
    flt, fparams = "", []  # type: str, List[Any]
    if category and category != "all":
        flt += " AND d.category = ?"
        fparams.append(category)
    if not compare:
        flt += " AND d.version_role != 'prior_ref'"
    if not include_appendix:
        flt += " AND d.gate IN (" + ",".join("?" * (len(gates) + 1)) + ")"
        fparams += ["", *gates]

    rows: List[sqlite3.Row] = []
    seen_ids = set()

    def take(found: Sequence[sqlite3.Row]) -> None:
        for r in found:
            if r["chunk_id"] not in seen_ids:
                seen_ids.add(r["chunk_id"])
                rows.append(r)

    try:
        total = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] or 1
        idf: Dict[str, float] = {}
        fts = " JOIN chunks_fts f ON f.chunk_id = c.chunk_id WHERE chunks_fts MATCH ?"
        for t in long_terms:
            df = conn.execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH ?", (_phrase(t),)).fetchone()[0]
            idf[t] = math.log(1.0 + total / (1.0 + df))
        if long_terms:
            take(conn.execute(cols + fts + flt + " ORDER BY bm25(chunks_fts, 0, 3, 3, 1, 2) LIMIT 200",
                              [" OR ".join(_phrase(t) for t in long_terms), *fparams]).fetchall())
            if len(long_terms) > 1:
                take(conn.execute(cols + fts + flt + " ORDER BY bm25(chunks_fts, 0, 3, 3, 1, 2) LIMIT 60",
                                  [" AND ".join(_phrase(t) for t in long_terms), *fparams]).fetchall())
        # 두 글자 용어(배관·밸브·펌프)는 trigram 색인에 없다 → 문서 제목·조문 이름에서 후보를 찾는다
        in_name = "(d.title LIKE ? ESCAPE '\\' OR c.breadcrumb LIKE ? ESCAPE '\\')"
        for t in short_terms:
            like = _like(t)
            df = conn.execute("SELECT COUNT(*) FROM chunks c JOIN docs d ON d.doc_id = c.doc_id WHERE " + in_name,
                              (like, like)).fetchone()[0]
            idf[t] = math.log(1.0 + total / (1.0 + df))
        if short_terms:
            both = " + ".join(f"{idf[t]:.4f} * {in_name}" for t in short_terms)
            likes = [x for t in short_terms for x in (_like(t), _like(t))]
            title_bonus = " + ".join(f"{idf[t]:.4f} * (d.title LIKE ? ESCAPE '\\')" for t in short_terms)
            take(conn.execute(
                cols + " WHERE (" + " OR ".join([in_name] * len(short_terms)) + ")" + flt
                + f" ORDER BY {both} + 0.5 * ({title_bonus}) DESC, d.tier, c.chunk_id LIMIT 120",
                [*likes, *fparams, *likes, *(_like(t) for t in short_terms)]).fetchall())
            if not rows:
                # 이름에 전혀 없을 때만 본문 전체를 훑는다(느리지만 0건보다 낫다; 첨자 태그 제거본과 비교)
                take(conn.execute(
                    cols + " WHERE (" + " OR ".join([f"{_SQL_BODY_PLAIN} LIKE ? ESCAPE '\\'"] * len(short_terms)) + ")" + flt
                    + " ORDER BY d.tier, d.rel_path LIMIT 200", [*(_like(t) for t in short_terms), *fparams]).fetchall())
        if codes:
            # 문서 코드 일치는 본문 일치와 별도로 가져와 합친다(코드만 있는 질의도 찾도록)
            take(conn.execute(cols + " WHERE d.code IN (" + ",".join("?" * len(codes)) + ")" + flt + " LIMIT 50",
                              [*codes, *fparams]).fetchall())
    except sqlite3.Error:
        return []

    out = _limit_per_doc(_rank(rows, terms, idf, plugin, query or "", codes, gates), limit, 2)
    for h in out:
        del h["local"]  # 훅 포인터가 절을 고를 때만 쓰는 값
    _attach_prior_companions(conn, out)
    return out


# 대화체 질문에서 후보를 찾을 때의 상한: 흔한 말까지 BM25로 정렬하면 큰 색인에서 수백 ms가 걸린다
QUESTION_TOKENS = 32
QUESTION_ROWS = 6000
QUESTION_FOCUS = 8  # 규칙이 걸린 구절에 말이 이만큼 있으면 다른 구절은 보지 않는다
RE_QUESTION_TOKEN = re.compile(r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9._-]*")
RE_CLAUSE = re.compile(r"(?<=[.?!,;])\s+|\n+")


def _question_terms(text: str, keywords: Sequence[str], plugin: DomainPlugin) -> List[str]:
    """질문에서 찾을 말을 고른다.

    긴 지시문에는 문서와 무관한 말이 더 많다. 규칙 키워드가 든 구절을 먼저 쓰고, 말이 모자랄 때만 가까운
    구절부터 더한다(전부 넣으면 엉뚱한 말이 후보를 차지하고 점수도 묽어진다).
    """
    parts = [p for p in RE_CLAUSE.split(text) if p.strip()]
    flat = [re.sub(r"\s+", "", p).lower() for p in parts]
    keys = [re.sub(r"\s+", "", k).lower() for k in keywords]
    focus = [i for i, p in enumerate(flat) if any(k in p for k in keys)] or list(range(len(parts)))
    near = sorted((i for i in range(len(parts)) if i not in focus), key=lambda i: min(abs(i - f) for f in focus))
    terms: List[str] = []
    for n, words in enumerate([keywords, *(RE_QUESTION_TOKEN.findall(parts[i]) for i in (*focus, *near))]):
        if n > len(focus) and len(terms) >= QUESTION_FOCUS:
            break
        for w in words:
            w = plugin.strip_particles(w.strip("._-")).lower()
            if len(w) >= 2 and w not in KO_ASK_WORDS and w not in terms and len(terms) < QUESTION_TOKENS:
                terms.append(w)
    return terms


def question_hits(
    conn: sqlite3.Connection,
    question: str,
    plugin: DomainPlugin,
    category: Optional[str] = None,
    limit: int = 3,
    *,
    keywords: Sequence[str] = (),
    include_prior: bool = False,
) -> List[Dict[str, Any]]:
    """대화체 질문에 가장 가까운 절(문서당 1건). 훅 포인터용이라 본문은 돌려주지 않는다.

    색인에 있는 말 가운데 드문 것으로 후보를 찾고, 흔한 말과 두 글자 말은 순위에만 쓴다. 비교 질문인지는
    호출자가 정한다(일상어 '이전에'로 구판이 섞이지 않도록).
    """
    text = unicodedata.normalize("NFC", RE_SUP_SUB_TAG.sub("", question or ""))
    terms = _question_terms(text, keywords, plugin)
    cols = ("SELECT c.chunk_id, c.heading, c.breadcrumb, c.line_start, c.body, d.rel_path, d.title, d.category, d.tier,"
            " d.version_role, d.badge, d.gate, d.code, d.pair_key, d.suspicious_hidden"
            " FROM chunks c JOIN docs d ON d.doc_id = c.doc_id")
    flt = " AND d.gate = ''" + ("" if include_prior else " AND d.version_role != 'prior_ref'")
    params: List[Any] = []
    if category:
        flt += " AND d.category = ?"
        params.append(category)
    try:
        total = conn.execute("SELECT MAX(chunk_id) FROM chunks").fetchone()[0] or 1
        freq: Dict[str, int] = {}
        for t in terms:
            if len(t) >= 3:
                freq[t] = conn.execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH ?", (_phrase(t),)).fetchone()[0]
        terms = [t for t in terms if freq.get(t, 1)]
        idf = {t: math.log(1.0 + total / (1.0 + freq[t])) for t in terms if t in freq}
        picked: List[str] = []
        load = 0
        for t in sorted((t for t in terms if t in freq), key=lambda t: freq[t]):
            if picked and load + freq[t] > QUESTION_ROWS:
                break
            picked.append(t)
            load += freq[t]
        rows: List[sqlite3.Row] = []
        if picked:
            rows = conn.execute(
                cols + " JOIN chunks_fts f ON f.chunk_id = c.chunk_id WHERE chunks_fts MATCH ?" + flt
                + " ORDER BY bm25(chunks_fts, 0, 3, 3, 1, 2) LIMIT 200",
                [" OR ".join(_phrase(t) for t in picked), *params]).fetchall()
        short = [t for t in terms if len(t) == 2 and RE_HANGUL.search(t)][:3]
        if not rows and short:
            like = "(d.title LIKE ? ESCAPE '\\' OR c.breadcrumb LIKE ? ESCAPE '\\')"
            likes = [x for t in short for x in (_like(t), _like(t))]
            rows = conn.execute(
                cols + " WHERE (" + " OR ".join([like] * len(short)) + ")" + flt
                + " ORDER BY " + " + ".join([like] * len(short)) + " DESC, d.tier, c.chunk_id LIMIT 120",
                [*likes, *params, *likes]).fetchall()
    except sqlite3.Error:
        return []
    # 두 글자 말은 trigram 색인에 없다 → 후보 안에서 얼마나 흔한지로 무게를 정한다('기준'처럼 어디나 있는 말은 가볍게)
    texts = [f"{r['title']} {r['breadcrumb']} {r['body']}".lower() for r in rows]
    for t in [t for t in terms if t not in idf]:
        share = sum(t in x for x in texts) / max(1, len(texts))
        if share:
            idf[t] = math.log(1.0 + 1.0 / (0.05 + share))
    terms = [t for t in terms if t in idf]  # 문서에 없는 말은 점수의 분모에도 넣지 않는다
    # 문서는 전체 점수로, 그 안의 절은 문서 이름에 없는 말로 고른다(이름을 함께 말하면 첫머리가 뽑히는 것을 막는다)
    docs: Dict[str, Dict[str, Any]] = {}
    for h in _rank(rows, terms, idf, plugin, text):
        best = docs.get(h["rel_path"])
        if best is None:
            docs[h["rel_path"]] = dict(h)
        elif h["local"] > best["local"]:
            docs[h["rel_path"]] = {**h, "score": best["score"]}
    return list(docs.values())[:limit]


def _attach_prior_companions(conn: sqlite3.Connection, hits: List[Dict[str, Any]]) -> None:
    """현행 결과와 같은 pair_key를 가진 prior_ref 문서(결과에 없는 것)를 hit["prior_companions"]로 붙인다."""
    keys = sorted({h["pair_key"] for h in hits if h.get("pair_key") and h.get("version_role") == "current"})
    if not keys:
        return
    shown = {h["rel_path"] for h in hits}
    try:
        rows = conn.execute(
            "SELECT pair_key, rel_path FROM docs WHERE version_role = 'prior_ref' AND pair_key IN ("
            + ",".join("?" * len(keys)) + ") ORDER BY rel_path",
            keys,
        ).fetchall()
    except sqlite3.Error:
        return
    by_key: Dict[str, List[str]] = {}
    for r in rows:
        if r["rel_path"] not in shown:
            by_key.setdefault(r["pair_key"], []).append(r["rel_path"])
    for h in hits:
        comp = by_key.get(h.get("pair_key") or "") if h.get("version_role") == "current" else None
        if comp:
            h["prior_companions"] = comp[:MAX_COMPANIONS]


def count_excluded_prior_conn(
    conn: sqlite3.Connection,
    query: str,
    plugin: DomainPlugin,
    category: str = "all",
    *,
    include_appendix: bool = False,
) -> int:
    """기본 검색(``include_prior=False``)에서 제외된 구판·보관(``prior_ref``) 일치 문서 건수."""
    hits = search_manual_conn(
        conn, query, plugin, category=category, limit=20, include_prior=True, include_appendix=include_appendix,
    )
    return len({h["rel_path"] for h in hits if h.get("version_role") == "prior_ref"})


def search_manual(
    db_path: Path,
    query: str,
    plugin: DomainPlugin,
    category: str = "all",
    limit: int = 8,
    *,
    include_prior: bool = False,
    include_appendix: bool = False,
) -> List[Dict[str, Any]]:
    conn = open_readonly(db_path)
    if conn is None:
        return []
    try:
        return search_manual_conn(
            conn, query, plugin, category, limit, include_prior=include_prior, include_appendix=include_appendix,
        )
    finally:
        conn.close()
