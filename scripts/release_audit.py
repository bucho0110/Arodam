#!/usr/bin/env python3
"""Arodam 릴리스 유출 감사기 (표준 라이브러리 전용 · 범용 엔진).

이 파일에는 어떤 비공개 금지어도 들어 있지 않다. 금지어는 리포 밖 파일로 넘긴다.

사용:
    python -B scripts/release_audit.py --repo . --dist dist_tmp --denylist <비공개 정규식 파일>
    python -B scripts/release_audit.py --repo . --denylist-hashes <sha256 목록 파일>   # 공개 CI용

4대 게이트
  1) wheel/sdist 화이트리스트(허가 외 파일 0건) + 필수 파일 존재
  2) Git 추적·미추적(무시 제외) 파일 전체(이 스크립트 자신 포함) + wheel/sdist 본문 금지어 0건
     (Google Drive 바로가기 폴더 이름은 src/arodam/_paths.py와 *.md 문서에서만 허용, 폴더 ID는 항상 차단)
  3) AGPL 의존성·import 0건
  4) 유효 옥텟 RFC1918 사설 IP 0건 + ``git log`` 작성자·커미터 메타데이터 감사

종료 코드: 0 = 통과 · 1 = 위반 발견 · 2 = 사용 오류
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import tomllib
import unicodedata
import zipfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

MAX_SCAN_BYTES = 8 * 1024 * 1024

# --- 1) 화이트리스트 · 필수 파일 ------------------------------------------------
WHEEL_ALLOW = (
    r"arodam/[A-Za-z0-9_]+\.py",
    r"arodam/plugins/[A-Za-z0-9_]+\.py",
    r"arodam/atlas_assets/[A-Za-z0-9_.-]+\.(?:js|css)",
    r"arodam/assets/[A-Za-z0-9_.-]+\.(?:ico|png)",
    r"arodam/starter_kit/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:md|json|tmpl)",
    r"arodam-[^/]+\.dist-info/(?:METADATA|WHEEL|RECORD|entry_points\.txt|top_level\.txt|licenses/(?:LICENSE|NOTICE))",
)
STARTER_REQUIRED = (
    r"starter_kit/arodam\.manifest\.json", r"starter_kit/KNOWLEDGE/README\.md",
    r"starter_kit/KNOWLEDGE/00_INDEX\.md", r"starter_kit/KNOWLEDGE/routing_rules\.json",
    r"starter_kit/skills/arodam-organize/SKILL\.md", r"starter_kit/skills/arodam-tidy/SKILL\.md",
    r"starter_kit/snippets/CLAUDE\.md\.tmpl", r"starter_kit/snippets/AGENTS\.md\.tmpl",
)
CORE_MODULES = (
    "__init__", "__main__", "cli", "gui", "gui_theme", "hooks", "route_shim", "server", "config", "_paths", "i18n", "store", "writer", "manuals", "manual_search",
    "router", "atlas", "atlas_window", "doctor", "tidy", "converter", "scanner", "rules", "connect", "secrets",
)
WHEEL_REQUIRED = tuple(rf"arodam/{m}\.py" for m in CORE_MODULES) + tuple(rf"arodam/{s}" for s in STARTER_REQUIRED) + (
    r"arodam/atlas_assets/atlas\.js", r"arodam/atlas_assets/atlas\.css",
    r"arodam/assets/arodam\.ico", r"arodam/assets/arodam_32\.png", r"arodam/assets/arodam_64\.png", r"arodam/assets/arodam_128\.png", r"arodam/assets/arodam_launcher_128\.png", r"arodam/assets/arodam_16\.png", r"arodam/assets/arodam_40\.png", r"arodam/assets/arodam_48\.png", r"arodam/assets/arodam_launcher\.ico", r"arodam/assets/arodam_launcher_16\.png", r"arodam/assets/arodam_launcher_32\.png", r"arodam/assets/arodam_launcher_40\.png", r"arodam/assets/arodam_launcher_48\.png", r"arodam/assets/arodam_launcher_64\.png",
    r"arodam-[^/]+\.dist-info/licenses/LICENSE", r"arodam-[^/]+\.dist-info/licenses/NOTICE",
)
SDIST_ALLOW = (
    r"(?:pyproject\.toml|LICENSE|NOTICE|README\.md|README\.ko\.md|SECURITY\.md|CONTRIBUTING\.md|CHANGELOG\.md"
    r"|MANIFEST\.in|PKG-INFO|setup\.cfg)",
    r"docs/[A-Za-z0-9_.-]+\.md",
    r"docs/benchmarks/[A-Za-z0-9_.-]+\.json",
    r"installer/(?:install\.bat|install\.ps1|uninstall\.bat|uninstall\.ps1)",
    r"src/arodam/[A-Za-z0-9_]+\.py",
    r"src/arodam/plugins/[A-Za-z0-9_]+\.py",
    r"src/arodam/atlas_assets/[A-Za-z0-9_.-]+\.(?:js|css)",
    r"src/arodam/assets/[A-Za-z0-9_.-]+\.(?:ico|png)",
    r"src/arodam/starter_kit/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:md|json|tmpl)",
    r"src/arodam\.egg-info/(?:PKG-INFO|SOURCES\.txt|dependency_links\.txt|entry_points\.txt|requires\.txt|top_level\.txt)",
    r"tests/[A-Za-z0-9_]+\.py",
    r"scripts/(?:release_audit|build_wheelhouse)\.py",
)
DOC_REQUIRED = (
    r"README\.md", r"README\.ko\.md", r"SECURITY\.md", r"CONTRIBUTING\.md", r"CHANGELOG\.md",
    r"docs/CASE_STUDY\.md", r"docs/CASE_STUDY\.ko\.md", r"docs/NOTE_FORMAT_SPEC\.md",
)
INSTALLER_REQUIRED = (
    r"installer/install\.bat", r"installer/install\.ps1",
    r"installer/uninstall\.bat", r"installer/uninstall\.ps1",
)
SDIST_REQUIRED = (
    r"LICENSE", r"NOTICE", r"pyproject\.toml", r"PKG-INFO", r"scripts/release_audit\.py",
    r"scripts/build_wheelhouse\.py",
    r"tests/test_[A-Za-z0-9_]+\.py", r"tests/test_converter\.py", r"tests/test_scanner_rules\.py",
    r"tests/test_connect_cli_e2e\.py", r"tests/test_installer_and_docs\.py", r"tests/test_v091\.py", r"tests/test_v092\.py",
    r"src/arodam/assets/arodam\.ico", r"src/arodam/assets/arodam_32\.png", r"src/arodam/assets/arodam_64\.png", r"src/arodam/assets/arodam_128\.png", r"src/arodam/assets/arodam_launcher_128\.png", r"src/arodam/assets/arodam_16\.png", r"src/arodam/assets/arodam_40\.png", r"src/arodam/assets/arodam_48\.png", r"src/arodam/assets/arodam_launcher\.ico", r"src/arodam/assets/arodam_launcher_16\.png", r"src/arodam/assets/arodam_launcher_32\.png", r"src/arodam/assets/arodam_launcher_40\.png", r"src/arodam/assets/arodam_launcher_48\.png", r"src/arodam/assets/arodam_launcher_64\.png",
) + DOC_REQUIRED + INSTALLER_REQUIRED + tuple(rf"src/arodam/{m}\.py" for m in CORE_MODULES) + tuple(rf"src/arodam/{s}" for s in STARTER_REQUIRED)
REPO_REQUIRED = (
    "LICENSE", "NOTICE", "pyproject.toml", "MANIFEST.in", "README.md", "README.ko.md", "SECURITY.md",
    "CONTRIBUTING.md", "CHANGELOG.md", "docs/CASE_STUDY.md", "docs/CASE_STUDY.ko.md", "docs/NOTE_FORMAT_SPEC.md",
    "installer/install.bat", "installer/install.ps1", "installer/uninstall.bat", "installer/uninstall.ps1",
    "scripts/release_audit.py",
    "scripts/build_wheelhouse.py",
)
REPO_FORBIDDEN = re.compile(r"(?:^|/)(?:__pycache__/|[^/]+\.(?:pyc|sqlite\d?|sqlite-wal|sqlite-shm|db)$|\.env$)")

# --- 2) 내장 규칙(비공개 단어 아님) ----------------------------------------------
GDRIVE_SHORTCUT_RX = re.compile(r"[.]shortcut-targets-by-id")
GDRIVE_FOLDER_ID_RX = re.compile(r"[.]shortcut-targets-by-id[\\/]+[A-Za-z0-9_-]{12,}")
SHORTCUT_ALLOWED = re.compile(r"(?:^|/)arodam/_paths\.py$|\.md$")

# --- 3) AGPL ------------------------------------------------------------------
AGPL_NAMES = ("pymupdf", "fitz", "pyhwp", "hwp5")
AGPL_IMPORT_RX = re.compile(r"^\s*(?:import|from)\s+(" + "|".join(AGPL_NAMES) + r")\b", re.M | re.I)
AGPL_REQ_RX = re.compile(r"^Requires-Dist:\s*(" + "|".join(AGPL_NAMES) + r")\b", re.M | re.I)

# --- 4) 사설 IP · git 메타 ------------------------------------------------------
_OCT = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
PRIVATE_IP_RX = re.compile(
    r"(?<![\d.])(?:10\." + _OCT + r"\." + _OCT + r"\." + _OCT
    + r"|172\.(?:1[6-9]|2\d|3[01])\." + _OCT + r"\." + _OCT
    + r"|192\.168\." + _OCT + r"\." + _OCT + r")(?![\d.]*\d)"
)
DEFAULT_EMAIL_ALLOW = r"^[A-Za-z0-9._+-]+@users\.noreply\.github\.com$|^noreply@[A-Za-z0-9.-]+$"


class Report:
    def __init__(self) -> None:
        self.sections: Dict[str, List[str]] = {
            "whitelist_violations": [], "missing_required": [], "leaks": [], "agpl": [],
            "private_ip": [], "git_log": [], "repo_hygiene": [],
        }
        self.info: List[str] = []

    def add(self, key: str, msg: str) -> None:
        self.sections[key].append(msg)

    @property
    def ok(self) -> bool:
        return not any(self.sections.values())

    def counts(self) -> Dict[str, int]:
        return {k: len(v) for k, v in self.sections.items()}


# ---------------------------------------------------------------------------
# 입력 읽기
# ---------------------------------------------------------------------------

def load_denylist(path: Optional[Path]) -> List[Tuple[str, "re.Pattern[str]"]]:
    if path is None:
        return []
    rules = []
    for i, ln in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        try:
            rules.append((f"denylist#L{i}", re.compile(s)))
        except re.error as exc:
            raise SystemExit(f"denylist L{i} 정규식 오류: {exc}")
    return rules


def load_hashes(path: Optional[Path]) -> set:
    if path is None:
        return set()
    out = set()
    for ln in path.read_text(encoding="utf-8-sig").splitlines():
        s = ln.strip().lower()
        if re.fullmatch(r"[0-9a-f]{64}", s):
            out.add(s)
    return out


def token_hash(tok: str) -> str:
    return hashlib.sha256(unicodedata.normalize("NFC", tok).lower().encode("utf-8")).hexdigest()


BINARY_ASSET_RX = re.compile(r"\.(?:ico|png|gif)$", re.I)
BINARY_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\x00\x00\x01\x00", b"GIF87a", b"GIF89a")


def decode_text(data: bytes, name: str = "") -> Optional[str]:
    """텍스트면 str, 이진(브랜드 아이콘·문서 이미지 .ico/.png/.gif 포함)이면 None — 이진은 누출 정규식 검사 대상이 아니다."""
    if (name and BINARY_ASSET_RX.search(name)) or data.startswith(BINARY_MAGIC):
        return None
    if b"\x00" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def git(repo: Path, *args: str) -> Tuple[int, str]:
    try:
        cp = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)
    return cp.returncode, cp.stdout.decode("utf-8", errors="replace")


def repo_files(repo: Path) -> List[str]:
    """추적 파일 + 무시되지 않은 미추적 파일(커밋 전 감사도 같은 범위를 보도록)."""
    code, out = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if code != 0:
        raise SystemExit("git ls-files 실패: --repo가 Git 저장소인지 확인하세요.")
    return sorted({p for p in out.split("\x00") if p})


# ---------------------------------------------------------------------------
# 본문 검사
# ---------------------------------------------------------------------------

def scan_text(label: str, rel: str, text: str, rules: Sequence[Tuple[str, "re.Pattern[str]"]], hashes: set,
              rep: Report) -> None:
    for name, rx in rules:
        for m in rx.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            rep.add("leaks", f"{label}:{rel}:L{line} {name}")
    if hashes:
        for m in re.finditer(r"[\w.-]+", text):
            tok = m.group(0)
            if token_hash(tok) in hashes:
                line = text.count("\n", 0, m.start()) + 1
                rep.add("leaks", f"{label}:{rel}:L{line} denylist-hash")
    for m in GDRIVE_FOLDER_ID_RX.finditer(text):
        rep.add("leaks", f"{label}:{rel}:L{text.count(chr(10), 0, m.start()) + 1} gdrive-folder-id")
    if not SHORTCUT_ALLOWED.search(rel):
        for m in GDRIVE_SHORTCUT_RX.finditer(text):
            rep.add("leaks", f"{label}:{rel}:L{text.count(chr(10), 0, m.start()) + 1} gdrive-shortcut-outside-allowed")
    if rel.endswith(".py"):
        for m in AGPL_IMPORT_RX.finditer(text):
            rep.add("agpl", f"{label}:{rel}: import {m.group(1)}")
    for m in AGPL_REQ_RX.finditer(text):
        rep.add("agpl", f"{label}:{rel}: Requires-Dist {m.group(1)}")
    for m in PRIVATE_IP_RX.finditer(text):
        rep.add("private_ip", f"{label}:{rel}:L{text.count(chr(10), 0, m.start()) + 1}")


def check_pyproject(repo: Path, rep: Report) -> None:
    pp = repo / "pyproject.toml"
    try:
        data = tomllib.loads(pp.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        rep.add("repo_hygiene", f"pyproject.toml 읽기 실패: {type(exc).__name__}")
        return
    proj = data.get("project", {})
    deps = list(proj.get("dependencies", []))
    for extra in (proj.get("optional-dependencies") or {}).values():
        deps.extend(extra)
    for d in deps:
        name = re.split(r"[\s<>=!~;\[]", str(d).strip(), maxsplit=1)[0].lower()
        if name in AGPL_NAMES:
            rep.add("agpl", f"pyproject.toml dependency: {name}")
    if proj.get("dependencies"):
        rep.add("repo_hygiene", "pyproject.toml: 코어 dependencies는 비어 있어야 합니다")


def check_whitelist(label: str, names: Iterable[str], allow: Sequence[str], required: Sequence[str], rep: Report) -> None:
    allow_rx = [re.compile(a) for a in allow]
    names = list(names)
    for n in names:
        if n.endswith("/"):
            continue
        if not any(rx.fullmatch(n) for rx in allow_rx):
            rep.add("whitelist_violations", f"{label}: {n}")
    for req in required:
        rx = re.compile(req)
        if not any(rx.fullmatch(n) for n in names):
            rep.add("missing_required", f"{label}: {req}")


def audit_wheel(path: Path, rules, hashes, rep: Report) -> None:
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        check_whitelist(f"wheel {path.name}", names, WHEEL_ALLOW, WHEEL_REQUIRED, rep)
        for n in names:
            info = zf.getinfo(n)
            if n.endswith("/") or info.file_size > MAX_SCAN_BYTES:
                continue
            text = decode_text(zf.read(n), n)
            if text is not None:
                scan_text(f"wheel {path.name}", n, text, rules, hashes, rep)


def audit_sdist(path: Path, rules, hashes, rep: Report) -> None:
    with tarfile.open(path, "r:gz") as tf:
        members = [m for m in tf.getmembers() if m.isfile()]
        rels = []
        for m in members:
            parts = m.name.split("/", 1)
            rels.append(parts[1] if len(parts) == 2 else parts[0])
        check_whitelist(f"sdist {path.name}", rels, SDIST_ALLOW, SDIST_REQUIRED, rep)
        for m, rel in zip(members, rels):
            if m.size > MAX_SCAN_BYTES:
                continue
            fp = tf.extractfile(m)
            if fp is None:
                continue
            text = decode_text(fp.read(), rel)
            if text is not None:
                scan_text(f"sdist {path.name}", rel, text, rules, hashes, rep)


def audit_git_log(repo: Path, rules, hashes, email_allow: "re.Pattern[str]", rep: Report) -> int:
    code, out = git(repo, "log", "--all", "--format=%an%n%ae%n%cn%n%ce")
    if code != 0:
        rep.info.append("git log: 커밋 없음(감사 대상 0줄)")
        return 0
    lines = [ln for ln in out.splitlines() if ln.strip()]
    for i, ln in enumerate(lines):
        for name, rx in rules:
            if rx.search(ln):
                rep.add("git_log", f"commit-meta line {i + 1}: {name}")
        if hashes and any(token_hash(t) in hashes for t in re.findall(r"[\w.-]+", ln)):
            rep.add("git_log", f"commit-meta line {i + 1}: denylist-hash")
        if i % 2 == 1 and not email_allow.search(ln):
            rep.add("git_log", f"commit-meta line {i + 1}: email not in allow pattern")
        if PRIVATE_IP_RX.search(ln):
            rep.add("git_log", f"commit-meta line {i + 1}: private ip")
    return len(lines)


def run_audit(
    repo: Path,
    dist: Optional[Path],
    denylist: Optional[Path],
    denylist_hashes: Optional[Path],
    *,
    check_git_log: bool = True,
    email_allow: str = DEFAULT_EMAIL_ALLOW,
    require_sdist: bool = False,
) -> Report:
    rep = Report()
    rules = load_denylist(denylist)
    hashes = load_hashes(denylist_hashes)
    rep.info.append(f"denylist 규칙 {len(rules)}개 · 해시 {len(hashes)}개")
    files = repo_files(repo)
    rep.info.append(f"리포 파일 {len(files)}개(자기 자신 포함 여부: {'scripts/release_audit.py' in files})")
    for req in REPO_REQUIRED:
        if req not in files:
            rep.add("missing_required", f"repo: {req}")
    for rel in files:
        if REPO_FORBIDDEN.search(rel):
            rep.add("repo_hygiene", f"repo: 추적 금지 파일 {rel}")
        p = repo / rel
        try:
            if p.stat().st_size > MAX_SCAN_BYTES:
                continue
            text = decode_text(p.read_bytes(), rel)
        except OSError:
            continue
        if text is not None:
            scan_text("repo", rel, text, rules, hashes, rep)
    check_pyproject(repo, rep)
    if dist is not None:
        wheels = sorted(dist.glob("arodam-*.whl"))
        sdists = sorted(dist.glob("arodam-*.tar.gz"))
        if not wheels:
            rep.add("missing_required", f"dist: wheel 없음 ({dist})")
        if require_sdist and not sdists:
            rep.add("missing_required", f"dist: sdist 없음 ({dist})")
        for w in wheels:
            audit_wheel(w, rules, hashes, rep)
        for s in sdists:
            audit_sdist(s, rules, hashes, rep)
        rep.info.append(f"wheel {len(wheels)}개 · sdist {len(sdists)}개 감사")
    if check_git_log:
        n = audit_git_log(repo, rules, hashes, re.compile(email_allow), rep)
        rep.info.append(f"git log 메타데이터 {n}줄 감사")
    return rep


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Arodam 릴리스 유출 감사")
    ap.add_argument("--repo", default=".", help="Git 저장소 루트")
    ap.add_argument("--dist", help="wheel/sdist가 든 폴더")
    ap.add_argument("--denylist", help="비공개 금지어 정규식 파일(리포 밖)")
    ap.add_argument("--denylist-hashes", help="금지 토큰 SHA-256 목록 파일(공개 CI용)")
    ap.add_argument("--no-git-log", action="store_true")
    ap.add_argument("--email-allow", default=DEFAULT_EMAIL_ALLOW)
    ap.add_argument("--require-sdist", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    repo = Path(a.repo).resolve()
    if not (repo / "pyproject.toml").is_file():
        sys.stderr.write("--repo에 pyproject.toml이 없습니다.\n")
        return 2
    rep = run_audit(
        repo,
        Path(a.dist).resolve() if a.dist else None,
        Path(a.denylist) if a.denylist else None,
        Path(a.denylist_hashes) if a.denylist_hashes else None,
        check_git_log=not a.no_git_log,
        email_allow=a.email_allow,
        require_sdist=a.require_sdist,
    )
    if a.json:
        sys.stdout.write(json.dumps({"ok": rep.ok, "counts": rep.counts(), "info": rep.info, "findings": rep.sections},
                                    ensure_ascii=False, indent=2) + "\n")
    else:
        for ln in rep.info:
            sys.stdout.write(f"[info] {ln}\n")
        for key, items in rep.sections.items():
            for it in items[:200]:
                sys.stdout.write(f"[{key}] {it}\n")
        c = rep.counts()
        sys.stdout.write(
            "SUMMARY " + " ".join(f"{k}={v}" for k, v in c.items()) + f" RESULT={'PASS' if rep.ok else 'FAIL'}\n"
        )
    return 0 if rep.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
