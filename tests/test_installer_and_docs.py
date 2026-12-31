"""마일스톤 3-C: Windows 설치기 오프라인 E2E + 공개 문서 검증.

- 설치기 E2E는 방금 빌드한 wheel 하나만 든 임시 ``wheelhouse``로 ``installer/install.ps1``을 실제 실행한다.
  사용자 폴더는 한글+공백 경로(``홍 길동``)이고, ``USERPROFILE``·``APPDATA``·``LOCALAPPDATA``·``ARODAM_HOME``은
  모두 임시 폴더다. ``HTTP(S)_PROXY``를 닫힌 포트로 돌려 네트워크를 쓰면 실패하게 만든 상태에서
  ``--no-index`` 오프라인 설치가 끝까지 성공해야 한다.
- 문서 검사는 타사 노트·메모리 제품명을 평문으로 두지 않기 위해 소문자 토큰의 SHA-256만 들고 대조한다.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unicodedata
import unittest
from pathlib import Path
from typing import Dict, List, Optional

from _support import ROOT, IsolatedTestCase
from arodam import config

PUBLIC_DOCS = (
    "README.md", "README.ko.md", "SECURITY.md", "CONTRIBUTING.md", "CHANGELOG.md",
    "docs/CASE_STUDY.md", "docs/CASE_STUDY.ko.md", "docs/NOTE_FORMAT_SPEC.md",
)
INSTALLER_FILES = ("installer/install.bat", "installer/install.ps1", "installer/uninstall.bat", "installer/uninstall.ps1")

# 타사 노트·메모리 제품명(소문자)의 SHA-256. 공개 트리에 이름 자체를 남기지 않는다.
PRODUCT_TOKEN_SHA256 = frozenset({
    "4e2295dd929e424aa1afde7049924cb231f451c9884d7915ae33690b73b227ec",
    "aa475625981493dc52fceb3cb9a39f54d22903284538f5562d2118678b6e6149",
    "a9aff9e0737a5d4a1e54696619dca2eab4d7f7d5b4b127bd399e39ad1e77c78f",
    "9c00698ac74e7a92334ccb98edd66de201b70df839727c1ef19b6d98fabf5dac",
    "31f61ed3e6e210c5f3f729345968bdbcf267cf0fbfec31eac02ed9966ba1d067",
    "01ff033d051e5a40b4e3db17f6276a7555eb0df7961521aa16d62bc77c74709a",
    "155e607825187242b6fd2023bee182418db35e8b8c9104def27b1f44448ac09f",
    "079f912e7f330a1bebb8f346ce65568201cec4bf4d2f7eeb69583578542bf91b",
    "e0bb10f49d3253b5660530f27e27985aed53a87d1b03278d41a2c336bd99e625",
    "585eb2250108f9317795f7bafe44882fa0785e6597667040f47783daf456ea62",
    "6c8f4e88ef789f9941f1e8120bd538d9edcf60be64d915f4f999edf76ea2c9b2",
    "1875762df9aa7737d0f6f4e0dc63bbd76cc4a2e88d0aa749211b812ddbd8673b",
    "682ad9f9a7219697f772dfd42688a5b967305b769a60e7455bd1baab8244a46e",
    "752ae8b3c213e675c07557b52f75ac9997827add6d683fae865b3c1bb7d923e9",
    "3a69d1f4524e83107fb506cb8929c25c4023742b52ffae66e8339ec76c2e03e4",
})
ARCH_CATEGORIES = (
    "Local Markdown note apps", "Server & vector-DB AI memory systems", "Single-AI built-in local memory",
)
ARCH_CATEGORIES_KO = ("로컬 마크다운 노트 앱", "서버·벡터DB형 AI 메모리", "단일 AI 내장 로컬 메모리")


def product_hits(text: str) -> List[str]:
    hits = []
    for m in re.finditer(r"[A-Za-z0-9]+", text):
        if hashlib.sha256(m.group(0).lower().encode("utf-8")).hexdigest() in PRODUCT_TOKEN_SHA256:
            hits.append(f"L{text.count(chr(10), 0, m.start()) + 1}")
    return hits


_CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_NEW_BLOCK = re.compile(r"\s*(?:#{1,6}\s|[-*+]\s|\d+[.)]\s)")


def _punct(ch):
    return bool(ch) and unicodedata.category(ch)[0] in "PS"


def _prose_blocks(text):
    """코드 블록을 빼고 인라인 문맥 단위(문단·목록 항목·제목·표 셀)로 묶은 [(줄번호, 글), …]을 돌려준다."""
    fence, block = None, []
    for no, line in enumerate(text.split("\n"), 1):
        line = re.sub(r"^\s*(?:>\s?)+", "", line)
        m = re.match(r"\s*(`{3,}|~{3,})", line)
        if m and (fence is None or m.group(1)[0] == fence):
            fence = None if fence else m.group(1)[0]
            line = ""
        elif fence:
            continue
        line = _CODE.sub(lambda c: "`" + "x" * (len(c.group(0)) - 2) + "`", line)
        table = line.lstrip().startswith("|")
        if block and (not line.strip() or table or _NEW_BLOCK.match(line)):
            yield block
            block = []
        if table:
            for cell in re.split(r"(?<!\\)\|", line):
                yield [(no, cell)]
        elif line.strip():
            block.append((no, line))
    if block:
        yield block


def markdown_render_traps(text):
    """[(줄번호, "~" 또는 "**", 주변 글)] — 빈 목록이면 통과."""
    out = []
    for block in _prose_blocks(text):
        opened = []
        for no, line in block:
            if "~" in line:
                out.append((no, "~", line.strip()[:70]))
            for m in re.finditer(r"(?<![\\*])\*\*(?!\*)", line):
                a, z = line[:m.start()][-1:], line[m.end():][:1]
                left = bool(z) and not z.isspace() and (not _punct(z) or not a or a.isspace() or _punct(a))
                right = bool(a) and not a.isspace() and (not _punct(a) or not z or z.isspace() or _punct(z))
                here = (no, "**", line[max(0, m.start() - 24): m.end() + 6].strip())
                if opened and right:
                    opened.pop()
                elif left:
                    opened.append(here)
                else:
                    out.append(here)
        out += opened
    return sorted(set(out))


class TestPublicMarkdownRendering(unittest.TestCase):
    """GitHub 화면에서 글이 깨지는 두 가지를 막는다: 물결표 취소선 · 그대로 노출되는 굵게 기호."""

    def test_public_docs_have_no_render_traps(self):
        files = [*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md"), *(ROOT / ".github").rglob("*.md")]
        kit = ROOT / "src" / "arodam" / "starter_kit"
        files += [*kit.rglob("*.md"), *kit.rglob("*.md.tmpl")]
        self.assertGreaterEqual(len(files), 14)
        for p in files:
            with self.subTest(doc=p.relative_to(ROOT).as_posix()):
                self.assertEqual(markdown_render_traps(p.read_text(encoding="utf-8")), [],
                                 "범위는 – (en dash), 어림은 '약'을 쓰고, 괄호·따옴표는 굵게 기호 밖에 둡니다")

    def test_detector_catches_known_traps(self):
        bad = ("응답 1~5ms · 대형 20~200ms", "**[추가]**를 누릅니다", "**개인 폴더(또는 클라우드)**에 둡니다", '**"오프라인"**으로')
        ok = ("응답 1–5ms", "[**추가**]를 누릅니다", "**개인 폴더**(또는 클라우드)에 둡니다", "`~/.arodam` 폴더", "**[추가]** 단추",
              "**두 줄에 걸친\n굵게** 표시", "```text\n1~5 **[x]**를\n```", "| **가** | 나 |")
        for s in bad:
            self.assertTrue(markdown_render_traps(s), s)
        for s in ok:
            self.assertEqual(markdown_render_traps(s), [], s)


class TestPublicDocs(unittest.TestCase):
    def read(self, rel: str) -> str:
        data = (ROOT / rel).read_bytes()
        self.assertFalse(data.startswith(b"\xef\xbb\xbf"), f"{rel}: BOM 금지")
        return data.decode("utf-8")

    def test_docs_exist_utf8_lf(self):
        for rel in PUBLIC_DOCS + INSTALLER_FILES:
            with self.subTest(rel=rel):
                text = self.read(rel)
                self.assertTrue(text.strip(), f"{rel}: 비어 있음")
                if not rel.endswith(".bat"):
                    self.assertNotIn("\r", text, f"{rel}: LF만 허용")

    def test_no_third_party_product_names(self):
        for rel in PUBLIC_DOCS:
            with self.subTest(rel=rel):
                self.assertEqual(product_hits(self.read(rel)), [], f"{rel}: 타사 제품명 발견")

    def test_product_token_matcher_works(self):
        # 해시 대조가 실제로 동작하는지(대소문자·점 접두 포함) 합성 토큰으로 확인한다.
        name = bytes.fromhex("6f6273696469616e").decode("ascii")
        self.assertEqual(len(product_hits(f"x .{name.capitalize()} y\n{name.upper()}")), 2)
        self.assertEqual(product_hits("Arodam works with plain markdown folders."), [])

    def test_no_copyleft_mention_and_installer_ascii(self):
        for rel in PUBLIC_DOCS:
            self.assertNotRegex(self.read(rel), r"(?i)\bAGPL\b", rel)
        for rel in INSTALLER_FILES:
            data = (ROOT / rel).read_bytes()
            self.assertTrue(all(b < 0x80 for b in data), f"{rel}: 순수 ASCII여야 합니다")

    def test_brand_tagline_links_and_architecture_table(self):
        en, ko = self.read("README.md"), self.read("README.ko.md")
        from arodam import __version__
        self.assertIn(f"Arodam (`v{__version__}`)", en)
        self.assertIn("# Arodam", en)
        self.assertIn("Arodam Atlas", en)
        self.assertIn("README.ko.md", en)
        self.assertIn("README.md", ko)
        self.assertIn(f"# 아로담 (Arodam) v{__version__}", ko)
        self.assertIn("아로담 성도", ko)
        for cat in ARCH_CATEGORIES:
            self.assertIn(cat, en)
        for cat in ARCH_CATEGORIES_KO:
            self.assertIn(cat, ko)
        self.assertIn("Works alongside your existing Markdown note apps & vault folders", en)
        self.assertIn("기존 마크다운 노트 앱·볼트 폴더와 함께 쓰기", ko)
        for doc in ("docs/CASE_STUDY.md", "docs/NOTE_FORMAT_SPEC.md", "SECURITY.md", "CONTRIBUTING.md",
                    "CHANGELOG.md"):
            self.assertIn(doc, en)
        self.assertIn("## [0.9.0]", self.read("CHANGELOG.md"))

    def test_case_study_uses_ranges_and_valid_manifests(self):
        for rel in ("docs/CASE_STUDY.md", "docs/CASE_STUDY.ko.md"):
            text = self.read(rel)
            blocks = re.findall(r"```json\n(.*?)```", text, re.S)
            self.assertGreaterEqual(len(blocks), 2, rel)
            for b in blocks:
                data = json.loads(b)
                self.assertIn("doc_roots", data)
                self.assertIn("min_reader_version", data)
                merged, extra = config.validate_manifest(data, rel)  # 실제 검증기를 통과하는 예시여야 한다
                self.assertEqual(extra, {})
                self.assertEqual(merged["doc_roots"], data["doc_roots"])
        en = self.read("docs/CASE_STUDY.md")
        for phrase in ("100+ long-term notes", "200,000+ lines of reference manuals", "Local FTS5 lookup",
                       "Domain A", "Domain B"):
            self.assertIn(phrase, en)
        ko = self.read("docs/CASE_STUDY.ko.md")
        for phrase in ("100여 건의 장기기억", "20만 줄 이상의 참고 문서"):
            self.assertIn(phrase, ko)

    def test_note_format_spec_fields(self):
        spec = self.read("docs/NOTE_FORMAT_SPEC.md")
        for field in ("id", "type", "scope", "source", "created", "updated", "status", "tags", "provenance",
                      "suspicious_hidden_text", "min_reader_version", "min_writer_version", "rule_proposal",
                      "handoff", "[[wikilink]]"):
            self.assertIn(field, spec)

    def test_security_doc_points(self):
        sec = self.read("SECURITY.md")
        for phrase in ("doc_roots", "nonce", "over-mark", "best effort", "Unicode Tag", "secret"):
            self.assertIn(phrase.lower(), sec.lower(), phrase)

    def test_pyproject_release_and_manifest(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertFalse(any(c.startswith("Development Status") for c in data["project"]["classifiers"]))
        self.assertNotIn("beta", data["project"]["description"].lower())
        self.assertEqual(data["project"]["dependencies"], [])
        mi = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for token in ("README.ko.md", "CHANGELOG.md", "CONTRIBUTING.md", "docs", "installer"):
            self.assertIn(token, mi)

    def test_license_notice_and_pyproject_bucho(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["license"], "LicenseRef-BUCHO-Free-Public-Arodam-1.0")
        self.assertEqual(data["project"]["authors"], [{"name": "BUCHO"}])
        self.assertEqual(data["project"]["license-files"], ["LICENSE", "NOTICE"])
        self.assertFalse(any(c.startswith("License ::") for c in data["project"]["classifiers"]),
                         "PEP 639: license 식과 License 분류자를 함께 쓰지 않는다")
        lic = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(lic.startswith("BUCHO 무료 공개 라이선스 (아로담 / Arodam)\n\n저작권 © 2026 BUCHO (부초)\n"))
        for token in ("[아로담 추가 허락]", "원작: BUCHO — 아로담 (Arodam)", "BUCHO Free-of-Charge Public License (Arodam)",
                      "[Additional Permission for Arodam]", "Original work: BUCHO — Arodam",
                      "the Korean version shall prevail."):
            self.assertIn(token, lic)
        self.assertNotIn("Apache License", lic)
        notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
        for token in ("아로담 (Arodam)", "저작권 © 2026 BUCHO (부초)", "--with-pdf", "BSD-3-Clause",
                      "Copyright © 2026 BUCHO", "[Trademarks & Branding]"):
            self.assertIn(token, notice)
        self.assertNotIn("not bundled with this distribution", notice, "옛 pypdf 문장(사실 오류) 제거")
        contrib = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertNotIn("licensed under Apache-2.0", contrib)
        self.assertIn("irrevocable right to use it", contrib)
        for readme in ("README.md", "README.ko.md"):
            txt = (ROOT / readme).read_text(encoding="utf-8")
            self.assertNotIn("Apache-2.0 —", txt, readme)
            self.assertIn("Copyright © 2026 BUCHO (부초)", txt, readme)
            self.assertNotIn("헌법 코어", txt, readme)
            self.assertNotIn("constitution core", txt, readme)
        for path in ("LICENSE", "NOTICE", "README.md", "README.ko.md", "CONTRIBUTING.md", "CHANGELOG.md",
                     "pyproject.toml", "docs/NOTE_FORMAT_SPEC.md"):
            raw = (ROOT / path).read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{path}: BOM 없음")
            self.assertNotIn(b"\r\n", raw, f"{path}: LF 줄바꿈")

    def test_brand_icon_packaging_and_shortcuts(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn("assets/*", data["tool"]["setuptools"]["package-data"]["arodam"])
        self.assertIn("recursive-include src/arodam/assets *", (ROOT / "MANIFEST.in").read_text(encoding="utf-8"))
        assets = ROOT / "src" / "arodam" / "assets"
        self.assertTrue((assets / "arodam.ico").read_bytes().startswith(b"\x00\x00\x01\x00"))
        for png in ("arodam_16.png", "arodam_32.png", "arodam_40.png", "arodam_48.png", "arodam_64.png", "arodam_128.png",
                    "arodam_launcher_128.png"):
            self.assertTrue((assets / png).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"), png)
        ps = (ROOT / "installer" / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("'assets' / 'arodam.ico'", ps)
        self.assertIn("SetIconLocation(iconPath, 0)", ps)
        self.assertEqual(ps.count('$workDir, $ArodamIco,'), 2, "Atlas·Doctor = 대표 arodam.ico")
        self.assertEqual(ps.count('$workDir, $LauncherIco,'), 1, "Launcher = 전용 arodam_launcher.ico")
        self.assertIn('"arodam_launcher.ico"', ps)
        self.assertTrue(ps.isascii())
        # 아이콘 캐시 갱신(ie4uinit -show)은 fail-open이며 격리 테스트(ARODAM_HOME)에서는 실행하지 않는다
        self.assertIn('ie4uinit.exe', ps)
        i_ie4 = ps.index("ie4uinit.exe")
        self.assertIn("if (-not $env:ARODAM_HOME) {", ps[max(0, i_ie4 - 300):i_ie4])
        import importlib.util

        spec = importlib.util.spec_from_file_location("release_audit_icons", ROOT / "scripts" / "release_audit.py")
        ra = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(ra)
        for name in ("arodam/assets/arodam.ico", "arodam/assets/arodam_16.png", "arodam/assets/arodam_32.png",
                     "arodam/assets/arodam_40.png", "arodam/assets/arodam_48.png", "arodam/assets/arodam_64.png",
                     "arodam/assets/arodam_128.png", "arodam/assets/arodam_launcher_128.png",
                     "arodam/gui_theme.py"):
            self.assertTrue(any(re.fullmatch(a, name) for a in ra.WHEEL_ALLOW), name)
            self.assertTrue(any(re.fullmatch(r, name) for r in ra.WHEEL_REQUIRED), name)
            self.assertTrue(any(re.fullmatch(a, "src/" + name) for a in ra.SDIST_ALLOW), name)
            self.assertTrue(any(re.fullmatch(r, "src/" + name) for r in ra.SDIST_REQUIRED), name)
        # 이진 아이콘은 누출 정규식 검사 대상이 아니다(UnicodeDecodeError 없이 건너뜀)
        self.assertIsNone(ra.decode_text((assets / "arodam.ico").read_bytes(), "arodam/assets/arodam.ico"))
        self.assertIsNone(ra.decode_text((assets / "arodam_32.png").read_bytes()))
        self.assertEqual(ra.decode_text("plain text".encode("utf-8"), "a.py"), "plain text")


# ---------------------------------------------------------------------------
# 설치기 E2E
# ---------------------------------------------------------------------------

def _windows_powershell() -> Optional[str]:
    if os.name != "nt":
        return None
    sysroot = os.environ.get("SystemRoot", "")
    cand = Path(sysroot) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(cand) if cand.is_file() else shutil.which("powershell")


POWERSHELL = _windows_powershell()
PWSH = shutil.which("pwsh") if os.name == "nt" else None
GIT = shutil.which("git")


def _decode(b: bytes) -> str:
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("cp949", errors="replace")


def _snapshot(root: Path) -> Dict[str, str]:
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "<dir>"
    return out


@unittest.skipUnless(POWERSHELL and GIT, "Windows PowerShell·git 필요")
class TestPackagedAiUsageRules(unittest.TestCase):
    """공개 패키지에서 AI 사용 규칙(먼저 검색 · 묻지 않고 능동 저장 · 정리/엮기 스킬 · 읽기 전용 외부 폴더)이 빠지면 안 된다."""

    def rule_docs(self) -> Dict[str, str]:
        import importlib.util

        spec = importlib.util.spec_from_file_location("arodam_build_wheelhouse", ROOT / "scripts" / "build_wheelhouse.py")
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        snip = ROOT / "src" / "arodam" / "starter_kit"
        docs = {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in ("README.md", "README.ko.md")}
        for rel in ("snippets/AGENTS.md.tmpl", "snippets/CLAUDE.md.tmpl", "KNOWLEDGE/README.md"):
            docs[rel] = (snip / rel).read_text(encoding="utf-8")
        docs["START_HERE.txt"] = mod.render_start_here("0.0.0")
        return docs

    def test_rules_present_in_every_packaged_doc(self):
        for rel, txt in self.rule_docs().items():
            with self.subTest(doc=rel):
                # 먼저 검색(저토큰): 라우트 포인터 → manual 원문 → search → 필요한 부분만 read
                self.assertIn("[ARODAM-ROUTE]", txt)
                for tool in ("manual", "search", "read"):
                    self.assertRegex(txt, r"(arodam_|\{\{tool_prefix\}\})" + tool)
                # 묻지 않고 능동 저장 · _inbox 전용 · 비밀값 금지
                self.assertRegex(txt, r"(arodam_|\{\{tool_prefix\}\})save")
                self.assertTrue("without asking" in txt or "묻지 않고" in txt, "능동 저장 규칙")
                self.assertIn("_inbox/", txt)
                self.assertIn("API", txt, "비밀값·API 키 저장 금지")
                self.assertIn("rule_proposal", txt)
                self.assertIn("EXTERNAL_DOC", txt)
                # 스킬과 호출 문구
                for token in ("arodam-tidy", "arodam-organize", "아로담 정돈", "인박스 정리", "노트 건강검진",
                              "tidy inbox", "폴더 정리", "성도로 엮어줘", "organize folder"):
                    self.assertIn(token, txt)
                # 업무·팀 폴더는 읽기 전용 외부 폴더로 연결
                self.assertIn("add-root", txt)
                self.assertTrue("read-only" in txt or "읽기 전용" in txt)
                self.assertIn("+ Add folder", txt)

    def test_setup_guides_explain_connect_and_brand_folder(self):
        docs = self.rule_docs()
        for rel in ("README.md", "README.ko.md", "KNOWLEDGE/README.md", "START_HERE.txt"):
            with self.subTest(doc=rel):
                txt = docs[rel]
                self.assertIn("arodam connect", txt)
                for token in ("CLAUDE.md", "GEMINI.md", "AGENTS.md", "Arodam/", "arodam.manifest.json", "KNOWLEDGE/"):
                    self.assertIn(token, txt)
        for rel in ("README.md", "README.ko.md"):
            self.assertIn("@local/<alias>/guide/index.md" if rel == "README.md" else "@local/<이름>/guide/index.md", docs[rel])
        for rel in ("snippets/AGENTS.md.tmpl", "snippets/CLAUDE.md.tmpl"):
            self.assertIn("{{server_name}}", docs[rel])
            self.assertIn("status: stale", docs[rel])
            self.assertIn("01_memory/", docs[rel])


@unittest.skipUnless(os.name == "nt", "Windows installer/uninstaller E2E")
class TestInstallerE2E(IsolatedTestCase):
    wheelhouse: Path
    _build_tmp: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._build_tmp = Path(tempfile.mkdtemp(prefix="arodam-wheel-"))
        cp = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            capture_output=True, check=True)
        src_copy = cls._build_tmp / "src"
        for rel in [x for x in cp.stdout.decode("utf-8").split("\x00") if x]:
            if not (ROOT / rel).is_file():
                continue
            dst = src_copy / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, dst)
        cls.wheelhouse = cls._build_tmp / "wheelhouse"
        env = dict(os.environ, PIP_NO_CACHE_DIR="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONDONTWRITEBYTECODE="1")
        b = subprocess.run([sys.executable, "-B", "-m", "pip", "wheel", "--no-build-isolation", "--no-deps",
                            "--no-index", str(src_copy), "-w", str(cls.wheelhouse)],
                           capture_output=True, env=env, cwd=str(cls._build_tmp), timeout=300)
        if b.returncode != 0:
            shutil.rmtree(cls._build_tmp, ignore_errors=True)
            raise RuntimeError(_decode(b.stderr)[-2000:])
        shutil.rmtree(src_copy, ignore_errors=True)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls._build_tmp, ignore_errors=True)

    def setUp(self) -> None:
        super().setUp()
        # 한글+공백 사용자 폴더로 격리 환경을 다시 잡는다.
        self.user = self.tmp / "Users" / "홍 길동"
        self.appdata = self.user / "AppData" / "Roaming"
        self.localappdata = self.user / "AppData" / "Local"
        self.arodam_home_k = self.user / ".arodam"
        self.desktop = self.user / "Desktop"
        self.od_desktop = self.user / "OneDrive" / "Desktop"
        for d in (self.appdata, self.localappdata, self.desktop, self.od_desktop):
            d.mkdir(parents=True, exist_ok=True)
        self.install_dir = self.localappdata / "arodam" / "venv"
        self.start_menu = self.appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Arodam"
        from arodam import __version__
        self.wheels = sorted(self.wheelhouse.glob(f"arodam-{__version__}-py3-none-any.whl"))

    def ps_env(self) -> Dict[str, str]:
        sysroot = os.environ.get("SystemRoot", r"C:\Windows")
        keep = ("SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT", "TEMP", "TMP", "NUMBER_OF_PROCESSORS",
                "PROCESSOR_ARCHITECTURE", "OS")
        env = {k: os.environ[k] for k in keep if k in os.environ}
        # PATH에는 시스템 폴더만 둔다: 실제 claude/codex/uv/py가 보이지 않아 결과가 결정적이다.
        env["PATH"] = os.pathsep.join([str(Path(sysroot) / "System32"), sysroot,
                                       str(Path(sysroot) / "System32" / "WindowsPowerShell" / "v1.0")])
        env.update({
            "USERPROFILE": str(self.user), "HOME": str(self.user), "APPDATA": str(self.appdata),
            "LOCALAPPDATA": str(self.localappdata), "ARODAM_HOME": str(self.arodam_home_k),
            "CLAUDE_CONFIG_DIR": str(self.user / ".claude"), "CODEX_HOME": str(self.user / ".codex"),
            "OneDrive": str(self.user / "OneDrive"),
            # 네트워크를 쓰려 하면 즉시 실패하도록 닫힌 포트를 프록시로 지정한다.
            "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
            "PIP_NO_CACHE_DIR": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
        })
        return env

    def run_ps(self, script: str, *args: str, exe: Optional[str] = None, timeout: float = 600.0):
        cmd = [exe or POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(ROOT / "installer" / script), *args]
        r = subprocess.run(cmd, capture_output=True, env=self.ps_env(), cwd=str(self.user), timeout=timeout)
        return r.returncode, _decode(r.stdout) + _decode(r.stderr)

    def run_arodam(self, *args: str):
        exe = self.install_dir / "Scripts" / "arodam.exe"
        r = subprocess.run([str(exe), *args], capture_output=True, env=self.ps_env(), cwd=str(self.user), timeout=180)
        return r.returncode, _decode(r.stdout), _decode(r.stderr)

    def assert_desktops_untouched(self) -> None:
        self.assertEqual(list(self.desktop.iterdir()), [], "바탕화면에 파일이 생기면 안 됩니다")
        self.assertEqual(list(self.od_desktop.iterdir()), [], "OneDrive 바탕화면에 파일이 생기면 안 됩니다")

    def test_offline_install_cli_e2e_and_uninstall_preserves_knowledge(self):
        self.assertEqual(len(self.wheels), 1, list(self.wheelhouse.iterdir()))
        reg_file = self.tmp / "uninstall_reg.json"
        rc, out = self.run_ps("install.ps1", "-Wheelhouse", str(self.wheelhouse), "-InstallDir", str(self.install_dir),
                              "-StartMenuDir", str(self.start_menu), "-UninstallRegFile", str(reg_file),
                              "-PythonExe", sys.executable)
        self.assertEqual(rc, 0, out[-4000:])
        self.assertIn("Method      : venv-offline", out)
        from arodam import __version__
        self.assertIn(f"arodam {__version__}", out)
        info = json.loads((self.install_dir / "arodam-install.json").read_text(encoding="utf-8"))
        self.assertEqual(info["method"], "venv-offline")
        self.assertFalse(info["profiles_existed_before"])
        self.assertTrue(info["uninstall_reg_added"])
        uninst_dir = self.localappdata / "arodam"
        self.assertEqual(Path(info["uninstaller_dir"]).resolve(), uninst_dir.resolve())
        self.assertTrue((uninst_dir / "uninstall.ps1").is_file(), "설치 폴더에 uninstall.ps1 복사본 보관")
        self.assertTrue((uninst_dir / "uninstall.bat").is_file(), "설치 폴더에 uninstall.bat 복사본 보관")
        reg = json.loads(reg_file.read_text(encoding="utf-8"))
        self.assertEqual(reg["DisplayName"], "Arodam Atlas")
        self.assertEqual(reg["DisplayVersion"], __version__)
        self.assertEqual(reg["Publisher"], "BUCHO")
        self.assertIn("uninstall.ps1", reg["UninstallString"])
        self.assertIn("-PauseOnExit", reg["UninstallString"])
        self.assertNotIn("-PauseOnExit", reg["QuietUninstallString"])
        lnks = sorted(p.name for p in self.start_menu.iterdir())
        self.assertEqual(lnks, ["Arodam Atlas.lnk", "Arodam Doctor.lnk", "Arodam Launcher.lnk"])
        read_lnk_ps = (
            "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
            "Add-Type -TypeDefinition @'\n"
            "using System; using System.Runtime.InteropServices; using System.Runtime.InteropServices.ComTypes; using System.Text;\n"
            "[ComImport, Guid(\"00021401-0000-0000-C000-000000000046\")] internal class SL {}\n"
            "[ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid(\"000214F9-0000-0000-C000-000000000046\")]\n"
            "internal interface ISL {\n"
            "  void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder f, int c, IntPtr p, int fl);\n"
            "  void GetIDList(out IntPtr i); void SetIDList(IntPtr i);\n"
            "  void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder n, int c); void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string n);\n"
            "  void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder d, int c); void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string d);\n"
            "  void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder a, int c); void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string a);\n"
            "  void GetHotkey(out short h); void SetHotkey(short h); void GetShowCmd(out int s); void SetShowCmd(int s);\n"
            "  void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder p, int c, out int i);\n"
            "  void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string p, int i);\n"
            "  void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string p, int r); void Resolve(IntPtr h, int f); void SetPath([MarshalAs(UnmanagedType.LPWStr)] string f);\n"
            "}\n"
            "public static class LnkReader {\n"
            "  public static string[] Read(string p) {\n"
            "    var l=(ISL)new SL(); ((IPersistFile)l).Load(p,0);\n"
            "    var t=new StringBuilder(1024); l.GetPath(t,1024,IntPtr.Zero,0);\n"
            "    var a=new StringBuilder(1024); l.GetArguments(a,1024);\n"
            "    var ic=new StringBuilder(1024); int idx; l.GetIconLocation(ic,1024,out idx);\n"
            "    Marshal.FinalReleaseComObject(l); return new[]{t.ToString(),a.ToString(),ic.ToString()+\",\"+idx};\n"
            "  }\n"
            "}\n"
            "'@; [LnkReader]::Read($env:ARODAM_LNK)"
        )
        for name, tail, arg in (("Arodam Atlas.lnk", "pythonw.exe", "-m arodam atlas --live --app"),
                                ("Arodam Doctor.lnk", "cmd.exe", "doctor"),
                                ("Arodam Launcher.lnk", "pythonw.exe", "arodam.gui")):
            env = self.ps_env()
            env["ARODAM_LNK"] = str(self.start_menu / name)
            r = subprocess.run([POWERSHELL, "-NoProfile", "-Command", read_lnk_ps], capture_output=True, env=env, timeout=60)
            target, args, icon_loc = (_decode(r.stdout).strip().splitlines() + ["", "", ""])[:3]
            self.assertTrue(target.lower().endswith(tail.lower()), (name, target))
            self.assertIn(arg, args, name)
            # 아로담 브랜드 아이콘: 설치된 패키지의 assets/arodam.ico,0
            # 대표(황금 길잡이별) arodam.ico · 런처만 전용(에메랄드) arodam_launcher.ico
            want_ico = "arodam_launcher.ico" if name == "Arodam Launcher.lnk" else "arodam.ico"
            self.assertTrue(icon_loc.lower().endswith(f"\\arodam\\assets\\{want_ico},0"), (name, icon_loc))
            self.assertTrue(Path(icon_loc.rsplit(",", 1)[0]).is_file(), (name, icon_loc))
        self.assert_desktops_untouched()

        # --- CLI E2E (설치된 venv의 arodam.exe) ---
        rc, so, se = self.run_arodam("--version")
        self.assertEqual((rc, so.strip()), (0, f"arodam {__version__}"), se)
        cloud = self.user / "Cloud Drive" / "My Brain"
        (cloud / "Docs").mkdir(parents=True)
        (cloud / "Docs" / "guide.md").write_text("# 가이드\n\n원본 문서는 읽기 전용입니다.\n", encoding="utf-8")
        rc, so, se = self.run_arodam("init", "--non-interactive", "--knowledge-dir", str(cloud / "KNOWLEDGE"),
                                     "--doc-root", str(cloud / "Docs"), "--device-name", "pc-a")
        self.assertEqual(rc, 0, so + se)
        self.assertTrue(json.loads(so)["manifest_created"])
        note = cloud / "KNOWLEDGE" / "01_memory" / "my_note.md"
        note.write_text(IsolatedTestCase.note("my_note", "사용자 노트 본문"), encoding="utf-8")
        rc, so, se = self.run_arodam("reindex")
        self.assertEqual(rc, 0, so + se)
        rc, so, se = self.run_arodam("atlas")
        self.assertEqual(rc, 0, so + se)
        atlas_html = Path(so.strip().splitlines()[-1])
        self.assertTrue(atlas_html.is_file(), so)
        self.assertTrue(str(atlas_html).startswith(str(self.arodam_home_k)), "Atlas는 로컬 캐시에 생성")
        rc, so, se = self.run_arodam("doctor")
        self.assertEqual(rc, 0, so + se)
        rc, so, se = self.run_arodam("connect", "antigravity")
        self.assertEqual(rc, 0, so + se)
        agy = self.user / ".gemini" / "config"
        self.assertIn("arodam", json.loads((agy / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"])
        self.assertTrue((agy / "skills" / "arodam-organize" / "SKILL.md").is_file())

        before = _snapshot(cloud)
        self.assertIn("KNOWLEDGE/01_memory/my_note.md", before)
        self.assertIn("Docs/guide.md", before)

        # 실사용 중 생성되는 성도 전용 브라우저 프로필(atlas_app)·로그(logs)·런처 잠금 파일 시뮬레이션
        app_cache = uninst_dir / "atlas_app" / "f49a437c5daa" / "Default" / "Cache"
        app_cache.mkdir(parents=True, exist_ok=True)
        (app_cache / "data_0").write_bytes(b"x" * 4096)
        logs_dir = uninst_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        (logs_dir / "gui_error.log").write_text("simulated log\n", encoding="utf-8")
        (self.arodam_home_k / "launcher.lock").write_text("0", encoding="utf-8")
        (self.arodam_home_k / "gui_prefs.json").write_text('{"theme":"dark"}', encoding="utf-8")

        # --- 제거: 설치 폴더(%LOCALAPPDATA%\arodam) 안의 복사본 uninstall.bat을 그 폴더 안에서 직접 실행 ---
        # Windows Explorer 더블클릭과 동일하게 cmd /d /s /c 전체 명령을 외곽 따옴표로 감싼다(한글+공백 경로 보호).
        uninst_cmd = (
            f'cmd.exe /d /s /c ""{uninst_dir / "uninstall.bat"}" '
            f'-InstallDir "{self.install_dir}" -StartMenuDir "{self.start_menu}" '
            f'-UninstallRegFile "{reg_file}""'
        )
        r_un = subprocess.run(
            uninst_cmd, capture_output=True, env=self.ps_env(), cwd=str(uninst_dir), timeout=300,
        )
        out = _decode(r_un.stdout) + _decode(r_un.stderr)
        self.assertEqual(r_un.returncode, 0, out[-4000:])
        self.assertNotIn("batch file cannot be found", out.lower(), out[-2000:])
        self.assertFalse(self.install_dir.exists(), "venv 제거")
        self.assertFalse(uninst_dir.exists(), "설치 폴더 복사본·atlas_app·logs와 빈 %LOCALAPPDATA%\\arodam 폴더까지 깔끔히 제거")
        self.assertFalse((self.arodam_home_k / "launcher.lock").exists(), "런처 잠금 파일 정리")
        self.assertFalse((self.arodam_home_k / "gui_prefs.json").exists(), "런처 환경 파일 정리")
        self.assertFalse(reg_file.exists(), "Windows 설정 > 앱 제거 항목 원복")
        self.assertFalse(self.start_menu.exists(), "시작 메뉴 바로가기 폴더 제거")
        self.assertEqual(_snapshot(cloud), before, "클라우드 KNOWLEDGE·원본 문서는 100% 보존")
        self.assertNotIn("arodam", json.loads((agy / "mcp_config.json").read_text(encoding="utf-8")).get("mcpServers", {}))
        self.assertFalse((agy / "skills" / "arodam-organize").exists())
        self.assertFalse((self.arodam_home_k / "cache").exists(), "재생성 가능한 로컬 캐시 제거")
        self.assertFalse((self.arodam_home_k / "profiles.json").exists())
        self.assertEqual(len(list(self.arodam_home_k.glob("profiles.json.uninstalled-*"))), 1, "프로필은 지우지 않고 보관")
        self.assert_desktops_untouched()
        print(f"\n[installer-e2e] offline --no-index · user='{self.user.name}' · method={info['method']} · "
              f"{info['version']} · start_menu_lnk={len(lnks)} · desktop_files=0 · "
              f"cloud_files_preserved={sum(1 for v in before.values() if v != '<dir>')}/"
              f"{sum(1 for v in before.values() if v != '<dir>')} · venv_removed=True")

    def test_dry_run_uses_isolated_defaults_and_changes_nothing(self):
        for exe in [x for x in (POWERSHELL, PWSH) if x]:
            with self.subTest(exe=Path(exe).name):
                rc, out = self.run_ps("install.ps1", "-Wheelhouse", str(self.wheelhouse), "-DryRun",
                                      "-PythonExe", sys.executable, exe=exe, timeout=120)
                self.assertEqual(rc, 0, out[-3000:])
                self.assertIn("Dry run finished.", out)
                self.assertIn("--no-index", out)
                self.assertFalse((self.localappdata / "arodam").exists(), "dry-run은 아무것도 만들지 않음")
                self.assertFalse(self.start_menu.exists())
                rc, out = self.run_ps("uninstall.ps1", "-DryRun", exe=exe, timeout=120)
                self.assertEqual(rc, 0, out[-3000:])
        self.assert_desktops_untouched()

    def test_with_pdf_requires_pypdf_wheel_offline(self):
        rc, out = self.run_ps("install.ps1", "-Wheelhouse", str(self.wheelhouse), "-WithPdf", "-DryRun",
                              "-PythonExe", sys.executable, timeout=120)
        self.assertEqual(rc, 2, out)
        self.assertIn("pypdf", out)

    def test_install_bat_passes_arguments(self):
        r = subprocess.run(["cmd.exe", "/d", "/c", str(ROOT / "installer" / "install.bat"), "-DryRun", "-Wheelhouse",
                            str(self.wheelhouse), "-PythonExe", sys.executable],
                           capture_output=True, env=self.ps_env(), cwd=str(self.user), timeout=120)
        out = _decode(r.stdout) + _decode(r.stderr)
        self.assertEqual(r.returncode, 0, out[-3000:])
        self.assertIn("Dry run finished.", out)

    def test_uninstall_bat_passes_arguments(self):
        r = subprocess.run(["cmd.exe", "/d", "/c", str(ROOT / "installer" / "uninstall.bat"), "-DryRun"],
                           capture_output=True, env=self.ps_env(), cwd=str(self.user), timeout=120)
        out = _decode(r.stdout) + _decode(r.stderr)
        self.assertEqual(r.returncode, 0, out[-3000:])
        self.assertIn("Dry run: nothing will be changed.", out)


if __name__ == "__main__":
    unittest.main()
