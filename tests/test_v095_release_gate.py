"""v0.9.5 공개 전 게이트 테스트: GitHub Actions CI · 이슈/PR 템플릿 · 깨끗한 데모 시각 자료 · GIF 감사 지원."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

from _support import ROOT


def _load_audit_module():
    spec = importlib.util.spec_from_file_location("release_audit", ROOT / "scripts" / "release_audit.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class TestV095ReleaseGate(unittest.TestCase):
    def test_ci_workflow_covers_matrix_and_release_audit(self) -> None:
        ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for token in (
            "windows-latest",
            "ubuntu-latest",
            "unittest discover -s tests",
            "scripts/release_audit.py",
            "--require-sdist",
            "ARODAM_DENYLIST_HASHES",
            "--denylist-hashes",
            "fetch-depth: 0",
        ):
            self.assertIn(token, ci, token)

    def test_github_issue_and_pr_templates_exist(self) -> None:
        required = (
            ".github/ISSUE_TEMPLATE/bug_report.yml",
            ".github/ISSUE_TEMPLATE/feature_request.yml",
            ".github/ISSUE_TEMPLATE/config.yml",
            ".github/pull_request_template.md",
        )
        for rel in required:
            p = ROOT / rel
            self.assertTrue(p.is_file(), rel)
            self.assertGreater(p.stat().st_size, 100, rel)
        pr = (ROOT / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
        self.assertIn("release_audit.py", pr)
        self.assertIn("AGPL", pr)

    def test_demo_visual_assets_valid_and_linked_in_readmes(self) -> None:
        assets = {
            "atlas-3d-dark.png": b"\x89PNG\r\n\x1a\n",
            "atlas-2d-light.png": b"\x89PNG\r\n\x1a\n",
            "atlas-3d-dark-ko.png": b"\x89PNG\r\n\x1a\n",
            "launcher-dark.png": b"\x89PNG\r\n\x1a\n",
            "launcher-dark-ko.png": b"\x89PNG\r\n\x1a\n",
            "atlas-demo.gif": b"GIF89a",
        }
        for name, magic in assets.items():
            p = ROOT / "docs" / "assets" / name
            self.assertTrue(p.is_file(), name)
            raw = p.read_bytes()
            self.assertTrue(raw.startswith(magic), name)
            self.assertLess(len(raw), 2 * 1024 * 1024, name)
        en = (ROOT / "README.md").read_text(encoding="utf-8")
        ko = (ROOT / "README.ko.md").read_text(encoding="utf-8")
        for ref in ("docs/assets/atlas-demo.gif", "docs/assets/atlas-3d-dark.png",
                    "docs/assets/atlas-2d-light.png", "docs/assets/launcher-dark.png"):
            self.assertIn(ref, en, ref)
        for ref in ("docs/assets/atlas-demo.gif", "docs/assets/atlas-3d-dark-ko.png",
                    "docs/assets/atlas-2d-light.png", "docs/assets/launcher-dark-ko.png"):
            self.assertIn(ref, ko, ref)

    def test_release_audit_treats_gif_as_binary(self) -> None:
        mod = _load_audit_module()
        self.assertIsNone(mod.decode_text(b"GIF89a\x01\x00\x01\x00", "docs/assets/atlas-demo.gif"))


if __name__ == "__main__":
    unittest.main()
