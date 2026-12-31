"""store(FTS5 · 잠금 · fts_pending · handoff · UTC) · writer · secrets 테스트."""

from __future__ import annotations

import os
import sqlite3
import unittest
from pathlib import Path

from _support import IsolatedTestCase

from arodam import _paths, secrets
from arodam.store import KnowledgeStore, chunk_body, parse_note
from arodam.writer import InboxWriter, list_inbox, normalize_device_name


class TestNoteParsing(unittest.TestCase):
    def test_parse_and_chunk(self):
        text = IsolatedTestCase.note("n1", "# 제목\n내용\n```\n# 코드 안 헤딩\n```\n## 둘째\n끝")
        fm, body, line, errs = parse_note(text)
        self.assertEqual(errs, [])
        self.assertEqual(fm["name"], "n1")
        self.assertEqual(fm["description"], "n1 설명")
        self.assertEqual(fm["tags"], ["t"])
        chunks = chunk_body(body, line)
        self.assertEqual([c["heading"] for c in chunks], ["제목", "둘째"])
        self.assertTrue(text.split("\n")[chunks[0]["line_start"] - 1].startswith("# 제목"))

    def test_long_section_is_split(self):
        body = "# h\n" + "\n".join("가나다라마바사 " * 10 for _ in range(60))
        chunks = chunk_body(body, 1, max_chars=500)
        self.assertGreater(len(chunks), 3)
        self.assertTrue(all(len(c["body"]) <= 600 for c in chunks))


