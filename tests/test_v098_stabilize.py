"""v0.9.8 안정화 회귀·재현 시험 (W1~W6).

- W1: (1) 충돌 사본 오탐 제거(형제 원본·폴더·_inbox ULID 구분), 단일 문서 인코딩/쓰기 오류 격리,
      미지원 문서 8종 카운트, GUI convert rc=1 → reindex 계속(rc=2 중단)
- W2: 드라이브 미연결(스트리밍 G: 지연) 시 로컬 매니페스트 캐시·색인/변환본 보존·자동 복구,
      빈 기존 폴더/remove-root 정상 삭제, os.walk 읽기 오류 시 삭제 생략, doctor 읽기 전용 유지
- W3: pypdf 누락 안내(pypdf>=7.0,<8 · python.exe), build_wheelhouse 구 pypdf 정리, -WithPdf/-NoPdf 충돌 거부
- W4: 한국어 Windows cp949 파이프 _out/_err 출력 증발 방지(텍스트 replace · JSON ensure_ascii=True 무손실)
- W5: 런처 스크롤 영역 + fit() 작업영역 높이 상한 + outer 위젯 계약·테마 동기화 유지
- W6: Windows 업그레이드(2회 설치 + 0.9.7 손상 복구) 시 arodam-install.json 승계 및 제거 후 PATH 0건 E2E
"""

from __future__ import annotations

import builtins
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Dict, List, Optional
from unittest import mock

from _support import ROOT, SRC, IsolatedTestCase
from arodam import _paths, cli, config, converter, doctor, gui, manuals, server, store


def _make_docx(path: Path, text: str = "본문 테스트") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    ).encode("utf-8")
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml)
    return path


