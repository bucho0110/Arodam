"""doctor(읽기 전용 9종) · tidy · CLI 테스트."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

from _support import IsolatedTestCase

from arodam import _paths, doctor, hooks, tidy
from arodam.store import KnowledgeStore


def snapshot(root: Path):
    out = {}
    for p in sorted(root.rglob("*")):
        st = p.stat()
        out[str(p)] = (p.is_dir(), st.st_size if p.is_file() else 0, st.st_mtime_ns if p.is_file() else 0)
    return out


class TestDoctor(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain(doc_roots=["docs"])
        self.write_profiles(self.cloud)
        self.cfg = self.load_cfg()
        kb = self.cfg.kb_root
        (kb / "01_memory" / "a.md").write_text(self.note("a"), encoding="utf-8")
        (kb / "01_memory" / "a (1).md").write_text(self.note("a-copy"), encoding="utf-8")
        nfd = "각.md"  # NFD 파일명
        (self.cloud / "docs" / nfd).write_text("# x", encoding="utf-8")
        (self.cloud / "docs" / "hidden.md").write_text("정상\u200b문장 \U000E0041", encoding="utf-8")
        (self.cloud / "docs" / "stray.sqlite").write_bytes(b"x")
        (self.cloud / "docs" / "__pycache__").mkdir()
        (self.cloud / "docs" / "_converted").mkdir()
        (self.cloud / "docs" / "_converted" / "r (1).md").write_text("# r", encoding="utf-8")
        conv = self.cfg.converted_dir
        conv.mkdir(parents=True)
        (conv / "orphan.md").write_text("---\nsource_rel: docs/gone.docx\n---\n", encoding="utf-8")

    def test_all_checks_and_read_only(self):
        before_cloud = snapshot(self.cloud)
        before_home = snapshot(self.arodam_home)
        rep = doctor.run_doctor(self.cfg)
        self.assertEqual(snapshot(self.cloud), before_cloud, "doctor는 클라우드 폴더를 바꾸면 안 됩니다")
        self.assertEqual(snapshot(self.arodam_home), before_home, "doctor는 로컬 캐시도 만들거나 바꾸지 않습니다")
        by = {c["name"]: c for c in rep["checks"]}
        self.assertEqual(set(by), set(doctor.CHECK_NAMES))
        self.assertGreaterEqual(len(by), 8)
        self.assertEqual(by["conflict_copies"]["status"], "warn")
        self.assertEqual(by["unicode_nfc"]["status"], "warn")
        self.assertEqual(by["sync_dir_pollution"]["status"], "warn")
        self.assertEqual(by["suspicious_hidden_text"]["status"], "warn")
        self.assertEqual(by["converted_orphans"]["status"], "warn")
        self.assertEqual(len(by["converted_orphans"]["detail"]["conflicts"]), 1)
        self.assertEqual(by["index_integrity"]["detail"], {"kb": "missing", "manuals": "missing"})
        self.assertEqual(by["hooks_health"]["status"], "warn")
        self.assertIn(by["streaming_hint"]["status"], ("ok", "warn"))
        self.assertEqual(by["config_version"]["status"], "ok")
        self.assertIn("doctor", doctor.format_text(rep))

    def test_healthy_after_index_and_sync(self):
        os.remove(self.cfg.kb_root / "01_memory" / "a (1).md")
        st = KnowledgeStore.from_config(self.cfg)
        st.reindex()
        st.close()
        hooks.sync_rules_cache(self.cfg.kb_root, self.cfg.rules_cache_path)
        by = {c["name"]: c for c in doctor.run_doctor(self.cfg)["checks"]}
        self.assertEqual(by["index_integrity"]["detail"]["kb"], "ok")
        self.assertEqual(by["hooks_health"]["status"], "ok")
        self.assertEqual(by["conflict_copies"]["status"], "warn")  # _converted 충돌 사본은 남아 있음


class TestTidy(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain()
        self.write_profiles(self.cloud, device_name="dev-a")
        self.cfg = self.load_cfg()
        self.kb = self.cfg.kb_root

    def _inbox(self, topic, ntype="reference", age=0.0, extra=""):
        import time

        nm = f"{_paths.ulid_new(time.time() - age)}_dev-b_claude_{topic}.md"
        (self.kb / "_inbox" / nm).write_text(self.note(nm[:-3], ntype=ntype, extra=extra), encoding="utf-8")
        return nm

    def test_preflight_record_review(self):
        a = self._inbox("note-a")
        h = self._inbox("handoff-old", ntype="handoff", age=9 * 86400)
        e = self._inbox("ext", extra="provenance: external_doc\n")
        pre = tidy.preflight(self.cfg)
        self.assertEqual(pre["pending"], 3)
        self.assertEqual(pre["expired_handoffs"], [h])
        self.assertEqual(pre["external_doc"], [e])
        tidy.record(self.cfg, h, "expired")
        tidy.record(self.cfg, a, "merged", "01_memory/a.md")
        self.assertEqual(tidy.preflight(self.cfg)["pending"], 1)
        rv = tidy.review(self.cfg)
        self.assertEqual(rv["pending_review"], 1)
        tidy.record(self.cfg, e, "approved", "-", "user approved")
        rv = tidy.review(self.cfg)
        self.assertEqual(rv["pending_review"], 0)
        self.assertEqual(tidy.preflight(self.cfg)["pending"], 1, "approved는 대기열에서 빼지 않습니다")
        with self.assertRaises(ValueError):
            tidy.record(self.cfg, "../x.md", "merged")
        with self.assertRaises(ValueError):
            tidy.record(self.cfg, a, "bogus")
        log = (self.kb / "_merged.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(log), 3)
        self.assertTrue(all(ln.split("\t")[0].endswith("Z") for ln in log))

    def test_merge_frontmatter_rules(self):
        fm = {"name": "x", "description": "d", "scope": "work", "type": "case", "tags": ["a"],
              "provenance": "external_doc", "updated": "2026-12-01"}
        out = tidy.build_merge_frontmatter(fm)
        self.assertIn("provenance: external_doc", out)
        with self.assertRaises(ValueError):
            tidy.build_merge_frontmatter(dict(fm, type="handoff"))

    def test_health(self):
        (self.kb / "01_memory" / "a.md").write_text(self.note("a", "[[b]] [[missing]]"), encoding="utf-8")
        (self.kb / "01_memory" / "b.md").write_text(self.note("b"), encoding="utf-8")
        (self.kb / "01_memory" / "c.md").write_text(self.note("a", ntype="handoff"), encoding="utf-8")
        rep = tidy.health(self.cfg)
        issues = {i["issue"] for i in rep["issues"]}
        self.assertIn("broken_wikilink", issues)
        self.assertIn("canonical_handoff", issues)
        self.assertIn("duplicate_name", issues)
        self.assertEqual(rep["notes"], 3, "KNOWLEDGE/README.md는 세지 않습니다")

    def test_read_only_profile_blocks_record(self):
        cloud = self.make_brain(name="ro", min_writer_version="9.9.9")
        self.write_profiles(cloud, name="ro")
        cfg = self.load_cfg("ro")
        with self.assertRaises(ValueError):
            tidy.record(cfg, "x.md", "merged")


class TestCli(IsolatedTestCase):
    def test_version_and_3b_commands_exist(self):
        from arodam import __version__

        cp = self.run_py(["-m", "arodam.cli", "--version"])
        self.assertEqual(cp.stdout.decode().strip(), f"arodam {__version__}")
        cp = self.run_py(["-m", "arodam.cli", "init", "--non-interactive"])
        self.assertEqual(cp.returncode, 2)
        self.assertIn("--knowledge-dir", json.loads(cp.stdout)["error"])
        for cmd in (["convert"], ["scan"], ["rules", "apply"], ["list-roots"], ["add-root", "x"], ["remove-root", "x"]):
            cp = self.run_py(["-m", "arodam.cli", *cmd])
            self.assertEqual(cp.returncode, 2, cmd)
            self.assertIn("브레인을 찾지 못했습니다", cp.stderr.decode("utf-8"), cmd)
        cp = self.run_py(["-m", "arodam.cli", "connect", "nope"])
        self.assertEqual(cp.returncode, 2)

    def test_reindex_atlas_doctor_tidy(self):
        cloud = self.make_brain(doc_roots=["docs"])
        self.write_profiles(cloud)
        (cloud / "KNOWLEDGE" / "01_memory" / "a.md").write_text(self.note("a"), encoding="utf-8")
        (cloud / "docs" / "d.md").write_text("# D\n본문", encoding="utf-8")
        cp = self.run_py(["-m", "arodam.cli", "reindex"])
        self.assertEqual(cp.returncode, 0, cp.stderr.decode("utf-8", "replace"))
        res = json.loads(cp.stdout)
        self.assertEqual((res["kb"]["added"], res["manuals"]["added"]), (1, 1))
        out = self.tmp / "atlas_out" / "a.html"
        cp = self.run_py(["-m", "arodam.cli", "atlas", "--out", str(out), "--no-body"])
        self.assertEqual(cp.returncode, 0, cp.stderr.decode("utf-8", "replace"))
        self.assertTrue(out.is_file())
        cp = self.run_py(["-m", "arodam.cli", "atlas", "--out", str(cloud / "x.html")])
        self.assertEqual(cp.returncode, 2, "동기화 폴더(클라우드 루트) 안에는 성도 HTML을 쓰지 않습니다")
        cp = self.run_py(["-m", "arodam.cli", "doctor", "--json"])
        self.assertIn(cp.returncode, (0, 1))
        self.assertEqual(len(json.loads(cp.stdout)["checks"]), 10)
        cp = self.run_py(["-m", "arodam.cli", "tidy", "preflight"])
        self.assertEqual(json.loads(cp.stdout)["pending"], 0)
        cp = self.run_py(["-m", "arodam.cli", "tidy", "review", "--approve", "a.md"])
        self.assertEqual(cp.returncode, 2, "--yes 없이 출처 승인 불가")

    def test_no_brain_message(self):
        cp = self.run_py(["-m", "arodam.cli", "doctor"])
        self.assertEqual(cp.returncode, 2)
        self.assertIn("설정 오류", cp.stderr.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
