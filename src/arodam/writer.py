"""``_inbox/`` append-only 작성기 (Tier 2 · 표준 라이브러리 전용).

- 파일명: ``<ULID>_<기기명>_<에이전트>_<토픽>.md`` — ULID라 이름순 = 시간순
- ``open('xb')`` 배타 생성 1회 쓰기 + fsync, 기존 파일 덮어쓰기·삭제 없음
- 기기명: NFC 정규화 후 ``^[A-Za-z0-9가-힣.-]{1,32}$`` (밑줄 금지 — 파일명 구분자)
- 시각: UTC ISO-8601(``Z``)
- ``provenance``: agent | user | external_doc | import
"""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import _paths
from . import config as _config
from . import secrets as _secrets

SAVE_TYPES = ("feedback", "case", "procedure", "reference", "handoff", "rule_proposal")
HANDOFF_TYPE = "handoff"
PROVENANCE_VALUES = ("agent", "user", "external_doc", "import")
MAX_TOPIC_LEN = 40
MAX_AGENT_LEN = 16
MAX_DESC_LEN = 200
MAX_BODY_LEN = 20_000
MAX_TAGS = 12
MAX_TAG_LEN = 40
MAX_SAVES_PER_SESSION = 20
MAX_PEEK_BYTES = 1_048_576
# _merged.log에서 "처리 끝"으로 보는 결과(kept · approved는 대기열에 남긴다)
CLOSED_RESULTS = frozenset({"merged", "dup", "rejected", "expired"})

_RE_TOPIC_BAD = re.compile(r"[^0-9a-z가-힣-]+")
_RE_AGENT_BAD = re.compile(r"[^0-9a-z-]+")
_RE_MULTI_DASH = re.compile(r"-{2,}")


def normalize_device_name(name: str) -> str:
    """NFC 정규화 후 규칙 검사. 어긋나면 ValueError."""
    n = unicodedata.normalize("NFC", (name or "").strip())
    if not _config.is_valid_device_name(n):
        raise ValueError("기기명은 1~32자 영문·숫자·한글·점·하이픈만 허용됩니다(밑줄 금지).")
    return n


def normalize_topic(topic: str, max_len: int = MAX_TOPIC_LEN) -> str:
    t = unicodedata.normalize("NFC", (topic or "").strip().lower())
    t = _RE_TOPIC_BAD.sub("-", t)
    t = _RE_MULTI_DASH.sub("-", t).strip("-")
    return (t[:max_len].strip("-")) or "note"


def normalize_agent(agent: Optional[str], max_len: int = MAX_AGENT_LEN) -> str:
    a = _RE_AGENT_BAD.sub("-", (agent or "agent").strip().lower())
    a = _RE_MULTI_DASH.sub("-", a).strip("-")
    return (a[:max_len].strip("-")) or "agent"


def yaml_dq(val: str) -> str:
    """YAML 큰따옴표 문자열(JSON 호환 이스케이프)."""
    import json

    return json.dumps(val, ensure_ascii=False)


def normalize_body_hash(body: str) -> str:
    norm = "\n".join(ln.rstrip() for ln in body.replace("\r\n", "\n").strip().split("\n"))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def list_inbox(kb_root: Path, limit: int = 20, handoff: Optional[bool] = None) -> Dict[str, Any]:
    """미병합 _inbox 파일 목록(최신순). _merged.log에 기록된 파일은 제외한다."""
    inbox = Path(kb_root) / "_inbox"
    merged = merged_filenames(Path(kb_root) / "_merged.log")
    items: List[Dict[str, Any]] = []
    try:
        names = sorted((e.name for e in os.scandir(inbox) if e.is_file(follow_symlinks=False)), reverse=True)
    except OSError:
        names = []
    for nm in names:
        info = _paths.parse_inbox_filename(nm)
        if info is None or nm.lower() in merged:
            continue
        is_handoff = info["topic"].startswith(_paths.HANDOFF_TOPIC_PREFIX)
        if handoff is not None and is_handoff != handoff:
            continue
        ep = _paths.ulid_epoch(info["ulid"])
        items.append({
            "filename": nm, "device": info["device"], "agent": info["agent"], "topic": info["topic"],
            "handoff": is_handoff, "created_at": _paths.utc_now_iso(ep) if ep is not None else None,
        })
    return {"total": len(items), "items": items[: max(1, int(limit))]}