class TestW2OfflineDriveProtection(IsolatedTestCase):
    def test_offline_cloud_preserves_notes_manuals_converted_and_recovers(self):
        cloud = self.make_brain(
            "brain_w2",
            doc_roots=("docs",),
            tool_prefix="custom_",
        )
        local_dir = self.tmp / "local_proj"
        local_dir.mkdir(parents=True)
        (local_dir / "local_guide.md").write_text("# 로컬 가이드\n\n로컬 본문 내용입니다.\n", encoding="utf-8")
        (cloud / "KNOWLEDGE" / "01_memory" / "mem_alpha.md").write_text(
            self.note("mem_alpha", "알파 기억 내용입니다."), encoding="utf-8"
        )
        (cloud / "docs" / "cloud_manual.md").write_text("# 클라우드 매뉴얼\n\n표준 가이드 본문입니다.\n", encoding="utf-8")
        _make_docx(cloud / "docs" / "spec.docx", "설계 시방서 본문입니다.")
        self.write_profiles(
            cloud,
            name="main",
            writable_canonical=True,
            local_doc_roots=[{"alias": "proj", "path": str(local_dir)}],
        )

        cfg = self.load_cfg("main")
        # 매니페스트 캐시 저장을 포함해 초기 변환·색인
        conv_res = converter.convert_roots(cfg)
        self.assertEqual(conv_res["converted"], 1)
        st = store.KnowledgeStore.from_config(cfg)
        self.addCleanup(st.close)
        r_kb = st.reindex()
        self.assertEqual(r_kb["total"], 1)
        mi = manuals.ManualIndex.from_config(cfg)
        self.addCleanup(mi.close)
        r_m = mi.reindex()
        self.assertEqual(r_m["total"], 3)  # cloud_manual.md + @local/proj/local_guide.md + @converted/spec

        # 로컬 매니페스트 캐시가 기록되도록 cli.cmd_reindex 또는 config 캐시 호출을 거친 상태 확인
        if hasattr(config, "save_manifest_cache"):
            config.save_manifest_cache(cfg)

        # 드라이브 미연결 시뮬레이션: 클라우드 폴더 이름 변경
        cloud_hidden = self.tmp / "cloud" / "brain_w2_OFFLINE"
        cloud.rename(cloud_hidden)
        try:
            cfg2 = self.load_cfg("main")
            self.assertFalse(getattr(cfg2, "cloud_root_available", True))
            self.assertEqual(cfg2.tool_prefix, "custom_")
            self.assertEqual(cfg2.doc_roots, ("docs",))

            st2 = store.KnowledgeStore.from_config(cfg2)
            self.addCleanup(st2.close)
            # ensure_fresh / reindex / reindex(full=True) 모두 기존 KB 보존
            for r in (st2.ensure_fresh(ttl_sec=0), st2.reindex(), st2.reindex(full=True)):
                self.assertIsInstance(r, dict)
                self.assertTrue(r.get("skipped_unavailable"))
                for k in ("added", "updated", "removed", "errors"):
                    self.assertIn(k, r)
            self.assertEqual(st2.stats()["docs"], 1)

            # 로컬 폴더에 새 문서 추가 → 클라우드 행은 보존하면서 로컬 문서만 증분 반영
            (local_dir / "local_added.md").write_text("# 로컬 추가\n\n새 로컬 문서입니다.\n", encoding="utf-8")
            mi2 = manuals.ManualIndex.from_config(cfg2)
            self.addCleanup(mi2.close)
            r_inc = mi2.reindex()
            self.assertEqual(r_inc["removed"], 0)
            self.assertEqual(r_inc["added"], 1)
            self.assertEqual(mi2.stats()["docs"], 4)
            # --full은 누락 루트가 있으면 거부하고 기존 색인 보존
            r_full = mi2.reindex(full=True)
            self.assertTrue(r_full.get("skipped_unavailable_roots"))
            self.assertEqual(mi2.stats()["docs"], 4)
            # ensure_fresh 재호출 시 보존 행 때문에 매번 불필요한 재색인하지 않음
            self.assertIsNone(mi2.ensure_fresh(ttl_sec=0))

            # convert_roots / prune_local_cache도 미연결 클라우드 원본의 변환본을 지우지 않음
            conv_off = converter.convert_roots(cfg2)
            self.assertEqual(conv_off["pruned"], 0)
            pr_off = converter.prune_local_cache(cfg2)
            self.assertEqual(pr_off["pruned"], 0)
            self.assertEqual(len(list(cfg2.converted_dir.glob("*.md"))), 1)

            # doctor converted_orphans는 미연결 클라우드 변환본을 고아로 오판하지 않음
            rep = doctor.run_doctor(cfg2)
            chk = next(c for c in rep["checks"] if c["name"] == "converted_orphans")
            self.assertEqual(chk["detail"].get("orphans", []), [])

            # MCP 서버: 오프라인 시작 시 캐시된 custom_ prefix 유지 + 검색 결과에 경고 표시
            ctx = server.ToolContext(cfg2)
            self.addCleanup(ctx.close)
            sess = server.SessionState()
            reg = server.build_registry(ctx, sess)
            self.assertIn("custom_search", reg)
            self.assertIn("custom_manual", reg)
            out_s = reg["custom_search"]["handler"]({"query": "알파 기억"})
            self.assertIn("mem_alpha", out_s)
            self.assertTrue("연결" in out_s or "offline" in out_s.lower() or "unavailable" in out_s.lower(), out_s)
            out_m = reg["custom_manual"]["handler"]({"query": "표준 가이드"})
            self.assertIn("cloud_manual.md", out_m)
            self.assertTrue("연결" in out_m or "offline" in out_m.lower() or "unavailable" in out_m.lower(), out_m)

            # 드라이브 복구: 서버 재시작 없이 다음 ensure_fresh에서 자동 정상화
            cloud_hidden.rename(cloud)
            (cloud / "KNOWLEDGE" / "01_memory" / "mem_beta.md").write_text(
                self.note("mem_beta", "베타 복구 기억입니다."), encoding="utf-8"
            )
            (cloud / "docs" / "cloud_new.md").write_text("# 복구 문서\n\n복구 후 추가된 문서입니다.\n", encoding="utf-8")
            ctx.store._last_fresh_mono = 0.0
            ctx.manuals._last_fresh_mono = 0.0
            out_s2 = reg["custom_search"]["handler"]({"query": "베타 복구"})
            self.assertIn("mem_beta", out_s2)
            out_m2 = reg["custom_manual"]["handler"]({"query": "복구 후 추가된"})
            self.assertIn("cloud_new.md", out_m2)
        finally:
            if cloud_hidden.exists() and not cloud.exists():
                cloud_hidden.rename(cloud)

    def test_empty_existing_folder_and_remove_root_still_delete_rows(self):
        cloud = self.make_brain("brain_empty", doc_roots=("docs",))
        local_dir = self.tmp / "local_rm"
        local_dir.mkdir(parents=True)
        note_p = cloud / "KNOWLEDGE" / "01_memory" / "gone.md"
        note_p.write_text(self.note("gone", "사라질 노트"), encoding="utf-8")
        doc_p = cloud / "docs" / "gone_doc.md"
        doc_p.write_text("# 사라질 문서\n\n본문\n", encoding="utf-8")
        docx_p = _make_docx(cloud / "docs" / "gone_word.docx", "사라질 워드")
        (local_dir / "loc.md").write_text("# 로컬 문서\n\n로컬 내용\n", encoding="utf-8")
        self.write_profiles(
            cloud,
            name="main",
            local_doc_roots=[{"alias": "rmtest", "path": str(local_dir)}],
        )
        cfg = self.load_cfg("main")
        converter.convert_roots(cfg)
        st = store.KnowledgeStore.from_config(cfg)
        self.addCleanup(st.close)
        mi = manuals.ManualIndex.from_config(cfg)
        self.addCleanup(mi.close)
        st.reindex()
        mi.reindex()
        self.assertEqual(st.stats()["docs"], 1)
        self.assertEqual(mi.stats()["docs"], 3)

        # 실제 폴더는 존재하지만 파일을 모두 지움 → 정상 삭제(과잉 보호 금지)
        note_p.unlink()
        doc_p.unlink()
        docx_p.unlink()
        self.assertEqual(st.reindex()["removed"], 1)
        self.assertEqual(st.stats()["docs"], 0)
        self.assertEqual(converter.prune_local_cache(cfg)["pruned"], 1)
        r_m = mi.reindex()
        self.assertEqual(r_m["removed"], 2)  # gone_doc.md + @converted/gone_word
        self.assertEqual(mi.stats()["docs"], 1)

        # 등록 해제(remove-root) 시 해당 로컬 루트 행도 정상 삭제
        self.write_profiles(cloud, name="main", local_doc_roots=[])
        cfg2 = self.load_cfg("main")
        mi2 = manuals.ManualIndex.from_config(cfg2)
        self.addCleanup(mi2.close)
        self.assertEqual(mi2.reindex()["removed"], 1)
        self.assertEqual(mi2.stats()["docs"], 0)

    def test_os_walk_read_error_skips_deletions(self):
        cloud = self.make_brain("brain_walkerr", doc_roots=("docs",))
        (cloud / "KNOWLEDGE" / "01_memory" / "keep.md").write_text(self.note("keep", "보존 노트"), encoding="utf-8")
        (cloud / "docs" / "keep.md").write_text("# 보존 문서\n\n보존 본문\n", encoding="utf-8")
        self.write_profiles(cloud, name="main")
        cfg = self.load_cfg("main")
        st = store.KnowledgeStore.from_config(cfg)
        self.addCleanup(st.close)
        mi = manuals.ManualIndex.from_config(cfg)
        self.addCleanup(mi.close)
        st.reindex()
        mi.reindex()

        def failing_walk(top, *args, onerror=None, **kwargs):
            if onerror is not None:
                onerror(OSError("simulated I/O error"))
            return iter(())

        with mock.patch("os.walk", side_effect=failing_walk):
            r_kb = st.reindex()
            r_m = mi.reindex()
        self.assertEqual(r_kb["removed"], 0)
        self.assertEqual(st.stats()["docs"], 1)
        self.assertEqual(r_m["removed"], 0)
        self.assertEqual(mi.stats()["docs"], 1)

    def test_doctor_never_writes_manifest_cache(self):
        cloud = self.make_brain("brain_doc_ro", doc_roots=("docs",))
        self.write_profiles(cloud, name="main")
        cfg = self.load_cfg("main")
        cache_dir = Path(cfg.cache_dir)
        before = sorted(p.name for p in cache_dir.rglob("*")) if cache_dir.exists() else []
        doctor.run_doctor(cfg)
        after = sorted(p.name for p in cache_dir.rglob("*")) if cache_dir.exists() else []
        self.assertEqual(before, after, "doctor는 캐시 폴더에 어떤 파일도 만들지 않아야 합니다")

    def test_missing_doc_root_does_not_trigger_false_outdated_warning(self):
        cloud = self.make_brain("brain_unavail_rev", doc_roots=("docs",))
        # 두 번째 doc_root는 다른 PC에만 있는 폴더(현재 PC에 없음)
        mp = cloud / "arodam.manifest.json"
        mdata = json.loads(mp.read_text(encoding="utf-8"))
        mdata["doc_roots"] = ["docs", "only_on_other_pc"]
        mp.write_text(json.dumps(mdata, ensure_ascii=False), encoding="utf-8")
        (cloud / "docs" / "a.md").write_text("# 기준\n\n본문 내용입니다.\n", encoding="utf-8")
        self.write_profiles(cloud, name="main")
        cfg = self.load_cfg("main")
        mi = manuals.ManualIndex.from_config(cfg)
        self.addCleanup(mi.close)
        mi.reindex()
        self.assertFalse(mi.outdated(), "일부 미존재 doc_root가 있어도 방금 만든 색인을 옛 색인으로 오판하면 안 됩니다")
        chk = doctor.check_manual_index_rev(cfg)
        self.assertEqual(chk["status"], "ok", chk)

    def test_unreadable_subfolder_only_protects_that_subfolder(self):
        cloud = self.make_brain("brain_sub_perm", doc_roots=("docs",))
        (cloud / "docs" / "pub").mkdir(parents=True)
        (cloud / "docs" / "priv").mkdir(parents=True)
        pub_old = cloud / "docs" / "pub" / "old.md"
        pub_old.write_text("# 공개 구문서\n\n내용\n", encoding="utf-8")
        (cloud / "docs" / "priv" / "keep.md").write_text("# 비공개 보존\n\n내용\n", encoding="utf-8")
        (cloud / "KNOWLEDGE" / "01_memory" / "pub").mkdir(parents=True)
        (cloud / "KNOWLEDGE" / "01_memory" / "priv").mkdir(parents=True)
        mem_old = cloud / "KNOWLEDGE" / "01_memory" / "pub" / "m_old.md"
        mem_old.write_text(self.note("m_old", "공개 노트"), encoding="utf-8")
        (cloud / "KNOWLEDGE" / "01_memory" / "priv" / "m_keep.md").write_text(self.note("m_keep", "비공개 노트"), encoding="utf-8")
        self.write_profiles(cloud, name="main")
        cfg = self.load_cfg("main")

        st = store.KnowledgeStore.from_config(cfg)
        self.addCleanup(st.close)
        mi = manuals.ManualIndex.from_config(cfg)
        self.addCleanup(mi.close)
        st.reindex()
        mi.reindex()
        self.assertEqual(st.stats()["docs"], 2)
        self.assertEqual(mi.stats()["docs"], 2)

        # 공개 폴더에서는 삭제 + 추가, 비공개 하위 폴더만 os.walk 읽기 거부 발생
        pub_old.unlink()
        (cloud / "docs" / "pub" / "new.md").write_text("# 공개 신문서\n\n새 내용\n", encoding="utf-8")
        mem_old.unlink()
        (cloud / "KNOWLEDGE" / "01_memory" / "pub" / "m_new.md").write_text(self.note("m_new", "새 공개 노트"), encoding="utf-8")

        real_walk = os.walk
        priv_dirs = {str(cloud / "docs" / "priv"), str(cloud / "KNOWLEDGE" / "01_memory" / "priv")}

        def selective_walk(top, *args, onerror=None, **kwargs):
            for dp, dn, fns in real_walk(top, *args, onerror=onerror, **kwargs):
                if dp in priv_dirs:
                    if onerror is not None:
                        onerror(PermissionError(13, "denied", dp))
                    dn[:] = []
                    continue
                yield dp, dn, fns

        with mock.patch("os.walk", side_effect=selective_walk):
            r_m = mi.ensure_fresh(ttl_sec=0)
            r_s = st.ensure_fresh(ttl_sec=0)
        self.assertIsNotNone(r_m)
        self.assertEqual(r_m["added"], 1)
        self.assertEqual(r_m["removed"], 1)
        m_rels = {d["rel_path"] for d in mi.list_docs()}
        self.assertEqual(m_rels, {"docs/pub/new.md", "docs/priv/keep.md"})

        self.assertIsNotNone(r_s)
        self.assertEqual(r_s["added"], 1)
        self.assertEqual(r_s["removed"], 1)
        s_rels = {n["rel_path"] for n in st.list_notes()}
        self.assertEqual(s_rels, {"01_memory/pub/m_new.md", "01_memory/priv/m_keep.md"})

    def test_mid_reindex_stat_error_preserves_row_and_no_cache_holds_cloud(self):
        cloud = self.make_brain("brain_mid_stat", doc_roots=("docs",))
        doc_a = cloud / "docs" / "a.md"
        doc_b = cloud / "docs" / "b.md"
        doc_a.write_text("# 문서 A\n\n본문 A\n", encoding="utf-8")
        doc_b.write_text("# 문서 B\n\n본문 B\n", encoding="utf-8")
        self.write_profiles(cloud, name="main")
        cfg = self.load_cfg("main")
        mi = manuals.ManualIndex.from_config(cfg)
        self.addCleanup(mi.close)
        mi.reindex()
        self.assertEqual(mi.stats()["docs"], 2)

        # 권고 1: 색인 도중 stat()이 OSError를 내면 기존 행을 지우지 않고 보존
        real_stat = Path.stat

        def flaky_stat(self_p, *a, **k):
            if self_p.name == "b.md":
                raise OSError("transient disconnect")
            return real_stat(self_p, *a, **k)

        # Python 3.13 이하의 Path.is_symlink()는 연결 끊김 OSError를 그대로 던진다(3.14+는 삼킴) — 모든 판에서 재현
        real_is_symlink = Path.is_symlink

        def flaky_is_symlink(self_p):
            if self_p.name == "b.md":
                raise OSError("transient disconnect")
            return real_is_symlink(self_p)

        with mock.patch.object(Path, "stat", flaky_stat), mock.patch.object(Path, "is_symlink", flaky_is_symlink):
            r = mi.reindex()
        self.assertEqual(r["removed"], 0)
        self.assertEqual(mi.stats()["docs"], 2)

        # 권고 2: manifest.cache.json 없이 오프라인으로 열린 프로세스는 드라이브 복구 후에도 재시작 전까지 클라우드 행 보호
        mc = config.manifest_cache_path(cfg.cache_dir)
        if mc.exists():
            mc.unlink()
        cloud_off = self.tmp / "cloud" / "brain_mid_stat_OFF"
        cloud.rename(cloud_off)
        try:
            cfg_off = self.load_cfg("main")
            self.assertFalse(cfg_off.cloud_root_available)
            self.assertFalse(cfg_off.manifest_from_cache)
            mi_off = manuals.ManualIndex.from_config(cfg_off)
            self.addCleanup(mi_off.close)
            cloud_off.rename(cloud)
            r_hold = mi_off.reindex()
            self.assertEqual(r_hold["removed"], 0)
            self.assertEqual(mi_off.stats()["docs"], 2)
        finally:
            if cloud_off.exists() and not cloud.exists():
                cloud_off.rename(cloud)


