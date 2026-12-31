"""Arodam v0.9.2 기능 테스트: 외부 로컬 읽기 전용 doc_root(팀 GitHub 클론 분리) · convert --prune-local/진행률 ·
quickstart 마법사 · Tkinter GUI 런처/헤드리스 폴백 · Arodam Atlas(헌법 코어 · localStorage/기본값 복원 ·
출처 폴더 라벨/칩/배지 · 라우팅 트리거 · 다중 브레인 --no-body 격리) · 배포 ZIP 패키징(--zip)."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from _support import ROOT, IsolatedTestCase

from arodam import __version__, atlas, cli, config, converter, doctor, gui, manuals, scanner, server, store


class TestLocalDocRootsAndConvertPruneV092(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain(doc_roots=[])
        self.write_profiles(self.cloud, writable_canonical=True)
        # 클라우드 바깥의 팀 GitHub 로컬 클론 시뮬레이션
        self.team_repo = self.tmp / "dev" / "team-daily-notes"
        (self.team_repo / ".git").mkdir(parents=True)
        (self.team_repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (self.team_repo / "node_modules" / "pkg").mkdir(parents=True)
        (self.team_repo / "2026-12").mkdir(parents=True)
        (self.team_repo / "2026-12" / "standup.md").write_text(
            "# 팀 데일리 노트\n\n배포 점검 체크리스트와 장애 대응 정리.\n", encoding="utf-8"
        )

    def _snapshot(self, root: Path):
        out = {}
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(root).as_posix()
            out[rel] = p.read_bytes() if p.is_file() else b"<dir>"
        return out

    def test_external_team_repo_readonly_zero_pollution_and_prune_local(self):
        from test_converter import make_docx, p as docx_p

        make_docx(self.team_repo / "2026-12" / "weekly.docx", body=docx_p("주간 보고서", "1") + docx_p("정상 본문입니다."))
        before = self._snapshot(self.team_repo)

        # add-root: 클라우드 밖 폴더는 profiles.json의 local_doc_roots에 자동 등록
        cp = self.run_py(["-m", "arodam.cli", "add-root", str(self.team_repo)])
        self.assertEqual(cp.returncode, 0, cp.stderr.decode("utf-8", "replace"))
        added = json.loads(cp.stdout.decode("utf-8"))
        self.assertEqual(added["scope"], "local")
        self.assertEqual(added["doc_root"], "@local/team-daily-notes")
        self.assertTrue(added["read_only"])

        # 클라우드 매니페스트에는 절대경로가 절대 기록되지 않음
        manifest = json.loads((self.cloud / "arodam.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["doc_roots"], [])

        # list-roots는 기존 doc_roots + local_doc_roots 둘 다 반환
        lr = json.loads(self.run_py(["-m", "arodam.cli", "list-roots"]).stdout.decode("utf-8"))
        self.assertEqual(lr["doc_roots"], [])
        self.assertEqual(len(lr["local_doc_roots"]), 1)
        self.assertEqual(lr["local_doc_roots"][0]["doc_root"], "@local/team-daily-notes")

        # convert --progress: 로컬 캐시에만 변환 + 진행률 출력
        cp_c = self.run_py(["-m", "arodam.cli", "convert", "--progress"])
        self.assertEqual(cp_c.returncode, 0, cp_c.stderr.decode("utf-8", "replace"))
        self.assertIn("[convert] 1/1 @local/team-daily-notes/2026-12/weekly.docx", cp_c.stderr.decode("utf-8"))
        conv = json.loads(cp_c.stdout.decode("utf-8"))
        self.assertEqual(conv["converted"], 1)
        self.assertEqual(conv["total_sources"], 1)
        self.assertEqual(self._snapshot(self.team_repo), before, "로컬 변환 시 팀 Git 저장소에 0바이트 쓰기")

        # --publish를 돌려도 외부 로컬 폴더에는 절대 _converted/를 쓰지 않음
        cfg = self.load_cfg()
        pub = converter.convert_roots(cfg, publish=True)
        self.assertEqual(pub["skipped_local_publish"], 1)
        self.assertEqual(pub["cloud_writes"], 0)
        self.assertEqual(self._snapshot(self.team_repo), before, "--publish에서도 외부 Git 저장소 무오염")

        # scan · reindex · MCP manual/read · doctor 모두 외부 폴더 정상 처리
        sc = scanner.scan(cfg)
        self.assertEqual(sc["opened_files"], 0)
        self.assertTrue(any(r["root"] == "@local/team-daily-notes" for r in sc["rows"]))

        mi = manuals.ManualIndex.from_config(cfg)
        self.addCleanup(mi.close)
        rx = mi.reindex()
        self.assertGreaterEqual(rx["total"], 2)
        hits = mi.search("배포 점검")
        self.assertTrue(any(h["rel_path"] == "@local/team-daily-notes/2026-12/standup.md" for h in hits))
        doc_read = mi.read_doc("@local/team-daily-notes/2026-12/standup.md")
        self.assertIn("장애 대응 정리", doc_read["text"])

        # MCP server: doc_roots가 비어도 local_doc_roots가 있으면 arodam_manual 정상 동작
        ctx = server.ToolContext(cfg)
        self.addCleanup(ctx.close)
        sess = server.SessionState()
        reg = server.build_registry(ctx, sess)
        resp = server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "arodam_manual", "arguments": {"query": "배포 점검"}}},
            reg, sess, cfg,
        )
        self.assertFalse(resp["result"]["isError"])
        self.assertIn("@local/team-daily-notes/2026-12/standup.md", resp["result"]["content"][0]["text"])

        # doctor: 외부 저장소의 node_modules를 동기화 폴더 오염으로 오탐하지 않고, 로컬 변환본도 고아 오탐 없음
        rep = doctor.run_doctor(cfg)
        by_name = {c["name"]: c for c in rep["checks"]}
        self.assertEqual(by_name["sync_dir_pollution"]["status"], "ok", by_name["sync_dir_pollution"])
        self.assertEqual(by_name["converted_orphans"]["detail"]["orphans"], [], by_name["converted_orphans"])
        self.assertEqual(by_name["converted_orphans"]["status"], "ok", by_name["converted_orphans"])

        # 원본 docx 삭제 후 convert --prune-local → 로컬 캐시만 안전 정리
        (self.team_repo / "2026-12" / "weekly.docx").unlink()
        cp_p = self.run_py(["-m", "arodam.cli", "convert", "--prune-local"])
        self.assertEqual(cp_p.returncode, 0, cp_p.stderr.decode("utf-8", "replace"))
        pruned = json.loads(cp_p.stdout.decode("utf-8"))
        self.assertEqual(pruned["mode"], "prune_local")
        self.assertEqual(pruned["pruned"], 1)
        self.assertEqual(pruned["cloud_writes"], 0)

        # remove-root: 등록만 해제, 원본 폴더·파일은 100% 보존
        cp_rm = self.run_py(["-m", "arodam.cli", "remove-root", "@local/team-daily-notes"])
        self.assertEqual(cp_rm.returncode, 0, cp_rm.stderr.decode("utf-8", "replace"))
        self.assertTrue((self.team_repo / "2026-12" / "standup.md").is_file())


class TestQuickstartAndGuiV092(IsolatedTestCase):
    def test_quickstart_wizard_personal_brain_plus_external_repo(self):
        brain_parent = self.tmp / "PersonalArodam"
        ext_repo = self.tmp / "TeamGitDocs"
        ext_repo.mkdir(parents=True)
        (ext_repo / "daily.md").write_text("# 일일 정리\n팀 작업 로그\n", encoding="utf-8")
        answers = iter([str(brain_parent), str(ext_repo), "", ""])
        logs = []
        rc = cli.run_quickstart(
            no_open=True,
            input_fn=lambda _prompt: next(answers, ""),
            out_fn=logs.append,
        )
        self.assertEqual(rc, 0, "\n".join(logs))
        cfg = config.load_config()
        self.assertEqual(cfg.cloud_root.resolve(), brain_parent.resolve())
        self.assertEqual(len(cfg.local_doc_roots), 1)
        self.assertEqual(Path(cfg.local_doc_roots[0]["path"]).resolve(), ext_repo.resolve())
        self.assertTrue((cfg.cache_dir / "manuals_v1.sqlite").is_file())

    def test_gui_helpers_and_headless_fallback(self):
        cmd = gui.build_cli_cmd(["add-root", "C:/docs"], profile="main")
        self.assertIn("-m", cmd)
        self.assertIn("arodam.cli", cmd)
        self.assertIn("--profile", cmd)
        self.assertEqual(gui.parse_progress_line("[convert] 12/85 Docs/a.docx"), (12, 85, "Docs/a.docx"))
        self.assertIsNone(gui.parse_progress_line("plain output"))
        rows = gui.format_root_entries({
            "doc_roots": [{"doc_root": "Docs", "exists": True}],
            "local_doc_roots": [{"doc_root": "@local/team", "path": "C:/team", "exists": True}],
        })
        self.assertEqual(rows[0][1], "Docs")
        self.assertEqual(rows[1][1], "@local/team")
        self.assertTrue(rows[1][0].startswith("[로컬] @local/team"), rows[1][0])

        # tkinter 미설치/헤드리스 시 예외 대신 깔끔한 폴백 반환
        def broken_tk():
            raise ImportError("No module named '_tkinter'")

        rc = gui.launch(headless_fallback=False, _tk_loader=broken_tk)
        self.assertEqual(rc, 0)


class TestAtlasAndReleaseZipV092(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud_a = self.make_brain(
            name="brain-a",
            doc_roots=["Docs"],
            constitution_files=["AGENTS.md", "RULES/*.md"],
        )
        (self.cloud_a / "AGENTS.md").write_text("# 공용 헌법\n\n항상 읽기 전용으로 참조한다.\n", encoding="utf-8")
        (self.cloud_a / "RULES").mkdir()
        (self.cloud_a / "RULES" / "01_dev.md").write_text("# 개발 기준\n\nUTF-8 필수.\n", encoding="utf-8")
        (self.cloud_a / "Docs" / "guide.md").write_text("# 업무 가이드\n\n절차 안내.\n", encoding="utf-8")
        (self.cloud_a / "KNOWLEDGE" / "01_memory" / "rule-note.md").write_text(
            self.note("rule-note", "헌법 참조 기억", extra="canonical_ref: AGENTS.md\n"), encoding="utf-8"
        )
        # routing_rules.json에 primary_paths와 seed_memories 추가
        rpath = self.cloud_a / "KNOWLEDGE" / "routing_rules.json"
        rdata = json.loads(rpath.read_text(encoding="utf-8"))
        rdata["routes"][0]["primary_paths"] = ["RULES/01_dev.md", "Docs/guide.md"]
        rdata["routes"][0]["seed_memories"] = ["rule-note"]
        rpath.write_text(json.dumps(rdata, ensure_ascii=False, indent=2), encoding="utf-8")

        # 두 번째 브레인(비활성 브레인 격리 테스트용)
        self.cloud_b = self.make_brain(name="brain-b", doc_roots=[])
        (self.cloud_b / "KNOWLEDGE" / "01_memory" / "secret-b.md").write_text(
            self.note("secret-b", "타 브레인 비공개 본문"), encoding="utf-8"
        )

        self.write_profiles(self.cloud_a, name="main", active=True)
        self.write_profiles(self.cloud_b, name="other", active=False)
        self.cfg_a = self.load_cfg("main")
        self.cfg_b = self.load_cfg("other")

        for c in (self.cfg_a, self.cfg_b):
            st = store.KnowledgeStore.from_config(c)
            st.reindex()
            st.close()
        mi = manuals.ManualIndex.from_config(self.cfg_a)
        mi.reindex()
        mi.close()

    def test_atlas_constitution_folders_triggers_prefs_and_multibrain_isolation(self):
        g = atlas.build_graph(self.cfg_a)
        ids = {n["id"]: n for n in g["nodes"]}
        self.assertIn("const:AGENTS.md", ids)
        self.assertIn("const:RULES/01_dev.md", ids)
        self.assertTrue(ids["const:AGENTS.md"]["readonly_core"])
        self.assertEqual(ids["const:AGENTS.md"]["source_root"], "constitution")
        self.assertIn("route:R01_PROCEDURE", ids)
        self.assertEqual(ids["doc:Docs/guide.md"]["source_root"], "Docs")
        self.assertEqual(ids["kb:01_memory/rule-note.md"]["source_root"], "KNOWLEDGE")

        edge_kinds = {e[2] for e in g["edges"]}
        self.assertIn("constitution", edge_kinds)
        self.assertIn("trigger", edge_kinds)
        # AGENTS.md -> rule-note.md (canonical_ref) 연결 확인
        node_idx = {n["id"]: i for i, n in enumerate(g["nodes"])}
        self.assertIn([node_idx["const:AGENTS.md"], node_idx["kb:01_memory/rule-note.md"], "constitution"], g["edges"])
        self.assertIn([node_idx["const:RULES/01_dev.md"], node_idx["route:R01_PROCEDURE"], "constitution"], g["edges"])
        self.assertIn([node_idx["route:R01_PROCEDURE"], node_idx["doc:Docs/guide.md"], "trigger"], g["edges"])

        # JS 문법 · localStorage · 기본값 복원 · CSP · innerHTML 0건
        js, _css = atlas.load_assets()
        self.assertIn("arodam_atlas_prefs_v1", js)
        self.assertIn("resetPrefs", js)
        self.assertIn("folderLabels", js)
        self.assertNotIn("innerHTML", js)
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

        # --live 다중 브레인 전환: 비활성 브레인(other)은 --no-body 강제 격리 · 미등록 프로필은 404
        srv = atlas.make_live_server(self.cfg_a, 0)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            port = srv.server_address[1]

            def get(path: str):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
                r = c.getresponse()
                body = r.read()
                c.close()
                return r.status, body

            st_a, b_a = get("/graph.json?profile=main")
            self.assertEqual(st_a, 200)
            da = json.loads(b_a)
            self.assertFalse(da["meta"]["brain_isolated"])
            self.assertIn("헌법 참조 기억", json.dumps(da, ensure_ascii=False))
            self.assertNotIn("타 브레인 비공개 본문", json.dumps(da, ensure_ascii=False))

            st_b, b_b = get("/graph.json?profile=other")
            self.assertEqual(st_b, 200)
            db = json.loads(b_b)
            self.assertTrue(db["meta"]["brain_isolated"])
            self.assertTrue(db["meta"]["no_body"])
            self.assertNotIn("타 브레인 비공개 본문", json.dumps(db, ensure_ascii=False))
            self.assertNotIn("const:AGENTS.md", {n["id"] for n in db["nodes"]}, "브레인 간 노드 혼합 금지")

            st_404, _ = get("/graph.json?profile=nonexistent")
            self.assertEqual(st_404, 404)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_build_wheelhouse_release_zip_contains_mac_and_team_github_guide(self):
        wh = self.tmp / "wh"
        zpath = self.tmp / f"Arodam-Atlas-v{__version__}-win.zip"
        cp = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts" / "build_wheelhouse.py"),
             "--repo", str(ROOT), "--out", str(wh), "--zip", str(zpath)],
            capture_output=True, text=True,
        )
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertTrue(zpath.is_file())
        with zipfile.ZipFile(zpath) as zf:
            names = set(zf.namelist())
            top = zpath.stem
            for req in ("install.bat", "install.ps1", "uninstall.bat", "uninstall.ps1", "START_HERE.txt",
                        "README.ko.md", "LICENSE", "NOTICE", "wheelhouse/SHA256SUMS.txt"):
                self.assertIn(f"{top}/{req}", names)
            self.assertTrue(any(n.endswith(".whl") and f"arodam-{__version__}-" in n for n in names))
            start_txt = zf.read(f"{top}/START_HERE.txt").decode("utf-8")
            self.assertIn("팀 GitHub", start_txt)
            self.assertIn("macOS", start_txt)
            self.assertIn("arodam quickstart", start_txt)
            self.assertIn(f"아로담 성도 (Arodam Atlas) v{__version__}", start_txt)
            self.assertIn("'Arodam Atlas'", start_txt)
            self.assertNotRegex(start_txt.lower(), r"beta|베타")
            self.assertFalse(any("__pycache__" in n or n.endswith(".sqlite") for n in names))


if __name__ == "__main__":
    unittest.main()
