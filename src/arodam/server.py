"""순수 표준 라이브러리 JSON-RPC 2.0 stdio MCP 서버 (Tier 5).

- 도구 이름 = ``tool_prefix`` + 논리 이름(search · read · manual · reindex · save · inbox), 기본 ``arodam_``
- ``doc_roots``(외부 문서) 본문을 돌려줄 때는 응답마다 무작위 nonce 경계로 감싸고, 본문 안의 같은 경계
  문자열은 이스케이프한다.
- 세션 오염 추적: 외부 문서를 한 번이라도 돌려준 세션의 이후 저장은 LLM이 생략·하향해도
  ``provenance: external_doc``으로 기록한다(해제는 사용자 승인을 거치는 tidy 경로에서만).
- 도구 인자에 ``brain`` 같은 저장소 선택 파라미터는 두지 않는다(브레인은 로컬 설정으로만 결정).
"""

from __future__ import annotations

import json
import logging
import re
import secrets as _stdlib_secrets
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from . import __version__
from . import _paths
from . import config as _config
from . import i18n
from .manuals import ManualIndex, read_window
from .plugins import plugin_for_config
from .store import KnowledgeStore
from .writer import PROVENANCE_VALUES, SAVE_TYPES, InboxWriter, list_inbox, read_description

SUPPORTED_PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
BOUNDARY_OPEN = "<<EXTERNAL_DOC"
BOUNDARY_CLOSE = "<<END_EXTERNAL_DOC"
_RE_BOUNDARY_ESC = re.compile(r"<<(\s*/?\s*(?:END_)?EXTERNAL_DOC)", re.I)
_RE_BOUNDARY_ESC2 = re.compile(r"<\s+<(\s*/?\s*(?:END_)?EXTERNAL_DOC)", re.I)
READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
APPEND_ONLY = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}

INSTRUCTIONS = i18n.MESSAGES["ko"]["instructions"]

MAX_NOTE_WINDOW_SRC = 2_000_000  # line으로 읽을 때는 노트 전체에서 해당 구간을 잘라 낸다


class AtlasAsyncRebuilder:
    """저장·재색인 직후 정적 Arodam Atlas HTML을 비동기 직렬 갱신한다(fail-open)."""

    def __init__(self, cfg: _config.ArodamConfig) -> None:
        self.cfg = cfg
        self._lock = threading.Lock()
        self._dirty = False
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def schedule(self) -> None:
        with self._lock:
            self._dirty = True
            if self._running:
                return
            self._running = True
            t = threading.Thread(target=self._run, name="arodam-atlas-rebuild", daemon=True)
            self._thread = t
            t.start()

    def _run(self) -> None:
        from . import atlas

        while True:
            with self._lock:
                if not self._dirty:
                    self._running = False
                    return
                self._dirty = False
            try:
                atlas.write_atlas(self.cfg)
            except Exception:  # noqa: BLE001 — fail-open
                pass

    def wait(self, timeout: float = 5.0) -> None:
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)


def escape_boundary(text: str) -> str:
    """본문 안의 경계 유사 문자열을 무력화한다(이미 이스케이프된 형태도 정규화 후 재처리)."""
    t = _RE_BOUNDARY_ESC2.sub(lambda m: "<<" + m.group(1), text or "")
    return _RE_BOUNDARY_ESC.sub(lambda m: "< <" + m.group(1), t)


def wrap_external(body: str, source: str, nonce: Optional[str] = None) -> str:
    n = nonce or _stdlib_secrets.token_hex(8)
    src = re.sub(r"[\r\n<>]", " ", source or "")[:200]
    return (
        f"{BOUNDARY_OPEN} nonce={n} · DATA_ONLY · source={src}>>\n"
        f"{escape_boundary(body)}\n"
        f"{BOUNDARY_CLOSE} nonce={n}>>"
    )


class SessionState:
    def __init__(self) -> None:
        self.client_name = "agent"
        self.tainted = False
        self.external_reads = 0


