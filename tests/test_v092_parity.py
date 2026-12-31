"""v0.9.2 도메인 중립 동등성 보강 테스트.

구버전 경로 판정(is_prior_ref_path · 비오탐) · toc_parent 훅 · PDF 줄바꿈 결합(pdf_source) ·
prior_ref 기본 제외/include_prior/비교 질의 자동 노출/prior_companions · include_appendix 게이트 ·
성도 toc_edges/pair_edges · 동적 버전 표시 · 라이브 배너 · python -m arodam · 풍부한 라우팅 규칙 · 베타 표기 0건.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unittest
from pathlib import Path
from typing import Any, Collection, Dict, Mapping, Optional, Sequence, Tuple

from _support import IsolatedTestCase

from arodam import __version__, atlas, cli, manuals, router
from arodam.manuals import ManualIndex, is_pdf_derived, join_pdf_lines
from arodam.plugins import API_VERSION, DomainPlugin, GeneralPlugin, base_meta
from arodam.plugins.general import is_prior_ref_path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src" / "arodam" / "atlas_assets"


# ---------------------------------------------------------------------------
# 테스트용 도메인 중립 플러그인 (pair_key · gate · code · pdf_source · toc_parent)
# ---------------------------------------------------------------------------

class ParityPlugin(DomainPlugin):
    name = "parity_test"
    title = "Parity test"
    categories = ("docs",)

    def classify(self, rel_path: str) -> Dict[str, Any]:
        stem = Path(rel_path).stem
        low = rel_path.lower()
        if Path(rel_path).name.lower() == "00_index_main.md":
            return base_meta("docs", tier=3, version_role="toc", badge="TOC")
        if "/appendix/" in low:
            return base_meta("docs", tier=3, version_role="current", badge="APPX", gate="appendix")
        if is_prior_ref_path(rel_path):
            meta = base_meta("docs", tier=2, version_role="prior_ref", badge="PRIOR", pair_key=f"P_{stem}")
            return meta
        meta = base_meta("docs", tier=1, version_role="current", badge="CUR", pair_key=f"P_{stem}")
        meta.pop("code")
        meta["kds_code"] = "AB 10" if stem == "panel" else ""
        meta["pdf_source"] = "/split/" in low
        return meta

    def gate_patterns(self) -> Sequence[Tuple[str, "re.Pattern[str]"]]:
        return (("appendix", re.compile(r"부록|appendix", re.I)),)

    def prior_pairs(self) -> Mapping[str, str]:
        return {"2019": "P_panel"}

    def toc_parent(self, rel_path: str, existing_paths: Collection[str]) -> Optional[str]:
        anchor = "docs/00_INDEX_main.md"
        if rel_path != anchor and anchor in existing_paths and "/split/" in rel_path:
            return anchor
        return None


class TestPriorRefPathAndHooks(unittest.TestCase):
    POSITIVE = (
        "docs/old/a.md", "docs/구버전/a.md", "docs/manual(구버전).md", "docs/legacy_api/a.md",
        "docs/manual_old.md", "docs/manual-old.md", "docs/manual(old).md", "docs/구기준/a.md",
        "docs/설계_구판.md", "docs/2019구판.md", "docs/이전버전_안내.md", "docs/폐기/a.md", "docs/[폐기]안내.md",
        "docs/archive/a.md", "Archived/a.md", "docs/api_deprecated_v1.md", "docs/obsolete.md", "docs/개정전/a.md",
    )
    NEGATIVE = (
        "docs/이전설치.md", "docs/folder_old_style.md", "docs/threshold.md", "docs/golden.md", "docs/scaffold.md",
        "docs/holder.md", "docs/bold.md", "docs/cold.md", "docs/threshold/folder.md", "docs/이전설치/a.md",
        "docs/폐기물처리.md", "docs/구판화.md", "docs/old_style_guide.md", "docs/manual.md",
    )

    def test_positive_markers(self):
        for p in self.POSITIVE:
            self.assertTrue(is_prior_ref_path(p), p)

    def test_no_false_positives(self):
        for p in self.NEGATIVE:
            self.assertFalse(is_prior_ref_path(p), p)

    def test_general_classify_uses_helper(self):
        g = GeneralPlugin()
        self.assertEqual(g.classify("docs/manual_old.md")["version_role"], "prior_ref")
        self.assertEqual(g.classify("docs/folder_old_style.md")["version_role"], "current")
        self.assertEqual(g.classify("docs/00_INDEX_a.md")["version_role"], "toc")

    def test_base_hooks_backward_compatible(self):
        self.assertEqual(API_VERSION, 1)
        g = GeneralPlugin()
        self.assertIsNone(g.toc_parent("docs/a.md", {"docs/a.md"}))
        self.assertTrue(g.is_compare_query("이전 버전과 비교"))
        self.assertTrue(g.is_compare_query("compare with prior"))
        self.assertFalse(g.is_compare_query("설치 방법"))
        p = ParityPlugin()
        self.assertTrue(p.is_compare_query("panel 2019"))
        self.assertFalse(p.is_compare_query("panel 20190"))


class TestPdfLineJoin(unittest.TestCase):
    def test_join_rules(self):
        body = "\n".join([
            "## 4.1.3 여유폭",
            "4.1.3 여유폭",
            "(1) 패널의 여유폭은 최대부하에 따라 아래 표 4.1-1의 값 이상으로 하여야 하며 여",
            "유폭 산정 시에는 진동의 영향을 함께 검토한다.",
            "| 최대부하 | 여유폭 |",
            "| --- | --- |",
            "| 200 미만 | 0.6 |",
            "주) 설치 조건에 따라",
            "조정할 수 있다.",
            "```",
            "코드 블록 첫 줄",
            "둘째 줄",
            "```",
            "- 목록 하나",
            "- 목록 둘",
        ])
        joined, frags = join_pdf_lines(body)
        lines = joined.split("\n")
        self.assertIn("## 4.1.3 여유폭", lines)
        self.assertIn("4.1.3 여유폭", lines, "짧은 번호 제목은 잇지 않는다")
        self.assertIn("(1) 패널의 여유폭은 최대부하에 따라 아래 표 4.1-1의 값 이상으로 하여야 하며 여 "
                      "유폭 산정 시에는 진동의 영향을 함께 검토한다.", lines)
        self.assertIn("여유폭", frags)
        for row in ("| 최대부하 | 여유폭 |", "| --- | --- |", "| 200 미만 | 0.6 |"):
            self.assertIn(row, lines)
        self.assertIn("주) 설치 조건에 따라 조정할 수 있다.", lines)
        self.assertIn("코드 블록 첫 줄", lines)
        self.assertIn("둘째 줄", lines)
        self.assertIn("- 목록 하나", lines)
        self.assertIn("- 목록 둘", lines)

    def test_detection(self):
        self.assertTrue(is_pdf_derived("본문", {"pdf_source": True}))
        self.assertFalse(is_pdf_derived("본문", {"pdf_source": False}))
        self.assertTrue(is_pdf_derived("# 제목\n> 원문: PDF -> MD 변환\n본문", {}))
        self.assertTrue(is_pdf_derived('---\nformat: "pdf"\n---\n# t', {}, converted=True))
        self.assertFalse(is_pdf_derived('---\nformat: "docx"\n---\n# t', {}, converted=True))


class ManualFixture(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.ws = self.tmp / "ws"
        docs = self.ws / "docs"
        for sub in ("split", "v1(구버전)", "appendix"):
            (docs / sub).mkdir(parents=True)
        (docs / "00_INDEX_main.md").write_text("# 목차\n- panel\n", encoding="utf-8")
        self.split_text = ("# Panel\n\n## Clearance\n패널 여유폭은 최대부하에 따라 정하며 차폐\n"
                           "막 설치가 어려우면 별도 검토한다.\n")
        (docs / "split" / "panel.md").write_text(self.split_text, encoding="utf-8")
        (docs / "v1(구버전)" / "panel.md").write_text(
            "# Panel (v1)\n\n## Clearance\npanel clearance 구판 규정 패널 여유폭 0.5\n", encoding="utf-8")
        (docs / "appendix" / "panel_extra.md").write_text(
            "# Appendix panel\n\npanel clearance 부록 자료 패널\n", encoding="utf-8")
        (docs / "general.md").write_text("# General\n\npanel clearance overview 패널\n", encoding="utf-8")
        self.mi = ManualIndex(self.ws, ["docs"], self.tmp / "cache" / "m.sqlite", plugin=ParityPlugin())
        self.mi.reindex()


class TestManualIndexParity(ManualFixture):
    def test_pdf_source_join_without_touching_file(self):
        before = hashlib.sha256((self.ws / "docs" / "split" / "panel.md").read_bytes()).hexdigest()
        hits = self.mi.search("여유폭 설치가")
        top = [h for h in hits if h["rel_path"] == "docs/split/panel.md"]
        self.assertTrue(top, hits)
        self.assertIn("정하며 차폐 막 설치가", top[0]["snippet"], "끊긴 줄이 한 문장으로 이어져야 한다")
        # 단어 중간 줄바꿈(차폐/막)도 결합 조각 별칭으로 찾힌다
        frag_hits = self.mi.search("차폐막")
        self.assertIn("docs/split/panel.md", {h["rel_path"] for h in frag_hits})
        after = hashlib.sha256((self.ws / "docs" / "split" / "panel.md").read_bytes()).hexdigest()
        self.assertEqual(before, after, "원본 파일은 바뀌지 않아야 한다")

    def test_code_from_kds_code_meta(self):
        row = self.mi.open().execute("SELECT code FROM docs WHERE rel_path='docs/split/panel.md'").fetchone()
        self.assertEqual(row[0], "AB 10")

    def test_prior_excluded_by_default_with_companions(self):
        hits = self.mi.search("panel clearance")
        paths = [h["rel_path"] for h in hits]
        self.assertNotIn("docs/v1(구버전)/panel.md", paths)
        self.assertNotIn("docs/appendix/panel_extra.md", paths, "gate 문서는 기본 제외")
        cur = [h for h in hits if h["rel_path"] == "docs/split/panel.md"]
        self.assertTrue(cur, paths)
        self.assertEqual(cur[0]["prior_companions"], ["docs/v1(구버전)/panel.md"])
        self.assertNotIn("prior_companions", [h for h in hits if h["rel_path"] == "docs/general.md"][0])

    def test_include_prior_and_compare_query(self):
        for kwargs, q in (({"include_prior": True}, "panel clearance"), ({}, "panel clearance compare"),
                          ({}, "panel clearance 이전"), ({}, "panel clearance 2019")):
            paths = [h["rel_path"] for h in self.mi.search(q, **kwargs)]
            self.assertIn("docs/v1(구버전)/panel.md", paths, (q, kwargs))

    def test_include_appendix_and_gate_query(self):
        self.assertIn("docs/appendix/panel_extra.md",
                      [h["rel_path"] for h in self.mi.search("panel clearance", include_appendix=True)])
        self.assertIn("docs/appendix/panel_extra.md", [h["rel_path"] for h in self.mi.search("panel 부록")])

    def test_list_docs_has_pair_key(self):
        rows = {d["rel_path"]: d for d in self.mi.list_docs()}
        self.assertEqual(rows["docs/split/panel.md"]["pair_key"], "P_panel")


class TestAtlasTocAndPairEdges(unittest.TestCase):
    def test_toc_parent_hook_and_fallback(self):
        paths = [
            ("docs/README.md", "toc"), ("docs/00_INDEX_main.md", "toc"), ("docs/split/panel.md", "current"),
            ("docs/split/valve.md", "current"), ("docs/sub/README.md", "toc"), ("docs/sub/deep/x.md", "current"),
            ("docs/plain.md", "current"), ("top.md", "current"),
        ]
        links = set(atlas.compute_toc_links(paths, ParityPlugin()))
        self.assertIn(("docs/00_INDEX_main.md", "docs/split/panel.md"), links, "toc_parent 훅 우선")
        self.assertIn(("docs/00_INDEX_main.md", "docs/split/valve.md"), links)
        self.assertIn(("docs/sub/README.md", "docs/sub/deep/x.md"), links, "상위 폴더 목차로 폴백")
        self.assertIn(("docs/00_INDEX_main.md", "docs/plain.md"), links, "00_INDEX가 README보다 우선")
        self.assertIn(("docs/00_INDEX_main.md", "docs/sub/README.md"), links, "하위 목차는 상위 목차로")
        self.assertFalse(any(c == "top.md" for _p, c in links))
        self.assertFalse(any(p == c for p, c in links))

    def test_cycles_are_dropped(self):
        class Loop(GeneralPlugin):
            def toc_parent(self, rel_path, existing_paths):
                return {"a/x.md": "b/y.md", "b/y.md": "a/x.md"}.get(rel_path)

        links = atlas.compute_toc_links([("a/x.md", "current"), ("b/y.md", "current")], Loop())
        self.assertLessEqual(len(links), 1)

    def test_hook_errors_fall_back(self):
        class Broken(GeneralPlugin):
            def toc_parent(self, rel_path, existing_paths):
                raise RuntimeError("boom")

        links = atlas.compute_toc_links([("d/README.md", "toc"), ("d/a.md", "current")], Broken())
        self.assertEqual(links, [("d/README.md", "d/a.md")])

    def test_pair_links(self):
        rows = [
            (0, {"pair_key": "K1", "version_role": "current"}), (1, {"pair_key": "K1", "version_role": "prior_ref"}),
            (2, {"pair_key": "", "version_role": "prior_ref"}), (3, {"pair_key": "K2", "version_role": "current"}),
        ]
        self.assertEqual(atlas.compute_pair_links(rows), [(0, 1)])


class TestAtlasGraphMeta(IsolatedTestCase):
    def test_graph_meta_counts_and_version(self):
        cloud = self.make_brain(doc_roots=["docs"])
        self.write_profiles(cloud)
        cfg = self.load_cfg()
        (cloud / "docs" / "sub").mkdir()
        (cloud / "docs" / "README.md").write_text("# 목차", encoding="utf-8")
        (cloud / "docs" / "sub" / "a.md").write_text("# A", encoding="utf-8")
        (cloud / "docs" / "sub" / "a_old.md").write_text("# A old", encoding="utf-8")
        self.mi = ManualIndex.from_config(cfg)
        self.mi.reindex()
        self.mi.close()
        g = atlas.build_graph(cfg)
        self.assertEqual(g["meta"]["version"], __version__)
        self.assertEqual(g["meta"]["toc_edges"], 2)
        self.assertEqual(g["meta"]["pair_edges"], 0)
        ids = [n["id"] for n in g["nodes"]]
        toc = {(ids[a], ids[b]) for a, b, k in g["edges"] if k == "toc"}
        self.assertIn(("doc:docs/README.md", "doc:docs/sub/a.md"), toc)
        html = atlas.render_html(g)
        self.assertIn('id="ver-pill"', html)
        self.assertIn('id="btn-toc"', html)
        self.assertIn('id="btn-pair"', html)


class TestLocalAliasPathMatching(IsolatedTestCase):
    """@local/<alias>/ 로 붙인 외부 폴더도 primary_paths · canonical_ref 연결이 끊기지 않아야 한다(도메인 중립)."""

    def test_path_matcher_exact_suffix_and_ambiguity(self):
        m = atlas._PathMatcher()
        m.add("@local/proj/guide/index.md", 1)
        m.add("@local/proj/index.md", 2)
        m.add("docs/guide/other.md", 3)
        self.assertEqual(m.match("@local/proj/guide/index.md"), 1, "정확 일치 우선")
        self.assertEqual(m.match("docs/guide/index.md"), 1, "뒤 2조각 이상 일치")
        self.assertEqual(m.match("./Docs\\Guide\\index.md"), 1, "정규화(./ · 역슬래시 · 대소문자)")
        self.assertEqual(m.match("Area/Manuals/index.md"), 2, "@local/<alias>/ 뒤 꼬리 경로 전체 일치")
        self.assertEqual(m.match("proj/index.md"), 2)
        self.assertIsNone(m.match("other.md"), "파일 이름 한 조각만으로는 연결하지 않는다")
        m.add("@local/team/guide/index.md", 4)
        self.assertIsNone(m.match("docs/guide/index.md"), "같은 길이의 후보가 둘이면 모호 → 연결 안 함")
        self.assertEqual(m.match("team/guide/index.md"), 4, "별칭까지 맞으면 더 긴 일치가 유일")

    def test_build_graph_links_local_roots(self):
        cloud = self.make_brain(doc_roots=[])
        ext = self.tmp / "work" / "proj"
        (ext / "guide").mkdir(parents=True)
        (ext / "guide" / "index.md").write_text("# Guide index", encoding="utf-8")
        (ext / "guide" / "a.md").write_text("# A", encoding="utf-8")
        (ext / "index.md").write_text("# Root index", encoding="utf-8")
        (ext / "AGENTS.md").write_text("# Project rules", encoding="utf-8")
        self.write_profiles(cloud, local_doc_roots=[{"alias": "proj", "path": str(ext)}],
                            local_constitution_files=[str(ext / "AGENTS.md")])
        kb = cloud / "KNOWLEDGE"
        rules = json.loads((kb / "routing_rules.json").read_text(encoding="utf-8"))
        rules["routes"].append({"id": "R_LOCALDOC", "title": "Local docs", "keywords": ["guide"], "tools": ["manual"],
                                "primary_paths": ["docs/guide/index.md", "Area/Manuals/index.md", "rules/AGENTS.md"]})
        (kb / "routing_rules.json").write_text(json.dumps(rules, ensure_ascii=False), encoding="utf-8")
        (kb / "01_memory" / "ref-guide.md").write_text(
            self.note("ref-guide", extra="canonical_ref: Area/docs/guide/index.md\n"), encoding="utf-8")
        (kb / "01_memory" / "ref-rules.md").write_text(
            self.note("ref-rules", extra="canonical_ref: proj/AGENTS.md\n"), encoding="utf-8")
        cfg = self.load_cfg()
        from arodam.store import KnowledgeStore

        st = KnowledgeStore.from_config(cfg)
        st.reindex()
        st.close()
        self.mi = ManualIndex.from_config(cfg)
        self.mi.reindex()
        self.mi.close()
        g = atlas.build_graph(cfg)
        ids = [n["id"] for n in g["nodes"]]
        self.assertIn("doc:@local/proj/guide/index.md", ids)
        self.assertIn("const:@local/proj/AGENTS.md", ids, "붙인 폴더 안 헌법 파일은 @local/<alias>/ 표기")
        self.assertNotIn("doc:@local/proj/AGENTS.md", ids, "헌법 코어와 같은 파일은 문서 노드로 중복되지 않는다")
        es = {(ids[a], ids[b], k) for a, b, k in g["edges"]}
        self.assertIn(("route:R_LOCALDOC", "doc:@local/proj/guide/index.md", "trigger"), es)
        self.assertIn(("route:R_LOCALDOC", "doc:@local/proj/index.md", "trigger"), es)
        self.assertIn(("const:@local/proj/AGENTS.md", "route:R_LOCALDOC", "constitution"), es)
        self.assertIn(("kb:01_memory/ref-guide.md", "doc:@local/proj/guide/index.md", "wikilink"), es)
        self.assertIn(("const:@local/proj/AGENTS.md", "kb:01_memory/ref-rules.md", "constitution"), es)

    def test_same_named_lodestars_get_unique_ids_and_links(self):
        """같은 이름(AGENTS.md)의 길잡이별 3개가 한 노드로 덮어써져 연결선이 누락되던 버그 회귀 방지."""
        cloud = self.make_brain(doc_roots=[])
        work = cloud.parent  # 브레인 클라우드 루트의 상위(작업 루트)
        files = [work / "Alpha" / "AGENTS.md", work / "Alpha" / ".agents" / "AGENTS.md",
                 work / "Beta" / ".agents" / "AGENTS.md"]
        for i, f in enumerate(files):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(f"# rules {i}\n", encoding="utf-8")
        self.write_profiles(cloud, local_constitution_files=[str(f) for f in files])
        kb = cloud / "KNOWLEDGE"
        (kb / "01_memory" / "m-alpha-sub.md").write_text(
            self.note("m-alpha-sub", extra="canonical_ref: Alpha/.agents/AGENTS.md#4.3\n"), encoding="utf-8")
        (kb / "01_memory" / "m-bare.md").write_text(
            self.note("m-bare", extra="canonical_ref: AGENTS.md#1.4\n"), encoding="utf-8")
        (kb / "01_memory" / "m-multi.md").write_text(
            self.note("m-multi", extra="canonical_ref: \"AGENTS.md#5.2; Beta/.agents/AGENTS.md#4.4\"\n"),
            encoding="utf-8")
        cfg = self.load_cfg()
        from arodam.store import KnowledgeStore

        st = KnowledgeStore.from_config(cfg)
        st.reindex()
        st.close()
        g = atlas.build_graph(cfg)
        ids = [n["id"] for n in g["nodes"]]
        consts = [n["id"] for n in g["nodes"] if n["kind"] == "constitution"]
        self.assertEqual(consts, ["const:@local-core/Alpha/AGENTS.md", "const:@local-core/Alpha/.agents/AGENTS.md",
                                  "const:@local-core/Beta/.agents/AGENTS.md"], "고유 ID 3개")
        for c in consts:
            self.assertNotIn(":", c.split("const:", 1)[1].replace("@local-core/", ""), "절대경로·드라이브 문자 노출 없음")
        es = {(ids[a], ids[b], k) for a, b, k in g["edges"]}
        p1, p2, p3 = consts
        self.assertIn((p2, "kb:01_memory/m-alpha-sub.md", "constitution"), es, "경로 참조는 정확히 2번 노드")
        self.assertNotIn((p1, "kb:01_memory/m-alpha-sub.md", "constitution"), es)
        self.assertIn((p1, "kb:01_memory/m-bare.md", "constitution"), es, "파일 이름만 쓴 참조는 1번 주 노드")
        self.assertNotIn((p3, "kb:01_memory/m-bare.md", "constitution"), es)
        self.assertIn((p1, "kb:01_memory/m-multi.md", "constitution"), es, "';' 복수 참조 앞쪽")
        self.assertIn((p3, "kb:01_memory/m-multi.md", "constitution"), es, "';' 복수 참조 뒤쪽")
        for c in (p2, p3):
            self.assertIn((p1, c, "constitution"), es, "주 길잡이별 → 보조 길잡이별")


class TestDynamicVersionDisplay(unittest.TestCase):
    def test_no_hardcoded_version_in_assets(self):
        js = (ASSETS / "atlas.js").read_text(encoding="utf-8")
        self.assertNotIn(__version__, js)
        self.assertNotIn(__version__, atlas.HTML_BODY)
        self.assertIn("META.version", js)
        self.assertIn('fmt("version_pill"', js)
        self.assertIn('fmt("footer_brand"', js)
        for lang in ("ko", "en"):
            self.assertEqual(atlas.I18N[lang]["version_pill"], "v{version}")
            self.assertIn("{version}", atlas.I18N[lang]["footer_brand"])

    def test_layer_toggles_persist_and_reset(self):
        js = (ASSETS / "atlas.js").read_text(encoding="utf-8")
        self.assertIn('"arodam_atlas_prefs_v1"', js)
        for token in ("showToc: state.showToc", "showPair: state.showPair", "state.showToc = true;",
                      "state.showPair = true;", 'e[2] === "pair"'):
            self.assertIn(token, js)

    def test_live_banner(self):
        b = cli.live_banner("http://127.0.0.1:5555/")
        self.assertTrue(b.startswith(f"Arodam Atlas v{__version__} — Live viewer running at http://127.0.0.1:5555/"))
        self.assertIn("Close this window to stop", b)


class TestModuleEntry(IsolatedTestCase):
    def test_python_m_arodam_version(self):
        cp = self.run_py(["-m", "arodam", "--version"])
        self.assertEqual(cp.returncode, 0, cp.stderr.decode("utf-8", "replace"))
        self.assertEqual(cp.stdout.decode("utf-8").strip(), f"arodam {__version__}")


class TestServerManualArgs(IsolatedTestCase):
    def test_include_prior_over_stdio(self):
        cloud = self.make_brain(doc_roots=["docs"])
        self.write_profiles(cloud)
        (cloud / "docs" / "old").mkdir()
        (cloud / "docs" / "guide.md").write_text("# Guide\n\nzebracorn setup steps\n", encoding="utf-8")
        (cloud / "docs" / "old" / "guide.md").write_text("# Guide v1\n\nzebracorn legacy steps\n", encoding="utf-8")

        def rpc(i, method, params=None):
            msg = {"jsonrpc": "2.0", "id": i, "method": method}
            if params is not None:
                msg["params"] = params
            return json.dumps(msg)

        lines = [
            rpc(1, "initialize", {"protocolVersion": "2025-06-18"}),
            rpc(2, "tools/list"),
            rpc(3, "tools/call", {"name": "arodam_manual", "arguments": {"query": "zebracorn steps"}}),
            rpc(4, "tools/call", {"name": "arodam_manual",
                                  "arguments": {"query": "zebracorn steps", "include_prior": True, "include_appendix": False}}),
        ]
        cp = self.run_py(["-m", "arodam.cli", "serve"], stdin=("\n".join(lines) + "\n").encode("utf-8"))
        self.assertEqual(cp.returncode, 0, cp.stderr.decode("utf-8", "replace"))
        out = {r["id"]: r for r in (json.loads(x) for x in cp.stdout.decode("utf-8").splitlines() if x.strip())}
        manual_tool = [t for t in out[2]["result"]["tools"] if t["name"] == "arodam_manual"][0]
        props = manual_tool["inputSchema"]["properties"]
        self.assertEqual(props["include_prior"]["type"], "boolean")
        self.assertEqual(props["include_appendix"]["type"], "boolean")
        default_txt = out[3]["result"]["content"][0]["text"]
        prior_txt = out[4]["result"]["content"][0]["text"]
        self.assertIn("docs/guide.md", default_txt)
        self.assertNotIn("docs/old/guide.md", default_txt)
        self.assertIn("docs/old/guide.md", prior_txt)


class TestRichRoutingRules(unittest.TestCase):
    RULES = {
        "schema_version": 2,
        "description": "rich rules sample",
        "stopwords_exact": ["ok", "thanks"],
        "intent_groups": {"lookup": ["기준", "얼마"], "build": ["만들어"], "execute": ["실행"], "cleanup": ["삭제", "정리"]},
        "routes": [
            {
                "id": "R_CRITERIA", "title": "Criteria lookup", "threshold": 2.4, "preferred_mode": "work",
                "manual_category": "docs", "kb_scope": "work", "domain_weight": 1.4,
                "domain_terms": ["패널", "여유폭"], "strong_lookup_words": ["기준", "얼마"],
                "keywords": {"설계기준": 3.5, "여유폭": 2.8}, "intent_bonus": {"lookup": 1.0},
                "negative_keywords": {"백업": 2.5}, "primary_paths": ["docs/00_INDEX_main.md"],
                "how_to_search": "Open the pinpointed lines with read before answering.",
                "seed_memories": ["criteria-library"],
            },
            {
                "id": "R_TRASH", "title": "Disk cleanup", "threshold": 2.0,
                "keywords": {"휴지통": 2.0}, "intent_bonus": {"cleanup": 1.2},
                "require_context_for_cleanup": ["파일", "폴더", "휴지통"], "veto_object_words": ["레이어"],
                "phrase_keywords": {"용량 정리": 3.0},
            },
            {"id": "R_LEGACY", "title": "Legacy", "keywords": ["wheelhouse", "설치"], "tools": ["search"]},
        ],
    }

    def test_validate_and_evaluate(self):
        r = router.validate_rules(self.RULES)
        self.assertEqual(r, router.validate_rules(json.loads(json.dumps(r))), "정규화본 재검증은 멱등")
        crit = r["routes"][0]
        self.assertEqual(crit["tools"], ["manual", "search"])
        self.assertEqual(crit["keyword_weights"]["설계기준"], 3.5)
        hits = router.evaluate_prompt("패널 여유폭 기준이 얼마야", r)
        self.assertEqual(hits[0]["id"], "R_CRITERIA")
        self.assertIn("how_to_search", hits[0])
        self.assertEqual(router.evaluate_prompt("레이어 삭제해 줘", r), [])
        self.assertEqual(router.evaluate_prompt("폴더 용량 정리 해 줘", r)[0]["id"], "R_TRASH")
        self.assertEqual(router.evaluate_prompt("ok", r), [])
        self.assertEqual(router.evaluate_prompt("wheelhouse 설치 방법", r)[0]["id"], "R_LEGACY")
        txt = router.format_directive(hits, "arodam_")
        self.assertIn("Open the pinpointed lines", txt)

    def test_schema_errors_still_raised(self):
        bad = json.loads(json.dumps(self.RULES))
        bad["routes"][0]["keywords"] = {"설계기준": "heavy"}
        with self.assertRaises(router.RulesError):
            router.validate_rules(bad)
        bad2 = json.loads(json.dumps(self.RULES))
        bad2["schema_version"] = 1
        with self.assertRaises(router.RulesError):
            router.validate_rules(bad2)


class TestNoBetaLabels(unittest.TestCase):
    FILES = ("README.md", "README.ko.md", "CHANGELOG.md", "SECURITY.md", "pyproject.toml",
             "scripts/build_wheelhouse.py", "src/arodam/atlas.py", "src/arodam/atlas_assets/atlas.js",
             "src/arodam/cli.py", "src/arodam/gui.py", "installer/install.ps1", "installer/install.bat")

    def test_zero_user_facing_beta(self):
        for rel in self.FILES:
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"(?i)beta|베타", txt), rel)

    def test_zip_flag_renamed(self):
        import arodam
        src = (ROOT / "scripts" / "build_wheelhouse.py").read_text(encoding="utf-8")
        self.assertIn('"--zip"', src)
        self.assertIn("def build_release_zip(", src)
        self.assertIn(f"Arodam-Atlas-v{arodam.__version__}-win.zip", src)


class TestAtlasUxOverhaul(unittest.TestCase):
    """성도 UX 개편: 3D 기본 · 2D 모프 · 분리형 확대(0.12×–16×) · 방사형 목차 배치 · LOD · 스포트라이트 · 접기."""

    def setUp(self) -> None:
        self.js = (ASSETS / "atlas.js").read_text(encoding="utf-8")
        self.css = (ASSETS / "atlas.css").read_text(encoding="utf-8")

    def test_toolbar_buttons_and_i18n_parity(self):
        for bid in ("btn-view-mode", "btn-fit", "btn-local", "btn-collapse-big", "zoom-ind"):
            self.assertIn(f'id="{bid}"', atlas.HTML_BODY)
            self.assertIn(f'getElementById("{bid}")', self.js)
        ko, en = atlas.I18N["ko"], atlas.I18N["en"]
        self.assertEqual(set(ko), set(en))
        keys = ("view_to_2d", "view_to_3d", "view_mode_tip", "fit_view", "fit_view_tip", "local_view", "local_view_tip",
                "local_view_need_sel", "collapse_big", "collapse_big_tip", "collapse_big_none", "collapse_n", "expand_n",
                "toc_children", "toc_children_value", "zoom_level", "help_view", "help_fit", "help_lod", "help_local",
                "help_collapse")
        for k in keys:
            self.assertTrue(ko.get(k) and en.get(k), k)
        self.assertEqual(ko["view_to_2d"], "2D 평면")
        self.assertEqual(ko["view_to_3d"], "3D 별자리")
        self.assertEqual(ko["fit_view"], "화면 맞춤")
        self.assertEqual(ko["local_view"], "로컬 보기")
        self.assertEqual(ko["collapse_big"], "대형 목차 접기")
        for k in ("collapse_n", "expand_n"):
            self.assertIn("{n}", ko[k])
            self.assertIn("{n}", en[k])
        # data-i18n-title 키도 양 언어에 존재
        for k in re.findall(r'data-i18n-title="([a-z_0-9]+)"', atlas.HTML_BODY):
            self.assertIn(k, ko)
            self.assertIn(k, en)

    def test_three_d_default_and_morph(self):
        self.assertIn('viewMode: "3d"', self.js)
        self.assertIn("morphT: 1", self.js)
        self.assertIn('k === "3"', self.js)
        self.assertIn("function setViewMode(", self.js)
        self.assertIn("qSlerp(", self.js)
        self.assertIn("dur: 400", self.js)
        self.assertIn('state.viewMode === "2d" || ev.button === 2', self.js, "2D에서는 왼쪽 드래그가 팬")

    def test_decoupled_camera_zoom(self):
        self.assertIn("var FOCAL = 900;", self.js)
        self.assertIn("var ZOOM_MIN = 0.12, ZOOM_MAX = 16.0;", self.js)
        self.assertIn("var cam = { x: 0, y: 0, k: 1 };", self.js)
        self.assertNotIn("f + z + 600", self.js, "배율을 ~0.82로 묶던 옛 공식이 남아 있으면 안 됩니다")
        self.assertNotIn("state.zoom", self.js)
        self.assertIn("var ps = focal / (focal + ze);", self.js)
        self.assertIn("(px - cam.x) * cam.k", self.js)
        self.assertIn("function zoomAt(mx, my, factor)", self.js)
        self.assertIn("zoomAt(ev.clientX, ev.clientY", self.js, "휠 확대는 커서 기준")
        self.assertIn("function fitVisible(", self.js)
        self.assertIn('k === "f" || k === "F"', self.js)
        self.assertIn('addEventListener("dblclick"', self.js)
        self.assertIn("Math.max(cam.k, 2.4)", self.js)
        self.assertIn("dur: 420", self.js)
        self.assertRegex(self.js, r"load\(DATA\);\s*applyI18n\(\);[\s\S]{0,200}fitVisible\(false\);")

    def test_radial_toc_layout_and_collapse(self):
        for token in ('e[2] === "toc"', "tocChildren", "tocDesc", "Math.sqrt(u.size) + 1.5", "Math.sqrt(1 + tocDesc[s.idx]) + 1.5",
                      "clamp(Math.floor((r * sp) / SPACING), 1, 22)", "function smartKey(n)", "n.pair_key",
                      "function layoutMemories(", "function layoutTriggers(", "Math.max(400,"):
            self.assertIn(token, self.js)
        self.assertNotIn("Math.acos(2 * hash(", self.js, "무작위 구면 산포 배치는 제거되어야 합니다")
        for token in ("collapsedHubs", "FOLD_MIN_CHILDREN = 4", "BIG_TOC = 25", "AUTO_FOLD_TOC = 30",
                      "function toggleCollapse(", "function toggleCollapseBig(", "d.shift && hit >= 0 && isCollapsible(hit)"):
            self.assertIn(token, self.js)
        self.assertNotIn("hiddenKinds.manual = true", self.js, "대형 그래프에서도 문서를 통째로 숨기지 않는다")

    def test_lod_labels_spotlight_local_and_prefs(self):
        for token in ("function occFits(", "function occAdd(", "eff < 0.75", "eff < 1.8", "n.deg >= 2 || n.lead",
                      "spot.active && !spot.set[i] ? 0.10", "spot.active ? 0.04", "148,163,184", "71,85,105", "0.32",
                      "167,139,250", "function localActive(", 'k === "l" || k === "L"'):
            self.assertIn(token, self.js)
        for token in ("viewMode: state.viewMode", "localOnly: state.localOnly", "collapsedHubs: Object.keys(collapsedHubs)",
                      'state.viewMode = "3d";', "state.localOnly = false;", "collapsedHubs = {};"):
            self.assertIn(token, self.js)
        reset = re.search(r"function resetPrefs\(\) \{(.*?)\n  \}", self.js, re.S).group(1)
        self.assertIn("fitVisible(true)", reset)
        self.assertIn("button.primary", self.css)
        self.assertIn(".fold-btn", self.css)

    def test_no_separate_atlas_version_label(self):
        for txt in (self.js, atlas.__doc__ or "", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")):
            self.assertIsNone(re.search(r"Atlas v2|Atlas \(아로담 성도\) v2|성도 v2", txt))
        self.assertNotIn("innerHTML", self.js)
        self.assertNotRegex(self.js, r"https?://")

    def test_runtime_harness(self):
        import shutil
        import subprocess
        import tempfile

        node = shutil.which("node")
        if not node:
            self.skipTest("SKIP: node 미설치 — 런타임 하네스를 건너뜀(실패 아님)")
        chk = subprocess.run([node, "--check", str(ASSETS / "atlas.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(chk.returncode, 0, chk.stderr)
        with tempfile.TemporaryDirectory() as td:
            i18n_path = Path(td) / "i18n.json"
            i18n_path.write_text(json.dumps(atlas.I18N, ensure_ascii=False), encoding="utf-8")
            from atlas_harness_js import HARNESS_JS

            harness = Path(td) / "atlas_runtime_harness.js"
            harness.write_text(HARNESS_JS, encoding="utf-8")
            cp = subprocess.run([node, str(harness), str(ASSETS / "atlas.js"), str(i18n_path)],
                                capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        r = json.loads(cp.stdout)
        en = atlas.I18N["en"]
        self.assertEqual(r["default_view_button"], en["view_to_2d"], "기본은 3D(버튼은 2D 전환을 제안)")
        self.assertTrue(r["initial_in_view"], "첫 화면 자동 맞춤으로 모든 노드가 화면 안에 있어야 합니다")
        self.assertEqual(r["after_key3_button"], en["view_to_3d"])
        self.assertTrue(r["rotate_disabled_2d"])
        self.assertLess(r["auto_folded_visible"], 120, "문서 80건 초과 첫 방문: 초대형 목차만 자동 접힘")
        self.assertGreater(r["auto_folded_visible"], 50, "문서를 통째로 숨기지 않고 목차 허브는 보인다")
        self.assertGreater(r["distinct_nodes_2d"], 200)
        self.assertGreaterEqual(r["min_center_dist_2d"], 4.0, "2D 방사형 배치에서 노드가 겹치면 안 됩니다")
        self.assertEqual(r["zoom_max"], en["zoom_level"].format(k="16.00"))
        self.assertEqual(r["zoom_min"], en["zoom_level"].format(k="0.12"))
        self.assertEqual(r["dblclick_zoom"], en["zoom_level"].format(k="2.40"))
        self.assertTrue(r["panel_open_after_dblclick"])
        self.assertTrue(1 < r["local_nodes"] < 20, r["local_nodes"])
        self.assertGreaterEqual(r["collapse_big_hides"], 140, "140개 하위 허브 접기")
        self.assertEqual(r["prefs"]["viewMode"], "2d")
        self.assertFalse(r["prefs"]["localOnly"])
        self.assertGreaterEqual(r["prefs"]["collapsed"], 1)
        self.assertEqual(r["after_reset_button"], en["view_to_2d"])
        self.assertIsNone(r["after_reset_prefs"])
        # pos3d는 진짜 3축 은하, pos2d는 완전 평면, 3D → 2D 모프 도착 위치는 pos2d 그대로
        self.assertGreaterEqual(r["z_spread_ratio_3d"], 0.35, r["z_spread_ratio_3d"])
        self.assertGreater(r["pos3d_differs"], 0.9, "3D 배치는 2D 트리와 다른 배치여야 합니다")
        self.assertFalse(r["pos2d_has_z"])
        self.assertEqual(r["view3d"], {"morphT": 1, "viewMode": "3d"})
        self.assertEqual(r["view2d"], {"morphT": 0, "viewMode": "2d"})
        self.assertLess(r["morph2d_max_err"], 1e-6)
        self.assertGreater(r["morph2d_moved"], 0.9)
        self.assertLess(r["ps_range_3d"][0], 0.95, "3D 원근: 뒤쪽 별은 작게")
        self.assertGreater(r["ps_range_3d"][1], 1.05, "3D 원근: 앞쪽 별은 크게")
        self.assertLess(r["metrics"]["worldR3"], r["metrics"]["worldR2"], "3D 은하는 평면 트리보다 촘촘")
        self.assertGreaterEqual(r["metrics"]["focal"], 950)
        # 밤하늘: 1600×900에서 max(450, w·h/2300) = 626개 별, 캔버스는 resize 때 한 번만 만든다
        self.assertGreaterEqual(r["star_arcs"], 450)
        self.assertEqual(r["star_arcs"], r["metrics"]["stars"])
        self.assertEqual(r["star_canvases"], 1)
        # 별 분포 균일성(사선 줄무늬 회귀 방지): 4×4 격자 16칸 모두 점유 · |corr(x, y)| < 0.25
        self.assertEqual(r["star_dark"]["cells_populated"], 16, r["star_dark"])
        self.assertLess(abs(r["star_dark"]["corr_xy"]), 0.25, r["star_dark"])
        self.assertEqual(r["star_dark_nebula"], ["#0d1730", "#070b16", "#040710"])
        # 밝은 테마에서도 별하늘: 테마 전환 즉시 다시 그림 · 옅은 성도 종이 · 같은 수의 균일한 별
        self.assertEqual(r["light_theme_attr"], "light")
        self.assertEqual(r["light_rebuilt"], 1)
        self.assertGreaterEqual(r["light_stars"], 450)
        self.assertEqual(r["star_light"]["cells_populated"], 16, r["star_light"])
        self.assertLess(abs(r["star_light"]["corr_xy"]), 0.25, r["star_light"])
        self.assertEqual(r["star_light_nebula"], ["#eef2ff", "#f8fafc", "#f1f5f9"])
        self.assertEqual(r["dark_rebuilt_again"], 2, "다시 어두운 테마로 돌아오면 또 한 번 다시 그린다")
        # 범례 2구역: ① 아로담 브레인(고정 순서) ② 연결된 로컬 폴더(별칭 가나다 · @local/ 접두 제거 · RO 배지 · 전체 토글)
        lg = r["legend"]
        heads = [x["h"] for x in lg if "h" in x]
        self.assertEqual(heads[:2], [en["legend_brain_folders"], en["legend_local_folders"]])
        self.assertNotIn(en["legend_folders"], heads, "옛 단일 '출처 폴더' 구역은 2구역으로 나뉜다")

        def folder_part(lst):  # 스코프·종류 구역 앞까지만(출처 폴더 2구역)
            return lst[:[x.get("h") for x in lst].index(en["legend_scopes"])]

        lg = folder_part(lg)
        rows = [x["row"] for x in lg if "row" in x]
        self.assertEqual(rows, [en["folder_constitution"], en["folder_knowledge"], en["folder_routing"], "DocsA", "DocsB",
                                "Alpha_Docs", "RULES", "TOOLS"])
        self.assertFalse(any(x.startswith("@local/") for x in rows))
        self.assertEqual([x["ro"] for x in lg if "row" in x], [False] * 5 + [True] * 3)
        self.assertEqual([x["title"] for x in lg if "row" in x][-3:], ["@local/Alpha_Docs", "@local/RULES", "@local/TOOLS"])
        self.assertEqual(lg[[x.get("h") for x in lg].index(en["legend_local_folders"])]["toggle"], en["legend_local_hide_all"])
        hid = folder_part(r["legend_after_hide_all"])
        self.assertEqual([x["off"] for x in hid if "row" in x], [False] * 5 + [True] * 3)
        self.assertEqual(r["prefs_hidden_after_hide_all"], ["@local/Alpha_Docs", "@local/RULES", "@local/TOOLS"])
        self.assertEqual([x["off"] for x in folder_part(r["legend_after_show_all"]) if "row" in x], [False] * 8)
        # 캔버스 폴더 배너: 로컬 폴더는 [<별칭> · RO], 원시 [@local/…] 금지
        banners = r["banner_texts"]
        self.assertTrue(any(b.startswith("[TOOLS · " + en["folder_local_badge"] + "]") for b in banners), banners)
        self.assertFalse(any("@local/" in b for b in banners), banners)

    def test_dual_layout_and_starfield_tokens(self):
        for token in ("n.x2 + (n.x3 - n.x2) * mt", "n.y2 + (n.y3 - n.y2) * mt", "n.z3 * mt",
                      "Math.max(950, worldR3 * 1.45", "function depthAlpha(p)", "function sphereDir(",
                      "36 + Math.cbrt(Math.max(1, c)) * 26", "Math.max(450, Math.round((w * h) / 2300))",
                      "0.65 + 0.35 * mt3", "0.55 + 0.30 * mt3", "#0d1730", "#040710", "#eef2ff", "#f1f5f9",
                      "function mulberry32(seed)", "mulberry32(STAR_SEED)", "var STAR_SEED = 7331;",
                      "fitVisible(true, { mt: mtTo, q: qTo }, 400)"):
            self.assertIn(token, self.js)
        self.assertNotIn("bgStars", self.js)
        self.assertNotIn('hash("sx" + i)', self.js, "연속 문자열 해시 좌표는 사선 줄무늬를 만든다")
        self.assertNotIn('hash("sy" + i)', self.js)
        self.assertNotIn("if (dark && starCanvas)", self.js, "밝은 테마에서도 별하늘을 그린다")


class TestAtlasLegendSectionsAndBrandIcon(unittest.TestCase):
    """v0.9.2 시각 다듬기: 범례 2구역(아로담 브레인 · 연결된 로컬 폴더) · 브랜드 아이콘(파비콘·헤더 마크·GUI 창 아이콘)."""

    def setUp(self) -> None:
        self.js = (ASSETS / "atlas.js").read_text(encoding="utf-8")
        self.css = (ASSETS / "atlas.css").read_text(encoding="utf-8")

    def test_legend_i18n_parity_and_tokens(self):
        ko, en = atlas.I18N["ko"], atlas.I18N["en"]
        self.assertEqual(set(ko), set(en))
        expect_ko = {"legend_brain_folders": "아로담 브레인", "legend_local_folders": "연결된 로컬 폴더",
                     "folder_constitution": "길잡이별", "folder_knowledge": "기억 저장소", "folder_routing": "라우팅 규칙",
                     "folder_virtual": "가상 문서", "folder_local_badge": "로컬"}
        expect_en = {"legend_brain_folders": "Arodam Brain", "legend_local_folders": "Local Folders",
                     "folder_constitution": "Lodestar", "folder_knowledge": "Knowledge Base",
                     "folder_routing": "Routing Rules", "folder_virtual": "Virtual", "folder_local_badge": "RO"}
        for k, v in expect_ko.items():
            self.assertEqual(ko[k], v, k)
        for k, v in expect_en.items():
            self.assertEqual(en[k], v, k)
        for k in ("legend_local_show_all", "legend_local_hide_all", "legend_local_toggle_tip", "folder_local_badge_tip"):
            self.assertTrue(ko[k] and en[k], k)
        for token in ('t("legend_brain_folders")', 't("legend_local_folders")', '"ro-pill"', '"sec-toggle"',
                      'var LOCAL_PREFIX = "@local/";', "function folderSections(", "function localAlias(",
                      '["constitution", kb, "routing"]', 'present.indexOf("virtual")', "sections.local.length >= 2",
                      'localAlias(sr) + " · " + t("folder_local_badge")'):
            self.assertIn(token, self.js)
        for token in ("#legend .ro-pill", "#legend .sec-toggle", "#legend h3.sec-head"):
            self.assertIn(token, self.css)

    def test_graph_meta_kb_root(self):
        src = (ROOT / "src" / "arodam" / "atlas.py").read_text(encoding="utf-8")
        self.assertIn('"kb_root": kb_root_label', src)

    def test_brand_icon_favicon_and_header_mark(self):
        uri = atlas.load_brand_icon_uri()
        self.assertTrue(uri.startswith("data:image/png;base64,"))
        self.assertIs(atlas.load_brand_icon_uri(), uri, "캐시된 같은 문자열")
        head = atlas.load_brand_header_icon_uri()
        self.assertTrue(head.startswith("data:image/png;base64,"))
        self.assertNotEqual(head, uri, "헤더는 128px, 파비콘은 32px")
        html = atlas.render_html({"meta": {}, "nodes": [], "edges": []})
        # 파비콘은 공식 PNG 32 하나만 선언한다(구형 SVG 파비콘 없음)
        self.assertIn(f'<link rel="icon" type="image/png" sizes="32x32" href="{uri}">\n', html)
        self.assertEqual(html.count('rel="icon"'), 1)
        self.assertIn(f'<img class="brand-ico" src="{head}" width="28" height="28" alt="">\n<h1 data-i18n="app_title">', html)
        self.assertNotIn(atlas.BRAND_ICON_PLACEHOLDER, html)
        self.assertNotIn("image/svg+xml", html)
        self.assertIn("img-src data:;", html)
        self.assertNotRegex(html, r'(?:src|href)="https?://', "외부 네트워크 요청 없음")
        self.assertIn(".brand-ico", self.css)
        self.assertIn("box-shadow:0 0 8px rgba(56,189,248,.35)", self.css)
        self.assertIn("header .brand-ico{width:28px;height:28px;", self.css)

    def test_brand_icon_missing_is_fail_open(self):
        from unittest import mock

        with mock.patch.object(atlas, "_BRAND_ICON_CACHE", {}), \
                mock.patch.object(atlas, "BRAND_ICON_PATH", ROOT / "does-not-exist.png"), \
                mock.patch.object(atlas, "BRAND_HEADER_ICON_PATH", ROOT / "does-not-exist-64.png"):
            html = atlas.render_html({"meta": {}, "nodes": [], "edges": []})
        # PNG가 없으면 파비콘 선언과 헤더 마크를 깨진 이미지 대신 통째로 뺀다(fail-open)
        self.assertNotIn('rel="icon"', html)
        self.assertNotIn('class="brand-ico"', html)
        self.assertNotIn(atlas.BRAND_ICON_PLACEHOLDER, html)
        self.assertNotIn("image/svg+xml", html)

    def test_gui_window_icon_helper(self):
        from arodam import gui

        class FakeImg:
            def __init__(self, master=None, file=None):
                self.file = file

        class FakeTk:
            PhotoImage = FakeImg

        class FakeRoot:
            def __init__(self):
                self.calls = []
                self.binds = []
                self.idle = []

            def iconphoto(self, default, *imgs):
                self.calls.append(("iconphoto", default, tuple(Path(i.file).name for i in imgs)))

            def iconbitmap(self, *a, **k):  # 호출되면 안 된다(Tk ICO 파서가 PNG 프레임을 깨뜨림)
                self.calls.append(("iconbitmap",))

            def update_idletasks(self):
                self.calls.append(("update_idletasks",))

            def winfo_id(self):
                return 111

            def bind(self, seq, fn, add=None):
                self.binds.append((seq, fn, add))

            def after_idle(self, fn):
                self.idle.append(fn)

        class FakeUser32:
            def __init__(self):
                self.loads = []
                self.sent = []

            def GetSystemMetrics(self, idx):
                return {49: 16, 50: 16, 11: 32, 12: 32}[idx]

            def LoadImageW(self, hinst, path, typ, cx, cy, flags):
                self.loads.append((Path(path).name, typ, cx, cy, flags))
                return 0x1000 + cx

            def GetParent(self, hwnd):
                return 222

            def SendMessageW(self, hwnd, msg, wparam, lparam):
                self.sent.append((hwnd, msg, wparam, lparam))
                return 0

        root = FakeRoot()
        u = FakeUser32()
        self.assertTrue(gui._apply_window_icon(root, FakeTk, _user32=u))
        self.assertIn(("iconphoto", True, ("arodam_launcher_64.png", "arodam_launcher_32.png", "arodam_launcher_16.png")),
                      root.calls, "런처는 전용 에메랄드 아이콘")
        self.assertNotIn(("iconbitmap",), root.calls)
        self.assertEqual(Path(root._arodam_icon_img.file).name, "arodam_launcher_64.png")
        self.assertEqual(len(root._arodam_icon_imgs), 3)
        # LoadImageW 2회(작은·큰) + WM_SETICON(0·1)
        self.assertEqual(u.loads, [("arodam_launcher.ico", 1, 16, 16, 0x10), ("arodam_launcher.ico", 1, 32, 32, 0x10)])
        self.assertEqual(root._arodam_win_icons, (0x1010, 0x1020))
        self.assertEqual(u.sent, [(222, 0x0080, 0, 0x1010), (222, 0x0080, 1, 0x1020)])
        # <Map>: 자식 위젯 이벤트는 무시하고 root일 때만 after_idle로 다시 붙인다
        seqs = [b for b in root.binds if b[0] == "<Map>"]
        self.assertEqual(len(seqs), 1)
        on_map = seqs[0][1]
        on_map(type("Ev", (), {"widget": object()})())
        self.assertEqual(root.idle, [])
        on_map(type("Ev", (), {"widget": root})())
        self.assertEqual(len(root.idle), 1)
        root.idle[0]()
        self.assertEqual(len(u.sent), 4)

        # GetParent 실패(None) → winfo_id로 폴백
        class NoParentUser32(FakeUser32):
            def GetParent(self, hwnd):
                return None

        root2, u2 = FakeRoot(), NoParentUser32()
        self.assertTrue(gui._apply_window_icon(root2, FakeTk, _user32=u2))
        self.assertEqual({s[0] for s in u2.sent}, {111})

        hdr = gui._load_header_icon(root, FakeTk)
        self.assertEqual(Path(hdr.file).name, "arodam_launcher_32.png")
        self.assertIs(root._arodam_header_icon_img, hdr)

        class BrokenTk:
            @staticmethod
            def PhotoImage(**_kw):
                raise RuntimeError("no display")

        class BrokenRoot:
            def iconphoto(self, *_a):
                raise RuntimeError("x")

            def iconbitmap(self, **_k):
                raise RuntimeError("x")

        class BrokenUser32:
            def GetSystemMetrics(self, _i):
                raise OSError("x")

        self.assertFalse(gui._apply_window_icon(BrokenRoot(), BrokenTk, _user32=BrokenUser32()))
        self.assertIsNone(gui._load_header_icon(BrokenRoot(), BrokenTk))

    def test_gui_app_id_and_ico_frames(self):
        import struct

        from arodam import gui

        self.assertEqual(gui.APP_USER_MODEL_ID, "BC.Arodam.Launcher")
        data = gui.ICON_ICO.read_bytes()
        _r, typ, n = struct.unpack("<HHH", data[:6])
        self.assertEqual(typ, 1)
        frames = []
        for i in range(n):
            w, h, _c, _z, _pl, bpp, size, off = struct.unpack("<BBBBHHII", data[6 + 16 * i:22 + 16 * i])
            fmt = "PNG" if data[off:off + 8] == b"\x89PNG\r\n\x1a\n" else "BMP"
            frames.append((w or 256, h or 256, bpp, fmt))
        self.assertEqual(sorted(f[0] for f in frames), [16, 20, 24, 32, 40, 48, 64, 128, 256])
        for w, h, bpp, fmt in frames:
            self.assertEqual(w, h)
            self.assertEqual(bpp, 32)
            # 256만 PNG, 나머지는 Tk·LoadImageW 모두 읽는 비압축 BMP(DIB)
            self.assertEqual(fmt, "PNG" if w == 256 else "BMP", w)
        for png, px in ((gui.ICON_PNG_16, 16), (gui.ICON_PNG_32, 32), (gui.ICON_PNG_64, 64)):
            b = png.read_bytes()
            self.assertEqual(struct.unpack(">II", b[16:24]), (px, px), png.name)

    def test_gui_pythonw_no_std_streams(self):
        import sys
        from unittest import mock

        from arodam import gui

        def broken_tk():
            raise ImportError("No module named '_tkinter'")

        # pythonw.exe: sys.stderr·sys.stdin이 None이어도 죽지 않고 깔끔하게 0을 돌려준다
        with mock.patch.object(sys, "stderr", None), mock.patch.object(sys, "stdin", None):
            self.assertEqual(gui.launch(headless_fallback=True, _tk_loader=broken_tk), 0)

        # 창을 만든 뒤 예기치 못한 예외 → gui_error.log에 traceback, 반환 1, 메시지 창 시도
        shown = []

        class FakeMB:
            @staticmethod
            def showerror(title, body):
                shown.append((title, body))

        class ExplodingTk:
            @staticmethod
            def Tk():
                raise_later = RuntimeError("boom-after-root")
                return type("R", (), {"__getattr__": lambda self, n: (_ for _ in ()).throw(raise_later)})()

        def loader():
            return ExplodingTk, None, None, FakeMB

        log_p = gui.gui_error_log_path()
        with mock.patch.object(sys, "stderr", None), mock.patch.object(gui, "setup_windows_dpi_and_appid", lambda: None):
            rc = gui.launch(headless_fallback=False, _tk_loader=loader)
        self.assertEqual(rc, 1)
        self.assertTrue(log_p.is_file())
        self.assertIn("boom-after-root", log_p.read_text(encoding="utf-8"))
        self.assertEqual(len(shown), 1)
        self.assertIn(str(log_p), shown[0][1])

    def test_gui_root_labels_i18n_and_candidates(self):
        from arodam import gui

        payload = {
            "doc_roots": [{"doc_root": "Docs", "exists": False}],
            "local_doc_roots": [{"doc_root": "@local/team", "path": "C:/team", "exists": True}],
        }
        ko = gui.format_root_entries(payload)
        en = gui.format_root_entries(payload, lang="en")
        self.assertEqual(ko[0][0], "[클라우드] Docs [없음]")
        self.assertEqual(en[0][0], "[Cloud] Docs [missing]")
        self.assertTrue(en[1][0].startswith("[Local] @local/team"))
        self.assertTrue(ko[1][0].startswith("[로컬] @local/team"))
        self.assertEqual([r[1] for r in ko], [r[1] for r in en], "remove-root 인자는 언어와 무관")

        import tempfile

        from arodam import _paths

        tmp = Path(tempfile.mkdtemp(prefix="arodam-cand-"))
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        has_kb = tmp / "cloudA"
        (has_kb / "Arodam" / "KNOWLEDGE").mkdir(parents=True)
        plain = tmp / "cloudB"
        plain.mkdir()
        cands = [
            {"kind": "gdrive_shared", "path": str(tmp / _paths.GDRIVE_SHORTCUT_DIR)},
            {"kind": "onedrive", "path": str(plain)},
            {"kind": "gdrive_mirror", "path": str(has_kb)},
        ]
        items = gui.knowledge_candidates(cands, current_cloud_root="X:/cur", current_kb_root="X:/cur/KNOWLEDGE",
                                         current_tag="current")
        labels = [i[0] for i in items]
        self.assertEqual(labels[0], "[current] X:/cur")
        self.assertEqual(items[0][1], "X:/cur/KNOWLEDGE")
        self.assertTrue(labels[1].startswith("[gdrive_mirror]"), "이미 KNOWLEDGE가 있는 후보가 먼저")
        self.assertTrue(labels[2].startswith("[onedrive]"))
        self.assertFalse(any("gdrive_shared" in lbl for lbl in labels))
        self.assertEqual(len(gui.knowledge_candidates(cands)), 2, "활성 프로필이 없으면 [현재] 없음")

    def test_gui_icon_with_real_tk(self):
        try:
            import tkinter as tk

            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001 — 헤드리스·Tk 미내장
            self.skipTest(f"SKIP: Tk 사용 불가 ({type(exc).__name__})")
        try:
            root.withdraw()
            from arodam import gui

            self.assertTrue(gui._apply_window_icon(root, tk))
            self.assertIsNotNone(gui._load_header_icon(root, tk))
        finally:
            root.destroy()
        self.assertNotIn("worldR * 2.4", self.js, "옛 납작한 원반 원근식은 제거")


class TestGuiThemeHeadless(IsolatedTestCase):
    """gui_theme 순수 함수(창 없이) — 팔레트·테마 감지·설정 저장·DPI 아이콘 선택·스타일·DWM."""

    def test_palettes_and_theme_detection(self):
        from arodam import gui_theme as gt

        keys = {"bg", "card", "card2", "border", "fg", "muted", "accent", "accent_hover", "accent_fg", "ok", "warn",
                "input_bg"}
        self.assertEqual(set(gt.PALETTES["dark"]), keys)
        self.assertEqual(set(gt.PALETTES["light"]), keys)
        self.assertEqual(gt.PALETTES["dark"]["bg"], "#0b1220")
        self.assertEqual(gt.PALETTES["light"]["accent"], "#0284c7")
        self.assertEqual(gt.detect_system_theme(_reader=lambda: 1), "light")
        self.assertEqual(gt.detect_system_theme(_reader=lambda: 0), "dark")
        self.assertEqual(gt.detect_system_theme(_reader=lambda: (_ for _ in ()).throw(OSError("x"))), "dark")
        self.assertEqual(gt.resolve_theme({"theme": "light"}, system="dark"), "light")
        self.assertEqual(gt.resolve_theme({"theme": "bogus"}, system="light"), "dark", "저장값 없으면 다크(성도와 통일)")
        self.assertEqual(gt.resolve_theme({}), "dark")
        self.assertEqual(gt.other_theme("dark"), "light")

    def test_prefs_roundtrip_is_local_and_atomic(self):
        from arodam import gui_theme as gt

        p = gt.gui_prefs_path()
        self.assertEqual(p, self.arodam_home / "gui_prefs.json", "ARODAM_HOME 우선(테스트 격리)")
        self.assertEqual(gt.load_gui_prefs(), {})
        self.assertTrue(gt.save_gui_prefs({"theme": "light"}))
        self.assertEqual(gt.load_gui_prefs(), {"theme": "light"})
        self.assertFalse(p.with_name(p.name + ".tmp").exists())
        raw = p.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r\n", raw)
        p.write_text("{broken", encoding="utf-8")
        self.assertEqual(gt.load_gui_prefs(), {}, "깨진 파일은 기본값")
        env = {"LOCALAPPDATA": str(self.tmp / "lad"), "USERPROFILE": str(self.home), "HOME": str(self.home)}
        if os.name == "nt":
            self.assertEqual(gt.gui_prefs_path(env), self.tmp / "lad" / "arodam" / "gui_prefs.json")
        else:
            self.assertEqual(gt.gui_prefs_path(env), self.home / ".arodam" / "gui_prefs.json")

    def test_header_icon_by_dpi(self):
        from arodam import gui, gui_theme as gt

        self.assertEqual([gt.header_icon_size(s) for s in (1.0, 1.25, 1.5, 2.0)], [32, 40, 48, 64])
        self.assertEqual(gt.pick_header_icon(gui.ASSETS_DIR, 1.25).name, "arodam_launcher_40.png")
        self.assertEqual(gt.pick_header_icon(gui.ASSETS_DIR, 1.5).name, "arodam_launcher_48.png")
        self.assertEqual(gt.pick_header_icon(gui.ASSETS_DIR, 1.5, prefix="arodam").name, "arodam_48.png")
        only32 = self.tmp / "a"
        only32.mkdir()
        (only32 / "arodam_32.png").write_bytes((gui.ASSETS_DIR / "arodam_32.png").read_bytes())
        self.assertEqual(gt.pick_header_icon(only32, 2.0).name, "arodam_32.png", "없는 크기는 32로 폴백")
        self.assertIsNone(gt.pick_header_icon(self.tmp / "none", 1.0))

    def test_apply_style_uses_clam_and_button_tiers(self):
        from arodam import gui_theme as gt

        class FakeStyle:
            def __init__(self):
                self.theme, self.conf, self.maps = None, {}, {}

            def theme_use(self, name):
                self.theme = name

            def configure(self, name, **kw):
                self.conf.setdefault(name, {}).update(kw)

            def map(self, name, **kw):
                self.maps.setdefault(name, {}).update(kw)

        st = FakeStyle()
        pal = gt.palette("dark")
        gt.apply_style(st, pal, "Malgun Gothic")
        self.assertEqual(st.theme, "clam", "vista는 색 지정을 무시하므로 clam")
        for nm in ("Primary.TButton", "Secondary.TButton", "Ghost.TButton"):
            self.assertIn(nm, st.conf)
            self.assertEqual(st.conf[nm]["focuscolor"], st.conf[nm]["background"], "포커스 점선 숨김")
            self.assertIn(("active", st.maps[nm]["background"][2][1]), st.maps[nm]["background"])
        self.assertEqual(st.conf["Primary.TButton"]["background"], pal["accent"])
        self.assertIn(("readonly", pal["input_bg"]), st.maps["TCombobox"]["selectbackground"], "읽기 전용 파란 반전 제거")
        self.assertEqual(st.conf["Vertical.TScrollbar"]["gripcount"], 0)
        self.assertIn(("selected", pal["accent"]), st.maps["TCheckbutton"]["indicatorbackground"])
        self.assertIn("Dim.TCheckbutton", st.conf)
        opts = dict(gt.combobox_list_options(pal))
        self.assertEqual(opts["*TCombobox*Listbox.background"], pal["input_bg"])
        self.assertEqual(gt.role_config("text", pal)["insertbackground"], pal["fg"])

    def test_dwm_titlebar_attr_fallback(self):
        from arodam import gui_theme as gt

        class Root:
            def update_idletasks(self):
                pass

            def winfo_id(self):
                return 7

        class U:
            def GetParent(self, h):
                return 70

        class Dwm:
            def __init__(self, ok_attr):
                self.ok_attr, self.calls = ok_attr, []

            def DwmSetWindowAttribute(self, hwnd, attr, ptr, size):
                self.calls.append((hwnd, attr, size))
                return 0 if attr == self.ok_attr else -2147024809

        d = Dwm(20)
        self.assertTrue(gt.apply_dwm_dark_titlebar(Root(), True, _dwmapi=d, _user32=U()))
        self.assertEqual(d.calls, [(70, 20, 4)])
        d = Dwm(19)
        self.assertTrue(gt.apply_dwm_dark_titlebar(Root(), False, _dwmapi=d, _user32=U()))
        self.assertEqual([c[1] for c in d.calls], [20, 19], "구버전 Windows 10은 19로 재시도")
        self.assertFalse(gt.apply_dwm_dark_titlebar(Root(), True, _dwmapi=Dwm(0), _user32=U()))



class TestGuiDetectClaudeDesktop(IsolatedTestCase):
    def test_detect_clients_includes_claude_desktop(self):
        from arodam import connect, gui

        env = dict(os.environ)
        env.pop("CLAUDE_DESKTOP_CONFIG_DIR", None)
        env["PATH"] = ""
        det = gui.detect_clients(env)
        self.assertEqual(set(det), {"claude", "claude-desktop", "antigravity", "codex"})
        self.assertFalse(det["claude-desktop"])
        self.assertFalse(det["antigravity"])
        connect.ClientEnv(env).claude_desktop_dir.mkdir(parents=True)
        self.assertTrue(gui.detect_clients(env)["claude-desktop"])
        # 일반 .gemini 폴더만 있으면 Antigravity로 오탐하지 않고, 앱·IDE 폴더가 있으면 감지한다
        (self.home / ".gemini").mkdir(parents=True)
        self.assertFalse(gui.detect_clients(env)["antigravity"])
        if os.name == "nt":
            (Path(os.environ["APPDATA"]) / "Antigravity").mkdir(parents=True)
            self.assertTrue(gui.detect_clients(env)["antigravity"])
        else:
            (self.home / ".gemini" / "antigravity").mkdir(parents=True)
            self.assertTrue(gui.detect_clients(env)["antigravity"])
        self.assertEqual(gui.AI_CLIENT_ORDER, ("claude", "claude-desktop", "antigravity", "codex"))

class TestGuiBuildUiSmoke(IsolatedTestCase):
    """숨김 Tk로 런처 화면 전체를 지어 본다(한/영 × 다크/라이트 × 로그 서랍)."""

    def test_build_ui_languages_themes_and_log_drawer(self):
        try:
            import tkinter as tk
            from tkinter import filedialog, messagebox, ttk

            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001 — 헤드리스·Tk 미내장
            self.skipTest(f"SKIP: Tk 사용 불가 ({type(exc).__name__})")
        from unittest import mock

        from arodam import gui, gui_theme as gt

        try:
            root.withdraw()
            with mock.patch.object(gt, "apply_dwm_dark_titlebar", lambda *a, **k: False):
                ui = gui._build_ui(root, tk, ttk, filedialog, messagebox, profile=None, config_path=None,
                                   cur_lang="ko", theme="dark")
                w = ui["widgets"]
                self.assertEqual(root.title(), f"아로담 런처 v{gui.__version__}")
                self.assertEqual(w["btn_init"].cget("text"), "이 폴더 사용")
                self.assertEqual(w["btn_doctor"].cget("text"), "상태 점검")
                self.assertEqual(w["btn_conv"].cget("text"), "문서 반영")
                self.assertEqual(w["btn_prune"].cget("text"), "임시 파일 정리")
                self.assertEqual(w["btn_atlas"].cget("text"), "아로담 성도 열기")
                self.assertEqual(str(w["btn_atlas"].cget("style")), "Primary.TButton")
                self.assertEqual(w["btn_theme"].cget("text"), "테마", "성도와 같은 버튼명")
                for cid, cb in w["chk_ai"].items():
                    self.assertRegex(cb.cget("text"), r"^[^✓–].* · (감지됨|미감지)$", "감지 여부는 글자로")
                # AI 클라이언트 4종은 2×2 격자(한 줄에 4개를 늘어놓아 창 폭이 벌어지지 않게)
                self.assertEqual(list(w["chk_ai"]), ["claude", "claude-desktop", "antigravity", "codex"])
                cells = {cid: (int(cb.grid_info()["row"]), int(cb.grid_info()["column"]), cb.grid_info()["sticky"])
                         for cid, cb in w["chk_ai"].items()}
                self.assertEqual(cells, {"claude": (0, 0, "w"), "claude-desktop": (0, 1, "w"),
                                         "antigravity": (1, 0, "w"), "codex": (1, 1, "w")})
                self.assertTrue(w["chk_ai"]["claude-desktop"].cget("text").startswith("Claude Desktop · "))
                # 격리 환경: Claude Desktop 미설치 → 흐린 스타일
                self.assertEqual(str(w["chk_ai"]["claude-desktop"].cget("style")), "Dim.TCheckbutton")
                # 기존 kb가 없는 격리 환경: 공존 체크박스는 화면에 없다
                self.assertEqual(w["chk_coexist"].winfo_manager(), "")
                self.assertIn("②", w["outer"].winfo_children()[2].winfo_children()[0].winfo_children()[0].cget("text"))
                # 로그 서랍: 기본 접힘 → 펼침 → 접힘
                self.assertEqual(w["f_log"].winfo_manager(), "")
                self.assertEqual(w["btn_log"].cget("text"), "로그 보기 ▸")
                ui["set_log_open"](True)
                self.assertEqual(w["f_log"].winfo_manager(), "pack")
                self.assertEqual(w["btn_log"].cget("text"), "로그 접기 ▾")
                ui["set_log_open"](False)
                self.assertEqual(w["f_log"].winfo_manager(), "")
                # 영어
                ui["state"]["lang"] = "en"
                ui["apply_lang"]()
                self.assertEqual(w["btn_init"].cget("text"), "Use Folder")
                self.assertEqual(w["btn_conv"].cget("text"), "Update Docs")
                self.assertEqual(w["btn_atlas"].cget("text"), "Open Atlas")
                self.assertEqual(w["btn_doctor"].cget("text"), "Check Status")
                ui["relabel_roots"]({"local_doc_roots": [{"doc_root": "@local/t", "path": "C:/t", "exists": True}]})
                self.assertTrue(w["lst_roots"].get(0).startswith("[Local] @local/t"))
                # 테마 전환: tk 위젯 색이 바뀌고 설정이 로컬에 저장된다
                self.assertEqual(w["outer"].cget("bg"), gt.PALETTES["dark"]["bg"])
                ui["set_theme"]("light")
                self.assertEqual(w["outer"].cget("bg"), gt.PALETTES["light"]["bg"])
                self.assertEqual(w["lst_roots"].cget("bg"), gt.PALETTES["light"]["input_bg"])
                self.assertEqual(w["btn_theme"].cget("text"), "Theme")
                for cb in w["chk_ai"].values():
                    self.assertRegex(cb.cget("text"), r" · (Detected|Not found)$")
                self.assertEqual(w["chk_ai"]["claude-desktop"].cget("text"), "Claude Desktop · Not found")
                self.assertEqual(gt.load_gui_prefs().get("theme"), "light")
                ui["set_theme"]("dark")
                # 체크박스 표시기: 요소는 1회만 등록되고 테마 왕복(다크→라이트→다크 ×2)에도 오류가 없다
                style = ttk.Style(root)
                self.assertIn(gt.CHECKBOX_ELEMENT, style.element_names())
                self.assertIn(gt.CHECKBOX_ELEMENT, str(style.layout("TCheckbutton")))
                for th in ("light", "dark", "light", "dark"):
                    ui["set_theme"](th)
                self.assertEqual(sorted(root._arodam_cb_imgs), ["off", "off_dis", "on", "on_dis"])
                self.assertEqual(w["lst_roots"].cget("bg"), gt.PALETTES["dark"]["input_bg"])
                self.assertEqual(w["lst_roots"].cget("activestyle"), "none")
                # 활성 프로필 없음 → 주황 상태 점
                self.assertEqual(w["lbl_dot"].cget("fg"), gt.PALETTES["dark"]["warn"])
                # 헤더 아이콘은 DPI에 맞는 1:1 원본
                self.assertEqual(ui["header_icon"].name,
                                 f"arodam_launcher_{gt.header_icon_size(ui['state']['scale'])}.png")
                ui["fit"]()
        finally:
            root.destroy()



class TestGuiCanonicalRoleToggle(IsolatedTestCase):
    """v0.9.3 런처 ① 카드: 기기 역할 표시 · writable_canonical 안전 토글(켜기는 확인 후에만 저장)."""

    def _profiles(self):
        return json.loads((self.arodam_home / "profiles.json").read_text(encoding="utf-8"))

    def test_device_role_mapping(self):
        from arodam import gui

        self.assertEqual(gui.device_role(True), "primary")
        self.assertEqual(gui.device_role(False), "secondary")
        self.assertEqual(gui.device_role(None), "secondary", "미지정은 보조 기기(안전 기본값)")

    def test_toggle_on_requires_confirm_and_off_is_immediate(self):
        from arodam import config, gui

        cloud = self.make_brain()
        self.write_profiles(cloud, name="main", writable_canonical=False, label="keep-me")
        self.write_profiles(cloud, name="other", active=False, writable_canonical=True)
        asked = []
        # 켜기 + 취소 → 아무것도 쓰지 않는다
        self.assertIsNone(gui.apply_canonical_toggle("main", True, lambda: asked.append(1) or False))
        self.assertEqual(asked, [1])
        self.assertIs(self._profiles()["profiles"]["main"]["writable_canonical"], False)
        # 켜기 + 승인 → true 저장(다른 키·다른 프로필·active_profile 보존)
        self.assertIs(gui.apply_canonical_toggle("main", True, lambda: True), True)
        data = self._profiles()
        self.assertIs(data["profiles"]["main"]["writable_canonical"], True)
        self.assertEqual(data["profiles"]["main"]["label"], "keep-me")
        self.assertIs(data["profiles"]["other"]["writable_canonical"], True)
        self.assertEqual(data["active_profile"], "main")
        self.assertIs(self.load_cfg().writable_canonical, True)
        # 끄기 → 확인 없이 바로 false
        self.assertIs(gui.apply_canonical_toggle("main", False, lambda: self.fail("끄기는 확인하지 않는다")), False)
        self.assertIs(self._profiles()["profiles"]["main"]["writable_canonical"], False)
        self.assertIs(self.load_cfg().writable_canonical, False)
        with self.assertRaises(config.ConfigError):
            gui.set_writable_canonical("missing", True)

    def test_launcher_card_shows_role_and_toggles(self):
        try:
            import tkinter as tk
            from tkinter import filedialog, ttk

            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001 — 헤드리스·Tk 미내장
            self.skipTest(f"SKIP: Tk 사용 불가 ({type(exc).__name__})")
        from unittest import mock

        from arodam import gui, gui_theme as gt

        cloud = self.make_brain()
        self.write_profiles(cloud, name="main", writable_canonical=False)
        answers = []
        mb = mock.Mock()
        mb.askyesno.side_effect = lambda *a, **k: answers.pop(0)
        try:
            root.withdraw()
            with mock.patch.object(gt, "apply_dwm_dark_titlebar", lambda *a, **k: False):
                ui = gui._build_ui(root, tk, ttk, filedialog, mb, profile=None, config_path=None,
                                   cur_lang="ko", theme="dark")
                w = ui["widgets"]
                # 초기 표시: 보조 기기 · 체크 해제 · 전환 가능
                self.assertEqual(w["lbl_role"].cget("text"), "역할: 기억 추가·검색 전용 (보조 기기)")
                self.assertEqual(w["chk_canon"].cget("text"), "이 PC에서 아로담 정돈 허용")
                self.assertEqual(str(w["chk_canon"].cget("state")), "normal")
                self.assertFalse(w["chk_canon"].instate(["selected"]))
                # 켜기 → 확인 대화상자에서 '아니요' → 그대로
                answers.append(False)
                w["chk_canon"].invoke()
                self.assertEqual(mb.askyesno.call_count, 1)
                self.assertIn("1대 PC", mb.askyesno.call_args[0][1])
                self.assertIs(self._profiles()["profiles"]["main"]["writable_canonical"], False)
                self.assertEqual(w["lbl_role"].cget("text"), "역할: 기억 추가·검색 전용 (보조 기기)")
                self.assertFalse(w["chk_canon"].instate(["selected"]))
                # 켜기 → '예' → 메인 기기
                answers.append(True)
                w["chk_canon"].invoke()
                self.assertIs(self._profiles()["profiles"]["main"]["writable_canonical"], True)
                self.assertEqual(w["lbl_role"].cget("text"), "역할: 아로담 정돈 가능 (메인 기기)")
                self.assertTrue(w["chk_canon"].instate(["selected"]))
                # 영어 라벨
                ui["state"]["lang"] = "en"
                ui["apply_lang"]()
                self.assertEqual(w["lbl_role"].cget("text"), "Role: Arodam Tidy enabled (Primary PC)")
                self.assertEqual(w["chk_canon"].cget("text"), "Allow Arodam Tidy on this PC")
                # 끄기 → 확인 없이 바로 보조 기기
                w["chk_canon"].invoke()
                self.assertEqual(mb.askyesno.call_count, 2)
                self.assertIs(self._profiles()["profiles"]["main"]["writable_canonical"], False)
                self.assertEqual(w["lbl_role"].cget("text"), "Role: Capture & search only (Secondary PC)")
        finally:
            root.destroy()

    def test_docs_and_start_here_explain_two_tier_writes(self):
        import importlib.util

        ko = (ROOT / "README.ko.md").read_text(encoding="utf-8")
        en = (ROOT / "README.md").read_text(encoding="utf-8")
        for token in ("2단계 쓰기 구조", "`KNOWLEDGE/_inbox/`", "`KNOWLEDGE/01_memory/`", "1대 PC 권장",
                      "역할: 아로담 정돈 가능 (메인 기기)", "이 PC에서 아로담 정돈 허용"):
            self.assertIn(token, ko)
        for token in ("two-tier writes", "One PC recommended", "Role: Arodam Tidy enabled (Primary PC)",
                      "Allow Arodam Tidy on this PC"):
            self.assertIn(token, en)
        spec = importlib.util.spec_from_file_location("_bw_canon", ROOT / "scripts" / "build_wheelhouse.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        txt = mod.render_start_here("0.0.0")
        for token in ("2단계 쓰기 구조", "KNOWLEDGE/_inbox/", "KNOWLEDGE/01_memory/", "1대 PC",
                      "[이 PC에서 아로담 정돈 허용]"):
            self.assertIn(token, txt)

    def test_launcher_card_without_brain_disables_toggle(self):
        try:
            import tkinter as tk
            from tkinter import filedialog, messagebox, ttk

            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"SKIP: Tk 사용 불가 ({type(exc).__name__})")
        from unittest import mock

        from arodam import gui, gui_theme as gt

        try:
            root.withdraw()
            with mock.patch.object(gt, "apply_dwm_dark_titlebar", lambda *a, **k: False):
                ui = gui._build_ui(root, tk, ttk, filedialog, messagebox, profile=None, config_path=None,
                                   cur_lang="ko", theme="light")
                w = ui["widgets"]
                self.assertEqual(w["lbl_role"].cget("text"), "역할: 지식 폴더를 연결하면 표시됩니다")
                self.assertEqual(str(w["chk_canon"].cget("state")), "disabled")
        finally:
            root.destroy()


class TestCaseStudyMeasuredSaving(unittest.TestCase):
    """CASE_STUDY 비용 표는 docs/benchmarks 원자료로 다시 계산한 값과 같고, 재현 스크립트는 문법상 유효하다."""

    DOCS = ("docs/CASE_STUDY.ko.md", "docs/CASE_STUDY.md")

    def test_cost_table_matches_raw_tokens(self):
        raw = json.loads((ROOT / "docs" / "benchmarks" / "cost-2026-12-30.json").read_text(encoding="utf-8"))
        price, usd = raw["price_usd_per_mtok"], {}
        for s in raw["sessions"] + raw["less_favourable_sessions"]:
            for n in ("1", "5", "10"):
                write, read, out = s["cumulative"][n]
                usd.setdefault((s["manual"], s["method"], n), []).append(
                    (write * price["cache_write_1h"] + read * price["cache_read"] + out * price["output"]) / 1e6)
        avg = {k: round(sum(v) / len(v), 3) for k, v in usd.items()}
        self.assertGreaterEqual(len(avg), 30)
        for rel in self.DOCS:
            text = (ROOT / rel).read_text(encoding="utf-8")
            for (manual, method, n), x in avg.items():
                cell = f"${x:.3f}"
                if method != "attach":
                    cell += f" ({100 * (x / avg[manual, 'attach', n] - 1):+.0f}%)".replace("-", "−")
                if method in ("attach", "file_search", "arodam", "arodam_read_every_time"):
                    self.assertIn(f"| {cell} |", text, f"{rel}: {manual}/{method}/{n}")
                elif n == "10" and method != "arodam_no_headings_read_every_time":
                    self.assertIn(cell, " ".join(text.split()), f"{rel}: 불리한 조건 {method}")
            for m in raw["manuals"].values():
                self.assertIn(f"{m['chars']:,}", text, rel)
                self.assertIn(f"{m['tokens']:,}", text, rel)

    def test_no_unconditional_saving_claims(self):
        for rel in ("README.md", "README.ko.md", "scripts/build_wheelhouse.py", *self.DOCS):
            self.assertNotRegex((ROOT / rel).read_text(encoding="utf-8"), r"98\.6\s*%|90\s*%\s*(?:\+|이상)", rel)

    def test_speed_numbers_and_repro_script(self):
        for rel, title in zip(self.DOCS, ("직접 재현해 보기", "Reproduce it yourself")):
            text = (ROOT / rel).read_text(encoding="utf-8")
            for w in ("4.41 ms", "158.8 ms", "160.5 ms", title):
                self.assertIn(w, text, f"{rel}: {w}")
            for tok in ("[ARODAM-ROUTE]", "arodam_manual", "arodam_read", "arodam-hook route", "arodam add-root"):
                self.assertIn(tok, text, f"{rel}: {tok}")
            blocks = re.findall(r"```python\n(.*?)```", text, re.S)
            self.assertEqual(len(blocks), 1, rel)
            src = "\n".join(ln[3:] if ln.startswith("   ") else ln for ln in blocks[0].splitlines())
            compile(src, rel, "exec")
            for mod in ("from arodam import config", "from arodam.manuals import ManualIndex",
                        "from arodam.plugins import plugin_for_config"):
                self.assertIn(mod, src)


class TestAtlasAppWindow(IsolatedTestCase):
    """격리된 전용 앱 창(--app): 브라우저 탐지·전용 프로필·명령·중복 실행 감지·창 닫힘 시 서버 종료."""

    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain("appbrain")
        self.write_profiles(self.cloud)
        self.cfg = self.load_cfg()

    def test_find_app_browser_prefers_edge_then_chrome_then_path(self):
        env = {"ProgramFiles": r"C:\PF", "ProgramFiles(x86)": r"C:\PF86", "LOCALAPPDATA": r"C:\LAD"}
        edge = str(Path(r"C:\PF86") / "Microsoft" / "Edge" / "Application" / "msedge.exe")
        chrome = str(Path(r"C:\LAD") / "Google" / "Chrome" / "Application" / "chrome.exe")
        no_which = lambda _n: None  # noqa: E731
        self.assertEqual(atlas.find_app_browser(_which=no_which, _exists=lambda p: p in (edge, chrome),
                                                _platform="win32", _env=env), edge)
        self.assertEqual(atlas.find_app_browser(_which=no_which, _exists=lambda p: p == chrome,
                                                _platform="win32", _env=env), chrome)
        self.assertEqual(atlas.find_app_browser(_which=lambda n: "/x/chrome" if n == "chrome" else None,
                                                _exists=lambda p: False, _platform="win32", _env=env), "/x/chrome")
        self.assertIsNone(atlas.find_app_browser(_which=no_which, _exists=lambda p: False, _platform="win32", _env=env))
        mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        self.assertEqual(atlas.find_app_browser(_which=no_which, _exists=lambda p: p == mac, _platform="darwin"), mac)
        self.assertEqual(atlas.find_app_browser(_which=lambda n: "/usr/bin/" + n if n == "chromium-browser" else None,
                                                _exists=lambda p: False, _platform="linux"), "/usr/bin/chromium-browser")

    def test_app_profile_dir_is_local_and_isolated(self):
        bid = atlas.cfg_brain_id(self.cfg)
        self.assertRegex(bid, r"^[0-9a-f]{12}$")
        d = atlas.app_profile_dir(bid)
        self.assertEqual(d, self.arodam_home / "atlas_app" / bid, "ARODAM_HOME 우선(테스트 격리)")
        self.assertNotIn(str(self.cloud).lower(), str(d).lower(), "클라우드 동기화 폴더 밖")
        self.assertEqual(atlas.app_profile_dir("").name, "default")
        self.assertEqual(atlas.app_profile_dir("../evil").name, "default", "경로 탈출 차단")
        env = {"LOCALAPPDATA": str(self.tmp / "lad"), "USERPROFILE": str(self.home), "HOME": str(self.home)}
        if os.name == "nt":
            self.assertEqual(atlas.app_profile_dir("abc", env), self.tmp / "lad" / "arodam" / "atlas_app" / "abc")
        else:
            self.assertEqual(atlas.app_profile_dir("abc", env), self.home / ".arodam" / "atlas_app" / "abc")

    def test_build_app_browser_cmd(self):
        prof = self.tmp / "prof"
        cmd = atlas.build_app_browser_cmd("msedge.exe", "http://127.0.0.1:18427/", prof)
        self.assertEqual(cmd[0], "msedge.exe")
        for tok in ("--app=http://127.0.0.1:18427/", f"--user-data-dir={prof}", "--no-first-run",
                    "--no-default-browser-check", "--disable-sync"):
            self.assertIn(tok, cmd)
        self.assertEqual(atlas.DEFAULT_APP_PORT, 18427)

    def _start_server(self):
        import threading

        srv = atlas.make_live_server(self.cfg, 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv, srv.server_address[1]

    def test_healthz_brain_id_and_probe(self):
        import urllib.request

        _srv, port = self._start_server()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/healthz", timeout=5) as r:
            data = json.loads(r.read().decode("utf-8"))
        bid = atlas.cfg_brain_id(self.cfg)
        self.assertEqual(data, {"ok": True, "version": __version__, "brain_id": bid, "no_body": False, "include_manuals": True})
        self.assertNotIn(str(self.cloud).replace("\\", "/").split("/")[-1], json.dumps(data), "경로 비노출")
        self.assertEqual(atlas.probe_existing_live(port, bid, timeout=2), f"http://127.0.0.1:{port}/")
        self.assertIsNone(atlas.probe_existing_live(port, "000000000000", timeout=2), "다른 브레인")
        self.assertIsNone(atlas.probe_existing_live(port, "", timeout=2))

    def _closed(self, port):
        import socket

        s = socket.socket()
        s.settimeout(1)
        try:
            return s.connect_ex(("127.0.0.1", port)) != 0
        finally:
            s.close()

    def test_cmd_atlas_app_stops_server_when_window_closes_under_pythonw(self):
        import sys
        import threading
        import urllib.request
        from unittest import mock

        seen = {}
        bid = atlas.cfg_brain_id(self.cfg)

        class FakeProc:
            pid = 424242

            def __init__(self, cmd, **kw):
                seen["cmd"], seen["kw"] = cmd, kw

            def wait(self):
                url = [c for c in seen["cmd"] if c.startswith("--app=")][0][len("--app="):]
                seen["port"] = int(url.rsplit(":", 1)[1].strip("/"))
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(url + "healthz", timeout=5) as r:  # 창이 떠 있는 동안 서버가 응답
                    seen["health"] = json.loads(r.read().decode("utf-8"))
                return 0  # 사용자가 X를 눌렀다

        args = cli.build_parser().parse_args(["atlas", "--live", "--app"])
        with mock.patch.object(atlas, "find_app_browser", lambda **k: "C:/fake/msedge.exe"), \
                mock.patch.object(atlas, "probe_existing_live", lambda *a, **k: None), \
                mock.patch.object(cli, "make_app_window_icon", lambda: None), \
                mock.patch("subprocess.Popen", FakeProc), \
                mock.patch("webbrowser.open", side_effect=AssertionError("폴백 금지")), \
                mock.patch.object(sys, "stderr", None), mock.patch.object(sys, "stdout", None):
            rc = cli.cmd_atlas(args)
        self.assertEqual(rc, 0)
        self.assertEqual(seen["health"]["brain_id"], bid)
        self.assertIn(f"--user-data-dir={atlas.app_profile_dir(bid)}", seen["cmd"])
        self.assertTrue(atlas.app_profile_dir(bid).is_dir())
        self.assertIs(seen["kw"]["stdout"], __import__("subprocess").DEVNULL)
        self.assertTrue(self._closed(seen["port"]), "창을 닫으면 라이브 서버도 종료")
        self.assertFalse(any(t.name == "arodam-atlas-live" and t.is_alive() for t in threading.enumerate()))

    def test_cmd_atlas_app_reuses_running_server(self):
        from unittest import mock

        _srv, port = self._start_server()
        launched, waited = [], []

        class FakeProc:
            pid = 424243

            def __init__(self, cmd, **kw):
                launched.append(cmd)

            def wait(self):
                waited.append(1)  # 런처가 중지할 수 있도록 창이 닫힐 때까지 함께 산다
                return 0

        args = cli.build_parser().parse_args(["atlas", "--live", "--app"])
        with mock.patch.object(atlas, "DEFAULT_APP_PORT", port), \
                mock.patch.object(atlas, "find_app_browser", lambda **k: "C:/fake/chrome.exe"), \
                mock.patch.object(atlas, "make_live_server", side_effect=AssertionError("새 서버 금지")), \
                mock.patch.object(cli, "make_app_window_icon", lambda: None), \
                mock.patch("subprocess.Popen", FakeProc):
            self.assertEqual(cli.cmd_atlas(args), 0)
        self.assertEqual((len(launched), len(waited)), (1, 1))
        self.assertIn(f"--app=http://127.0.0.1:{port}/", launched[0])

    def test_cmd_atlas_app_falls_back_to_default_browser(self):
        from unittest import mock

        opened = []

        def fake_serve(srv):
            opened.append(("served", srv.server_address[1]))
            srv.server_close()

        args = cli.build_parser().parse_args(["atlas", "--live", "--app", "--port", "0"])
        with mock.patch.object(atlas, "find_app_browser", lambda **k: None), \
                mock.patch.object(atlas, "probe_existing_live", lambda *a, **k: None), \
                mock.patch("webbrowser.open", lambda url: opened.append(url)), \
                mock.patch.object(cli, "_serve_until_interrupt", fake_serve):
            self.assertEqual(cli.cmd_atlas(args), 0)
        self.assertTrue(opened[0].startswith("http://127.0.0.1:"))
        self.assertEqual(opened[1][0], "served")

    def test_cmd_atlas_app_logs_unhandled_error(self):
        import sys
        from unittest import mock

        args = cli.build_parser().parse_args(["atlas", "--live", "--app"])
        with mock.patch.object(atlas, "probe_existing_live", lambda *a, **k: None), \
                mock.patch.object(atlas, "make_live_server", side_effect=RuntimeError("boom-app")), \
                mock.patch.object(sys, "stderr", None):
            with self.assertRaises(RuntimeError):
                cli.cmd_atlas(args)
        log = cli.atlas_error_log_path()
        self.assertEqual(log, self.arodam_home / "logs" / "atlas_error.log")
        self.assertIn("boom-app", log.read_text(encoding="utf-8"))

    def test_gui_resets_atlas_button_when_window_closed(self):
        try:
            import tkinter as tk
            from tkinter import filedialog, messagebox, ttk

            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"SKIP: Tk 사용 불가 ({type(exc).__name__})")
        from unittest import mock

        from arodam import gui, gui_theme as gt

        class Exited:
            def poll(self):
                return 0

        try:
            root.withdraw()
            with mock.patch.object(gt, "apply_dwm_dark_titlebar", lambda *a, **k: False):
                ui = gui._build_ui(root, tk, ttk, filedialog, messagebox, profile=None, config_path=None,
                                   cur_lang="ko", theme="dark")
                ui["atlas_proc"]["p"] = Exited()
                ui["poll_once"]()
                self.assertIsNone(ui["atlas_proc"]["p"])
                self.assertEqual(ui["widgets"]["btn_atlas"].cget("text"), "아로담 성도 열기")
        finally:
            root.destroy()
        src = (Path(gui.__file__)).read_text(encoding="utf-8")
        self.assertIn('["atlas", "--live", "--app"]', src)



def _png_pixels(data):
    """테스트용 최소 PNG 디코더(8비트 RGBA · 필터 0 전용)."""
    import struct
    import zlib

    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w = 8, b"", 0
    while pos < len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        tag, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + ln]
        if tag == b"IHDR":
            w, h = struct.unpack(">II", body[:8])
        elif tag == b"IDAT":
            idat += body
        pos += 12 + ln
    raw = zlib.decompress(idat)
    stride = 1 + w * 4
    return w, [[tuple(raw[y * stride + 1 + x * 4:y * stride + 5 + x * 4]) for x in range(w)] for y in range(w)]


def _ico_px(path, size, x, y):
    import struct

    b = Path(path).read_bytes()
    n = struct.unpack("<HHH", b[:6])[2]
    for i in range(n):
        w, _h, _c, _r, _p, _bpp, ln, off = struct.unpack("<BBBBHHII", b[6 + 16 * i:22 + 16 * i])
        if (w or 256) == size:
            d = b[off:off + ln]
            row = size * 4
            o = 40 + (size - 1 - y) * row + x * 4
            bb, g, r, a = d[o:o + 4]
            return r, g, bb, a
    raise AssertionError(size)


class TestUx5Polish(IsolatedTestCase):
    """시각·UX 5건: 헤더 높이 변수 · 다크 기본/테마 · 둥근 ✓ 체크박스 · 성도 창 아이콘 · 런처 전용 아이콘."""

    def test_atlas_chrome_insets_css_js(self):
        css = atlas.load_assets()[1]
        js = atlas.load_assets()[0]
        for sel in ("#legend{", "#panel{"):
            rule = css[css.index(sel):css.index("}", css.index(sel))]
            self.assertIn("top:calc(var(--hdr-h, 64px) + 8px)", rule, sel)
            self.assertIn("bottom:calc(var(--ftr-h, 40px) + 8px)", rule, sel)
        self.assertIn("#toast{position:fixed;left:50%;bottom:calc(var(--ftr-h, 40px) + 8px)", css)
        self.assertIn("max-height:calc(100vh - var(--hdr-h, 64px) - var(--ftr-h, 40px) - 24px)", css)
        self.assertIn("@media (max-width:1500px){header .sub{display:none}}", css)
        self.assertIn("header button{padding:4px 8px}", css)
        self.assertNotIn("top:64px;bottom:44px", css)
        for tok in ("function syncChromeInsets()", "--hdr-h", "--ftr-h", "getBoundingClientRect().height",
                    "Math.ceil(", "new window.ResizeObserver(", "watchChromeInsets();"):
            self.assertIn(tok, js)

    def test_render_checkbox_png(self):
        from arodam import gui_theme as gt

        pal = gt.palette("dark")
        self.assertEqual([gt.checkbox_size(s) for s in (1.0, 1.25, 1.5, 2.0, 0.5)], [16, 20, 24, 24, 16])
        for size in (16, 20, 24):
            w, on = _png_pixels(gt.render_checkbox_png(size, checked=True, disabled=False, palette=pal))
            self.assertEqual(w, size)
            self.assertLess(on[0][0][3], 40, "둥근 모서리는 (거의) 투명")
            mx, my = int(0.43 * size), int(0.70 * size)
            r, g, b, a = on[my][mx]
            self.assertGreater(min(r, g, b), 200, f"✓ 꼭짓점은 흰색 {size}")
            self.assertEqual(on[int(0.22 * size)][int(0.22 * size)][:3], gt._hex_rgb(pal["accent"]), "체크됨 = accent 채움")
            _w, off = _png_pixels(gt.render_checkbox_png(size, checked=False, disabled=False, palette=pal))
            self.assertEqual(off[size // 2][size // 2][:3], gt._hex_rgb(pal["input_bg"]), "미체크 = input_bg 채움")
            self.assertEqual(off[size // 2][0][:3], gt._hex_rgb(pal.get("muted", pal["border"])), "미체크 = muted 1px")
            self.assertEqual(off[size // 2][0][3], 255, "테두리 픽셀은 불투명(1px이 두 픽셀로 번지지 않음)")
            _w, dis = _png_pixels(gt.render_checkbox_png(size, checked=True, disabled=True, palette=pal))
            self.assertLessEqual(dis[size // 2][size // 2][3], 128, "disabled = 알파 50%")

    def test_launcher_icon_is_emerald_and_brand_stays_gold(self):
        from arodam import gui

        assets = gui.ASSETS_DIR
        self.assertEqual(gui.ICON_ICO.name, "arodam_launcher.ico")
        data = gui.ICON_ICO.read_bytes()
        import struct

        self.assertEqual(struct.unpack("<HHH", data[:6]), (0, 1, 9), "런처 ico도 9프레임")
        gold = _ico_px(assets / "arodam.ico", 64, 32, 22)
        emerald = _ico_px(assets / "arodam_launcher.ico", 64, 32, 22)
        self.assertTrue(gold[0] > 200 and gold[1] > 200 and gold[2] < 190, f"대표 = 황금 길잡이별 {gold}")
        self.assertTrue(emerald[1] > emerald[0] + 80 and emerald[1] > 150, f"런처 = 에메랄드 {emerald}")
        for n in (16, 32, 40, 48, 64):
            self.assertTrue((assets / f"arodam_launcher_{n}.png").is_file())
            self.assertTrue((assets / f"arodam_{n}.png").is_file())
        self.assertEqual(atlas.BRAND_ICO_PATH.name, "arodam.ico", "성도·favicon·작업표시줄은 대표 황금")

    def test_live_favicon_route(self):
        import threading
        import urllib.request

        cloud = self.make_brain("fav")
        self.write_profiles(cloud)
        srv = atlas.make_live_server(self.load_cfg(), 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.assertIn("/favicon.ico", atlas.LIVE_ROUTES)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{srv.server_address[1]}/favicon.ico", timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers.get("Content-Type"), "image/x-icon")
            self.assertEqual(r.headers.get("Cache-Control"), "no-store")
            self.assertEqual(r.read(), atlas.BRAND_ICO_PATH.read_bytes())


class _FakeWin32:
    """AppWindowIcon용 가짜 user32/kernel32(실제 창은 건드리지 않는다)."""

    def __init__(self, windows, dpi=120):
        # windows: {hwnd: (pid, class, title, visible, owner)}
        self.windows = dict(windows)
        self.dpi = dpi
        self.big = {}
        self.sent = []
        self.loaded = []
        self.destroyed = []
        self.metric_dpi = []
        self.images = {}
        self.hung = set()

    # user32
    def EnumWindows(self, cb, lp):
        for h in list(self.windows):
            cb(h, lp)
        return 1

    def GetWindowThreadProcessId(self, h, ptr):
        ptr.contents.value = self.windows[h][0]
        return 1

    def GetClassNameW(self, h, buf, n):
        buf.value = self.windows[h][1]
        return len(buf.value)

    def GetWindowTextW(self, h, buf, n):
        buf.value = self.windows[h][2]
        return len(buf.value)

    def IsWindowVisible(self, h):
        return self.windows.get(h, (0, "", "", False))[3]

    def IsWindow(self, h):
        return h in self.windows

    def GetWindow(self, h, cmd):
        assert cmd == 4
        return self.windows[h][4]

    def GetDpiForWindow(self, h):
        return self.dpi

    def GetSystemMetricsForDpi(self, idx, dpi):
        self.metric_dpi.append((idx, dpi))
        return {11: 32, 12: 32, 49: 16, 50: 16}[idx] * dpi // 96

    def GetSystemMetrics(self, idx):
        return {11: 32, 12: 32, 49: 16, 50: 16}[idx]

    def LoadImageW(self, hinst, path, typ, cx, cy, flags):
        self.loaded.append((Path(path).name, typ, cx, cy, flags))
        return 0x5000 + cx

    def DestroyIcon(self, h):
        self.destroyed.append(h)
        return 1

    def SendMessageTimeoutW(self, h, msg, wp, lp, flags, timeout, res):
        self.sent.append((h, msg, wp, lp, flags, timeout))
        if h in self.hung or h not in self.windows:
            return 0
        if msg == 0x007F:
            res.contents.value = self.big.get(h, 0)
        elif msg == 0x0080 and wp == 1:
            self.big[h] = lp
        return 1

    # kernel32
    def OpenProcess(self, access, inherit, pid):
        assert access == 0x1000
        return 70000 + pid

    def QueryFullProcessImageNameW(self, h, flags, buf, size_ptr):
        buf.value = self.images.get(h - 70000, r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        return 1

    def CloseHandle(self, h):
        return 1


@unittest.skipUnless(os.name == "nt", "Windows Win32 WM_SETICON API")
class TestAtlasAppWindowIcon(IsolatedTestCase):
    """--app 창 작업표시줄 아이콘: 교차 프로세스 WM_SETICON(SendMessageTimeoutW · 창 DPI · DestroyIcon)."""

    def _binder(self, fake):
        return cli.AppWindowIcon(atlas.BRAND_ICO_PATH, fake, fake)

    def test_find_windows_by_pid_and_strict_title(self):
        fake = _FakeWin32({
            101: (500, "Chrome_WidgetWin_1", "아로담 성도 (Arodam Atlas)", True, None),
            102: (500, "Chrome_WidgetWin_1", "", False, None),           # 숨은 창
            103: (500, "Chrome_WidgetWin_1", "tip", True, 101),          # 소유자 있는 팝업
            104: (500, "Intermediate D3D Window", "", True, None),       # 다른 클래스
            201: (900, "Chrome_WidgetWin_1", "Arodam Atlas", True, None),
            202: (901, "Chrome_WidgetWin_1", "아로담 성도 (Arodam Atlas) - 개인 - Microsoft\u200b Edge", True, None),
            203: (902, "Chrome_WidgetWin_1", "Arodam Atlas", True, None),
        })
        fake.images[902] = r"C:\Tools\notabrowser.exe"
        b = self._binder(fake)
        self.assertEqual(b.windows_by_pid(500), [101])
        self.assertEqual(sorted(b.windows_by_title()), [101, 201],
                         "일반 Edge 탭 창(접미사)·브라우저가 아닌 프로세스는 제외")

    def test_ensure_uses_window_dpi_timeout_and_reapplies_only_when_overwritten(self):
        fake = _FakeWin32({101: (500, "Chrome_WidgetWin_1", "Arodam Atlas", True, None)}, dpi=120)
        b = self._binder(fake)
        self.assertTrue(b.ensure(101))
        # 125%(DPI 120): 큰 40px · 작은 20px — DPI 비인식 GetSystemMetrics(32/16)가 아니라 창 DPI 기준
        self.assertEqual(fake.loaded, [("arodam.ico", 1, 40, 40, 0x10), ("arodam.ico", 1, 20, 20, 0x10)])
        self.assertIn((11, 120), fake.metric_dpi)
        self.assertTrue(all(s[4] == 0x0003 and s[5] == 500 for s in fake.sent), "SMTO_BLOCK|ABORTIFHUNG · 500ms")
        sets = [s for s in fake.sent if s[1] == 0x0080]
        self.assertEqual([(s[2], s[3]) for s in sets], [(1, 0x5000 + 40), (0, 0x5000 + 20)])
        fake.sent.clear()
        self.assertTrue(b.ensure(101))
        self.assertEqual([s[1] for s in fake.sent], [0x007F], "이미 우리 아이콘이면 다시 걸지 않는다")
        fake.big[101] = 0x9999  # Chromium이 파비콘으로 덮어씀
        fake.sent.clear()
        b.ensure(101)
        self.assertEqual([s[1] for s in fake.sent], [0x007F, 0x0080, 0x0080])
        fake.hung.add(101)
        fake.sent.clear()
        self.assertFalse(b.ensure(101), "응답 없음(시간 초과)이면 이번 주기는 건너뜀")
        self.assertEqual(len(fake.sent), 1)
        self.assertEqual(len(fake.loaded), 2, "HICON은 한 번만 만든다")
        b.close()
        self.assertEqual(sorted(fake.destroyed), [0x5000 + 20, 0x5000 + 40])
        b.close()
        self.assertEqual(len(fake.destroyed), 2)

    def test_no_dpi_api_falls_back_to_system_metrics(self):
        class OldWin(_FakeWin32):
            """Windows 10 1607 이전: DPI API가 없다(hasattr가 False가 되도록 속성 조회 자체를 막는다)."""

            def __getattribute__(self, name):
                if name in ("GetDpiForWindow", "GetSystemMetricsForDpi"):
                    raise AttributeError(name)
                return object.__getattribute__(self, name)

        old = OldWin({101: (500, "Chrome_WidgetWin_1", "Arodam Atlas", True, None)})
        b = self._binder(old)
        self.assertTrue(b.ensure(101))
        self.assertEqual([x[2] for x in old.loaded], [32, 16])

    def test_watch_and_handoff_wait(self):
        import threading

        fake = _FakeWin32({101: (500, "Chrome_WidgetWin_1", "Arodam Atlas", True, None),
                           201: (900, "Chrome_WidgetWin_1", "아로담 성도 (Arodam Atlas)", True, None)})
        b = self._binder(fake)
        now = [0.0]

        class Stop:
            def __init__(self):
                self.waits = []

            def is_set(self):
                return len(self.waits) >= 3

            def wait(self, t):
                self.waits.append(t)
                now[0] += t

        state = {}
        stop = Stop()
        cli._watch_app_icon(b, 500, state, stop, lambda: now[0])
        self.assertTrue(state["seen"])
        self.assertEqual(fake.big.get(101), 0x5000 + 32 * 120 // 96)
        self.assertNotIn(201, fake.big, "pid로 찾으면 제목 보조 매칭은 쓰지 않는다")
        self.assertEqual(stop.waits, [0.5, 0.5, 0.5], "초기 10초는 0.5초 간격")
        # 핸드오프: pid 창이 없으면 제목 정확 일치 창을 대신 관리
        state2, stop2 = {"handoff": True}, Stop()
        cli._watch_app_icon(b, 777, state2, stop2, lambda: now[0])
        self.assertEqual(fake.big.get(201), 0x5000 + 32 * 120 // 96)
        # 2초 간격 전환(10초 경과 뒤)
        t = [100.0]
        stop3 = Stop()

        def clock():
            return t[0]

        orig_wait = stop3.wait

        def wait(x):
            orig_wait(x)
            t[0] += 11.0

        stop3.wait = wait
        cli._watch_app_icon(b, 500, {}, stop3, clock)
        self.assertEqual(stop3.waits, [0.5, 2.0, 2.0])
        # 핸드오프 창이 닫힐 때까지 서버 유지
        sleeps = []

        def sleep(x):
            sleeps.append(x)
            if len(sleeps) == 2:  # 제목이 정확히 같은 창 둘(101·201)이 모두 닫힐 때까지 서버 유지
                fake.windows.pop(201)
                fake.windows.pop(101)

        cli._wait_handoff_window(b, sleep, lambda: 0.0)
        self.assertNotIn(201, fake.windows)
        self.assertEqual(sleeps, [1.0, 1.0])
        # 창을 끝내 못 찾으면 제한 시간 뒤 반환
        fake.windows.clear()
        tt = [0.0]

        def sleep2(x):
            tt[0] += x

        cli._wait_handoff_window(b, sleep2, lambda: tt[0], find_timeout=2.0)
        self.assertGreaterEqual(tt[0], 2.0)
        self.assertIsInstance(threading.Event(), object)

    def test_cmd_atlas_app_handoff_keeps_server_until_window_closes(self):
        import sys
        from unittest import mock

        cloud = self.make_brain("hand")
        self.write_profiles(cloud)
        fake = _FakeWin32({201: (900, "Chrome_WidgetWin_1", "Arodam Atlas", True, None)})
        binder = cli.AppWindowIcon(atlas.BRAND_ICO_PATH, fake, fake)
        events = []

        class QuickProc:
            pid = 555

            def __init__(self, cmd, **kw):
                pass

            def wait(self):
                return 0  # 즉시 종료 = 기존 브라우저로 핸드오프

        def fake_wait(b, sleep, clock, find_timeout=10.0):
            events.append("handoff-wait")
            self.assertIs(b, binder)

        args = cli.build_parser().parse_args(["atlas", "--live", "--app"])
        with mock.patch.object(atlas, "find_app_browser", lambda **k: "C:/fake/msedge.exe"), \
                mock.patch.object(atlas, "probe_existing_live", lambda *a, **k: None), \
                mock.patch.object(cli, "make_app_window_icon", lambda: binder), \
                mock.patch.object(cli, "_wait_handoff_window", fake_wait), \
                mock.patch("subprocess.Popen", QuickProc), \
                mock.patch.object(sys, "stderr", None):
            self.assertEqual(cli.cmd_atlas(args), 0)
        self.assertEqual(events, ["handoff-wait"])
        self.assertIsNone(binder.h_big, "종료 시 DestroyIcon 정리")


if __name__ == "__main__":
    unittest.main()
