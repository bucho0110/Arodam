"""Arodam v0.9.1 기능 테스트: 실시간 증분 색인 · _merged.log 제외 · K1 일반 새 기억 · 한글 검색 · 한/영 I18N ·
Atlas 360° 쿼터니언/DOM 마크다운/ETag 304 · doctor 훅 단절 · build_wheelhouse · install.ps1 PATH."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from _support import ROOT, SRC, IsolatedTestCase

from arodam import __version__, atlas, cli, doctor, hooks, i18n, manuals, router, server, store, tidy, writer


class TestStoreAndManualsV091(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain(doc_roots=["docs"])
        self.write_profiles(self.cloud)
        self.cfg = self.load_cfg()

    def test_retired_inbox_excluded_and_ensure_fresh_detects_merged_log(self):
        st = store.KnowledgeStore.from_config(self.cfg)
        self.addCleanup(st.close)
        w = writer.InboxWriter.from_config(self.cfg)
        r = w.save(
            topic="retire-me", description="인박스 은퇴 테스트",
            body="은퇴할 유니크키워드알파 본문", scope="work", note_type="feedback", tags=["test"],
        )
        st.reindex()
        self.assertEqual(len(st.search("유니크키워드알파", include_inbox=True)), 1)
        self.assertEqual(len(st.search("유니크키워드알파", include_inbox=False)), 0)

        # _merged.log에 rejected 기록 -> 수동 reindex 없이 ensure_fresh(ttl_sec=0)가 자동 제외
        tidy.record(self.cfg, r["filename"], "rejected", "-", "not needed")
        res = st.ensure_fresh(ttl_sec=0.0)
        self.assertIsNotNone(res)
        self.assertEqual(res["removed"], 1)
        self.assertEqual(len(st.search("유니크키워드알파", include_inbox=True)), 0)
        # Atlas에서도 제외됨
        g = atlas.build_graph(self.cfg, include_manuals=False)
        self.assertFalse(any(r["filename"] in n["path"] for n in g["nodes"]))

    def test_korean_particle_stripping(self):
        self.assertEqual(store.strip_ko_particle("설계기준을"), "설계기준")
        self.assertEqual(store.strip_ko_particle("장치에서는"), "장치")
        self.assertEqual(store.strip_ko_particle("은"), "은")
        self.assertEqual(store.tokenize_query('설계기준을 "정확한문구를"'), ["설계기준", "정확한문구를"])

        st = store.KnowledgeStore.from_config(self.cfg)
        self.addCleanup(st.close)
        p = self.cloud / "KNOWLEDGE" / "01_memory" / "k-note.md"
        p.write_text(
            "---\nname: k-note\ndescription: \"설계기준 안내\"\nscope: work\ntype: reference\ntags: [기준]\nupdated: 2026-12-15\n---\n설계기준 본문입니다.\n",
            encoding="utf-8",
        )
        st.reindex()
        hits = st.search("설계기준을")
        self.assertEqual([h["name"] for h in hits], ["k-note"])

    def test_manuals_batch_commit_and_incremental_resume_and_ensure_fresh(self):
        d = self.cloud / "docs"
        for i in range(30):
            (d / f"doc_{i:02d}.md").write_text(f"# 문서 {i}\n배치커밋 본문 {i}\n", encoding="utf-8")
        mi = manuals.ManualIndex.from_config(self.cfg)
        self.addCleanup(mi.close)
        r = mi.reindex(batch_commit=10)
        self.assertEqual(r["added"], 30)
        self.assertGreaterEqual(r["batches_committed"], 3)

        # 중단 시뮬레이션: fts_pending='1' + 새 문서 1개 추가 → 기존 30건은 건너뛰고 새 1건만 추가 재개
        conn = mi.open()
        conn.execute("UPDATE meta SET value='1' WHERE key='fts_pending'")
        conn.commit()
        (d / "doc_30.md").write_text("# 문서 30\n추가재개 본문 30\n", encoding="utf-8")
        r2 = mi.reindex(batch_commit=10)
        self.assertTrue(r2["resumed"])
        self.assertFalse(r2["full"])
        self.assertEqual(r2["added"], 1)
        self.assertEqual(r2["total"], 31)
        self.assertEqual(mi.stats()["fts_pending"], "0")

        # ensure_fresh가 새 문서 감지
        (d / "doc_31.md").write_text("# 문서 31\n신선도감지키워드\n", encoding="utf-8")
        ef = mi.ensure_fresh(ttl_sec=0.0)
        self.assertIsNotNone(ef)
        self.assertEqual(ef["added"], 1)
        self.assertTrue(mi.search("신선도감지키워드"))


class TestServerHooksRouterDoctorV091(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain(doc_roots=["docs"], lang="en")
        self.write_profiles(self.cloud, device_name="pc-home")
        self.cfg = self.load_cfg()

    def test_server_bilingual_en_and_save_instant_search_and_async_atlas(self):
        ctx = server.ToolContext(self.cfg)
        self.addCleanup(ctx.close)
        sess = server.SessionState()
        reg = server.build_registry(ctx, sess)

        init_resp = server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            reg, sess, self.cfg,
        )
        self.assertIn("shared long-term memory", init_resp["result"]["instructions"])
        tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, reg, sess, self.cfg)
        search_spec = [x for x in tools_resp["result"]["tools"] if x["name"] == "arodam_search"][0]
        self.assertIn("Full-text search", search_spec["description"])
        self.assertIn("include_inbox", search_spec["inputSchema"]["properties"])

        # save 직후 수동 reindex 없이 바로 검색되고, 비동기 Atlas HTML도 자동 생성됨
        atlas_path = Path(self.cfg.atlas_out)
        if atlas_path.exists():
            atlas_path.unlink()
        save_resp = server.handle_message(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "arodam_save",
                "arguments": {
                    "topic": "instant-card", "description": "Instant search card",
                    "body": "UniqueTokenBeta991 inside body.", "scope": "work",
                    "type": "reference", "tags": ["instant"],
                },
            }},
            reg, sess, self.cfg,
        )
        self.assertFalse(save_resp["result"]["isError"])
        self.assertIn("Saved:", save_resp["result"]["content"][0]["text"])

        sr = server.handle_message(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "arodam_search", "arguments": {"query": "UniqueTokenBeta991"},
            }},
            reg, sess, self.cfg,
        )
        self.assertIn("1 memory hit(s)", sr["result"]["content"][0]["text"])
        ctx.wait_atlas(timeout=5.0)
        self.assertTrue(atlas_path.is_file(), "arodam_save 후 정적 Atlas HTML이 비동기 자동 생성되어야 합니다")

    def test_hooks_k1_general_memories_and_tail_log_trim(self):
        # 다른 기기(pc-office)가 일반 기억 2건 + 인계 1건을 남김
        self.write_profiles(self.cloud, device_name="pc-office")
        office_cfg = self.load_cfg()
        w = writer.InboxWriter.from_config(office_cfg)
        w.save(topic="general-tip-1", description="First office learning", body="body 1", scope="work", note_type="feedback", tags=["tip"])
        w.save(topic="general-tip-2", description="Second office learning", body="body 2", scope="work", note_type="case", tags=["tip"])
        w.save(topic="handoff-next", description="Finish widget build", body="handoff body", scope="work", note_type="handoff", tags=["handoff"])

        # pc-home에서 SessionStart -> 인계 1건 + 새 기억 2건 동시 안내(영문)
        self.write_profiles(self.cloud, device_name="pc-home")
        home_cfg = self.load_cfg()
        resp = hooks.session_start({}, "claude", home_cfg)
        txt = resp["hookSpecificOutput"]["additionalContext"]
        self.assertIn("1 handoff card(s) and 2 new memory note(s)", txt)
        self.assertIn("pc-office", txt)
        # 재실행 시 이미 본 항목은 억제
        self.assertEqual(hooks.session_start({}, "claude", home_cfg), {})

        # hook.log tail trim이 최근 로그를 보존(전량 삭제 방지)
        lp = Path(home_cfg.state_dir) / "hook.log"
        lp.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"2026-12-15T00:00:{i%60:02d}Z\tev\tline-{i:05d}-{'x'*40}\n" for i in range(6000)]
        lp.write_text("".join(lines), encoding="utf-8")
        self.assertGreater(lp.stat().st_size, hooks.LOG_MAX_BYTES)
        hooks._log(Path(home_cfg.state_dir), "tail_check", "LAST_MARKER_ALIVE")
        after = lp.read_text(encoding="utf-8")
        self.assertIn("LAST_MARKER_ALIVE", after)
        self.assertIn("line-05999", after)
        self.assertNotIn("line-00000", after)

    def test_router_two_char_hangul_pointer_and_english_directive(self):
        (self.cloud / "docs" / "bridge.md").write_text("# 교량 설계\n## 개요\n교량 여유고 검토\n", encoding="utf-8")
        mi = manuals.ManualIndex.from_config(self.cfg)
        mi.reindex()
        mi.close()
        ptrs = router.manual_pointers(self.cfg.manual_db_path, ["교량"])
        self.assertEqual(len(ptrs), 1)
        self.assertEqual(ptrs[0]["rel_path"], "docs/bridge.md")
        directive = router.format_directive(
            [{"id": "R1", "title": "Bridge", "keywords": ["교량"], "tools": ["manual"], "pointers": ptrs}],
            tool_prefix="arodam_",
            lang="en",
        )
        self.assertIn("Related memories or docs may exist", directive)
        self.assertIn("doc pointer:", directive)

    def test_doctor_detects_broken_hook_exe_and_english_format(self):
        cstate = Path(self.cfg.home) / "connect_state.json"
        cstate.parent.mkdir(parents=True, exist_ok=True)
        cstate.write_text(json.dumps({"hook_exe": str(Path(self.tmp) / "missing_arodam_hook.exe")}), encoding="utf-8")
        rep = doctor.run_doctor(self.cfg)
        hh = [c for c in rep["checks"] if c["name"] == "hooks_health"][0]
        self.assertEqual(hh["status"], "warn")
        self.assertIn("등록된 훅 실행파일 없음", hh["summary"])
        txt = doctor.format_text(rep, lang="en")
        self.assertIn(f"arodam doctor v{__version__}", txt)
        self.assertIn("files)", txt)


class TestAtlasAndInitV091(IsolatedTestCase):
    def test_init_indexes_immediately_and_writes_atlas(self):
        cloud = self.tmp / "cloud_init"
        kdir = cloud / "KNOWLEDGE"
        cp = self.run_py(["-m", "arodam.cli", "init", "--knowledge-dir", str(kdir), "--non-interactive"])
        self.assertEqual(cp.returncode, 0, cp.stderr.decode("utf-8", "replace"))
        data = json.loads(cp.stdout.decode("utf-8"))
        self.assertTrue(data["atlas_ready"])
        self.assertIn("knowledge_index", data)
        self.assertFalse(data["knowledge_index"].get("skipped_locked", True))

    def test_atlas_quaternion_360_dom_markdown_and_live_etag_304(self):
        js, _css = atlas.load_assets()
        self.assertIn("trackballRotate", js)
        self.assertIn("renderMarkdownSafe", js)
        self.assertNotIn("Math.max(-1.4", js, "수직 회전 pitch 클램프가 남아 있으면 안 됩니다")
        self.assertNotIn("innerHTML", js, "DOM 안전 렌더링에는 innerHTML을 쓰지 않습니다")
        self.assertEqual(set(atlas.I18N["ko"]), set(atlas.I18N["en"]))

        node = shutil.which("node")
        if node:
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as fp:
                fp.write(js)
                tmp_js = fp.name
            try:
                chk = subprocess.run([node, "--check", tmp_js], capture_output=True, text=True)
                self.assertEqual(chk.returncode, 0, chk.stderr)
            finally:
                os.unlink(tmp_js)

        cloud = self.make_brain()
        self.write_profiles(cloud)
        cfg = self.load_cfg()
        srv = atlas.make_live_server(cfg, 0)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            port = srv.server_address[1]
            c1 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c1.request("GET", "/graph.json")
            r1 = c1.getresponse()
            r1.read()
            self.assertEqual(r1.status, 200)
            etag = r1.getheader("ETag")
            self.assertTrue(etag)
            c1.close()

            c2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c2.request("GET", "/graph.json", headers={"If-None-Match": etag})
            r2 = c2.getresponse()
            body2 = r2.read()
            self.assertEqual(r2.status, 304)
            self.assertEqual(body2, b"")
            c2.close()
        finally:
            srv.shutdown()
            srv.server_close()


class TestWheelhouseAndInstallerPathV091(IsolatedTestCase):
    def test_build_wheelhouse_and_installer_path_roundtrip(self):
        wh = self.tmp / "wh"
        cp = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts" / "build_wheelhouse.py"),
             "--repo", str(ROOT), "--out", str(wh)],
            capture_output=True, text=True,
        )
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertTrue((wh / "SHA256SUMS.txt").is_file())
        self.assertTrue(list(wh.glob(f"arodam-{__version__}-*.whl")))

        if sys.platform != "win32":
            return
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if not ps:
            self.skipTest("PowerShell not available")

        path_file = self.tmp / "fake_user_path.txt"
        path_file.write_text(r"C:\Tools\ExistingBin;C:\Another\Bin" + "\n", encoding="utf-8")
        inst_dir = self.tmp / "inst_venv"
        sm_dir = self.tmp / "start_menu"
        env = self.sub_env()
        env.pop("PYTHONPATH", None)

        cp_in = subprocess.run(
            [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "installer" / "install.ps1"),
             "-Wheelhouse", str(wh), "-InstallDir", str(inst_dir), "-StartMenuDir", str(sm_dir),
             "-PythonExe", sys.executable, "-PathEnvFile", str(path_file), "-NoShortcuts"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(cp_in.returncode, 0, cp_in.stdout + cp_in.stderr)
        scripts_resolved = str((inst_dir / "Scripts").resolve())
        after_in = path_file.read_text(encoding="utf-8")
        self.assertIn(scripts_resolved, after_in)
        self.assertIn(r"C:\Tools\ExistingBin", after_in)

        cp_un = subprocess.run(
            [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "installer" / "uninstall.ps1"),
             "-InstallDir", str(inst_dir), "-StartMenuDir", str(sm_dir), "-PathEnvFile", str(path_file)],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(cp_un.returncode, 0, cp_un.stdout + cp_un.stderr)
        after_un = path_file.read_text(encoding="utf-8")
        self.assertNotIn(scripts_resolved, after_un)
        self.assertIn(r"C:\Tools\ExistingBin", after_un)
        self.assertIn(r"C:\Another\Bin", after_un)


if __name__ == "__main__":
    unittest.main()
