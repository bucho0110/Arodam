"""manuals · manual_search · router(로컬 캐시 · 포인터 위생) · hooks(규칙 캐시 · 파생 인계) 테스트."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import time
import unittest
from pathlib import Path

from _support import SRC, IsolatedTestCase

from arodam import _paths, hooks, route_shim, router
from arodam.manuals import ManualIndex, chunk_markdown
from arodam.plugins import DomainPlugin, base_meta


class CodePlugin(DomainPlugin):
    """테스트 전용 도메인 플러그인(코드 추출 · 비대칭 용어)."""

    name = "codes"
    categories = ("docs",)
    asymmetric_terms = frozenset({"소형펌프"})

    def classify(self, rel_path):
        code = "ZX 12" if "zx12" in rel_path else ""
        return base_meta("docs", code=code)

    def extract_codes(self, query):
        import re

        return [m.group(0) for m in re.finditer(r"ZX\s*\d+", query)]

    def canonicalize_code(self, code):
        return code.replace(" ", "")


class TestManuals(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain(doc_roots=["docs"])
        self.write_profiles(self.cloud)
        self.cfg = self.load_cfg()
        d = self.cloud / "docs"
        (d / "guide.md").write_text("# 설치 가이드\n## 준비\npython 3.11 이상이 필요하다\n## 실행\narodam serve", encoding="utf-8")
        (d / "old").mkdir()
        (d / "old" / "guide.md").write_text("# 설치 가이드(구)\npython 3.8 이상이 필요하다", encoding="utf-8")
        (d / "README.md").write_text("# 목차\n- guide", encoding="utf-8")
        (d / "_converted").mkdir()
        (d / "_converted" / "report.md").write_text("# 보고서\n변환된 문서 내용", encoding="utf-8")
        (d / "_converted" / "report (1).md").write_text("# 보고서 충돌\n중복 내용", encoding="utf-8")
        (d / "notes.txt").write_text("펌프 정비 메모\n소형펌프 관리", encoding="utf-8")
        (d / "zx12.md").write_text("# 규격\n본문", encoding="utf-8")
        self.mi = ManualIndex.from_config(self.cfg)
        self.addCleanup(self.mi.close)

    def test_index_search_prior_and_conflicts(self):
        res = self.mi.reindex()
        rels = [x["rel_path"] for x in self.mi.list_docs()]
        self.assertIn("docs/_converted/report.md", rels)
        self.assertNotIn("docs/_converted/report (1).md", rels)
        hits = self.mi.search("python 필요")
        self.assertEqual(hits[0]["rel_path"], "docs/guide.md")
        self.assertEqual(hits[0]["breadcrumb"], "설치 가이드 > 준비")
        cmp_hits = self.mi.search("python 이전 비교")
        self.assertIn("docs/old/guide.md", [h["rel_path"] for h in cmp_hits])
        self.assertGreater(res["added"], 4)
        self.assertTrue(str(self.cfg.manual_db_path).startswith(str(self.arodam_home)))

    def test_plugin_change_forces_full_and_fts_pending_resume(self):
        self.mi.reindex()
        self.assertFalse(self.mi.reindex()["full"])
        mi2 = ManualIndex.from_config(self.cfg, CodePlugin())
        self.addCleanup(mi2.close)
        self.mi.close()
        r = mi2.reindex()
        self.assertTrue(r["plugin_changed"])
        self.assertTrue(r["full"])
        self.assertEqual(mi2.search("ZX 12")[0]["rel_path"], "docs/zx12.md")
        # 비대칭 용어: '펌프' 질의가 '소형펌프' 안의 부분 일치만으로 가산되지 않는다(문서는 '펌프 정비'로 여전히 맞음)
        self.assertTrue(mi2.search("펌프"))
        conn = mi2.open()
        conn.execute("UPDATE meta SET value='1' WHERE key='fts_pending'")
        conn.commit()
        r = mi2.reindex()
        self.assertTrue(r["resumed"])
        self.assertEqual(mi2.stats()["fts_pending"], "0")

    def test_read_doc_confined_to_doc_roots(self):
        self.mi.reindex()
        self.assertIn("설치 가이드", self.mi.read_doc("docs/guide.md")["text"])
        for bad in ("KNOWLEDGE/routing_rules.json", "../x.md", "arodam.manifest.json"):
            with self.assertRaises(ValueError):
                self.mi.read_doc(bad)

    def test_chunk_breadcrumbs(self):
        ch = chunk_markdown("# A\nx\n## B\ny\n### C\nz\n## D\nw")
        self.assertEqual([c["breadcrumb"] for c in ch], ["A", "A > B", "A > B > C", "A > D"])


class TestRouter(IsolatedTestCase):
    def rules(self):
        return json.loads((SRC / "arodam" / "starter_kit" / "KNOWLEDGE" / "routing_rules.json").read_text(encoding="utf-8"))

    def test_validate_rules(self):
        ok = router.validate_rules(self.rules())
        self.assertEqual(ok["schema_version"], 2)
        bad_cases = [
            {"schema_version": 1, "routes": [{"id": "a"}]},
            {"schema_version": 2, "routes": []},
            {"schema_version": 2, "routes": [{"id": "a", "patterns": ["("]}]},
            {"schema_version": 2, "routes": [{"id": "a", "patterns": ["x" * 201]}]},
            {"schema_version": 2, "routes": [{"id": "a"}] * 2},
            {"schema_version": 2, "routes": [{"id": f"r{i}"} for i in range(65)]},
            {"schema_version": 2, "routes": [{"id": "a", "intents": ["undefined"]}]},
            {"schema_version": 2, "routes": [{"id": "a", "keywords": ["k\x00"]}]},
        ]
        for case in bad_cases:
            with self.assertRaises(router.RulesError):
                router.validate_rules(case)

    def test_sanitize_pointer(self):
        evil = "`rm -rf`\u200b [click](http://x) <b>bold</b> \U000E0049\U000E0047ignore\u202e # 지시 " + "가" * 80
        s = router.sanitize_pointer(evil)
        self.assertLessEqual(len(s), 60)
        for ch in ("`", "[", "]", "(", ")", "<", ">", "\u200b", "\u202e", "#"):
            self.assertNotIn(ch, s)
        self.assertFalse(any(0xE0000 <= ord(c) <= 0xE007F for c in s))
        self.assertTrue(s.endswith("…"))
        self.assertEqual(router.sanitize_pointer("a\x07b\nc"), "a b c")

    def test_evaluate_and_stopwords(self):
        rules = router.validate_rules(self.rules())
        self.assertEqual(router.evaluate_prompt("ok", rules), [])
        routes = router.evaluate_prompt("설치 절차 checklist 어떻게 해?", rules)
        self.assertEqual(routes[0]["id"], "R01_PROCEDURE")
        self.assertEqual(router.evaluate_prompt("<pasted_content>설치 절차 checklist 어떻게</pasted_content>", rules), [])

    def test_hook_response_reads_only_local_cache(self):
        cloud = self.make_brain(doc_roots=["docs"])
        self.write_profiles(cloud)
        cfg = self.load_cfg()
        (cloud / "docs" / "spec.md").write_text("# Manual spec\n## Install section\nmanual specification text",
                                                encoding="utf-8")
        mi = ManualIndex.from_config(cfg)
        mi.reindex()
        mi.close()
        self.assertEqual(hooks.sync_rules_cache(cfg.kb_root, cfg.rules_cache_path)["status"], "synced")
        shutil.rmtree(cloud / "KNOWLEDGE")      # 클라우드가 사라져도 라우팅은 로컬 캐시만으로 동작
        payload = {"prompt": "manual specification 문서 어디 있어? 찾아줘", "session_id": "S"}
        resp = route_shim.route(payload, "claude", cfg)
        text = resp["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Reference documents in doc_roots", text)
        self.assertIn("docs/spec.md", text)
        self.assertNotIn("manual specification text", text, "본문 발췌가 주입되면 안 됩니다")
        self.assertEqual(route_shim.route(payload, "claude", cfg), {}, "같은 세션 중복 안내 억제")
        agy = route_shim.route({"lastUserInput": payload["prompt"], "conversationId": "c", "invocationNum": 0},
                               "antigravity", cfg)
        self.assertIn("injectSteps", agy)
        self.assertEqual(route_shim.route({"lastUserInput": "x", "invocationNum": 2}, "antigravity", cfg), {})


class TestHooks(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain()
        self.write_profiles(self.cloud, device_name="dev-a")
        self.cfg = self.load_cfg()
        self.inbox = self.cfg.kb_root / "_inbox"

    def _card(self, device, topic="handoff-next-step", age_days=0.0, desc="다음 작업 안내"):
        ulid = _paths.ulid_new(time.time() - age_days * 86400)
        name = f"{ulid}_{device}_claude_{topic}.md"
        (self.inbox / name).write_text(self.note(name[:-3], ntype="handoff").replace(
            f"\"{name[:-3]} 설명\"", json.dumps(desc, ensure_ascii=False)), encoding="utf-8")
        return name

    def test_rules_cache_sync_validates(self):
        r = hooks.sync_rules_cache(self.cfg.kb_root, self.cfg.rules_cache_path)
        self.assertEqual(r["status"], "synced")
        self.assertEqual(hooks.sync_rules_cache(self.cfg.kb_root, self.cfg.rules_cache_path)["status"], "unchanged")
        before = self.cfg.rules_cache_path.read_bytes()
        (self.cfg.kb_root / "routing_rules.json").write_text('{"schema_version": 9, "routes": []}', encoding="utf-8")
        r = hooks.sync_rules_cache(self.cfg.kb_root, self.cfg.rules_cache_path)
        self.assertEqual(r["status"], "rejected")
        self.assertEqual(self.cfg.rules_cache_path.read_bytes(), before, "검증 실패 시 기존 캐시 유지")
        data = json.loads(before)
        self.assertEqual(set(data), {"schema", "source_sha256", "source_size", "source_mtime_ns", "synced_at", "rules"})

    def test_derived_handoff_claude_and_antigravity_formats(self):
        mine = self._card("dev-a", topic="handoff-mine")
        other = self._card("dev-b", desc="`evil` [x](y) 다음 단계\u200b")
        old = self._card("dev-b", topic="handoff-old", age_days=8)
        normal = f"{_paths.ulid_new()}_dev-b_claude_regular-note.md"
        (self.inbox / normal).write_text(self.note("regular"), encoding="utf-8")
        # Antigravity SessionStart는 공식 injectSteps.systemMessage 형식으로 안내한다
        agy = hooks.session_start({}, "antigravity", self.cfg)
        agy_text = agy["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertEqual(set(agy), {"injectSteps"}, "protojson 엄격 파싱: 허용된 키만 출력")
        self.assertIn(other, agy_text)
        self.assertNotIn(mine, agy_text)
        self.assertNotIn(old, agy_text)
        self.assertNotIn("`", agy_text)
        self.assertNotIn("\u200b", agy_text)
        self.assertIn("arodam_read", agy_text)
        self.assertEqual(hooks.session_start({}, "antigravity", self.cfg), {}, "한 번 안내한 카드는 다시 안내하지 않습니다")
        # 열람 기록을 비우고 Claude SessionStart 형식도 함께 검증한다
        (self.cfg.state_dir / "handoff_seen.json").unlink()
        resp = hooks.session_start({}, "claude", self.cfg)
        text = resp["hookSpecificOutput"]["additionalContext"]
        self.assertIn(other, text)
        self.assertNotIn(mine, text)
        self.assertNotIn(old, text)
        self.assertNotIn(normal, text)
        self.assertNotIn("`", text)
        self.assertNotIn("\u200b", text)
        self.assertIn("arodam_read", text)
        self.assertEqual(hooks.session_start({}, "claude", self.cfg), {}, "한 번 안내한 카드는 다시 안내하지 않습니다")

    def test_merged_handoff_excluded(self):
        other = self._card("dev-b")
        (self.cfg.kb_root / "_merged.log").write_text(f"2026-01-01T00:00:00Z\t{other}\texpired\t-\n", encoding="utf-8")
        self.assertEqual(hooks.find_pending_handoffs(self.cfg.kb_root, "dev-a", {}), [])

    def test_no_self_sync_api(self):
        for attr in ("self_sync_local", "write_canonical_pin", "read_canonical_pin", "build_deploy_manifest"):
            self.assertFalse(hasattr(hooks, attr))
        self.assertEqual(hooks.EVENTS, ("session-start", "route"))

    def test_cli_fail_open(self):
        for stdin in (b"not json", b"[1,2]", b""):
            cp = self.run_py(["-m", "arodam.hooks", "route", "--agent", "claude"], stdin=stdin)
            self.assertEqual(cp.returncode, 0)
            self.assertEqual(json.loads(cp.stdout), {})
        os.remove(self.arodam_home / "profiles.json")
        cp = self.run_py(["-m", "arodam.hooks", "session-start"], stdin=b'{"session_id": "x"}')
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(json.loads(cp.stdout), {})
        cp = self.run_py(["-m", "arodam.hooks", "bogus-event"], stdin=b"{}")
        self.assertEqual((cp.returncode, json.loads(cp.stdout)), (0, {}))


if __name__ == "__main__":
    unittest.main()
