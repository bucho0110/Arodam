"""_paths · config · profiles · v0.8 상위 호환 · 로컬 전용 플러그인 활성화 테스트."""

from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path

from _support import IsolatedTestCase

from arodam import _paths, config, plugins
from arodam.plugins.general import GeneralPlugin, is_prior_ref_path, is_toc_file


class TestPaths(IsolatedTestCase):
    def test_arodam_home_env_has_priority(self):
        self.assertEqual(_paths.arodam_home(), self.arodam_home)
        self.assertEqual(_paths.cache_root(), self.arodam_home / "cache")
        env = {"USERPROFILE": str(self.home), "HOME": str(self.home), "LOCALAPPDATA": str(self.tmp / "lad")}
        if os.name == "nt":
            self.assertEqual(_paths.cache_root(env), self.tmp / "lad" / "arodam" / "cache")
        else:
            self.assertEqual(_paths.cache_root(env), self.home / ".arodam" / "cache")
        self.assertEqual(_paths.arodam_home(env), self.home / ".arodam")

    def test_brain_id_is_stable_and_cache_dir_validated(self):
        a = _paths.brain_id(self.tmp / "x")
        self.assertEqual(a, _paths.brain_id(str(self.tmp / "x") + os.sep))
        self.assertRegex(a, r"^[0-9a-f]{12}$")
        with self.assertRaises(ValueError):
            _paths.cache_dir("../evil")

    @unittest.skipUnless(os.name == "nt", "Google Drive 미러링 DB 탐지는 Windows 전용")
    def test_discover_gdrive_mirror_from_drivefs_db(self):
        import sqlite3

        mirror = self.tmp / "MyMirror Drive"
        mirror.mkdir()
        gone = self.tmp / "gone"
        db_dir = Path(os.environ["LOCALAPPDATA"]).joinpath("Google", "DriveFS")
        db_dir.mkdir(parents=True)
        con = sqlite3.connect(str(db_dir / "root_preference_sqlite.db"))
        con.execute("CREATE TABLE roots (root_id INTEGER PRIMARY KEY, title TEXT, last_seen_absolute_path TEXT NOT NULL)")
        con.executemany("INSERT INTO roots (title, last_seen_absolute_path) VALUES (?, ?)",
                        [("Google Drive", str(mirror)), ("old", str(gone)), ("rel", "relative/path")])
        con.commit()
        con.close()
        found = _paths.discover_cloud_roots(dict(os.environ), drive_letters=())
        mirrors = [Path(f["path"]) for f in found if f["kind"] == "gdrive_mirror"]
        self.assertEqual(mirrors, [mirror], "실존하는 절대경로만 · 격리 환경(ARODAM_HOME)에서는 드라이브 스캔 없음")
        # DB가 깨져 있어도 예외 없이 건너뛴다
        (db_dir / "root_preference_sqlite.db").write_bytes(b"not a database")
        found = _paths.discover_cloud_roots(dict(os.environ), drive_letters=())
        self.assertFalse(any(f["kind"] == "gdrive_mirror" for f in found))

    def test_quickstart_skips_gdrive_shared_candidate(self):
        from arodam import cli

        (self.home / "Google Drive" / _paths.GDRIVE_SHORTCUT_DIR).mkdir(parents=True)
        (self.home / "Dropbox").mkdir()
        logs = []
        answers = iter([str(self.tmp / "Brain"), "", "", ""])
        rc = cli.run_quickstart(no_open=True, input_fn=lambda _p: next(answers, ""), out_fn=logs.append)
        self.assertEqual(rc, 0, "\n".join(logs))
        text = "\n".join(logs)
        self.assertIn("dropbox:", text)
        self.assertNotIn(_paths.GDRIVE_SHORTCUT_DIR, text)

    def test_discover_cloud_roots_fake_home(self):
        h = self.home
        (h / "Google Drive" / "My Drive").mkdir(parents=True)
        (h / "Google Drive" / _paths.GDRIVE_SHORTCUT_DIR).mkdir(parents=True)
        (h / "OneDrive - Contoso").mkdir()
        (h / "Dropbox").mkdir()
        (h / "iCloudDrive").mkdir()
        (h / "Sync").mkdir()
        od = self.tmp / "od_env"
        od.mkdir()
        dbx = self.tmp / "dbx_custom"
        dbx.mkdir()
        appdata = Path(os.environ["APPDATA"]) / "Dropbox"
        appdata.mkdir(parents=True)
        (appdata / "info.json").write_text(json.dumps({"personal": {"path": str(dbx)}}), encoding="utf-8")
        env = dict(os.environ, OneDrive=str(od))
        found = _paths.discover_cloud_roots(env, drive_letters=())
        kinds = {(f["kind"], Path(f["path"]).name) for f in found}
        self.assertIn(("gdrive", "My Drive"), kinds)
        self.assertIn(("gdrive_shared", _paths.GDRIVE_SHORTCUT_DIR), kinds)
        self.assertIn(("onedrive", "od_env"), kinds)
        self.assertIn(("onedrive", "OneDrive - Contoso"), kinds)
        self.assertIn(("dropbox", "dbx_custom"), kinds)
        self.assertIn(("dropbox", "Dropbox"), kinds)
        self.assertIn(("icloud", "iCloudDrive"), kinds)
        self.assertIn(("syncthing", "Sync"), kinds)

    def test_sync_dir_reason(self):
        self.assertIsNotNone(_paths.sync_dir_reason(self.tmp / "Google Drive" / "x.sqlite"))
        self.assertIsNotNone(_paths.sync_dir_reason(self.tmp / _paths.GDRIVE_SHORTCUT_DIR / "abc" / "x"))
        self.assertIsNotNone(_paths.sync_dir_reason(self.tmp / "cloud" / "a.db", extra_roots=[self.tmp / "cloud"]))
        st = self.tmp / "st"
        (st / ".stfolder").mkdir(parents=True)
        self.assertEqual(_paths.sync_dir_reason(st / "deep" / "x.db"), "marker:syncthing")
        self.assertIsNone(_paths.sync_dir_reason(self.tmp / "local" / "x.db"))
        self.assertEqual(_paths.sync_dir_reason(self.tmp / "od" / "x", env={"OneDrive": str(self.tmp / "od")}), "onedrive_env")

    def test_conflict_copy_patterns(self):
        for nm in ("a (1).md", "a.sync-conflict-20260101-101010-ABC.md", "a (conflicted copy 2026-01-01).md",
                   "a (Conflict 1).md", "노트 (충돌 1).md"):
            self.assertTrue(_paths.is_conflict_copy(nm), nm)
        for nm in ("a.md", "chapter (2024).md", "conflict-resolution.md"):
            self.assertFalse(_paths.is_conflict_copy(nm), nm)

    def test_utc_conversion_and_ulid(self):
        self.assertEqual(_paths.to_utc_iso("2026-12-14T18:30:00+09:00"), "2026-12-14T09:30:00Z")
        self.assertEqual(_paths.to_utc_iso("2026-12-14T09:30:00Z"), "2026-12-14T09:30:00Z")
        self.assertIsNone(_paths.to_utc_iso("not a date"))
        self.assertTrue(_paths.utc_now_iso().endswith("Z"))
        a = _paths.ulid_new(1_700_000_000.0)
        b = _paths.ulid_new(1_700_000_001.0)
        self.assertLess(a, b)
        self.assertAlmostEqual(_paths.ulid_epoch(a), 1_700_000_000.0, places=2)
        self.assertEqual(len(a), 26)

    def test_safe_join(self):
        self.assertIsNone(_paths.safe_join(self.tmp, "../x"))
        self.assertIsNone(_paths.safe_join(self.tmp, "/etc/passwd"))
        self.assertIsNone(_paths.safe_join(self.tmp, "C:/x"))
        self.assertEqual(_paths.safe_join(self.tmp, "a/b.md"), self.tmp / "a" / "b.md")

    def test_file_lock_heartbeat_and_stale(self):
        lp = self.tmp / "l" / "x.lock"
        a = _paths.FileLock(lp, stale_sec=0.5)
        self.assertTrue(a.try_acquire())
        b = _paths.FileLock(lp, stale_sec=0.5)
        self.assertFalse(b.try_acquire())
        old = time.time() - 100
        os.utime(lp, (old, old))
        a.heartbeat()
        self.assertGreater(lp.stat().st_mtime, old + 50)
        self.assertFalse(b.try_acquire())
        os.utime(lp, (old, old))
        self.assertTrue(b.try_acquire(), "heartbeat가 끊긴 잠금은 stale로 회수되어야 합니다")
        b.release()
        self.assertFalse(lp.exists())


