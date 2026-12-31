"""테스트 공용 도우미: 모든 테스트를 임시 홈으로 격리한다.

ARODAM_HOME · USERPROFILE · HOME · APPDATA · LOCALAPPDATA · CLAUDE_CONFIG_DIR · CODEX_HOME를 임시 폴더로
돌리고, 실제 사용자 홈·운영 파일에는 접근하지 않는다. 서브프로세스도 같은 격리 환경을 물려받는다.
"""

from __future__ import annotations

import gc
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

ISOLATED_KEYS = ("ARODAM_HOME", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "XDG_CONFIG_HOME")
CLEARED_KEYS = ("ARODAM_PROFILE", "ARODAM_CONFIG", "CLAUDE_DESKTOP_CONFIG_DIR", "OneDrive", "OneDriveCommercial", "OneDriveConsumer", "PYTHONPATH")
STARTER = SRC / "arodam" / "starter_kit"


class IsolatedTestCase(unittest.TestCase):
    """setUp마다 새 임시 루트와 격리 환경변수를 만든다."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="arodam-test-"))
        # 정리는 setUp에서 가장 먼저 등록한다: addCleanup은 역순으로 돌므로 테스트가 등록한 close()가 먼저 실행된다.
        self.addCleanup(remove_tree, self.tmp)
        self._saved = {k: os.environ.get(k) for k in ISOLATED_KEYS + CLEARED_KEYS + ("ARODAM_ATLAS_WINDOW",)}
        os.environ["ARODAM_ATLAS_WINDOW"] = "browser"  # 시험 중에 실제 자체 창을 띄우지 않는다
        home = self.tmp / "home"
        iso = {
            "ARODAM_HOME": home / ".arodam",
            "USERPROFILE": home,
            "HOME": home,
            "APPDATA": home / "AppData" / "Roaming",
            "LOCALAPPDATA": home / "AppData" / "Local",
            "CLAUDE_CONFIG_DIR": home / ".claude",
            "CODEX_HOME": home / ".codex",
            "XDG_CONFIG_HOME": home / ".config",
        }
        for k, v in iso.items():
            Path(v).mkdir(parents=True, exist_ok=True)
            os.environ[k] = str(v)
        for k in CLEARED_KEYS:
            os.environ.pop(k, None)
        self.home = home
        self.arodam_home = iso["ARODAM_HOME"]

    def tearDown(self) -> None:
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._close_resources()

    def _close_resources(self) -> None:
        """테스트가 속성으로 들고 있는 arodam 색인·저장소·SQLite 연결을 닫는다(Windows 파일 잠금 해제)."""
        import sqlite3

        for key, obj in list(vars(self).items()):
            mod = type(obj).__module__ or ""
            if isinstance(obj, sqlite3.Connection) or (mod.startswith("arodam") and callable(getattr(obj, "close", None))):
                try:
                    obj.close()
                except Exception:  # noqa: BLE001 - 정리 단계: 이미 닫힌 객체 등은 무시하고 다음 항목으로
                    pass
                setattr(self, key, None)

    # --- 픽스처 ------------------------------------------------------------------
    def make_brain(self, name: str = "brain", doc_roots: Sequence[str] = ("docs",), **manifest: Any) -> Path:
        cloud = self.tmp / "cloud" / name
        kb = cloud / "KNOWLEDGE"
        for sub in ("01_memory", "02_templates", "_inbox"):
            (kb / sub).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(STARTER / "KNOWLEDGE" / "README.md", kb / "README.md")
        shutil.copyfile(STARTER / "KNOWLEDGE" / "routing_rules.json", kb / "routing_rules.json")
        data = json.loads((STARTER / "arodam.manifest.json").read_text(encoding="utf-8"))
        data["doc_roots"] = list(doc_roots)
        data.update(manifest)
        (cloud / "arodam.manifest.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        for r in doc_roots:
            (cloud / r).mkdir(parents=True, exist_ok=True)
        return cloud

    def write_profiles(self, cloud: Path, name: str = "main", active: bool = True, **profile: Any) -> Path:
        prof = {"cloud_root": str(cloud), "device_name": "dev-a"}
        prof.update(profile)
        path = self.arodam_home / "profiles.json"
        data: Dict[str, Any] = {"profiles": {}}
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
        data["profiles"][name] = prof
        if active:
            data["active_profile"] = name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def load_cfg(self, profile: Optional[str] = None) -> Any:
        from arodam import config

        return config.load_config(profile=profile, cwd=str(self.tmp))

    @staticmethod
    def note(name: str, body: str = "본문", *, scope: str = "work", ntype: str = "reference",
             tags: Iterable[str] = ("t",), extra: str = "") -> str:
        return (
            f"---\nname: {name}\ndescription: \"{name} 설명\"\nscope: {scope}\ntype: {ntype}\nstatus: active\n"
            f"tags: [{', '.join(tags)}]\nupdated: 2026-12-01\n{extra}---\n\n{body}\n"
        )

    # --- 서브프로세스 ---------------------------------------------------------------
    def sub_env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        return env

    def run_py(self, args: Sequence[str], stdin: Optional[bytes] = None, timeout: float = 60.0,
               cwd: Optional[Path] = None, extra_flags: Sequence[str] = ()) -> subprocess.CompletedProcess:
        cmd = [sys.executable, "-B", "-X", "utf8", *extra_flags, *args]
        return subprocess.run(cmd, input=stdin if stdin is not None else b"", capture_output=True,
                              timeout=timeout, env=self.sub_env(), cwd=str(cwd or self.tmp))


def remove_tree(path: Path) -> None:
    """임시 폴더 정리: 닫히지 않은 SQLite 핸들은 gc로 놓고, 읽기 전용 파일(git 객체 등)은 쓰기 가능으로 바꿔 지운다."""
    gc.collect()

    def _retry(func, p, _exc) -> None:
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
            func(p)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_retry)
    else:
        shutil.rmtree(path, onerror=_retry)


def node_available() -> Optional[str]:
    return shutil.which("node")