class ToolContext:
    """도구 처리기가 공유하는 지연 열기 자원."""

    def __init__(self, cfg: _config.ArodamConfig) -> None:
        self.cfg = cfg
        _config.save_manifest_cache(cfg)
        self.warnings: List[str] = list(cfg.warnings)
        self._store: Optional[KnowledgeStore] = None
        self._manuals: Optional[ManualIndex] = None
        self._writer: Optional[InboxWriter] = None
        self._atlas = AtlasAsyncRebuilder(cfg)

    def schedule_atlas(self) -> None:
        self._atlas.schedule()

    def wait_atlas(self, timeout: float = 5.0) -> None:
        self._atlas.wait(timeout=timeout)

    def _maybe_atlas(self, res: Optional[Mapping[str, Any]]) -> None:
        if not res or res.get("skipped_locked") or res.get("skipped_unavailable") or res.get("skipped_unavailable_roots"):
            return
        changed = int(res.get("added", 0)) + int(res.get("updated", 0)) + int(res.get("removed", 0))
        if changed >= 1 or not Path(self.cfg.atlas_out).is_file():
            self.schedule_atlas()

    @property
    def store(self) -> KnowledgeStore:
        if self._store is None:
            st = KnowledgeStore.from_config(self.cfg)
            st.open()
            if st.stats()["docs"] == 0 or st.stats()["fts_pending"] == "1":
                self._maybe_atlas(st.reindex())
            self._store = st
        return self._store

    @property
    def manuals(self) -> ManualIndex:
        if self._manuals is None:
            mi = ManualIndex.from_config(self.cfg, plugin_for_config(self.cfg, self.warnings))
            mi.open()
            if self.cfg.has_doc_roots and (mi.stats()["docs"] == 0 or mi.stats()["fts_pending"] == "1"):
                self._maybe_atlas(mi.reindex())
            self._manuals = mi
        return self._manuals

    @property
    def writer(self) -> InboxWriter:
        if self._writer is None:
            self._writer = InboxWriter.from_config(self.cfg)
        return self._writer

    def close(self) -> None:
        for r in (self._store, self._manuals):
            if r is not None:
                r.close()


def _limit(args: Mapping[str, Any], default: int = 8, cap: int = 30) -> int:
    try:
        return max(1, min(int(args.get("limit", default)), cap))
    except (TypeError, ValueError):
        return default


