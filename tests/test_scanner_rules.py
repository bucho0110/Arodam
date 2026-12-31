"""scan(비하이드레이션 · 예산 · 커서 · 루프 차단 · 제외 폴더) · rules apply(검증 · 회귀 · in-place · 멱등성) 테스트."""

from __future__ import annotations

import builtins
import io
import json
import os
import unittest
from pathlib import Path
from typing import List

from _support import IsolatedTestCase

from arodam import _paths, rules, scanner


class OpenSpy:
    """scan 중에 대상 폴더 아래 파일이 열리는지 감시한다."""

    def __init__(self, root: Path) -> None:
        self.root = _paths.norm_path(root)
        self.hits: List[str] = []

    def _check(self, file: object) -> None:
        if isinstance(file, (str, bytes, os.PathLike)):
            p = os.fsdecode(os.fspath(file))
            if _paths.norm_path(p).startswith(self.root + "/"):
                self.hits.append(p)

    def __enter__(self) -> "OpenSpy":
        self._b, self._io, self._os = builtins.open, io.open, os.open
        spy = self

        def b_open(file, *a, **k):
            spy._check(file)
            return spy._b(file, *a, **k)

        def o_open(path, *a, **k):
            spy._check(path)
            return spy._os(path, *a, **k)

        builtins.open = b_open
        io.open = b_open
        os.open = o_open
        return self

    def __exit__(self, *exc) -> None:
        builtins.open, io.open, os.open = self._b, self._io, self._os


class TestScanner(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain(doc_roots=["docs"])
        self.write_profiles(self.cloud)
        d = self.cloud / "docs"
        for i in range(30):
            sub = d / f"주제{i:02d}" / "세부" / "더깊이"
            sub.mkdir(parents=True)
            (sub / f"설계기준_{i}.md").write_text("# 제목\n본문", encoding="utf-8")
            (d / f"주제{i:02d}" / f"보고서_{i}.docx").write_bytes(b"PK..")
        for skip in (".git", "node_modules", ".obsidian", ".trash", "_converted"):
            (d / skip).mkdir()
            (d / skip / "x.md").write_text("x", encoding="utf-8")
        self.cfg = self.load_cfg()

    def test_scan_opens_no_source_files(self):
        with OpenSpy(self.cloud) as spy:
            rep = scanner.scan(self.cfg)
        self.assertEqual(spy.hits, [], "scan은 stat만 사용해야 합니다")
        self.assertEqual(rep["opened_files"], 0)
        t = rep["totals"]
        self.assertEqual(t["binaries"], 30)
        self.assertEqual(t["unconverted"], 30)
        self.assertGreaterEqual(t["excluded_dirs"], 5)
        self.assertIn("설계기준", rep["keywords_filenames"])
        all_dirs = " ".join(r["dir"] for r in rep["rows"])
        self.assertNotIn("_converted", all_dirs)
        self.assertNotIn("node_modules", all_dirs)
        self.assertTrue(all(r["dir"].count("/") <= 1 for r in rep["rows"]), "깊이 2 집계")
        self.assertIn("convert_hint", rep)

    def test_budget_cursor_and_truncation(self):
        rep = scanner.scan(self.cfg, max_lines=10)
        self.assertTrue(rep["truncated"])
        self.assertEqual(len(rep["rows"]), 10)
        self.assertEqual(rep["next_cursor"], 10)
        rep2 = scanner.scan(self.cfg, max_lines=10, cursor=rep["next_cursor"])
        self.assertEqual(rep2["cursor"], 10)
        self.assertNotEqual(rep["rows"][0], rep2["rows"][0])
        full = scanner.scan(self.cfg)
        self.assertLessEqual(len(json.dumps(full["rows"], ensure_ascii=False)), scanner.DEFAULT_MAX_CHARS + 2000)
        self.assertLessEqual(len(scanner.format_text(full).splitlines()), scanner.DEFAULT_MAX_LINES + 10)

    def test_drilldown_path_and_rejects_escape(self):
        rep = scanner.scan(self.cfg, path="docs/주제03")
        self.assertEqual(rep["totals"]["files"], 2)
        with self.assertRaises(ValueError):
            scanner.scan(self.cfg, path="../outside")

    def test_link_loop_is_blocked(self):
        loop = self.cloud / "docs" / "주제00" / "loop"
        target = self.cloud / "docs"
        try:
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(target), str(loop))
            else:
                os.symlink(target, loop, target_is_directory=True)
        except (OSError, AttributeError) as exc:
            self.skipTest(f"링크 생성 불가: {exc}")
        try:
            rep = scanner.scan(self.cfg, max_lines=500)
            self.assertGreaterEqual(rep["totals"]["skipped_links"], 1)
            self.assertEqual(rep["totals"]["binaries"], 30, "링크를 따라가 중복 집계하지 않음")
        finally:
            os.rmdir(loop) if os.name == "nt" else os.unlink(loop)

    @unittest.skipUnless(os.name == "nt", "Windows 파일 속성 전용")
    def test_online_only_counted_without_opening(self):
        import ctypes

        f = self.cloud / "docs" / "주제01" / "보고서_1.docx"
        set_attr = ctypes.windll.kernel32.SetFileAttributesW
        self.assertTrue(set_attr(str(f), 0x1000 | 0x20))
        try:
            with OpenSpy(self.cloud) as spy:
                rep = scanner.scan(self.cfg)
            self.assertEqual(spy.hits, [])
            self.assertEqual(rep["totals"]["online_only"], 1)
            self.assertIn("오프라인 사용 가능 설정 필요 1건", rep["streaming_notice"])
        finally:
            set_attr(str(f), 0x20)

    def test_heading_keywords_and_orphans_from_local_index(self):
        from arodam.store import KnowledgeStore

        kb = self.cfg.kb_root
        (kb / "01_memory" / "hub.md").write_text(self.note("hub", "# 허브\n[[leaf]]"), encoding="utf-8")
        (kb / "01_memory" / "leaf.md").write_text(self.note("leaf", "# 잎사귀"), encoding="utf-8")
        (kb / "01_memory" / "alone.md").write_text(self.note("alone", "# 외톨이 헤딩"), encoding="utf-8")
        st = KnowledgeStore.from_config(self.cfg)
        try:
            st.reindex(full=True)
        finally:
            st.close()
        rep = scanner.scan(self.cfg)
        self.assertIn("외톨이", rep["keywords_headings"])
        self.assertEqual(rep["orphans"]["orphans"], 1)
        self.assertIn("01_memory/alone.md", rep["orphans"]["sample"])