class TestW1DocumentIndexingAndIsolation(IsolatedTestCase):
    def test_conflict_copy_sibling_dir_and_inbox_rules(self):
        # 형제 원본 없는 (1) 문서는 충돌 사본이 아니다
        self.assertFalse(_paths.is_conflict_copy("보고서 (1).hwpx", siblings={"other.hwpx"}))
        # 형제 원본이 같은 폴더에 있으면 충돌 사본이다
        self.assertTrue(_paths.is_conflict_copy("보고서 (1).hwpx", siblings={"보고서.hwpx", "보고서 (1).hwpx"}))
        # 디렉터리에는 숫자 (N) 규칙 미적용(명시적 충돌 표기만)
        self.assertFalse(_paths.is_conflict_copy("v1 (2).old", siblings={"v1.old", "v1 (2).old"}, is_dir=True))
        self.assertTrue(_paths.is_conflict_copy("docs (conflicted copy)", is_dir=True))
        # _inbox에서는 일반 사용자 메모의 (1) 허용, ULID 카드 (1)+원본만 충돌
        self.assertFalse(_paths.is_conflict_copy("메모 (1).md", siblings={"메모.md", "메모 (1).md"}, inbox_ulid_only=True))
        ulid_base = "01JABCDEFGHJKMNPQRSTVWXYZ1_pc-a_claude_topic.md"
        ulid_dup = "01JABCDEFGHJKMNPQRSTVWXYZ1_pc-a_claude_topic (1).md"
        self.assertTrue(_paths.is_conflict_copy(ulid_dup, siblings={ulid_base, ulid_dup}, inbox_ulid_only=True))

        # 통합 검증: converter · manuals · store · doctor
        cloud = self.make_brain("brain_w1_conflict", doc_roots=("docs",))
        _make_docx(cloud / "docs" / "standalone (1).docx", "단독 일번 문서")
        _make_docx(cloud / "docs" / "dup.docx", "원본 문서")
        _make_docx(cloud / "docs" / "dup (1).docx", "충돌 사본")
        (cloud / "docs" / "v1 (2).old").mkdir()
        (cloud / "docs" / "v1 (2).old" / "inside.md").write_text("# 점포함 폴더 안 문서\n\n내용\n", encoding="utf-8")
        (cloud / "KNOWLEDGE" / "_inbox" / "메모.md").write_text(self.note("메모1", "첫 메모"), encoding="utf-8")
        (cloud / "KNOWLEDGE" / "_inbox" / "메모 (1).md").write_text(self.note("메모2", "둘째 메모"), encoding="utf-8")
        self.write_profiles(cloud, name="main")
        cfg = self.load_cfg("main")

        srcs = [rel for rel, _r, _p, _st in converter.iter_sources(cfg)]
        self.assertIn("docs/standalone (1).docx", srcs)
        self.assertIn("docs/dup.docx", srcs)
        self.assertNotIn("docs/dup (1).docx", srcs)

        mi = manuals.ManualIndex.from_config(cfg)
        self.addCleanup(mi.close)
        mfiles = [rel for rel, _r, _p in mi.scan_files()]
        self.assertIn("docs/v1 (2).old/inside.md", mfiles)

        st = store.KnowledgeStore.from_config(cfg)
        self.addCleanup(st.close)
        sfiles = [rel for rel, _k, _p in st.scan_files()]
        self.assertIn("_inbox/메모.md", sfiles)
        self.assertIn("_inbox/메모 (1).md", sfiles)

        rep = doctor.run_doctor(cfg)
        chk = next(c for c in rep["checks"] if c["name"] == "conflict_copies")
        joined = "\n".join(chk["detail"]["files"])
        self.assertIn("dup (1).docx", joined)
        self.assertNotIn("standalone (1).docx", joined)
        self.assertNotIn("메모 (1).md", joined)

    def test_surrogate_and_single_doc_error_isolated_with_no_tmp(self):
        cloud = self.make_brain("brain_w1_iso", doc_roots=("docs",))
        _make_docx(cloud / "docs" / "01_surrogate.docx", "bad")
        _make_docx(cloud / "docs" / "02_boom.docx", "boom")
        _make_docx(cloud / "docs" / "03_good.docx", "정상 문서 본문")
        self.write_profiles(cloud, name="main")
        cfg = self.load_cfg("main")

        real_convert = converter.convert_file

        def fake_convert(path: Path):
            if path.name == "01_surrogate.docx":
                return {
                    "status": "ok", "message": "", "title": "surr",
                    "body": "앞부분 \ud800 뒷부분",
                    "hidden": [], "notes": [], "truncated": False, "metrics": {},
                }
            if path.name == "02_boom.docx":
                raise RuntimeError("unexpected parser crash")
            return real_convert(path)

        with mock.patch.object(converter, "convert_file", side_effect=fake_convert):
            rep = converter.convert_roots(cfg)

        # 01_surrogate는 정화되어 성공, 02_boom은 errors에 격리, 03_good은 계속 변환, .tmp 0개
        self.assertEqual(rep["converted"], 2)
        self.assertEqual(len(rep["errors"]), 1)
        self.assertIn("02_boom.docx", rep["errors"][0])
        self.assertEqual(list(cfg.converted_dir.glob("*.tmp")), [])
        self.assertEqual(list(cfg.converted_dir.glob(".*.tmp")), [])

    def test_unsupported_doc_extensions_counted_and_temp_ignored(self):
        cloud = self.make_brain("brain_w1_unsup", doc_roots=("docs",))
        for fn in ("slides.pptx", "old.doc", "sheet.xls", "~$lock.pptx", "pic.png", "note.md"):
            (cloud / "docs" / fn).write_bytes(b"dummy")
        self.write_profiles(cloud, name="main")
        cfg = self.load_cfg("main")
        rep = converter.convert_roots(cfg)
        self.assertEqual(rep.get("unsupported_skipped"), 3)
        self.assertTrue(rep.get("unsupported_hint"))

    def test_gui_step_continue_policy_convert_rc1_only(self):
        self.assertTrue(hasattr(gui, "should_continue_after_error"))
        self.assertTrue(gui.should_continue_after_error(["convert", "--progress"], 1))
        self.assertFalse(gui.should_continue_after_error(["convert", "--progress"], 2))
        self.assertFalse(gui.should_continue_after_error(["reindex"], 1))
        self.assertFalse(gui.should_continue_after_error(["doctor"], 1))