def read_description(path: Path, max_chars: int = 160) -> str:
    """카드 머리말의 description 한 줄(앞 4KB만 읽음). 없거나 못 읽으면 빈 문자열."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fp:
            head = fp.read(4096)
    except OSError:
        return ""
    from .store import parse_note  # 지연 import(순환 방지)

    fm = parse_note(head)[0] if "\n---" in head[3:] else {}
    # 외부 문서에서 온 카드의 문구는 경계 표시 없이 내보내지 않는다(내용은 arodam_read로 확인)
    if str(fm.get("provenance") or "") in ("external_doc", "import"):
        return f"(provenance={fm['provenance']})"
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(fm.get("description") or "")).strip()[:max_chars]


def merged_filenames(log_path: Path) -> Set[str]:
    """_merged.log(탭 구분: utc · 파일명 · 결과 · 대상 · 비고)에 기록된 파일명(소문자) 집합."""
    out: Set[str] = set()
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as fp:
            for ln in fp:
                parts = ln.rstrip("\n").split("\t")
                if len(parts) >= 3 and parts[1].strip() and parts[2].strip() in CLOSED_RESULTS:
                    out.add(parts[1].strip().lower())
    except OSError:
        pass
    return out


class InboxWriter:
    """세션 저장 상한 · 중복 본문 거부 · 시크릿 차단 · 불변 xb 저장."""

    def __init__(
        self,
        kb_root: Path,
        *,
        device_name: str,
        valid_scopes: Sequence[str],
        read_only_reason: Optional[str] = None,
        extra_secret_patterns: Sequence[str] = (),
        secret_providers: Optional[_secrets.ProviderSet] = None,
        max_saves: int = MAX_SAVES_PER_SESSION,
    ) -> None:
        self.kb_root = Path(kb_root)
        self.device_name = normalize_device_name(device_name)
        self.scope_order: Tuple[str, ...] = tuple(dict.fromkeys(valid_scopes))
        self.valid_scopes = frozenset(self.scope_order)
        self.read_only_reason = read_only_reason
        self.extra_secret_patterns = list(extra_secret_patterns)
        self.secret_providers = secret_providers
        self.max_saves = int(max_saves)
        self._save_count = 0
        self._seen: Set[str] = set()
        self._seen_loaded = False

    @classmethod
    def from_config(cls, cfg: Any) -> "InboxWriter":
        providers = _secrets.ProviderSet.from_module_paths(cfg.secret_providers) if cfg.secret_providers else None
        return cls(
            cfg.kb_root,
            device_name=cfg.device_name,
            valid_scopes=cfg.scope_enum,
            read_only_reason=cfg.read_only_reason,
            extra_secret_patterns=cfg.extra_secret_patterns,
            secret_providers=providers,
        )

    def _load_seen(self) -> None:
        if self._seen_loaded:
            return
        self._seen_loaded = True
        inbox = self.kb_root / "_inbox"
        merged = merged_filenames(self.kb_root / "_merged.log")
        try:
            entries = list(os.scandir(inbox))
        except OSError:
            return
        for e in entries:
            try:
                if not e.is_file(follow_symlinks=False) or e.name.lower() in merged:
                    continue
                if e.stat(follow_symlinks=False).st_size > MAX_PEEK_BYTES:
                    continue
                txt = Path(e.path).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
            except OSError:
                continue
            end = txt.find("\n---\n", 4)
            if txt.startswith("---\n") and end != -1:
                self._seen.add(normalize_body_hash(txt[end + 5:]))

    def save(
        self,
        *,
        topic: str,
        description: str,
        body: str,
        scope: str,
        note_type: str,
        tags: Sequence[str],
        agent_name: str = "agent",
        canonical_ref: Optional[str] = None,
        provenance: Optional[str] = None,
    ) -> Dict[str, Any]:
        if self.read_only_reason:
            raise ValueError(f"읽기 전용 모드라 저장할 수 없습니다: {self.read_only_reason}")
        if self._save_count >= self.max_saves:
            raise ValueError(f"세션당 저장 상한({self.max_saves}회)에 도달했습니다.")
        if not isinstance(topic, str) or not topic.strip():
            raise ValueError("topic은 비어 있을 수 없습니다.")
        if not isinstance(description, str) or not description.strip():
            raise ValueError("description은 비어 있을 수 없습니다.")
        desc = re.sub(r"\s+", " ", description).strip()
        if len(desc) > MAX_DESC_LEN:
            raise ValueError(f"description은 {MAX_DESC_LEN}자 이하여야 합니다.")
        if not isinstance(body, str) or not body.strip():
            raise ValueError("body는 비어 있을 수 없습니다.")
        body_c = body.replace("\r\n", "\n").replace("\r", "\n").strip()
        if len(body_c) > MAX_BODY_LEN:
            raise ValueError(f"body는 {MAX_BODY_LEN:,}자 이하여야 합니다.")
        if scope not in self.valid_scopes:
            raise ValueError("scope는 " + ", ".join(repr(s) for s in self.scope_order) + " 중 하나여야 합니다.")
        if note_type not in SAVE_TYPES:
            raise ValueError("type은 " + ", ".join(SAVE_TYPES) + " 중 하나여야 합니다.")
        if note_type != HANDOFF_TYPE and normalize_topic(topic).startswith(_paths.HANDOFF_TOPIC_PREFIX):
            raise ValueError("'handoff-'로 시작하는 topic은 type='handoff'에서만 쓸 수 있습니다.")
        prov = (provenance or "agent").strip()
        if prov not in PROVENANCE_VALUES:
            raise ValueError("provenance는 " + ", ".join(PROVENANCE_VALUES) + " 중 하나여야 합니다.")
        if not isinstance(tags, (list, tuple)) or not tags:
            raise ValueError("tags는 1개 이상의 문자열 목록이어야 합니다.")
        tags_c: List[str] = []
        for t in tags:
            if not isinstance(t, str):
                raise ValueError("tags 항목은 문자열이어야 합니다.")
            tc = t.strip()
            if not tc:
                continue
            if any(c in tc for c in "[],\r\n") or any(ord(c) < 32 or ord(c) == 127 for c in tc):
                raise ValueError("tags 항목에는 제어문자나 '[', ']', ','를 쓸 수 없습니다.")
            if len(tc) > MAX_TAG_LEN:
                raise ValueError(f"tags 항목은 {MAX_TAG_LEN}자 이하여야 합니다.")
            if tc.lower() not in (x.lower() for x in tags_c):
                tags_c.append(tc)
        if not tags_c or len(tags_c) > MAX_TAGS:
            raise ValueError(f"유효한 tags는 1~{MAX_TAGS}개여야 합니다.")
        canon = (canonical_ref or "").strip() or None

        fields = [("topic", topic), ("description", desc), ("tags", " ".join(tags_c)), ("body", body_c)]
        if canon:
            fields.append(("canonical_ref", canon))
        findings, warnings = _secrets.scan_secrets(fields, self.extra_secret_patterns, self.secret_providers)
        if findings:
            summary = ", ".join(f"{f['rule']}({f['field']} L{f['line']})" for f in findings[:5])
            raise ValueError(f"시크릿 의심 패턴이 감지되어 저장을 차단했습니다: {summary}. 값 대신 이름만 기록하세요.")

        bh = normalize_body_hash(body_c)
        self._load_seen()
        if bh in self._seen:
            raise ValueError(f"동일한 본문(body_sha256={bh})이 이미 _inbox에 있어 중복 저장을 거부했습니다.")
        inbox = self.kb_root / "_inbox"
        if not inbox.is_dir():
            raise RuntimeError("KNOWLEDGE/_inbox 폴더에 접근할 수 없습니다(동기화 상태를 확인하세요).")

        topic_slug = normalize_topic(topic)
        if note_type == HANDOFF_TYPE and not topic_slug.startswith(_paths.HANDOFF_TOPIC_PREFIX):
            topic_slug = normalize_topic(_paths.HANDOFF_TOPIC_PREFIX + topic_slug)
        agent_slug = normalize_agent(agent_name)
        now = _paths.utc_now_iso()
        target: Optional[Path] = None
        payload = b""
        stem = ""
        for _ in range(5):
            ulid = _paths.ulid_new()
            stem = f"{ulid}_{self.device_name}_{agent_slug}_{topic_slug}"
            lines = [
                "---",
                f"name: {stem}",
                f"description: {yaml_dq(desc)}",
                f"scope: {scope}",
                f"type: {note_type}",
                "status: active",
                f"tags: [{', '.join(tags_c)}]",
            ]
            if canon:
                lines.append(f"canonical_ref: {yaml_dq(canon)}")
            lines += [
                f"provenance: {prov}",
                f"updated: {now[:10]}",
                f"created_at: {now}",
                f"source_device: {self.device_name}",
                f"source_agent: {agent_slug}",
                f"body_sha256: {bh}",
                "---",
            ]
            payload = ("\n".join(lines) + "\n\n" + body_c + "\n").encode("utf-8")
            cand = inbox / f"{stem}.md"
            try:
                with open(cand, "xb") as fp:
                    fp.write(payload)
                    fp.flush()
                    os.fsync(fp.fileno())
                target = cand
                break
            except FileExistsError:
                continue
            except OSError as exc:
                # 부분 파일이 남아도 삭제하지 않는다(공유 폴더 삭제는 동기화 사고를 부른다)
                raise RuntimeError(f"_inbox 쓰기 실패({type(exc).__name__}) — 부분 파일은 삭제하지 않았습니다.") from exc
        if target is None:
            raise RuntimeError("고유 _inbox 파일명 생성에 5회 연속 실패했습니다.")
        size = target.stat().st_size
        if size != len(payload):
            raise RuntimeError("저장 크기가 일치하지 않습니다(파일은 삭제하지 않았습니다).")
        self._save_count += 1
        self._seen.add(bh)
        return {
            "filename": target.name,
            "name": stem,
            "rel_path": f"_inbox/{target.name}",
            "bytes": size,
            "body_sha256": bh,
            "provenance": prov,
            "source_device": self.device_name,
            "source_agent": agent_slug,
            "warnings": warnings,
            "session_saves": f"{self._save_count}/{self.max_saves}",
        }