PROPOSAL = """---
name: rule-proposal-{pid}
description: "규칙 제안"
scope: common
type: rule_proposal
proposal_id: {pid}
tags: [rules]
updated: 2026-12-01
---

제안 설명

```json
{body}
```
"""


class TestRulesApply(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain()
        self.kb = self.cloud / "KNOWLEDGE"
        self.rules_path = self.kb / "routing_rules.json"

    def cfg(self, canonical=True):
        self.write_profiles(self.cloud, writable_canonical=canonical)
        return self.load_cfg()

    def propose(self, pid: str, changes: list, fname: str = "") -> Path:
        name = fname or f"01JF0000000000000000000{len(list((self.kb / '_inbox').glob('*.md'))):03d}_dev-a_claude_rule-{pid.lower()}.md"
        path = self.kb / "_inbox" / name
        path.write_text(PROPOSAL.format(pid=pid, body=json.dumps({"changes": changes}, ensure_ascii=False)), encoding="utf-8")
        return path

    def test_apply_inplace_keeps_file_id_and_is_idempotent(self):
        cfg = self.cfg()
        self.propose("P1", [
            {"op": "add_keywords", "route_id": "R02_REFERENCE_DOCS", "field": "keywords", "values": ["설계기준"]},
            {"op": "add_regression_case", "case": {"prompt": "설계기준 문서 찾아줘", "expect": "R02_REFERENCE_DOCS"}},
        ])
        ino = os.stat(self.rules_path).st_ino
        before = self.rules_path.read_bytes()
        rep = rules.apply(cfg)
        self.assertTrue(rep["written"], rep)
        self.assertEqual([a["proposal_id"] for a in rep["applied"]], ["P1"])
        self.assertTrue(rep["same_file_id"])
        self.assertEqual(os.stat(self.rules_path).st_ino, ino, "in-place: 파일 ID 유지")
        self.assertEqual(rep["before_sha256"], _paths.sha256_bytes(before))
        self.assertEqual(rep["after_sha256"], _paths.sha256_bytes(self.rules_path.read_bytes()))
        data = json.loads(self.rules_path.read_text(encoding="utf-8"))
        self.assertIn("설계기준", data["routes"][1]["keywords"])
        self.assertEqual(data["applied_proposals"], ["P1"])
        self.assertIn("description", data, "알 수 없는 키 보존")
        self.assertTrue(Path(rep["backup"]).is_file())
        self.assertEqual(Path(rep["backup"]).read_bytes(), before)
        self.assertIsNone(_paths.sync_dir_reason(rep["backup"], (self.cloud,)))
        cache = json.loads(cfg.rules_cache_path.read_text(encoding="utf-8"))
        self.assertIn("설계기준", cache["rules"]["routes"][1]["keywords"])
        self.assertIn("P1", (self.kb / "_merged.log").read_text(encoding="utf-8"))
        rep2 = rules.apply(cfg)
        self.assertEqual(rep2["skipped_already_applied"], ["P1"])
        self.assertFalse(rep2["written"])
        # 로컬 기록만 남아 있어도(규칙 파일 메타 유실) 재적용하지 않는다
        data["applied_proposals"] = []
        self.rules_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(rules.apply(cfg)["skipped_already_applied"], ["P1"])

    def test_golden_and_negative_regression_block_bad_proposals(self):
        cfg = self.cfg()
        self.propose("BAD-GOLDEN", [{"op": "remove_keywords", "route_id": "R01_PROCEDURE", "field": "keywords",
                                     "values": ["설치", "절차", "체크리스트", "install", "checklist"]}])
        self.propose("BAD-NEGATIVE", [{"op": "add_keywords", "route_id": "R03_HANDOFF", "field": "keywords",
                                       "values": ["점심", "오늘"]}])
        self.propose("BAD-REGEX", [{"op": "update_route", "route_id": "R01_PROCEDURE", "set": {"patterns": ["(unclosed"]}}])
        self.propose("BAD-LONG", [{"op": "update_route", "route_id": "R01_PROCEDURE", "set": {"patterns": ["a" * 300]}}])
        self.propose("BAD-SCHEMA", [{"op": "update_route", "route_id": "R01_PROCEDURE", "set": {"schema_version": 3}}])
        before = self.rules_path.read_bytes()
        rep = rules.apply(cfg)
        ids = {r["proposal_id"]: r["reason"] for r in rep["rejected"]}
        self.assertEqual(set(ids), {"BAD-GOLDEN", "BAD-NEGATIVE", "BAD-REGEX", "BAD-LONG", "BAD-SCHEMA"})
        self.assertIn("회귀", ids["BAD-GOLDEN"])
        self.assertIn("회귀", ids["BAD-NEGATIVE"])
        self.assertIn("정규식", ids["BAD-REGEX"])
        self.assertEqual(self.rules_path.read_bytes(), before, "실패 제안은 파일을 바꾸지 않음")

    def test_dry_run_and_non_canonical(self):
        self.propose("P2", [{"op": "add_stopwords", "values": ["그래"]}])
        before = self.rules_path.read_bytes()
        rep = rules.apply(self.cfg(canonical=True), dry_run=True)
        self.assertFalse(rep["written"])
        self.assertEqual(self.rules_path.read_bytes(), before)
        rep = rules.apply(self.cfg(canonical=False))
        self.assertIn("writable_canonical", rep["refused"])
        self.assertEqual(self.rules_path.read_bytes(), before)

    def test_concurrent_change_is_detected(self):
        p = self.cloud / "x.json"
        p.write_bytes(b"{}")
        with self.assertRaises(_paths.InPlaceWriteError):
            _paths.inplace_rewrite(p, b'{"a":1}', expected_sha256="0" * 64)
        self.assertEqual(p.read_bytes(), b"{}")

    def test_cli_rules_apply(self):
        self.cfg()
        self.propose("P3", [{"op": "add_keywords", "route_id": "R01_PROCEDURE", "field": "keywords", "values": ["런북"]}])
        cp = self.run_py(["-m", "arodam.cli", "rules", "apply", "--dry-run"])
        self.assertEqual(cp.returncode, 0, cp.stderr.decode("utf-8", "replace"))
        self.assertTrue(json.loads(cp.stdout)["dry_run"])
        cp = self.run_py(["-m", "arodam.cli", "rules", "apply"])
        self.assertEqual(cp.returncode, 0, cp.stderr.decode("utf-8", "replace"))
        self.assertTrue(json.loads(cp.stdout)["written"])


if __name__ == "__main__":
    unittest.main()