class TestW4Cp949PipeSafeOutput(IsolatedTestCase):
    def test_cp949_pipe_does_not_drop_output_and_json_is_lossless(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC)
        env["PYTHONUTF8"] = "0"
        env["PYTHONIOENCODING"] = "cp949"
        code = (
            "from arodam import cli\n"
            "cli._out('한글 — 대시', False)\n"
        )
        cp = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, env=env, timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        text = cp.stdout.decode("cp949", errors="replace")
        self.assertIn("한글", text)
        self.assertIn("대시", text)

        code_json = (
            "from arodam import cli\n"
            "cli._out({'msg': '한글 — 대시', 'file': '보고서—1.hwpx'}, True)\n"
        )
        cp2 = subprocess.run([sys.executable, "-B", "-c", code_json], capture_output=True, env=env, timeout=30)
        self.assertEqual(cp2.returncode, 0, cp2.stderr)
        parsed = json.loads(cp2.stdout.decode("cp949"))
        self.assertEqual(parsed, {"msg": "한글 — 대시", "file": "보고서—1.hwpx"})


class TestW3PdfBundlingAndHint(IsolatedTestCase):
    def test_missing_pypdf_hint_uses_pip_pypdf7_and_python_exe(self):
        real_import = builtins.__import__

        def fake_import(name, *a, **k):
            if name == "pypdf":
                raise ImportError("no pypdf")
            return real_import(name, *a, **k)

        pdf = self.tmp / "sample.pdf"
        pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        with mock.patch.object(builtins, "__import__", side_effect=fake_import), \
             mock.patch.object(sys, "executable", r"C:\venv\Scripts\pythonw.exe"):
            res = converter.convert_file(pdf)
        self.assertEqual(res["status"], "needs_pdf_extra")
        self.assertIn("pypdf>=7.0,<8", res["message"])
        self.assertNotIn("pythonw.exe", res["message"].lower())
        self.assertNotIn("arodam[pdf]", res["message"])
        # POSIX(리눅스 CI) 환경에서도 pythonw.exe 문자열 치환이 일관되게 동작해야 한다
        with mock.patch.object(os, "name", "posix"), \
             mock.patch.object(sys, "executable", r"C:\venv\Scripts\pythonw.exe"):
            hint_posix = converter.pdf_install_hint()
        self.assertIn("python.exe", hint_posix.lower())
        self.assertNotIn("pythonw.exe", hint_posix.lower())

    def test_build_wheelhouse_cleans_stale_pypdf_without_with_pdf(self):
        spec = importlib.util.spec_from_file_location("bw_098", ROOT / "scripts" / "build_wheelhouse.py")
        bw = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(bw)

        out_dir = self.tmp / "wh"
        out_dir.mkdir()
        stale = out_dir / "pypdf-5.0.0-py3-none-any.whl"
        stale.write_bytes(b"stale")
        wheels = bw.build_wheelhouse(ROOT, out_dir, with_pdf=False)
        self.assertFalse(stale.exists(), "with_pdf=False일 때도 구 pypdf 휠을 정리해야 합니다")
        self.assertTrue(all(w.name.startswith("arodam-") for w in wheels))
        # Windows에서 만들어도 리눅스 `sha256sum -c`가 읽을 수 있게 LF여야 한다(CRLF면 파일명에 \r이 붙어 실패)
        self.assertNotIn(b"\r", (out_dir / "SHA256SUMS.txt").read_bytes())
        sums = (out_dir / "SHA256SUMS.txt").read_text(encoding="utf-8")
        self.assertNotIn("pypdf-", sums)