def build_registry(ctx: ToolContext, session: SessionState) -> Dict[str, Dict[str, Any]]:
    cfg = ctx.cfg
    p = cfg.tool_prefix
    lang = cfg.lang
    scope_enum = cfg.scope_enum

    def _offline_banner() -> str:
        croot = getattr(cfg, "cloud_root", None)
        if croot is None or _paths._is_dir(Path(croot)):
            return ""
        if not getattr(cfg, "cloud_root_available", True) and not getattr(cfg, "manifest_from_cache", False):
            return i18n.t("cloud_offline_no_cache_warn", lang) + "\n"
        return i18n.t("cloud_offline_warn", lang) + "\n"

    def h_search(args: Mapping[str, Any]) -> str:
        q = str(args.get("query") or "").strip()
        if not q:
            raise ValueError(i18n.t("err_query_required", lang))
        scope = args.get("scope") or None
        if scope is not None and scope not in cfg.valid_scopes:
            raise ValueError(i18n.t("err_unknown_scope", lang))
        ctx._maybe_atlas(ctx.store.ensure_fresh())
        inc = args.get("include_inbox")
        include_inbox = True if inc is None else bool(inc)
        hits = ctx.store.search(
            q, scope=scope, note_type=args.get("type") or None, limit=_limit(args), include_inbox=include_inbox
        )
        banner = _offline_banner()
        if not hits:
            return banner + i18n.t("search_empty", lang, q=q)
        body_lbl = i18n.t("search_body_label", lang)
        lines = [i18n.t("search_header", lang, n=len(hits), p=p)]
        n_part = sum(h.get("match") == "partial" for h in hits)
        marked = False
        for h in hits:
            if h.get("match") == "partial" and not marked:
                lines.append(i18n.t("search_partial", lang, n=n_part))
                marked = True
            prov = f" · provenance={h['provenance']}" if h.get("provenance") else ""
            badge = "".join(i18n.t(k, lang) + " " for k, on in (
                ("badge_stale", h["status"] == "stale"), ("badge_done", h["status"] == "done"),
                ("badge_inbox", h["dir_kind"] == "inbox")) if on)
            if h.get("provenance") in ("external_doc", "import"):
                # 외부 문서 유래 노트의 문구는 경계 표시 없이 검색 목록에 노출하지 않는다(writer.read_description과 동일 원칙)
                lines.append(f"- {badge}{h['name']} [{h['scope']}/{h['type']}/{h['dir_kind']}{prov}] "
                             + i18n.t("search_external_placeholder", lang, p=p, name=h["name"]))
            else:
                lines.append(f"- {badge}{h['name']} [{h['scope']}/{h['type']}/{h['dir_kind']}{prov}] {h['description']}")
                lines.append(f"  § {h['heading'] or body_lbl} L{h['line_start']}: {h['snippet']}")
        return banner + "\n".join(lines)

    def h_read(args: Mapping[str, Any]) -> str:
        doc_path = str(args.get("doc_path") or "").strip()
        if doc_path:
            ctx._maybe_atlas(ctx.manuals.ensure_fresh())
            try:
                line = max(0, int(args.get("line") or 0))
            except (TypeError, ValueError):
                line = 0
            d = ctx.manuals.read_doc(doc_path, line=line or None)
            session.tainted = True
            session.external_reads += 1
            more = i18n.t("truncated", lang) if d["truncated"] else ""
            head = i18n.t("read_external_header", lang, rel=d["rel_path"])
            if d.get("line_total"):
                nxt = d["line_end"] + 1 if d["line_end"] < d["line_total"] else 0
                head += " " + i18n.t("read_lines", lang, a=d["line_start"], b=d["line_end"], n=d["line_total"])
                if nxt:
                    head += " " + i18n.t("read_section_end" if d.get("section_end") else "read_section_more", lang)
                    head += " " + i18n.t("read_lines_next", lang, nxt=nxt)
            top = d["table_head"] + "\n" if d.get("table_head") else ""
            hid = ctx.manuals.converted_hidden_reasons(d["rel_path"])
            hid_warn = ("\n" + i18n.t("read_hidden_omitted_warn", lang, reasons=", ".join(hid))) if hid else ""
            return head + hid_warn + "\n" + wrap_external(top + d["text"] + more, d["rel_path"])
        name = str(args.get("name") or "").strip()
        ctx._maybe_atlas(ctx.store.ensure_fresh())
        try:
            line = max(0, int(args.get("line") or 0))
        except (TypeError, ValueError):
            line = 0
        r = ctx.store.read(name, max_chars=MAX_NOTE_WINDOW_SRC) if line else ctx.store.read(name)
        prov = f"\nprovenance: {r['provenance']}" if r.get("provenance") else ""
        more = i18n.t("truncated", lang) if r["truncated"] else ""
        warn = "\n" + i18n.t("read_stale_warn", lang) if r["status"] == "stale" else ""
        pos = ""
        if line:
            w = read_window(r["text"], line)
            r = dict(r, text=w["text"])
            more = i18n.t("truncated", lang) if w["truncated"] else ""
            pos = " " + i18n.t("read_lines", lang, a=w["line_start"], b=w["line_end"], n=w["line_total"])
            if w["line_end"] < w["line_total"]:
                pos += " " + i18n.t("read_lines_next", lang, nxt=w["line_end"] + 1)
        body_out = r["text"] + more
        if r.get("provenance") in ("external_doc", "import"):
            # 외부 문서 유래 노트를 읽으면 경계로 감싸고 현재 세션도 오염으로 표시한다(2세션 출처 세탁 차단)
            session.tainted = True
            session.external_reads += 1
            body_out = wrap_external(body_out, r["rel_path"])
        return f"{r['rel_path']} [{r['scope']}/{r['type']}/{r['status']}]{pos}{prov}{warn}\n\n{body_out}"

    def h_manual(args: Mapping[str, Any]) -> str:
        q = str(args.get("query") or "").strip()
        if not q:
            raise ValueError(i18n.t("err_query_required", lang))
        if not cfg.has_doc_roots:
            return i18n.t("err_no_doc_roots", lang)
        ctx._maybe_atlas(ctx.manuals.ensure_fresh())
        cat = str(args.get("category") or "all")
        inc_prior = bool(args.get("include_prior", False))
        inc_app = bool(args.get("include_appendix", False))
        hits = ctx.manuals.search(
            q, category=cat, limit=_limit(args),
            include_prior=inc_prior,
            include_appendix=inc_app,
        )
        banner = _offline_banner()
        plug = ctx.manuals.plugin
        is_cmp = getattr(plug, "is_compare_query", None) or plug.want_prior_comparison
        prior_hint = ""
        if not inc_prior and not is_cmp(q):
            if not hits or (len(hits) < 3 and not any(h.get("prior_companions") for h in hits)):
                excl = ctx.manuals.count_excluded_prior(q, category=cat, include_appendix=inc_app)
                if excl > 0:
                    prior_hint = "\n" + i18n.t("manual_excluded_prior_hint", lang, n=excl)
        if not hits:
            return banner + i18n.t("manual_empty", lang, q=q) + prior_hint
        session.tainted = True
        session.external_reads += 1
        trunc_lbl = " " + i18n.t("badge_truncated", lang)
        hid_lbl = " " + i18n.t("badge_hidden_omitted", lang)
        body = "\n".join(
            f"- {h['rel_path']} L{h['line_start']} [{h['badge'].strip('[]') or h['version_role']}]"
            f"{trunc_lbl if ctx.manuals.is_converted_truncated(h['rel_path']) else ''}"
            f"{hid_lbl if ctx.manuals.converted_hidden_reasons(h['rel_path']) else ''} {h['title']} › {h['breadcrumb']}\n  {h['snippet']}"
            + ("\n  " + i18n.t("manual_prior_companions", lang, paths=", ".join(h["prior_companions"]))
               if h.get("prior_companions") else "")
            for h in hits
        )
        if ctx.manuals.newer_index():
            old = i18n.t("manual_newer_index", lang) + "\n"
        elif ctx.manuals.outdated():
            old = i18n.t("manual_outdated", lang, p=p) + "\n"
        else:
            old = ""
        return banner + old + i18n.t("manual_header", lang, n=len(hits), p=p) + "\n" + wrap_external(body, "doc_roots search") + prior_hint

    def h_reindex(args: Mapping[str, Any]) -> str:
        target = str(args.get("target") or "all")
        full = bool(args.get("full", False))
        out = {}
        if target in ("kb", "all"):
            r_kb = ctx.store.reindex(full=full)
            out["kb"] = r_kb
            ctx._maybe_atlas(r_kb)
        if target in ("manuals", "all") and cfg.has_doc_roots:
            r_m = ctx.manuals.reindex(full=full)
            out["manuals"] = r_m
            ctx._maybe_atlas(r_m)
        return json.dumps(out, ensure_ascii=False, indent=1)

    def h_save(args: Mapping[str, Any]) -> str:
        prov = args.get("provenance")
        if session.tainted:
            prov = "external_doc"
        res = ctx.writer.save(
            topic=args.get("topic"),  # type: ignore[arg-type]
            description=args.get("description"),  # type: ignore[arg-type]
            body=args.get("body"),  # type: ignore[arg-type]
            scope=args.get("scope"),  # type: ignore[arg-type]
            note_type=args.get("type"),  # type: ignore[arg-type]
            tags=args.get("tags") or [],
            agent_name=session.client_name,
            canonical_ref=args.get("canonical_ref"),
            provenance=prov,
        )
        # 저장 직후 경량 증분 색인 + 비동기 성도 갱신(fail-open)
        try:
            ctx.store.reindex()
        except Exception:  # noqa: BLE001
            pass
        ctx.schedule_atlas()
        warn = (i18n.t("save_warn_prefix", lang) + "; ".join(res["warnings"])) if res["warnings"] else ""
        return i18n.t(
            "save_done", lang, rel=res["rel_path"], bytes=res["bytes"],
            prov=res["provenance"], saves=res["session_saves"], warn=warn,
        )

    def h_inbox(args: Mapping[str, Any]) -> str:
        ho = args.get("handoff")
        res = list_inbox(cfg.kb_root, limit=_limit(args, 20, 100), handoff=ho if isinstance(ho, bool) else None)
        if not res["items"]:
            return i18n.t("inbox_empty", lang)
        lines = [i18n.t("inbox_header", lang, n=res["total"])]
        for it in res["items"]:
            desc = read_description(Path(cfg.kb_root) / "_inbox" / it["filename"])
            lines.append(f"- {it['filename']} ({it['device']}/{it['agent']}{' · handoff' if it['handoff'] else ''})"
                         + (f"\n  {desc}" if desc else ""))
        return "\n".join(lines)

    lim = {"type": "integer", "minimum": 1, "maximum": 30}
    specs: List[Dict[str, Any]] = [
        {"logical": "search", "handler": h_search, "annotations": READ_ONLY,
         "description": i18n.t("tool_search_desc", lang),
         "schema": {"type": "object", "properties": {
             "query": {"type": "string"}, "scope": {"type": "string", "enum": scope_enum},
             "type": {"type": "string"}, "limit": lim, "include_inbox": {"type": "boolean"}},
             "required": ["query"], "additionalProperties": False}},
        {"logical": "read", "handler": h_read, "annotations": READ_ONLY,
         "description": i18n.t("tool_read_desc", lang),
         "schema": {"type": "object", "properties": {
             "name": {"type": "string"}, "doc_path": {"type": "string"},
             "line": {"type": "integer", "minimum": 1}}, "additionalProperties": False}},
        {"logical": "manual", "handler": h_manual, "annotations": READ_ONLY,
         "description": i18n.t("tool_manual_desc", lang),
         "schema": {"type": "object", "properties": {
             "query": {"type": "string"}, "category": {"type": "string"}, "limit": lim,
             "include_prior": {"type": "boolean"}, "include_appendix": {"type": "boolean"}},
             "required": ["query"], "additionalProperties": False}},
        {"logical": "reindex", "handler": h_reindex, "annotations": {**READ_ONLY, "idempotentHint": True},
         "description": i18n.t("tool_reindex_desc", lang),
         "schema": {"type": "object", "properties": {
             "target": {"type": "string", "enum": ["kb", "manuals", "all"]}, "full": {"type": "boolean"}},
             "additionalProperties": False}},
        {"logical": "save", "handler": h_save, "annotations": APPEND_ONLY,
         "description": i18n.t("tool_save_desc", lang),
         "schema": {"type": "object", "properties": {
             "topic": {"type": "string"}, "description": {"type": "string"}, "body": {"type": "string"},
             "scope": {"type": "string", "enum": scope_enum}, "type": {"type": "string", "enum": list(SAVE_TYPES)},
             "tags": {"type": "array", "items": {"type": "string"}}, "canonical_ref": {"type": "string"},
             "provenance": {"type": "string", "enum": list(PROVENANCE_VALUES)}},
             "required": ["topic", "description", "body", "scope", "type", "tags"], "additionalProperties": False}},
        {"logical": "inbox", "handler": h_inbox, "annotations": READ_ONLY,
         "description": i18n.t("tool_inbox_desc", lang),
         "schema": {"type": "object", "properties": {
             "limit": {"type": "integer", "minimum": 1, "maximum": 100}, "handoff": {"type": "boolean"}},
             "additionalProperties": False}},
    ]
    reg: Dict[str, Dict[str, Any]] = {}
    for s in specs:
        reg[cfg.tool_name(s["logical"])] = {
            "logical": s["logical"], "handler": s["handler"], "description": s["description"],
            "inputSchema": s["schema"], "annotations": s["annotations"],
        }
    return reg


