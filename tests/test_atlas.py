"""Arodam Atlas: CSP · I18N · 다크 기본 · 포인터 전용 AI 명령 복사 · textarea 폴백 · --no-body · node --check · --live."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import re
import subprocess
import threading
import unittest

from _support import IsolatedTestCase, node_available

from arodam import atlas
from arodam.store import KnowledgeStore


def _script_and_data(html):
    data = re.search(r'<script type="application/json" id="arodam-data">(.*?)</script>', html, re.S).group(1)
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    return json.loads(data), scripts


class TestAtlas(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain(doc_roots=["docs"])
        self.write_profiles(self.cloud)
        self.cfg = self.load_cfg()
        kb = self.cfg.kb_root
        (kb / "01_memory" / "hub.md").write_text(self.note("hub", "비밀 본문 내용 [[leaf]] [[sub/leaf2]]"), encoding="utf-8")
        (kb / "01_memory" / "leaf.md").write_text(self.note("leaf", "잎 노트"), encoding="utf-8")
        (kb / "01_memory" / "sub").mkdir()
        (kb / "01_memory" / "sub" / "leaf2.md").write_text(self.note("leaf2", "둘째 잎"), encoding="utf-8")
        (kb / "_inbox" / "h.md").write_text(self.note("hand", ntype="handoff", extra="provenance: external_doc\n"),
                                            encoding="utf-8")
        (self.cloud / "docs" / "README.md").write_text("# 목차", encoding="utf-8")
        (self.cloud / "docs" / "a.md").write_text("# 문서 A", encoding="utf-8")
        st = KnowledgeStore.from_config(self.cfg)
        st.reindex()
        st.close()
        from arodam.manuals import ManualIndex

        mi = ManualIndex.from_config(self.cfg)
        mi.reindex()
        mi.close()

    def test_graph_edges_buckets(self):
        g = atlas.build_graph(self.cfg)
        ids = [n["id"] for n in g["nodes"]]
        kinds = {e[2] for e in g["edges"]}
        self.assertTrue({"wikilink", "handoff", "toc"} <= kinds, kinds)
        hub = ids.index("kb:01_memory/hub.md")
        targets = {g["nodes"][e[1]]["id"] for e in g["edges"] if e[0] == hub and e[2] == "wikilink"}
        self.assertEqual(targets, {"kb:01_memory/leaf.md", "kb:01_memory/sub/leaf2.md"})
        self.assertIn("bucket:handoff", ids)
        self.assertTrue(g["meta"]["generated_at"].endswith("Z"))

    def test_html_csp_dark_i18n(self):
        out = atlas.write_atlas(self.cfg)
        self.assertTrue(str(out).startswith(str(self.arodam_home)))
        html = out.read_text(encoding="utf-8")
        self.assertIn('<html lang="ko" data-theme="dark">', html)
        csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', html).group(1)
        self.assertTrue(csp.startswith("default-src 'none'"))
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-eval", csp)
        self.assertNotIn("connect-src", csp, "정적 파일에는 네트워크 연결 허용 없음")
        data, scripts = _script_and_data(html)
        self.assertEqual(len(scripts), 1)
        digest = base64.b64encode(hashlib.sha256(scripts[0].encode("utf-8")).digest()).decode()
        self.assertIn(f"'sha256-{digest}'", csp)
        style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
        sdigest = base64.b64encode(hashlib.sha256(style.encode("utf-8")).digest()).decode()
        self.assertIn(f"'sha256-{sdigest}'", csp)
        self.assertNotRegex(html, r"https?://(?!www\.w3\.org)")
        self.assertNotIn("innerHTML", scripts[0])
        self.assertNotIn("eval(", scripts[0])
        self.assertIn("비밀 본문", json.dumps(data, ensure_ascii=False))
        raw = re.search(r'id="arodam-data">(.*?)</script>', html, re.S).group(1)
        self.assertNotIn("<", raw, "데이터 블록 안의 '<'는 모두 이스케이프되어야 합니다")

    def test_i18n_parity_and_coverage(self):
        ko, en = atlas.I18N["ko"], atlas.I18N["en"]
        self.assertEqual(set(ko), set(en))
        self.assertGreaterEqual(len(ko), 99)
        js, _css = atlas.load_assets()
        used = set(re.findall(r'\bt\("([a-z_]+)"\)', js)) | set(re.findall(r'fmt\("([a-z_]+)"', js))
        used |= set(re.findall(r'data-i18n(?:-ph|-aria)?="([a-z_]+)"', atlas.HTML_BODY))
        for prefix in ("kind_", "type_", "status_", "provenance_"):
            used |= {k for k in ko if k.startswith(prefix)}
        self.assertEqual(used - set(ko), set())
        for k in ko:
            self.assertTrue(ko[k] and en[k], k)
        self.assertIn("{tool}", ko["copy_ai_template"])
        self.assertIn("로 열어 확인해 줘", ko["copy_ai_template"])

    def test_ai_copy_is_pointer_only_with_textarea_fallback(self):
        js, _ = atlas.load_assets()
        fn = re.search(r"function aiCommand\(n\) \{(.*?)\n  \}", js, re.S).group(1)
        self.assertIn("n.id", fn)
        self.assertIn("n.path", fn)
        for banned in ("n.title", "n.desc", "n.excerpt", "n.tags", "textContent"):
            self.assertNotIn(banned, fn)
        self.assertIn('document.createElement("textarea")', js)
        self.assertIn('document.execCommand("copy")', js)
        self.assertIn("window.isSecureContext", js)
        rendered = atlas.I18N["ko"]["copy_ai_template"].format(id="kb:01_memory/hub.md", path="KNOWLEDGE/01_memory/hub.md",
                                                               tool="arodam_read")
        self.assertEqual(rendered, "노드 ID: kb:01_memory/hub.md\n상대 경로: KNOWLEDGE/01_memory/hub.md\narodam_read로 열어 확인해 줘")

    def test_no_body(self):
        html = atlas.render_html(atlas.build_graph(self.cfg, no_body=True))
        data, _ = _script_and_data(html)
        self.assertTrue(data["meta"]["no_body"])
        blob = json.dumps(data["nodes"], ensure_ascii=False)
        self.assertNotIn("비밀 본문", blob)
        self.assertNotIn("hub 설명", blob)
        self.assertTrue(all("excerpt" not in n and "desc" not in n for n in data["nodes"]))

    def test_node_check(self):
        node = node_available()
        if not node:
            self.skipTest("SKIP: node 미설치 — JS 구문 검사(node --check)를 건너뜀(실패 아님)")
        html = atlas.render_html(atlas.build_graph(self.cfg))
        _data, scripts = _script_and_data(html)
        f = self.tmp / "atlas_inline.js"
        f.write_text(scripts[0], encoding="utf-8")
        cp = subprocess.run([node, "--check", str(f)], capture_output=True, timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr.decode("utf-8", "replace"))

    def test_live_server_get_only(self):
        srv = atlas.make_live_server(self.cfg, 0)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]

        def req(method, path, host="127.0.0.1"):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request(method, path, headers={"Host": f"{host}:{port}"})
            r = c.getresponse()
            body = r.read()
            hdrs = dict(r.getheaders())
            c.close()
            return r.status, hdrs, body

        s, h, b = req("GET", "/")
        self.assertEqual(s, 200)
        self.assertIn("default-src 'none'", h["Content-Security-Policy"])
        self.assertIn("connect-src 'self'", h["Content-Security-Policy"])
        self.assertIn(b'"live":true', b)
        s, _h, b = req("GET", "/graph.json")
        self.assertEqual(s, 200)
        self.assertIn("nodes", json.loads(b))
        s, _h, b = req("GET", "/healthz")
        self.assertEqual((s, json.loads(b)["ok"]), (200, True))
        self.assertEqual(req("GET", "/etc/passwd")[0], 404)
        self.assertEqual(req("POST", "/graph.json")[0], 405)
        self.assertEqual(req("DELETE", "/")[0], 405)
        self.assertEqual(req("GET", "/", host="evil.example")[0], 403)
        self.assertEqual(srv.server_address[0], "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