class TestW5LauncherScrollAndFit(IsolatedTestCase):
    def test_launcher_fit_caps_minsize_and_keeps_outer_contract(self):
        try:
            import tkinter as tk
            from tkinter import filedialog, messagebox, ttk
            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"Tk unavailable: {exc}")
        from arodam import gui_theme as gt

        try:
            root.withdraw()
            with mock.patch.object(gt, "apply_dwm_dark_titlebar", lambda *a, **k: False):
                ui = gui._build_ui(root, tk, ttk, filedialog, messagebox,
                                   profile=None, config_path=None, cur_lang="ko", theme="dark")
                w = ui["widgets"]
                # 스크롤 캔버스가 존재하고 outer는 기존 카드 계약 유지
                self.assertIn("canvas", w)
                self.assertIn("②", w["outer"].winfo_children()[2].winfo_children()[0].winfo_children()[0].cget("text"))
                # 작은 화면 높이(560px)에서 fit()이 작업영역 높이를 넘기지 않아야 한다
                with mock.patch.object(gui, "_work_area_height", return_value=560):
                    ui["fit"]()
                    _min_w, min_h = root.minsize()
                    self.assertLessEqual(int(min_h), 560)
                    ui["set_log_open"](True)
                    _min_w2, min_h2 = root.minsize()
                    self.assertLessEqual(int(min_h2), 560)
                # 테마 전환 시 canvas와 outer 배경이 함께 동기화
                ui["set_theme"]("light")
                self.assertEqual(w["outer"].cget("bg"), gt.PALETTES["light"]["bg"])
                self.assertEqual(w["canvas"].cget("bg"), gt.PALETTES["light"]["bg"])
        finally:
            try:
                root.destroy()
            except Exception:  # noqa: BLE001
                pass


