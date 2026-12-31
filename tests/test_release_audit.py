"""scripts/release_audit.py 단위 테스트 + 실제 wheel 빌드 후 감사 통합 테스트.

통합 테스트의 비공개 금지어 파일은 환경변수 ``ARODAM_AUDIT_DENYLIST``로 넘긴다(없으면 합성 목록 사용).
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from _support import ROOT, IsolatedTestCase

_spec = importlib.util.spec_from_file_location("release_audit", ROOT / "scripts" / "release_audit.py")
audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit)

GIT = shutil.which("git")
SHORTCUT = "." + "shortcut-targets-by-id"  # 테스트 데이터 조립(공개 규칙 문자열)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)


@unittest.skipUnless(GIT, "git 미설치")
class TestAuditUnits(IsolatedTestCase):
    def make_repo(self, files, email="maint@users.noreply.github.com"):
        repo = self.tmp / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "Test Maint")
        git(repo, "config", "user.email", email)
        git(repo, "config", "core.autocrlf", "false")
        base = {
            "pyproject.toml": '[project]\nname = "arodam"\ndependencies = []\n',
            "LICENSE": "BUCHO 무료 공개 라이선스 (아로담 / Arodam)\n", "NOTICE": "n\n", "README.md": "r\n", "SECURITY.md": "s\n",
            "scripts/release_audit.py": "# engine\n",
        }
        for req in audit.REPO_REQUIRED:  # 필수 문서·설치기 자리표시자
            base.setdefault(req, "placeholder\n")
        base.update(files)
        for rel, text in base.items():
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return repo

    def deny(self, *patterns):
        p = self.tmp / "deny.txt"
        p.write_text("# comment\n\n" + "\n".join(patterns) + "\n", encoding="utf-8")
        return p

    def test_clean_repo_passes(self):
        repo = self.make_repo({"src/arodam/x.py": "print('ok')\n"})
        rep = audit.run_audit(repo, None, self.deny(r"\bZorblax\b"), None)
        self.assertTrue(rep.ok, rep.sections)

    def test_denylist_hits_including_untracked_and_self(self):
        repo = self.make_repo({"docs/a.md": "hello Zorblax\n", "scripts/release_audit.py": "x = 'Zorblax'\n"})
        rep = audit.run_audit(repo, None, self.deny(r"\bZorblax\b"), None)
        hits = rep.sections["leaks"]
        self.assertEqual(len(hits), 2)
        self.assertTrue(any("scripts/release_audit.py" in h for h in hits), "감사기 자신도 스캔해야 합니다")

    def test_hash_denylist(self):
        repo = self.make_repo({"a.txt": "token QuuxCorp here\n"})
        hp = self.tmp / "h.txt"
        hp.write_text(hashlib.sha256(b"quuxcorp").hexdigest() + "\n", encoding="utf-8")
        rep = audit.run_audit(repo, None, None, hp)
        self.assertEqual(len(rep.sections["leaks"]), 1)

    def test_shortcut_exception_and_folder_id(self):
        repo = self.make_repo({
            "src/arodam/_paths.py": f"X = '{SHORTCUT}'\n",
            "docs/guide.md": f"Google Drive uses {SHORTCUT} folders.\n",
            "src/arodam/other.py": f"Y = '{SHORTCUT}'\n",
            "docs/id.md": f"{SHORTCUT}/1AbCdEfGhIjKlMnOp\n",
        })
        rep = audit.run_audit(repo, None, None, None)
        leaks = rep.sections["leaks"]
        self.assertEqual(len(leaks), 2, leaks)
        self.assertTrue(any("other.py" in x and "outside-allowed" in x for x in leaks))
        self.assertTrue(any("id.md" in x and "folder-id" in x for x in leaks))

    def test_agpl_and_private_ip(self):
        ip_ok = ".".join(["192", "168", "0", "1"])
        ip_ten = ".".join(["10", "1", "2", "3"])
        ip_bad = ".".join(["192", "168", "300", "1"])
        ip_pub = ".".join(["172", "32", "0", "1"])
        repo = self.make_repo({
            "src/arodam/m.py": "import fitz\nfrom hwp5 import x\n",
            "docs/n.md": f"{ip_ok} {ip_ten} {ip_bad} {ip_pub} 127.0.0.1 v10.0.0.1234\n",
            "pyproject.toml": '[project]\nname = "arodam"\ndependencies = []\n[project.optional-dependencies]\npdf = ["pymupdf>=1"]\n',
        })
        rep = audit.run_audit(repo, None, None, None)
        self.assertEqual(len(rep.sections["agpl"]), 3, rep.sections["agpl"])
        self.assertEqual(len(rep.sections["private_ip"]), 2, rep.sections["private_ip"])

    def test_git_log_metadata(self):
        repo = self.make_repo({}, email="someone@corp.example")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "init")
        rep = audit.run_audit(repo, None, self.deny(r"Test Maint"), None)
        self.assertTrue(any("email" in x for x in rep.sections["git_log"]))
        self.assertTrue(any("denylist" in x for x in rep.sections["git_log"]))

    def test_repo_hygiene(self):
        repo = self.make_repo({"src/a.pyc": "x", "pyproject.toml": '[project]\nname="s"\ndependencies=["x"]\n'})
        rep = audit.run_audit(repo, None, None, None)
        self.assertEqual(len(rep.sections["repo_hygiene"]), 2, rep.sections["repo_hygiene"])

    def test_whitelist(self):
        rep = audit.Report()
        audit.check_whitelist("wheel", ["arodam/__init__.py", "arodam/evil.exe"], audit.WHEEL_ALLOW,
                              (r"arodam/__init__\.py", r"arodam/cli\.py"), rep)
        self.assertEqual(rep.sections["whitelist_violations"], ["wheel: arodam/evil.exe"])
        self.assertEqual(rep.sections["missing_required"], [r"wheel: arodam/cli\.py"])


@unittest.skipUnless(GIT, "git 미설치")
class TestAuditWheelIntegration(IsolatedTestCase):
    def test_build_wheel_and_audit(self):
        # 리포 파일을 임시 폴더로 복사해 빌드(리포 안에 build/ · egg-info를 남기지 않는다)
        cp = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            capture_output=True, check=True)
        src_copy = self.tmp / "src_copy"
        for rel in [x for x in cp.stdout.decode("utf-8").split("\x00") if x]:
            dst = src_copy / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, dst)
        dist = self.tmp / "dist"
        env = self.sub_env()
        env["PIP_NO_CACHE_DIR"] = "1"
        env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        b = subprocess.run([sys.executable, "-B", "-m", "pip", "wheel", "--no-build-isolation", "--no-deps",
                            str(src_copy), "-w", str(dist)], capture_output=True, env=env, cwd=str(self.tmp), timeout=300)
        self.assertEqual(b.returncode, 0, b.stderr.decode("utf-8", "replace")[-2000:])
        from arodam import __version__

        wheels = list(dist.glob(f"arodam-{__version__}-*.whl"))
        self.assertEqual(len(wheels), 1)
        deny_env = os.environ.get("ARODAM_AUDIT_DENYLIST")
        if deny_env and Path(deny_env).is_file():
            deny = Path(deny_env)
        else:
            import uuid

            deny = self.tmp / "deny.txt"
            deny.write_text("\\b" + uuid.uuid4().hex + "\\b\n", encoding="utf-8")
        r = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "release_audit.py"), "--repo", str(ROOT),
                            "--dist", str(dist), "--denylist", str(deny)], capture_output=True, env=env, timeout=300)
        out = r.stdout.decode("utf-8", "replace")
        print("\n[release_audit] " + out.strip().splitlines()[-1] + f" (denylist={'private' if deny_env else 'synthetic'})")
        self.assertEqual(r.returncode, 0, out[-3000:])
        self.assertIn("RESULT=PASS", out)


if __name__ == "__main__":
    unittest.main()
