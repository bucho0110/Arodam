"""v0.9.6(v1.0 직전 소크본) 테스트: 상위 schema 가드 · 설치기 창 유지 · 공개 URL 통일 · v1.0 동결 범위 · 패키지 메타데이터."""

from __future__ import annotations

import email
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Tuple

from _support import ROOT, IsolatedTestCase

import arodam
from arodam import config, doctor

NEW_REPO = "https://github.com/bucho0110/Arodam"
OLD_REPO_PATH = "bucho0110/arodam-atlas"
RAW_ASSETS = "https://raw.githubusercontent.com/bucho0110/Arodam/main/docs/assets/"
LICENSE_ID = "LicenseRef-BUCHO-Free-Public-Arodam-1.0"


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def tree_state(root: Path) -> Dict[str, Any]:
    """폴더 전체의 (상대경로 → 내용) 스냅샷: 어떤 파일도 생기거나 바뀌지 않았는지 비교한다."""
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None) for p in sorted(root.rglob("*"))}


class TestFutureSchemaGuard(IsolatedTestCase):
    def future_brain(self, schema: int, **manifest: Any) -> Path:
        cloud = self.make_brain(schema=schema, **manifest)
        self.write_profiles(cloud, writable_canonical=True)
        return cloud

    def load_allowed(self) -> Any:
        return config.load_config(cwd=str(self.tmp), allow_reader_error=True)

    def test_supported_maximum_is_one(self):
        self.assertEqual(config.MAX_SUPPORTED_SCHEMA, 1)
        self.assertLessEqual(config.CONFIG_SCHEMA, config.MAX_SUPPORTED_SCHEMA)

    def test_future_schema_refused_by_default(self):
        for schema in (2, 99):
            with self.subTest(schema=schema):
                self.future_brain(schema)
                with self.assertRaises(config.ConfigVersionError) as cm:
                    self.load_cfg()
                self.assertIn(f"schema {schema}", str(cm.exception))
                self.assertIn("업그레이드", str(cm.exception))
                self.assertIn("upgrade", str(cm.exception))

    def test_future_schema_refused_on_every_lookup_path(self):
        cloud = self.future_brain(2)
        with self.assertRaises(config.ConfigVersionError):
            config.load_config(profile="main", cwd=str(self.tmp))
        with self.assertRaises(config.ConfigVersionError):
            config.load_config(config_path=cloud / config.MANIFEST_NAME)
        with self.assertRaises(config.ConfigVersionError):
            config.load_config(cwd=str(cloud / "KNOWLEDGE"))
        # 구 이름 매니페스트 폴백으로도 우회할 수 없다
        (cloud / config.MANIFEST_NAME).rename(cloud / config.LEGACY_MANIFEST_NAME)
        with self.assertRaises(config.ConfigVersionError):
            config.load_config(profile="main", cwd=str(self.tmp))

    def test_allow_reader_error_reports_and_doctor_fails(self):
        for schema in (2, 99):
            with self.subTest(schema=schema):
                self.future_brain(schema)
                cfg = self.load_allowed()
                self.assertIn(f"schema {schema}", cfg.reader_error)
                self.assertIn(f"schema {schema}", cfg.read_only_reason)
                self.assertFalse(cfg.write_allowed)
                self.assertIs(cfg.writable_canonical, False)
                with self.assertRaises(config.ConfigVersionError):
                    config.assert_reader_compatible(cfg)
                rep = doctor.run_doctor(cfg)
                check = {c["name"]: c for c in rep["checks"]}["config_version"]
                self.assertEqual(check["status"], "fail")
                self.assertIn(f"schema {schema}", check["summary"])
                self.assertEqual(rep["status"], "fail")

    def test_future_schema_with_changed_field_shapes(self):
        # 상위 형식은 기존 키의 모양도 바꿀 수 있다: 형식 오류가 아니라 업그레이드 안내가 나와야 한다
        self.future_brain(2, scopes={"work": {}}, min_reader_version=2)
        with self.assertRaises(config.ConfigVersionError):
            self.load_cfg()
        cfg = self.load_allowed()
        self.assertFalse(cfg.write_allowed)
        self.assertEqual(doctor.check_config_version(cfg)["status"], "fail")

    def test_cli_doctor_reports_and_other_commands_stop_without_writes(self):
        cloud = self.future_brain(2)
        before = tree_state(cloud)
        r = self.run_py(["-m", "arodam", "doctor", "--json"])
        self.assertEqual(r.returncode, 1, r.stderr.decode("utf-8", "replace"))
        checks = {c["name"]: c["status"] for c in json.loads(r.stdout.decode("utf-8"))["checks"]}
        self.assertEqual(checks["config_version"], "fail")
        for args in (["reindex"], ["serve"], ["add-root", str(cloud / "docs")], ["atlas"]):
            with self.subTest(args=args[0]):
                r = self.run_py(["-m", "arodam", *args])
                err = r.stderr.decode("utf-8", "replace")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("schema 2", err)
                self.assertNotIn("Traceback", err)
        self.assertEqual(tree_state(cloud), before)

    def test_init_refuses_before_creating_anything(self):
        cloud = self.tmp / "cloud" / "newer"
        cloud.mkdir(parents=True)
        (cloud / config.MANIFEST_NAME).write_text(json.dumps({"schema": 2}), encoding="utf-8")
        before = tree_state(cloud)
        r = self.run_py(["-m", "arodam", "init", "--knowledge-dir", str(cloud / "KNOWLEDGE"),
                         "--non-interactive", "--force-coexist"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("schema 2", r.stderr.decode("utf-8", "replace"))
        self.assertEqual(tree_state(cloud), before, "상위 schema 브레인에는 폴더·파일을 만들지 않는다")
        self.assertFalse((self.arodam_home / "profiles.json").exists(), "프로필도 만들지 않는다")

    def test_manifest_edit_rechecks_schema_before_writing(self):
        from arodam import cli

        cloud = self.make_brain()
        self.write_profiles(cloud, writable_canonical=True)
        cfg = self.load_cfg()
        mp = cloud / config.MANIFEST_NAME
        data = json.loads(mp.read_text(encoding="utf-8"))
        data["schema"] = 2  # 설정을 읽은 뒤 다른 PC가 형식을 올린 상황
        mp.write_text(json.dumps(data), encoding="utf-8")
        before = mp.read_bytes()

        def mutate(d: Dict[str, Any]) -> bool:
            d["name"] = "changed"
            return True

        with self.assertRaises(config.ConfigVersionError):
            cli._manifest_inplace(cfg, mutate)
        self.assertEqual(mp.read_bytes(), before)

    def test_schema_one_and_min_versions_unchanged(self):
        cloud = self.make_brain(schema=1)
        self.write_profiles(cloud, writable_canonical=True)
        cfg = self.load_cfg()
        self.assertIsNone(cfg.reader_error)
        self.assertTrue(cfg.write_allowed)
        self.assertTrue(cfg.writable_canonical)
        # min_reader_version 미달은 종전대로 예외 없이 reader_error로만 남는다(쓰기 강등은 min_writer_version 담당)
        self.make_brain(schema=1, min_reader_version="9.0.0")
        cfg = self.load_cfg()
        self.assertIn("9.0.0", cfg.reader_error)
        self.assertTrue(cfg.write_allowed)

    def test_broken_schema_one_manifest_is_still_a_format_error(self):
        self.make_brain(scopes={"work": {}})
        self.write_profiles(self.tmp / "cloud" / "brain")
        with self.assertRaises(config.ConfigError) as cm:
            self.load_cfg()
        self.assertNotIsInstance(cm.exception, config.ConfigVersionError)


class TestInstallerPause(IsolatedTestCase):
    def test_ascii_line_endings_and_switches(self):
        for rel in ("installer/install.bat", "installer/install.ps1"):
            self.assertTrue(all(b < 0x80 for b in (ROOT / rel).read_bytes()), rel)
        bat = (ROOT / "installer" / "install.bat").read_bytes()
        self.assertEqual(bat.count(b"\n"), bat.count(b"\r\n"), "cmd 라벨·goto가 안전하도록 CRLF만 허용")
        ps1 = read("installer/install.ps1")
        self.assertIn("[switch]$PauseOnExit", ps1)
        self.assertIn("[switch]$NoPause", ps1)
        stop = ps1.split("function Stop-Install", 1)[1].split("\n}", 1)[0]
        self.assertIn("Wait-IfPaused", stop)
        txt = bat.decode("ascii")
        for token in ("-DryRun", "-NoPause", "ARODAM_NO_PAUSE", "pause >nul"):
            self.assertIn(token, txt)

    def run_bat(self, *args: str, path: str = "", **env: str) -> Tuple[int, str]:
        """입력 없는 파이프(닫지 않음)로 실행한다: 키를 기다리면 timeout으로 실패한다."""
        full = dict(os.environ, LOCALAPPDATA=str(self.tmp / "lad"), APPDATA=str(self.tmp / "ad"), **env)
        if "ARODAM_NO_PAUSE" not in env:
            full.pop("ARODAM_NO_PAUSE", None)
        if path:
            full["PATH"] = path
        rfd, wfd = os.pipe()  # 쓰기 끝을 열어 둬 EOF가 오지 않게 한다
        try:
            r = subprocess.run(["cmd.exe", "/d", "/c", str(ROOT / "installer" / "install.bat"), *args],
                               stdin=rfd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=full,
                               cwd=str(self.tmp), timeout=90)
        finally:
            os.close(rfd)
            os.close(wfd)
        return r.returncode, r.stdout.decode("utf-8", "replace")

    @unittest.skipUnless(os.name == "nt", "Windows 전용")
    def test_bat_never_blocks_when_told_or_redirected(self):
        missing = str(self.tmp / "no such (folder)")
        cases = {
            "dry-run": (["-DryRun", "-PythonExe", sys.executable], {}, 0),
            "dry-run last, lower case": (["-PythonExe", sys.executable, "-PathEnvFile", "", "-dryrun"], {}, 0),
            "no-pause on failure": (["-Wheelhouse", missing, "-NoPause"], {}, 2),
            "env on failure": (["-Wheelhouse", missing], {"ARODAM_NO_PAUSE": "1"}, 2),
            "redirected input on failure": (["-Wheelhouse", missing], {}, 2),
        }
        for name, (args, env, want) in cases.items():
            with self.subTest(case=name):
                rc, out = self.run_bat(*args, **env)
                self.assertEqual(rc, want, out[-2000:])
                self.assertNotIn("Press any key", out)
                if want == 0:
                    self.assertIn("Dry run finished.", out)

    @unittest.skipUnless(os.name == "nt", "Windows 전용")
    def test_bat_without_powershell_keeps_exit_code(self):
        sys32 = str(Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32")
        rc, out = self.run_bat("-NoPause", path=sys32)
        self.assertEqual(rc, 9009, out)
        self.assertIn("Windows PowerShell was not found", out)

    @unittest.skipUnless(os.name == "nt", "Windows 전용")
    def test_ps1_pause_switch_is_ignored_when_redirected(self):
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(ROOT / "installer" / "install.ps1"), "-PauseOnExit", "-Wheelhouse",
                            str(self.tmp / "missing")], stdin=subprocess.DEVNULL, capture_output=True, timeout=90)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn(b"Press Enter to close", r.stdout)


class TestPublicMetadata(unittest.TestCase):
    def test_no_old_repository_url(self):
        for rel in ("pyproject.toml", ".github/ISSUE_TEMPLATE/config.yml", "README.md", "README.ko.md"):
            self.assertNotIn(OLD_REPO_PATH, read(rel), rel)
        self.assertIn(f"{NEW_REPO}/blob/main/SECURITY.md", read(".github/ISSUE_TEMPLATE/config.yml"))

    def test_readme_image_links_and_files_exist(self):
        # README.md는 PyPI 소개글이라 절대 주소, README.ko.md는 GitHub 전용이라 비공개 상태에서도 보이는 상대 경로
        for rel, base in (("README.md", RAW_ASSETS), ("README.ko.md", "docs/assets/")):
            images = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", read(rel))
            self.assertGreaterEqual(len(images), 4, rel)
            for url in images:
                self.assertTrue(url.startswith(base), f"{rel}: {url}")
                self.assertTrue((ROOT / "docs" / "assets" / url[len(base):]).is_file(), url)

    def test_freeze_scope_documented(self):
        spec = read("docs/NOTE_FORMAT_SPEC.md")
        self.assertIn("## 7. v1.0 Stability & Freeze Scope", spec)
        scope = spec.split("## 7. v1.0 Stability & Freeze Scope", 1)[1]
        for token in ("Note frontmatter v1", "[[wikilink]]", "schema: 1", "schema > 1", "fail-closed",
                      "saegim.manifest.json", "*_search", "*_read", "*_manual", "*_save", "*_reindex", "*_inbox",
                      "additionalProperties: false", "DomainPlugin", "API_VERSION = 1", "CLI subcommands"):
            self.assertIn(token, scope, token)

    def test_freeze_scope_matches_code(self):
        import argparse

        from arodam import cli
        from arodam.plugins import API_VERSION

        scope = read("docs/NOTE_FORMAT_SPEC.md").split("**Public CLI subcommands:**", 1)[1].split("\n\n", 1)[0]
        documented = {x.split()[0] for x in re.findall(r"`([^`]+)`", scope)}
        sub = next(a for a in cli.build_parser()._actions if isinstance(a, argparse._SubParsersAction))
        self.assertEqual(set(sub.choices) - documented, set(), "문서에 없는 공개 서브커맨드")
        self.assertEqual(API_VERSION, 1)
        self.assertEqual(set(config.LOGICAL_TOOLS), {"search", "read", "manual", "save", "reindex", "inbox"})

    def test_security_supported_versions(self):
        sec = read("SECURITY.md")
        self.assertIn("0.9.x", sec)
        self.assertIn("1.x", sec)

    def test_wheel_metadata_ready_for_pypi(self):
        with tempfile.TemporaryDirectory(prefix="arodam-meta-") as td:
            src, out = Path(td) / "src_copy", Path(td) / "out"
            out.mkdir()
            shutil.copytree(ROOT / "src", src / "src", ignore=shutil.ignore_patterns("*.egg-info", "__pycache__"))
            for name in ("pyproject.toml", "README.md", "LICENSE", "NOTICE", "MANIFEST.in"):
                shutil.copyfile(ROOT / name, src / name)
            code = "import sys; from setuptools import build_meta as b; print(b.prepare_metadata_for_build_wheel(sys.argv[1]))"
            r = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", code, str(out)], cwd=str(src),
                               capture_output=True, timeout=180)
            self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-2000:])
            raw = next(out.glob("*.dist-info/METADATA")).read_bytes()
        msg = email.message_from_bytes(raw)
        self.assertEqual(msg["Name"], "arodam")
        self.assertEqual(msg["Version"], arodam.__version__)
        self.assertEqual(msg["License-Expression"], LICENSE_ID)
        self.assertEqual(sorted(msg.get_all("License-File")), ["LICENSE", "NOTICE"])
        self.assertEqual(msg["Description-Content-Type"], "text/markdown")
        self.assertGreaterEqual(tuple(int(x) for x in msg["Metadata-Version"].split(".")), (2, 4))
        # License-Expression과 옛 License 분류자를 함께 넣으면 PyPI가 업로드를 거부한다
        self.assertIsNone(msg["License"])
        self.assertFalse([c for c in msg.get_all("Classifier") if c.startswith("License ::")])
        urls = dict(u.split(", ", 1) for u in msg.get_all("Project-URL"))
        self.assertEqual(urls, {"Homepage": NEW_REPO, "Repository": NEW_REPO, "Issues": f"{NEW_REPO}/issues",
                                "Changelog": f"{NEW_REPO}/blob/main/CHANGELOG.md"})
        self.assertFalse([d for d in msg.get_all("Requires-Dist") or [] if "extra ==" not in d], "코어 의존성 0개")
        # packaging은 코어 의존성이 아니므로 있을 때만(pip 내장본 포함) PyPI와 같은 엄격 검증을 더한다
        for mod in ("packaging.metadata", "pip._vendor.packaging.metadata"):
            try:
                strict = importlib.import_module(mod)
            except ImportError:
                continue
            meta = strict.Metadata.from_email(raw, validate=True)
            self.assertEqual(str(meta.license_expression), LICENSE_ID)
            break


if __name__ == "__main__":
    unittest.main()