def _windows_powershell() -> Optional[str]:
    if os.name != "nt":
        return None
    sysroot = os.environ.get("SystemRoot", "")
    cand = Path(sysroot) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(cand) if cand.is_file() else shutil.which("powershell")


POWERSHELL = _windows_powershell()


@unittest.skipUnless(os.name == "nt" and POWERSHELL, "Windows installer upgrade E2E")
class TestW6UpgradeAndPdfFlagsE2E(IsolatedTestCase):
    wheelhouse: Path
    _build_tmp: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._build_tmp = Path(tempfile.mkdtemp(prefix="arodam-w6-"))
        cls.wheelhouse = cls._build_tmp / "wheelhouse"
        cls.wheelhouse.mkdir()
        env = dict(os.environ, PIP_NO_CACHE_DIR="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONDONTWRITEBYTECODE="1")
        b = subprocess.run(
            [sys.executable, "-B", "-m", "pip", "wheel", "--no-build-isolation", "--no-deps",
             "--no-index", str(ROOT), "-w", str(cls.wheelhouse)],
            capture_output=True, env=env, cwd=str(cls._build_tmp), timeout=300,
        )
        if b.returncode != 0:
            shutil.rmtree(cls._build_tmp, ignore_errors=True)
            raise RuntimeError(b.stderr.decode("utf-8", errors="replace")[-1000:])

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls._build_tmp, ignore_errors=True)

    def _ps_env(self) -> Dict[str, str]:
        sysroot = os.environ.get("SystemRoot", r"C:\Windows")
        keep = ("SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT", "TEMP", "TMP",
                "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS")
        env = {k: os.environ[k] for k in keep if k in os.environ}
        env["PATH"] = os.pathsep.join([str(Path(sysroot) / "System32"), sysroot,
                                       str(Path(sysroot) / "System32" / "WindowsPowerShell" / "v1.0")])
        env.update({
            "USERPROFILE": str(self.home), "HOME": str(self.home),
            "APPDATA": str(self.home / "AppData" / "Roaming"),
            "LOCALAPPDATA": str(self.home / "AppData" / "Local"),
            "ARODAM_HOME": str(self.arodam_home),
            "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
            "PIP_NO_CACHE_DIR": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
        })
        return env

    def _run_ps(self, script: str, *args: str):
        cmd = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(ROOT / "installer" / script), *args]
        r = subprocess.run(cmd, capture_output=True, env=self._ps_env(), cwd=str(self.home), timeout=300)
        return r.returncode, r.stdout.decode("utf-8", errors="replace") + r.stderr.decode("utf-8", errors="replace")

    def test_with_pdf_and_no_pdf_conflict_rejected(self):
        rc, out = self._run_ps("install.ps1", "-Wheelhouse", str(self.wheelhouse),
                               "-WithPdf", "-NoPdf", "-DryRun", "-PythonExe", sys.executable)
        self.assertEqual(rc, 2, out)

    def test_upgrade_preserves_install_record_heals_097_and_uninstall_cleans_path(self):
        inst_dir = (self.home / "AppData" / "Local" / "arodam" / "venv").resolve()
        sm_dir = (self.home / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Arodam").resolve()
        path_file = (self.tmp / "user_path.txt").resolve()
        reg_file = (self.tmp / "uninstall_reg.json").resolve()
        path_file.write_text(r"C:\Existing\Bin" + "\n", encoding="utf-8")

        common = [
            "-Wheelhouse", str(self.wheelhouse),
            "-InstallDir", str(inst_dir),
            "-StartMenuDir", str(sm_dir),
            "-PathEnvFile", str(path_file),
            "-UninstallRegFile", str(reg_file),
            "-NoShortcuts",
            "-PythonExe", sys.executable,
        ]
        # 1차 설치
        rc, out = self._run_ps("install.ps1", *common)
        self.assertEqual(rc, 0, out[-2000:])
        info1 = json.loads((inst_dir / "arodam-install.json").read_text(encoding="utf-8"))
        self.assertTrue(info1["path_added"])
        self.assertFalse(info1["profiles_existed_before"])
        self.assertIn(str(inst_dir / "Scripts").lower(), path_file.read_text(encoding="utf-8").lower())

        # 사용자가 init으로 profiles.json 생성 후 2차(업그레이드) 설치
        (self.arodam_home / "profiles.json").write_text('{"profiles":{}}', encoding="utf-8")
        rc, out2 = self._run_ps("install.ps1", *common)
        self.assertEqual(rc, 0, out2[-2000:])
        info2 = json.loads((inst_dir / "arodam-install.json").read_text(encoding="utf-8"))
        self.assertTrue(info2["path_added"], "업그레이드 후에도 path_added=true가 승계되어야 합니다")
        self.assertEqual(info2["path_entry"].lower(), str(inst_dir / "Scripts").lower())
        self.assertFalse(info2["profiles_existed_before"], "최초 설치 시점의 profiles_existed_before가 승계되어야 합니다")
        self.assertIn("Upgrade complete", out2)
        self.assertIn("connect all", out2)

        # 0.9.7 2회 설치로 이미 path_added=false가 되어 버린 상태도 복구되는지 확인
        info2["path_added"] = False
        info2["path_entry"] = ""
        (inst_dir / "arodam-install.json").write_text(json.dumps(info2, indent=2) + "\n", encoding="utf-8")
        rc, out3 = self._run_ps("install.ps1", *common)
        self.assertEqual(rc, 0, out3[-2000:])
        info3 = json.loads((inst_dir / "arodam-install.json").read_text(encoding="utf-8"))
        self.assertTrue(info3["path_added"], "0.9.7 손상 기록(path_added=false)이 PATH 존재로 복구되어야 합니다")

        # 제거 후 User PATH에 아로담 Scripts 항목 0건
        rc, out_un = self._run_ps(
            "uninstall.ps1",
            "-InstallDir", str(inst_dir),
            "-StartMenuDir", str(sm_dir),
            "-PathEnvFile", str(path_file),
            "-UninstallRegFile", str(reg_file),
        )
        self.assertEqual(rc, 0, out_un[-2000:])
        final_path = path_file.read_text(encoding="utf-8").strip()
        self.assertNotIn("arodam", final_path.lower(), f"제거 후 PATH 잔존: {final_path}")
        self.assertIn(r"C:\Existing\Bin", final_path)


if __name__ == "__main__":
    unittest.main()