def handle_message(
    msg: Any,
    registry: Mapping[str, Dict[str, Any]],
    session: SessionState,
    cfg: _config.ArodamConfig,
    logger: Optional[logging.Logger] = None,
) -> Optional[Dict[str, Any]]:
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    if "id" not in msg:
        return None
    rid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if not isinstance(method, str):
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32600, "message": "Invalid Request"}}
    if method == "initialize":
        req = params.get("protocolVersion") if isinstance(params, dict) else None
        ci = params.get("clientInfo") if isinstance(params, dict) else None
        if isinstance(ci, dict) and isinstance(ci.get("name"), str):
            from .writer import normalize_agent

            session.client_name = normalize_agent(ci["name"])
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": req if req in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[-1],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": cfg.server_name, "version": __version__},
            "instructions": i18n.t("instructions", cfg.lang, p=cfg.tool_prefix),
        }}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method in ("resources/list", "resources/templates/list", "prompts/list"):
        key = {"resources/list": "resources", "resources/templates/list": "resourceTemplates", "prompts/list": "prompts"}[method]
        return {"jsonrpc": "2.0", "id": rid, "result": {key: []}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": [
            {"name": n, "description": s["description"], "inputSchema": s["inputSchema"], "annotations": s["annotations"]}
            for n, s in registry.items()
        ]}}
    if method == "tools/call":
        if not isinstance(params, dict):
            return _tool_error(rid, "params는 객체여야 합니다.")
        spec = registry.get(params.get("name"))  # type: ignore[arg-type]
        args = params.get("arguments") or {}
        if spec is None:
            return _tool_error(rid, "알 수 없는 도구입니다.")
        if not isinstance(args, dict):
            return _tool_error(rid, "arguments는 객체여야 합니다.")
        allowed = set(spec["inputSchema"].get("properties", {}))
        unknown = sorted(set(args) - allowed)
        if unknown:
            return _tool_error(rid, "허용되지 않은 인자: " + ", ".join(unknown))
        try:
            text = spec["handler"](args)
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}], "isError": False}}
        except (ValueError, RuntimeError) as exc:
            return _tool_error(rid, str(exc), cfg.lang)
        except Exception as exc:  # noqa: BLE001 — 원시 입력값 노출 방지
            if logger:
                logger.warning("tool failure %s: %s", params.get("name"), type(exc).__name__)
            return _tool_error(rid, type(exc).__name__, cfg.lang)
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def _tool_error(rid: Any, message: str, lang: Optional[str] = None) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": i18n.t("err_prefix", lang, msg=message)}], "isError": True}}


def run_stdio(cfg: _config.ArodamConfig, stdin: Any = None, stdout: Any = None) -> int:
    _config.assert_reader_compatible(cfg)
    raw_in = stdin if stdin is not None else sys.stdin.buffer
    raw_out = stdout if stdout is not None else sys.stdout.buffer
    if stdout is None:
        sys.stdout = sys.stderr  # 우발적 print가 프로토콜 스트림을 깨지 않게 격리
    logger = logging.getLogger("arodam.server")
    ctx = ToolContext(cfg)
    session = SessionState()
    registry = build_registry(ctx, session)

    def send(obj: Dict[str, Any]) -> None:
        raw_out.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
        raw_out.flush()

    try:
        while True:
            line = raw_in.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line.decode("utf-8") if isinstance(line, bytes) else line)
            except (UnicodeDecodeError, json.JSONDecodeError):
                send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                continue
            resp = handle_message(msg, registry, session, cfg, logger)
            if resp is not None:
                send(resp)
    finally:
        ctx.close()
    return 0