class TestConfig(IsolatedTestCase):
    def test_defaults_and_cache_location(self):
        cloud = self.make_brain()
        self.write_profiles(cloud)
        cfg = self.load_cfg()
        self.assertEqual(cfg.server_name, "arodam")
        self.assertEqual(cfg.tool_prefix, "arodam_")
        self.assertEqual([s["id"] for s in cfg.scopes], ["work", "personal", "common"])
        self.assertEqual(cfg.scope_enum, ["work", "personal", "common"])
        self.assertEqual(cfg.cache_dir, self.arodam_home / "cache" / cfg.brain)
        self.assertEqual(cfg.rules_cache_path.name, "routing_rules.cache.json")
        self.assertEqual(cfg.kb_lock_path.name, "arodam_index.lock")
        self.assertEqual(cfg.manuals_lock_path.name, "manuals_index.lock")
        self.assertEqual(cfg.domain_plugin, "general")
        self.assertEqual(cfg.device_name, "dev-a")
        self.assertEqual(cfg.source, "active_profile")

    def test_no_brain_is_config_error(self):
        with self.assertRaises(config.ConfigError):
            self.load_cfg()

    def test_marker_resolution(self):
        cloud = self.make_brain()
        cfg = config.load_config(cwd=str(cloud / "KNOWLEDGE" / "01_memory"))
        self.assertEqual(cfg.source, "marker")
        self.assertEqual(cfg.cloud_root.resolve(), cloud.resolve())

    def test_v08_manifest_upward_compatible(self):
        cloud = self.make_brain(
            server_name="kb", tool_prefix="kb_", domain_plugin="acme_domain",
            scopes=[{"id": "Alpha", "color": "#38bdf8"}, {"id": "Beta"}, {"id": "common"}],
            legacy_field={"nested": [1, 2]}, min_writer_version="0.0.0",
        )
        self.write_profiles(cloud, index_dir=str(self.tmp / "idx"), writable_canonical=True,
                            queue_dir=str(self.tmp / "q"), label="old profile")
        cfg = self.load_cfg()
        self.assertEqual(cfg.tool_name("search"), "kb_search")
        self.assertEqual(cfg.server_name, "kb")
        self.assertIn("legacy_field", cfg.manifest_extra)
        self.assertEqual(cfg.manifest_extra["legacy_field"], {"nested": [1, 2]})
        self.assertEqual(cfg.cache_dir, self.tmp / "idx")
        self.assertEqual(cfg.domain_plugin, "general")
        self.assertTrue(any("acme_domain" in w for w in cfg.warnings))
        self.assertTrue(cfg.writable_canonical)
        self.assertEqual(cfg.scope_enum, ["Alpha", "Beta", "common"])

    def test_manifest_rejects_absolute_paths_and_bad_values(self):
        with self.assertRaises(config.ConfigError):
            config.validate_manifest({"doc_roots": ["C:/abs"]})
        with self.assertRaises(config.ConfigError):
            config.validate_manifest({"doc_roots": ["../up"]})
        with self.assertRaises(config.ConfigError):
            config.validate_manifest({"custom": {"p": "C:\\x"}})
        with self.assertRaises(config.ConfigError):
            config.validate_manifest({"scopes": [{"id": "constructor"}]})
        with self.assertRaises(config.ConfigError):
            config.validate_manifest({"extra_secret_patterns": ["("]})
        with self.assertRaises(config.ConfigError):
            config.validate_manifest({"min_reader_version": "x"})

    def test_release_candidate_version_is_accepted(self):
        for v in ("1.0.0", "1.0.0rc2", "1.0.0-rc.2", "1.2.3+local"):
            self.assertEqual(config.parse_semver(v)[:1], (1,), v)
        self.assertFalse(config.version_lt("1.0.0rc2", "0.9.0"), "공개 전 시험판도 기존 매니페스트를 연다")
        for v in ("1.0", "1.0.0rc", "1.0.0x2", ""):
            with self.assertRaises(config.ConfigError):
                config.parse_semver(v)

    def test_reader_writer_versions(self):
        cloud = self.make_brain(min_reader_version="9.0.0", min_writer_version="9.0.0")
        self.write_profiles(cloud, writable_canonical=True)
        cfg = self.load_cfg()
        self.assertIsNotNone(cfg.reader_error)
        self.assertFalse(cfg.write_allowed)
        self.assertFalse(cfg.writable_canonical)
        with self.assertRaises(config.ConfigVersionError):
            config.assert_reader_compatible(cfg)

    def test_plugin_activation_only_from_local_profile(self):
        mod_dir = self.tmp / "plugmods"
        mod_dir.mkdir()
        (mod_dir / "acme_plugin_mod.py").write_text(
            "from arodam.plugins import DomainPlugin, base_meta\n"
            "class Acme(DomainPlugin):\n"
            "    name = 'acme'\n"
            "    categories = ('acme_docs',)\n"
            "    def classify(self, rel_path):\n"
            "        return base_meta('acme_docs')\n",
            encoding="utf-8",
        )
        sys.path.insert(0, str(mod_dir))
        self.addCleanup(lambda: sys.path.remove(str(mod_dir)))
        # 매니페스트만 요청 → 비활성(general) + 경고
        cloud = self.make_brain(domain_plugin="acme")
        self.write_profiles(cloud)
        cfg = self.load_cfg()
        self.assertEqual(cfg.domain_plugin, "general")
        self.assertTrue(cfg.warnings)
        # 로컬 프로필 요청 + 캐시 없음 → general 강등
        self.write_profiles(cloud, domain_plugin="acme")
        cfg = self.load_cfg()
        self.assertEqual(cfg.domain_plugin, "general")
        self.assertTrue(any("general" in w for w in cfg.warnings))
        # 로컬 프로필 요청 + 캐시된 모듈 경로 → 활성
        self.write_profiles(cloud, domain_plugin="acme", plugin_cache={"plugins": {"acme": "acme_plugin_mod:Acme"}})
        cfg = self.load_cfg()
        self.assertEqual(cfg.domain_plugin, "acme")
        warns = []
        pl = plugins.plugin_for_config(cfg, warns)
        self.assertEqual(pl.name, "acme")
        self.assertEqual(warns, [])
        # 캐시 경로가 깨졌으면 로드 시 general 강등
        bad = plugins.load_plugin("acme", "no_such_mod_xyz:Thing", warn=warns.append)
        self.assertIsInstance(bad, GeneralPlugin)
        self.assertTrue(warns)

    def test_secret_providers_local_only(self):
        cloud = self.make_brain(secret_providers=["remote"])
        self.write_profiles(cloud, secret_providers=["local"],
                            plugin_cache={"secret_providers": {"local": "mod_x:fn"}})
        cfg = self.load_cfg()
        self.assertEqual(cfg.secret_providers, [("local", "mod_x:fn")])
        self.assertTrue(any("매니페스트" in w for w in cfg.warnings))

    def test_profile_validation(self):
        cloud = self.make_brain()
        self.write_profiles(cloud, device_name="bad_name")
        with self.assertRaises(config.ConfigError):
            self.load_cfg()
        self.write_profiles(cloud, device_name="ok-name")
        self.write_profiles(cloud, plugin_cache={"plugins": {"x": "not a path"}})
        with self.assertRaises(config.ConfigError):
            self.load_cfg()

    def test_save_profiles_refuses_sync_dir(self):
        with self.assertRaises(_paths.SyncDirError):
            config.save_profiles(self.tmp / "Google Drive" / "h", {"profiles": {}})
        p = config.save_profiles(self.arodam_home, {"profiles": {}, "keep_me": 1})
        self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["keep_me"], 1)

    def test_device_name_rule(self):
        for ok in ("dev-a", "노트북.1", "PC-2"):
            self.assertTrue(config.is_valid_device_name(ok), ok)
        for bad in ("a_b", "", "x" * 33, "a b", "a/b"):
            self.assertFalse(config.is_valid_device_name(bad), bad)
        self.assertTrue(config.is_valid_device_name("\u1100\u1161"))  # NFD '가' → NFC 정규화 후 허용
        self.assertTrue(config.is_valid_device_name(config.default_device_name()))


class TestGeneralPlugin(unittest.TestCase):
    def test_prior_and_toc_rules(self):
        self.assertTrue(is_prior_ref_path("docs/old/a.md"))
        self.assertTrue(is_prior_ref_path("docs/구버전/a.md"))
        self.assertTrue(is_prior_ref_path("docs/manual(구버전).md"))
        self.assertTrue(is_prior_ref_path("docs/legacy_api/a.md"))
        self.assertFalse(is_prior_ref_path("docs/threshold/folder.md"))
        self.assertFalse(is_prior_ref_path("docs/이전설치/a.md"))
        self.assertFalse(is_prior_ref_path("docs/golden.md"))
        self.assertTrue(is_toc_file("docs/README.md"))
        self.assertTrue(is_toc_file("docs/00_INDEX_tools.md"))
        p = GeneralPlugin()
        self.assertEqual(p.classify("docs/a.md")["version_role"], "current")
        self.assertEqual(p.strip_particles("설치에서"), "설치")
        self.assertEqual(p.strip_particles("가"), "가")
        self.assertTrue(p.want_prior_comparison("이전 버전과 비교"))
        self.assertEqual(p.extract_codes("anything"), [])


if __name__ == "__main__":
    unittest.main()