class TestStore(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain()
        self.write_profiles(self.cloud)
        self.cfg = self.load_cfg()
        self.kb = self.cfg.kb_root
        (self.kb / "01_memory" / "alpha.md").write_text(
            self.note("alpha", "# 배포 절차\n빌드 후 wheel을 만든다. [[beta]]", tags=("deploy", "빌드")), encoding="utf-8")
        (self.kb / "01_memory" / "beta.md").write_text(
            self.note("beta", "# 참고\nFTS5 trigram 색인", scope="common"), encoding="utf-8")
        self.store = KnowledgeStore.from_config(self.cfg)
        self.addCleanup(self.store.close)

    def test_reindex_search_read(self):
        res = self.store.reindex()
        self.assertEqual(res["added"], 2)
        self.assertEqual(res["errors"], [])
        hits = self.store.search("wheel")
        self.assertEqual(hits[0]["name"], "alpha")
        self.assertEqual(self.store.search("빌드")[0]["name"], "alpha")   # 2글자 → LIKE 경로
        self.assertEqual(self.store.search("trigram", scope="common")[0]["name"], "beta")
        # shared_scopes("common")는 다른 스코프 검색 시 자동 포함되고, 비공유 스코프는 격리된다
        self.assertEqual(self.store.search("trigram", scope="work")[0]["name"], "beta")
        self.assertEqual(self.store.search("wheel", scope="other"), [])
        r = self.store.read("alpha")
        self.assertIn("배포 절차", r["text"])
        self.assertEqual(self.store.reindex()["added"], 0)
        notes = {n["name"]: n for n in self.store.list_notes()}
        self.assertEqual(notes["alpha"]["links"], ["beta"])

    def test_readme_not_indexed_and_db_local(self):
        self.store.reindex()
        rels = [n["rel_path"] for n in self.store.list_notes()]
        self.assertNotIn("README.md", rels)
        self.assertTrue(str(self.cfg.db_path).startswith(str(self.arodam_home)))

    def test_refuses_sqlite_in_sync_dir(self):
        st = KnowledgeStore(self.kb, self.kb / "index.sqlite")
        with self.assertRaises(_paths.SyncDirError):
            st.open()
        st2 = KnowledgeStore(self.kb, self.tmp / "Google Drive" / "i.sqlite")
        with self.assertRaises(_paths.SyncDirError):
            st2.open()

    def test_handoff_only_in_inbox(self):
        (self.kb / "01_memory" / "bad.md").write_text(self.note("bad", ntype="handoff"), encoding="utf-8")
        (self.kb / "_inbox" / "ok.md").write_text(self.note("okh", ntype="handoff"), encoding="utf-8")
        res = self.store.reindex()
        reasons = {e["rel_path"]: e["reason"] for e in res["errors"]}
        self.assertIn("01_memory/bad.md", reasons)
        self.assertIn("handoff", reasons["01_memory/bad.md"])
        names = [n["name"] for n in self.store.list_notes()]
        self.assertIn("okh", names)
        self.assertNotIn("bad", names)

    def test_utc_storage(self):
        (self.kb / "_inbox" / "t.md").write_text(
            self.note("tz", extra="created_at: \"2026-12-14T18:30:00+09:00\"\n"), encoding="utf-8")
        self.store.reindex()
        conn = sqlite3.connect(str(self.cfg.db_path))
        try:
            created, indexed = conn.execute("SELECT created_at, indexed_at FROM docs WHERE name='tz'").fetchone()
            last = conn.execute("SELECT value FROM meta WHERE key='last_indexed_at'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(created, "2026-12-14T09:30:00Z")
        self.assertTrue(indexed.endswith("Z"))
        self.assertTrue(last.endswith("Z"))

    def test_fts_pending_resume(self):
        self.store.reindex()
        conn = self.store.open()
        conn.execute("DELETE FROM chunks_fts")          # 중단된 색인으로 FTS가 비었다고 가정
        conn.execute("UPDATE meta SET value='1' WHERE key='fts_pending'")
        conn.commit()
        self.assertEqual(self.store.search("wheel"), [])
        res = self.store.reindex()
        self.assertTrue(res["resumed"])
        self.assertTrue(res["full"])
        self.assertEqual(self.store.search("wheel")[0]["name"], "alpha")
        self.assertEqual(self.store.stats()["fts_pending"], "0")

    def test_lock_busy_skips(self):
        lk = _paths.FileLock(self.cfg.kb_lock_path)
        self.assertTrue(lk.try_acquire())
        try:
            res = self.store.reindex(lock_timeout=0.1)
            self.assertTrue(res["skipped_locked"])
        finally:
            lk.release()
        self.assertFalse(self.store.reindex()["skipped_locked"])

    def test_heartbeat_called_during_batches(self):
        for i in range(60):
            (self.kb / "01_memory" / f"n{i}.md").write_text(self.note(f"n{i}"), encoding="utf-8")
        calls = []
        orig = _paths.FileLock.heartbeat

        def spy(lock):
            calls.append(lock.path.name)
            orig(lock)

        _paths.FileLock.heartbeat = spy
        try:
            self.store.reindex()
        finally:
            _paths.FileLock.heartbeat = orig
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(set(calls), {"arodam_index.lock"})

    def test_conflict_copy_ignored_and_errors_reported(self):
        (self.kb / "01_memory" / "alpha (1).md").write_text(self.note("alpha-dup"), encoding="utf-8")
        (self.kb / "01_memory" / "broken.md").write_text("no frontmatter", encoding="utf-8")
        res = self.store.reindex()
        self.assertIn("01_memory/broken.md", [e["rel_path"] for e in res["errors"]])
        self.assertNotIn("alpha-dup", [n["name"] for n in self.store.list_notes()])


class TestWriter(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain()
        self.write_profiles(self.cloud, device_name="노트북-1")
        self.cfg = self.load_cfg()
        self.w = InboxWriter.from_config(self.cfg)

    def _save(self, **kw):
        args = dict(topic="Build Tips", description="빌드 팁", body="wheel 빌드는 로컬에서", scope="work",
                    note_type="procedure", tags=["build"])
        args.update(kw)
        return self.w.save(**args)

    def test_save_creates_immutable_ulid_file(self):
        r = self._save()
        info = _paths.parse_inbox_filename(r["filename"])
        self.assertIsNotNone(info)
        self.assertEqual(info["device"], "노트북-1")
        self.assertEqual(info["topic"], "build-tips")
        text = (self.cfg.kb_root / r["rel_path"]).read_text(encoding="utf-8")
        self.assertIn("provenance: agent", text)
        self.assertRegex(text, r"created_at: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
        r2 = self._save(body="두 번째 본문")
        self.assertLess(r["filename"], r2["filename"], "ULID 파일명은 시간순이어야 합니다")
        listing = list_inbox(self.cfg.kb_root)
        self.assertEqual(listing["items"][0]["filename"], r2["filename"])

    def test_duplicate_body_and_limits(self):
        self._save()
        with self.assertRaises(ValueError):
            self._save()
        with self.assertRaises(ValueError):
            self._save(scope="nope", body="x1")
        with self.assertRaises(ValueError):
            self._save(note_type="template", body="x2")
        with self.assertRaises(ValueError):
            self._save(topic="handoff-x", body="x3")
        with self.assertRaises(ValueError):
            self._save(provenance="bogus", body="x4")
        with self.assertRaises(ValueError):
            self._save(tags=["a,b"], body="x5")

    def test_handoff_prefix_and_provenance(self):
        r = self._save(note_type="handoff", topic="db migration", body="다음 기기에서 이어서", provenance="external_doc")
        self.assertTrue(_paths.parse_inbox_filename(r["filename"])["topic"].startswith("handoff-"))
        self.assertEqual(r["provenance"], "external_doc")

    def test_device_name_regex(self):
        with self.assertRaises(ValueError):
            normalize_device_name("my_pc")
        self.assertEqual(normalize_device_name("\u1100\u1161-1"), "가-1")
        with self.assertRaises(ValueError):
            InboxWriter(self.cfg.kb_root, device_name="a_b", valid_scopes=["work"])

    def test_secret_blocking(self):
        fake_key = "AKIA" + "ABCDEFGHIJKLMNOP"
        with self.assertRaises(ValueError) as cm:
            self._save(body=f"key is {fake_key}")
        self.assertNotIn(fake_key, str(cm.exception))
        with self.assertRaises(ValueError):
            self._save(body="password = Hunter2xyz!")
        self.assertTrue(self._save(body="password: <your-password>")["filename"])

    def test_read_only_blocks(self):
        w = InboxWriter(self.cfg.kb_root, device_name="d", valid_scopes=["work"], read_only_reason="old")
        with self.assertRaises(ValueError):
            w.save(topic="t", description="d", body="b", scope="work", note_type="case", tags=["x"])

    def test_missing_inbox_is_runtime_error_without_deletion(self):
        w = InboxWriter(self.tmp / "nowhere", device_name="d", valid_scopes=["work"])
        with self.assertRaises(RuntimeError):
            w.save(topic="t", description="d", body="b", scope="work", note_type="case", tags=["x"])


class TestSecrets(IsolatedTestCase):
    def test_rules_and_extra_patterns(self):
        f, _ = secrets.scan_secrets([("body", "ghp_" + "a" * 36)])
        self.assertEqual(f[0]["rule"], "github_token")
        f, _ = secrets.scan_secrets([("body", "url?token=abcdef123456")])
        self.assertIn("url_query_secret", {x["rule"] for x in f})
        f, _ = secrets.scan_secrets([("body", "비밀번호: qwer1234!!")])
        self.assertEqual(f[0]["rule"], "assignment_ko")
        f, _ = secrets.scan_secrets([("body", "token = ${ENV_TOKEN}")])
        self.assertEqual(f, [])
        f, _ = secrets.scan_secrets([("body", "line1\nPROJ-SECRET-42")], extra_patterns=[r"PROJ-SECRET-\d+"])
        self.assertEqual((f[0]["rule"], f[0]["line"]), ("extra_0", 2))

    def test_provider_values(self):
        ps = secrets.ProviderSet([("p", lambda: ["s3cr3t-value-xyz", "short"])])
        f, _ = secrets.scan_secrets([("body", "use s3cr3t-value-xyz here")], providers=ps)
        self.assertEqual(f[0]["rule"], "provider_value")
        f, _ = secrets.scan_secrets([("body", "short only")], providers=ps)
        self.assertEqual(f, [])
        broken = secrets.ProviderSet.from_module_paths([("x", "no_such_module_abc:fn")])
        self.assertEqual(len(broken), 0)
        _f, warns = secrets.scan_secrets([("body", "hello")], providers=broken)
        self.assertTrue(warns)

    def test_writer_uses_local_provider(self):
        mod_dir = self.tmp / "provmods"
        mod_dir.mkdir()
        (mod_dir / "prov_mod_abc.py").write_text("def values():\n    return ['local-only-secret-1']\n", encoding="utf-8")
        import sys

        sys.path.insert(0, str(mod_dir))
        self.addCleanup(lambda: sys.path.remove(str(mod_dir)))
        cloud = self.make_brain()
        self.write_profiles(cloud, secret_providers=["prov"],
                            plugin_cache={"secret_providers": {"prov": "prov_mod_abc:values"}})
        cfg = self.load_cfg()
        w = InboxWriter.from_config(cfg)
        with self.assertRaises(ValueError):
            w.save(topic="t", description="d", body="it is local-only-secret-1", scope="work",
                   note_type="case", tags=["x"])


if __name__ == "__main__":
    unittest.main()
