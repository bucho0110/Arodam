"""v0.9.3 테스트: 아로담(Arodam) 리브랜딩 · 공식 로고 1종 통일(성도 구형 SVG 제거) · 구 매니페스트 읽기 호환 폴백."""

from __future__ import annotations

import base64
import json
import re
import struct
import unittest
from pathlib import Path

from _support import ROOT, IsolatedTestCase

import arodam
from arodam import atlas
from arodam import config as _config

ASSETS = ROOT / "src" / "arodam" / "assets"
OLD_BRAND = re.compile("sae" + "gim|새" + "김", re.IGNORECASE)  # 이 파일 자체가 검사에 걸리지 않게 나눠 쓴다
LEGACY_MANIFEST = "sae" + "gim.manifest.json"


def png_size(path: Path) -> tuple:
    raw = path.read_bytes()
    assert raw.startswith(b"\x89PNG\r\n\x1a\n"), path
    return struct.unpack(">II", raw[16:24])


class TestRebrandIdentity(unittest.TestCase):
    def test_version_and_package(self):
        parts = _config.parse_semver(arodam.__version__)
        self.assertGreaterEqual(parts, (0, 9, 3))
        py = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        for token in ('name = "arodam"', 'arodam = "arodam.cli:main"', 'arodam-hook = "arodam.hooks:main"',
                      'arodam-gui = "arodam.gui:main"', "https://github.com/bucho0110/Arodam",
                      'license = "LicenseRef-BUCHO-Free-Public-Arodam-1.0"'):
            self.assertIn(token, py)

    def test_default_server_and_tool_names(self):
        merged, _extra = _config.validate_manifest({}, "default")
        self.assertEqual(merged["server_name"], "arodam")
        self.assertEqual(merged["tool_prefix"], "arodam_")
        self.assertIn("[ARODAM-ROUTE]", (ROOT / "src" / "arodam" / "hooks.py").read_text(encoding="utf-8")
                      + (ROOT / "src" / "arodam" / "i18n.py").read_text(encoding="utf-8"))

    def test_brand_titles_and_slogans(self):
        ko = (ROOT / "README.ko.md").read_text(encoding="utf-8")
        en = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertTrue(ko.startswith(f"# 아로담 (Arodam) v{arodam.__version__}"))
        self.assertIn("PC를 바꿔도, AI를 바꿔도 기억은 그대로 이어집니다.", ko)
        self.assertIn(f"Arodam (`v{arodam.__version__}`)", en)
        self.assertIn("Change PCs or switch AI tools, and your AI still remembers.", en)
        for rel in ("LICENSE", "NOTICE"):
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("아로담 (Arodam)", txt, rel)
        skills = ROOT / "src" / "arodam" / "starter_kit" / "skills"
        self.assertEqual(sorted(p.name for p in skills.iterdir() if p.is_dir()), ["arodam-organize", "arodam-tidy"])

    def test_no_old_brand_in_source_except_manifest_fallback(self):
        bad = []
        for p in sorted((ROOT / "src").rglob("*")):
            if not p.is_file() or p.suffix.lower() in {".png", ".ico", ".pyc"} or "__pycache__" in p.parts:
                continue
            if OLD_BRAND.search(p.name):
                bad.append(str(p.relative_to(ROOT)))
            for no, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if OLD_BRAND.search(line) and LEGACY_MANIFEST not in line:
                    bad.append(f"{p.relative_to(ROOT)}:{no}: {line.strip()[:80]}")
        self.assertEqual(bad, [])


class TestOfficialLogoUnified(unittest.TestCase):
    def test_assets_present(self):
        names = sorted(p.name for p in ASSETS.iterdir())
        sizes = (16, 32, 40, 48, 64, 128)
        expect = ["arodam.ico", "arodam_launcher.ico"] + [f"arodam_{s}.png" for s in sizes] \
            + [f"arodam_launcher_{s}.png" for s in sizes]
        self.assertEqual(names, sorted(expect))
        for s in sizes:
            self.assertEqual(png_size(ASSETS / f"arodam_{s}.png"), (s, s))
            self.assertEqual(png_size(ASSETS / f"arodam_launcher_{s}.png"), (s, s))
            self.assertEqual(png_size(ASSETS / f"arodam_launcher_{s}.png"), (s, s))

    def test_atlas_has_no_legacy_inline_svg(self):
        src = (ROOT / "src" / "arodam" / "atlas.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, re.compile(r"<svg|svg\+xml|BRAND_ICON_SVG|load_brand_icon_svg_uri", re.I))
        self.assertFalse(hasattr(atlas, "BRAND_ICON_SVG"))
        self.assertEqual(atlas.BRAND_ICON_PATH.name, "arodam_32.png")
        self.assertEqual(atlas.BRAND_HEADER_ICON_PATH.name, "arodam_128.png")
        self.assertEqual(atlas.BRAND_ICO_PATH.name, "arodam.ico")

    def test_rendered_html_uses_official_png_only(self):
        html = atlas.render_html({"meta": {}, "nodes": [], "edges": []})
        b32 = "data:image/png;base64," + base64.b64encode((ASSETS / "arodam_32.png").read_bytes()).decode("ascii")
        b64 = "data:image/png;base64," + base64.b64encode((ASSETS / "arodam_128.png").read_bytes()).decode("ascii")
        self.assertIn(f'<link rel="icon" type="image/png" sizes="32x32" href="{b32}">', html)
        self.assertIn(f'<img class="brand-ico" src="{b64}" width="28" height="28" alt="">', html)
        self.assertNotIn("<svg", html.split('<script type="application/json"')[0].lower())
        self.assertNotIn("image/svg+xml", html)
        self.assertIn("img-src data:;", html)
        self.assertIn("<title>Arodam Atlas</title>", html)


class TestLegacyManifestFallback(IsolatedTestCase):
    def _manifest(self, name: str, brain: str) -> Path:
        root = self.tmp / "cloud"
        root.mkdir(exist_ok=True)
        (root / "KNOWLEDGE").mkdir(exist_ok=True)
        p = root / name
        p.write_text(json.dumps({"schema": 1, "name": brain}), encoding="utf-8")
        return root

    def test_legacy_only_is_read(self):
        root = self._manifest(LEGACY_MANIFEST, "old-brain")
        self.assertEqual(_config.resolve_manifest_path(root).name, LEGACY_MANIFEST)
        merged, _extra, path = _config.load_manifest_at(root)
        self.assertEqual(path.name, LEGACY_MANIFEST)
        self.assertEqual(merged["name"], "old-brain")
        self.assertEqual(_config.find_marker(root / "KNOWLEDGE").name, LEGACY_MANIFEST)

    def test_new_name_wins_when_both_exist(self):
        root = self._manifest(LEGACY_MANIFEST, "old-brain")
        self._manifest(_config.MANIFEST_NAME, "new-brain")
        self.assertEqual(_config.resolve_manifest_path(root).name, "arodam.manifest.json")
        merged, _extra, path = _config.load_manifest_at(root)
        self.assertEqual((path.name, merged["name"]), ("arodam.manifest.json", "new-brain"))

    def test_default_path_when_none(self):
        root = self.tmp / "empty"
        root.mkdir()
        self.assertEqual(_config.resolve_manifest_path(root), root / "arodam.manifest.json")

    def test_spec_documents_fallback(self):
        spec = (ROOT / "docs" / "NOTE_FORMAT_SPEC.md").read_text(encoding="utf-8")
        self.assertIn(LEGACY_MANIFEST, spec)


if __name__ == "__main__":
    unittest.main()
