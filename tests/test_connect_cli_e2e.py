"""3대장 연동(connect/disconnect) · kb 충돌 가드 · 훅 래퍼 · 한글+공백 경로 CLI E2E · 계층 격리 테스트.

실제 사용자 홈과 실제 claude/codex CLI는 절대 쓰지 않는다: 모든 경로는 임시 폴더, PATH는 가짜 CLI 폴더 +
시스템 폴더로만 구성한다.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

from _support import ISOLATED_KEYS, SRC, IsolatedTestCase

from arodam import connect

FAKE_CLI = """import json, os, sys
log = os.environ.get("FAKE_CLI_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fp:
        fp.write(json.dumps([os.path.basename(sys.argv[0])] + sys.argv[1:], ensure_ascii=False) + "\\n")
sys.exit(0)
"""


def system_path() -> List[str]:
    root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT")
    if os.name == "nt" and root:
        return [str(Path(root) / "System32"), root]
    return ["/usr/bin", "/bin"]


class ConnectBase(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.fakebin = self.tmp / "fakebin"
        self.fakebin.mkdir()
        self.calls: List[List[str]] = []
        self.cloud = self.make_brain()
        self.write_profiles(self.cloud)
        self.cfg = self.load_cfg()

    def env(self, with_claude: bool = False, with_codex: bool = False) -> Dict[str, str]:
        e = dict(os.environ)
        for name, on in (("claude", with_claude), ("codex", with_codex)):
            if on:
                if os.name == "nt":
                    (self.fakebin / f"{name}.cmd").write_text("@exit /b 0\r\n", encoding="ascii")
                else:
                    f = self.fakebin / name
                    f.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
                    f.chmod(0o755)
        e["PATH"] = os.pathsep.join([str(self.fakebin)] + system_path())
        e.pop("Path", None)
        return e

    def runner(self, cmd: Sequence[str]) -> Tuple[int, str]:
        self.calls.append([Path(cmd[0]).stem] + list(cmd[1:]))
        return 0, ""

    @property
    def claude_dir(self) -> Path:
        return Path(os.environ["CLAUDE_CONFIG_DIR"])


class TestClaude(ConnectBase):
    def test_connect_disconnect_restores_user_settings_exactly(self):
        user_settings = {
            "model": "x",
            "hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "my-own-hook.sh"}]}],
                      "Stop": []},
            "permissions": {"allow": ["Bash(ls)"]},
        }
        (self.claude_dir / "settings.json").write_text(json.dumps(user_settings), encoding="utf-8")
        (self.claude_dir / "CLAUDE.md").write_text("# 내 규칙\n\n사용자 내용\n", encoding="utf-8")
        rep = connect.connect(self.cfg, "claude", env=self.env(with_claude=True), runner=self.runner)
        r = rep["results"][0]
        self.assertEqual(r["hooks"], 4)
        add = next(c for c in self.calls if c[1:3] == ["mcp", "add-json"])
        self.assertEqual(add[:4], ["claude", "mcp", "add-json", "arodam"])
        self.assertEqual(add[-2:], ["-s", "user"], "-s user 필수")
        payload = json.loads(add[4])
        self.assertEqual(payload["type"], "stdio")
        self.assertIn("serve", payload["args"])
        self.assertEqual(payload["env"], {"PYTHONUTF8": "1"})
        s = json.loads((self.claude_dir / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(s["model"], "x")
        self.assertEqual(s["permissions"], {"allow": ["Bash(ls)"]})
        self.assertEqual(len(s["hooks"]["SessionStart"]), 3)
        self.assertEqual(s["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"], "my-own-hook.sh")
        self.assertTrue(any(
            "route" in g["hooks"][0].get("args", [])
            and "--agent" in g["hooks"][0].get("args", [])
            and "claude" in g["hooks"][0].get("args", [])
            for g in s["hooks"]["UserPromptSubmit"]
        ))
        md = (self.claude_dir / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("<!-- >>> arodam managed:claude >>> -->", md)
        self.assertIn("사용자 내용", md)
        self.assertTrue((self.claude_dir / "skills" / "arodam-organize" / "SKILL.md").is_file())
        self.assertTrue((self.claude_dir / "skills" / "arodam-tidy" / "SKILL.md").is_file())
        # 재연동은 중복 없이 멱등
        connect.connect(self.cfg, "claude", env=self.env(with_claude=True), runner=self.runner)
        s2 = json.loads((self.claude_dir / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(connect.claude_count_ours(s2), 4)
        self.assertEqual((self.claude_dir / "CLAUDE.md").read_text(encoding="utf-8").count("managed:claude >>>"), 1)
        # 사용자가 연동 뒤에 추가한 설정은 원복 후에도 남아야 한다(백업 덮어쓰기 금지)
        s2["theme"] = "dark"
        (self.claude_dir / "settings.json").write_text(json.dumps(s2), encoding="utf-8")
        connect.disconnect("claude", env=self.env(with_claude=True), runner=self.runner)
        self.assertEqual(self.calls[-1][:4], ["claude", "mcp", "remove", "arodam"])
        after = json.loads((self.claude_dir / "settings.json").read_text(encoding="utf-8"))
        expected = dict(user_settings, theme="dark")
        self.assertEqual(after, expected, "우리 항목만 정밀 제거")
        self.assertEqual((self.claude_dir / "CLAUDE.md").read_text(encoding="utf-8"), "# 내 규칙\n\n사용자 내용\n")
        self.assertFalse((self.claude_dir / "skills" / "arodam-organize").exists())

    def test_cli_missing_skips_mcp_but_patches_rest(self):
        rep = connect.connect(self.cfg, "claude", env=self.env(), runner=self.runner)
        r = rep["results"][0]
        self.assertTrue(r["mcp"].startswith("skipped"))
        self.assertEqual(self.calls, [], "CLI가 없으면 설정 파일 직접 패치 폴백도 하지 않음")
        self.assertFalse((self.home / ".claude.json").exists())
        self.assertEqual(r["hooks"], 4)

    def test_find_cli_discovers_user_local_bin_without_path(self):
        # 시작 메뉴·탐색기 실행 시 PATH에 ~/.local/bin이 빠져 있어도 claude 네이티브 설치본을 찾아 MCP를 등록한다
        local_bin = self.home / ".local" / "bin"
        local_bin.mkdir(parents=True)
        exe = local_bin / ("claude.exe" if os.name == "nt" else "claude")
        exe.write_text("", encoding="ascii")
        e = self.env()
        e["PATH"] = ""
        ce = connect.ClientEnv(e)
        self.assertIsNone(ce.which("claude"))
        self.assertEqual(ce.find_cli("claude"), str(exe))
        rep = connect.connect(self.cfg, "claude", env=e, runner=self.runner)
        self.assertTrue(rep["results"][0]["mcp"].startswith("registered("))
        self.assertEqual(self.calls[-1][:4], ["claude", "mcp", "add-json", "arodam"])

    def test_user_owned_skill_is_never_overwritten(self):
        d = self.claude_dir / "skills" / "arodam-tidy"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text("# 내가 만든 스킬\n", encoding="utf-8")
        rep = connect.connect(self.cfg, "claude", env=self.env(), runner=self.runner)
        self.assertEqual(rep["results"][0]["skills"]["arodam-tidy"], "skipped_user_owned")
        connect.disconnect("claude", env=self.env(), runner=self.runner)
        self.assertEqual((d / "SKILL.md").read_text(encoding="utf-8"), "# 내가 만든 스킬\n")


class TestGuard(ConnectBase):
    def test_existing_kb_server_blocks_connect_and_init(self):
        (self.claude_dir / ".claude.json").write_text(json.dumps({"mcpServers": {"kb": {"command": "x"}}}), encoding="utf-8")
        with self.assertRaises(connect.ConnectError) as cm:
            connect.connect(self.cfg, "claude", env=self.env(), runner=self.runner)
        self.assertIn("--force-coexist", str(cm.exception))
        self.assertFalse((self.claude_dir / "settings.json").exists(), "거부 시 아무것도 쓰지 않음")
        rep = connect.connect(self.cfg, "claude", force_coexist=True, env=self.env(), runner=self.runner)
        self.assertTrue(rep["coexist_with"])
        cp = self.run_py(["-m", "arodam.cli", "init", "--knowledge-dir", str(self.tmp / "c2" / "KNOWLEDGE"), "--non-interactive"])
        self.assertEqual(cp.returncode, 2)
        self.assertIn("kb", cp.stderr.decode("utf-8"))
        self.assertFalse((self.tmp / "c2").exists())

    def test_legacy_profile_with_kb_manifest_is_detected(self):
        legacy = self.tmp / "legacy"
        legacy.mkdir()
        (legacy / "arodam.manifest.json").write_text(json.dumps({"server_name": "kb", "tool_prefix": "kb_"}), encoding="utf-8")
        self.write_profiles(legacy, name="old", active=False)
        found = connect.detect_legacy_kb(connect.ClientEnv(self.env()))
        self.assertTrue(any("profile 'old'" in f for f in found))

    def test_gemini_and_codex_kb_registrations_are_detected(self):
        g = self.home / ".gemini" / "antigravity-ide"
        g.mkdir(parents=True)
        (g / "mcp_config.json").write_text(json.dumps({"mcpServers": {"kb": {}}}), encoding="utf-8")
        codex_home = Path(os.environ["CODEX_HOME"])
        (codex_home / "config.toml").write_text('[mcp_servers.kb]\ncommand = "x"\n', encoding="utf-8")
        found = connect.detect_legacy_kb(connect.ClientEnv(self.env()))
        self.assertEqual(len(found), 2)


class TestAntigravityCodex(ConnectBase):
    def test_antigravity_all_candidates_hooks_contract_and_agents_md(self):
        g = self.home / ".gemini"
        legacy = g / "antigravity" / "mcp_config.json"
        ide = g / "antigravity-ide" / "mcp_config.json"
        for f in (legacy, ide):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"mcpServers": {"other": {"command": "o"}}}), encoding="utf-8")
        hooks = g / "config" / "hooks.json"
        hooks.parent.mkdir(parents=True, exist_ok=True)
        hooks.write_text("[1, 2]", encoding="utf-8")  # 계약 불일치
        agents = self.tmp / "proj" / "AGENTS.md"
        agents.parent.mkdir()
        agents.write_text("# 프로젝트 규칙\n", encoding="utf-8")
        rep = connect.connect(self.cfg, "antigravity", agents_md=str(agents), env=self.env(), runner=self.runner)
        r = rep["results"][0]
        self.assertEqual(sorted(r["mcp_files"]), sorted([str(legacy), str(ide)]), "존재하는 후보 전부 패치")
        self.assertFalse((g / "config" / "mcp_config.json").exists(), "후보가 있으면 새 파일을 만들지 않음")
        for f in (legacy, ide):
            data = json.loads(f.read_text(encoding="utf-8"))
            self.assertIn("arodam", data["mcpServers"])
            self.assertEqual(data["mcpServers"]["arodam"]["env"], {"PYTHONUTF8": "1"})
            self.assertIn("other", data["mcpServers"])
        self.assertEqual(r["hooks"], "downgraded(baseline)")
        self.assertEqual(hooks.read_text(encoding="utf-8"), "[1, 2]", "계약 불일치 hooks.json은 그대로")
        self.assertTrue(r["warnings"])
        self.assertIn("arodam managed:antigravity", agents.read_text(encoding="utf-8"))
        self.assertTrue((g / "config" / "skills" / "arodam-organize" / "SKILL.md").is_file())
        connect.disconnect("antigravity", env=self.env(), runner=self.runner)
        self.assertEqual(agents.read_text(encoding="utf-8"), "# 프로젝트 규칙\n", "연동 기록의 agents_md 경로로 원복")
        for f in (legacy, ide):
            self.assertEqual(json.loads(f.read_text(encoding="utf-8")), {"mcpServers": {"other": {"command": "o"}}})

    def test_antigravity_creates_primary_and_hooks_when_absent(self):
        g = self.home / ".gemini"
        # 기존 타 훅(orca-status)과 구형 "hooks" 키가 섞여 있어도 공식 "arodam" 그룹으로 깔끔히 이주한다
        (g / "config").mkdir(parents=True, exist_ok=True)
        (g / "config" / "hooks.json").write_text(json.dumps({
            "orca-status": {"PreInvocation": [{"type": "command", "command": "orca.cmd", "timeout": 30}]},
            "hooks": {"PreInvocation": [{"command": "arodam-hook route --agent antigravity", "timeout": 15}]},
        }), encoding="utf-8")
        rep = connect.connect(self.cfg, "antigravity", env=self.env(), runner=self.runner)
        self.assertTrue((g / "config" / "mcp_config.json").is_file())
        mcp = json.loads((g / "config" / "mcp_config.json").read_text(encoding="utf-8"))
        self.assertEqual(mcp["mcpServers"]["arodam"]["env"], {"PYTHONUTF8": "1"})
        h = json.loads((g / "config" / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("orca-status", h, "다른 훅 그룹 보존")
        self.assertNotIn("hooks", h, "구형 hooks 키의 우리 항목은 공식 그룹으로 이주하며 정리")
        self.assertEqual(sorted(h["arodam"]), ["PreInvocation", "SessionStart"])
        self.assertEqual(h["arodam"]["PreInvocation"][0]["type"], "command")
        self.assertIn("route --agent antigravity", h["arodam"]["PreInvocation"][0]["command"])
        self.assertIn("arodam managed:antigravity", (g / "GEMINI.md").read_text(encoding="utf-8"))
        self.assertEqual(rep["results"][0]["hooks"], 2)
        connect.disconnect("antigravity", env=self.env(), runner=self.runner)
        after = json.loads((g / "config" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(after, {"orca-status": {"PreInvocation": [{"type": "command", "command": "orca.cmd", "timeout": 30}]}})
        self.assertFalse((g / "GEMINI.md").exists(), "우리가 만든 빈 파일은 정리")

    def test_codex_toml_patch_protects_user_keys(self):
        codex_home = Path(os.environ["CODEX_HOME"])
        user_toml = 'model = "gpt"\napproval = "on-request"\n\n[mcp_servers.other]\ncommand = "o"\nargs = ["a"]\n\n[profiles.fast]\nmodel = "mini"\n'
        (codex_home / "config.toml").write_text(user_toml, encoding="utf-8")
        before = tomllib.loads(user_toml)
        rep = connect.connect(self.cfg, "codex", env=self.env(), runner=self.runner)
        self.assertEqual(rep["results"][0]["method"], "file")
        text = (codex_home / "config.toml").read_text(encoding="utf-8")
        self.assertIn(connect.CODEX_BEGIN, text)
        after = tomllib.loads(text)
        self.assertIn("arodam", after["mcp_servers"])
        self.assertEqual(after["mcp_servers"]["arodam"]["env"], {"PYTHONUTF8": "1"})
        self.assertEqual(connect._toml_without(after, "arodam"), before, "우리 테이블 외 키 동일")
        self.assertIn("arodam managed:codex", (codex_home / "AGENTS.md").read_text(encoding="utf-8"))
        connect.connect(self.cfg, "codex", env=self.env(), runner=self.runner)  # 멱등
        self.assertEqual((codex_home / "config.toml").read_text(encoding="utf-8").count(connect.CODEX_BEGIN), 1)
        connect.disconnect("codex", env=self.env(), runner=self.runner)
        restored = (codex_home / "config.toml").read_text(encoding="utf-8")
        self.assertEqual(tomllib.loads(restored), before)
        self.assertEqual(restored, user_toml)

    def test_codex_user_table_conflict_and_cli_preference(self):
        codex_home = Path(os.environ["CODEX_HOME"])
        (codex_home / "config.toml").write_text('[mcp_servers.arodam]\ncommand = "mine"\n', encoding="utf-8")
        with self.assertRaises(connect.ConnectError):
            connect.connect(self.cfg, "codex", env=self.env(), runner=self.runner)
        (codex_home / "config.toml").unlink()
        rep = connect.connect(self.cfg, "codex", env=self.env(with_codex=True), runner=self.runner)
        self.assertEqual(rep["results"][0]["method"], "cli")
        self.assertEqual(self.calls[-1][:5], ["codex", "mcp", "add", "arodam", "--"])

    def test_agents_md_markers_are_per_client(self):
        codex_home = Path(os.environ["CODEX_HOME"])
        shared = codex_home / "AGENTS.md"
        shared.write_text("# 공용\n", encoding="utf-8")
        connect.connect(self.cfg, "antigravity", agents_md=str(shared), env=self.env(), runner=self.runner)
        connect.connect(self.cfg, "codex", env=self.env(), runner=self.runner)
        text = shared.read_text(encoding="utf-8")
        self.assertIn("managed:antigravity", text)
        self.assertIn("managed:codex", text)
        connect.disconnect("codex", env=self.env(), runner=self.runner)
        text = shared.read_text(encoding="utf-8")
        self.assertIn("managed:antigravity", text)
        self.assertNotIn("managed:codex", text)
        connect.disconnect("antigravity", env=self.env(), runner=self.runner)
        self.assertEqual(shared.read_text(encoding="utf-8"), "# 공용\n")



class TestClaudeDesktop(ConnectBase):
    """Claude Desktop(일반 채팅 앱): claude_desktop_config.json mcpServers 정밀 추가·제거 · 미설치 건너뜀 · MSIX 경로."""

    def denv(self) -> Dict[str, str]:
        e = self.env()
        e.pop("CLAUDE_DESKTOP_CONFIG_DIR", None)
        return e

    def desktop_cfg(self) -> Path:
        return connect.ClientEnv(self.denv()).claude_desktop_dir / "claude_desktop_config.json"

    def test_connect_disconnect_roundtrip_preserves_user_settings(self):
        p = self.desktop_cfg()
        p.parent.mkdir(parents=True)
        original = {"preferences": {"theme": "dark", "quickEntry": True}, "globalShortcut": "Ctrl+Space",
                    "mcpServers": {"filesystem": {"command": "npx", "args": ["-y", "fs-server", "C:/x"]}}}
        p.write_text(json.dumps(original, ensure_ascii=False, indent=2), encoding="utf-8")
        ce = connect.ClientEnv(self.denv())
        self.assertTrue(ce.claude_desktop_detected)
        self.assertEqual(ce.claude_desktop_config_candidates[0], p)
        rep = connect.connect(self.cfg, "claude-desktop", env=self.denv(), runner=self.runner)
        r = rep["results"][0]
        self.assertEqual((r["client"], r["method"], r["mcp_files"]), ("claude-desktop", "config", [str(p)]))
        self.assertTrue(r["backup_dir"] and Path(r["backup_dir"]).is_dir(), "변경 전 원본 백업")
        data = json.loads(p.read_text(encoding="utf-8"))
        for k in ("preferences", "globalShortcut"):
            self.assertEqual(data[k], original[k])
        self.assertEqual(data["mcpServers"]["filesystem"], original["mcpServers"]["filesystem"])
        ours = data["mcpServers"][self.cfg.server_name]
        self.assertEqual(ours["env"], {"PYTHONUTF8": "1"})
        self.assertIn("serve", ours["args"])
        self.assertEqual(self.calls, [], "Claude Desktop 연동은 외부 CLI를 부르지 않는다")
        connect.connect(self.cfg, "claude-desktop", env=self.denv(), runner=self.runner)  # 멱등
        self.assertEqual(json.loads(p.read_text(encoding="utf-8")), data)
        connect.disconnect("claude-desktop", cfg=self.cfg, env=self.denv(), runner=self.runner)
        self.assertEqual(json.loads(p.read_text(encoding="utf-8")), original, "다른 키·서버 100% 원래대로")
        state = json.loads(connect.ClientEnv(self.denv()).state_path.read_text(encoding="utf-8"))
        self.assertNotIn("claude-desktop", state)

    def test_explicit_connect_creates_file_and_disconnect_cleans_created_key(self):
        p = self.desktop_cfg()
        self.assertFalse(p.parent.exists())
        connect.connect(self.cfg, "claude-desktop", env=self.denv(), runner=self.runner)
        self.assertTrue(p.is_file(), "명시 호출은 주 경로에 새로 만든다")
        self.assertIn(self.cfg.server_name, json.loads(p.read_text(encoding="utf-8"))["mcpServers"])
        connect.disconnect("claude-desktop", cfg=self.cfg, env=self.denv(), runner=self.runner)
        self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {}, "연결 때 만든 빈 mcpServers만 정리")
        # 원래 빈 mcpServers가 있던 파일은 빈 객체를 그대로 둔다
        p.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
        connect.connect(self.cfg, "claude-desktop", env=self.denv(), runner=self.runner)
        connect.disconnect("claude-desktop", cfg=self.cfg, env=self.denv(), runner=self.runner)
        self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"mcpServers": {}})

    def test_connect_all_skips_when_not_installed_without_creating_folders(self):
        root = self.desktop_cfg().parent
        rep = connect.connect(self.cfg, "all", env=self.denv(), runner=self.runner)
        r = next(x for x in rep["results"] if x["client"] == "claude-desktop")
        self.assertEqual(r["method"], "skipped")
        self.assertEqual(r["mcp_files"], [])
        self.assertIn("Claude Desktop not detected — skipped", r["warnings"])
        self.assertFalse(root.exists(), "미설치 PC에 빈 설정 폴더를 만들지 않는다")
        state = json.loads(connect.ClientEnv(self.denv()).state_path.read_text(encoding="utf-8"))
        self.assertNotIn("claude-desktop", state)
        self.assertEqual([x["client"] for x in rep["results"]], list(connect.CLIENTS))
        rep = connect.disconnect("all", cfg=self.cfg, env=self.denv(), runner=self.runner)
        self.assertFalse(root.exists())

    def test_connect_all_includes_detected_desktop(self):
        self.desktop_cfg().parent.mkdir(parents=True)
        rep = connect.connect(self.cfg, "all", env=self.denv(), runner=self.runner)
        r = next(x for x in rep["results"] if x["client"] == "claude-desktop")
        self.assertEqual(r["method"], "config")
        self.assertTrue(self.desktop_cfg().is_file())

    @unittest.skipUnless(os.name == "nt", "Windows 전용 경로")
    def test_msix_store_install_candidate_and_override(self):
        lad = Path(os.environ["LOCALAPPDATA"])
        store = lad / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Roaming" / "Claude"
        ce = connect.ClientEnv(self.denv())
        self.assertEqual(len(ce.claude_desktop_config_candidates), 1, "Packages 폴더가 없으면 후보 1개")
        self.assertFalse(ce.claude_desktop_detected)
        (lad / "Packages" / "Claude_other" / "LocalCache").mkdir(parents=True)  # Roaming/Claude 없음 → 제외
        store.mkdir(parents=True)
        ce = connect.ClientEnv(self.denv())
        self.assertEqual(ce.claude_desktop_config_candidates[1:], [store / "claude_desktop_config.json"])
        self.assertTrue(ce.claude_desktop_detected, "Store 설치본만 있어도 감지")
        rep = connect.connect(self.cfg, "all", env=self.denv(), runner=self.runner)
        r = next(x for x in rep["results"] if x["client"] == "claude-desktop")
        self.assertEqual(r["mcp_files"], [str(store / "claude_desktop_config.json")], "실존 후보만 패치")
        self.assertFalse((Path(os.environ["APPDATA"]) / "Claude").exists())
        connect.disconnect("claude-desktop", cfg=self.cfg, env=self.denv(), runner=self.runner)
        self.assertEqual(json.loads((store / "claude_desktop_config.json").read_text(encoding="utf-8")), {})
        # 최신 Windows Claude Desktop(user-data-move): %LOCALAPPDATA%\Claude-Data\claude_* 경로 감지·패치·원복
        cd_dir = lad / "Claude-Data" / "claude_pzs8sxrjxfjjc"
        cd_dir.mkdir(parents=True)
        cd_cfg = cd_dir / "claude_desktop_config.json"
        cd_orig = {"coworkUserFilesPath": "C:\\Users\\demo\\Claude", "preferences": {"theme": "dark"}}
        cd_cfg.write_text(json.dumps(cd_orig, indent=2), encoding="utf-8")
        rep_cd = connect.connect(self.cfg, "claude-desktop", env=self.denv(), runner=self.runner)
        self.assertIn(str(cd_cfg), rep_cd["results"][0]["mcp_files"])
        cd_after = json.loads(cd_cfg.read_text(encoding="utf-8"))
        self.assertEqual(cd_after["coworkUserFilesPath"], cd_orig["coworkUserFilesPath"])
        self.assertIn(self.cfg.server_name, cd_after["mcpServers"])
        connect.disconnect("claude-desktop", cfg=self.cfg, env=self.denv(), runner=self.runner)
        self.assertEqual(json.loads(cd_cfg.read_text(encoding="utf-8")), cd_orig, "Claude-Data 원본 설정 완전 복구")
        # 환경변수 지정 시 그 폴더만 쓴다(Store·Claude-Data 후보 제외)
        e = self.denv()
        e["CLAUDE_DESKTOP_CONFIG_DIR"] = str(self.tmp / "cdc")
        ce = connect.ClientEnv(e)
        self.assertEqual(ce.claude_desktop_config_candidates, [self.tmp / "cdc" / "claude_desktop_config.json"])

    def test_non_windows_default_locations(self):
        def env_for(os_name, platform, **extra):
            e = self.denv()
            e.update(extra)
            ce = connect.ClientEnv(e)
            ce.os_name, ce.platform = os_name, platform
            return ce

        mac = env_for("posix", "darwin")
        self.assertEqual(mac.claude_desktop_dir, mac.home / "Library" / "Application Support" / "Claude")
        self.assertEqual(len(mac.claude_desktop_config_candidates), 1, "MSIX 후보는 Windows 전용")
        lin = env_for("posix", "linux", XDG_CONFIG_HOME=str(self.tmp / "xdg"))
        self.assertEqual(lin.claude_desktop_dir, self.tmp / "xdg" / "Claude")
        lin2 = env_for("posix", "linux", XDG_CONFIG_HOME="")
        self.assertEqual(lin2.claude_desktop_dir, lin2.home / ".config" / "Claude")
        win = env_for("nt", "win32", APPDATA="")
        self.assertEqual(win.claude_desktop_dir, win.home / "AppData" / "Roaming" / "Claude", "APPDATA 없을 때 폴백")

    def test_legacy_kb_in_desktop_config_is_detected_and_foreign_entry_protected(self):
        p = self.desktop_cfg()
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({"mcpServers": {"kb": {"command": "python", "args": ["-m", "kb_server"]}}}),
                     encoding="utf-8")
        found = connect.detect_legacy_kb(connect.ClientEnv(self.denv()))
        self.assertTrue(any("claude_desktop_config.json" in f and "mcpServers.kb" in f for f in found), found)
        with self.assertRaises(connect.ConnectError):
            connect.connect(self.cfg, "claude-desktop", env=self.denv(), runner=self.runner)
        p.write_text(json.dumps({"mcpServers": {self.cfg.server_name: {"command": "other", "args": []}}}),
                     encoding="utf-8")
        with self.assertRaises(connect.ConnectError):
            connect.connect(self.cfg, "claude-desktop", env=self.denv(), runner=self.runner)

    def test_cli_choices_follow_clients(self):
        from arodam import cli

        args = cli.build_parser().parse_args(["connect", "claude-desktop"])
        self.assertEqual(args.client, "claude-desktop")
        args = cli.build_parser().parse_args(["disconnect", "claude-desktop"])
        self.assertEqual(args.client, "claude-desktop")
        self.assertEqual(connect.expand_clients("all"), ["claude", "claude-desktop", "antigravity", "codex"])

    def test_instructions_carry_proactive_save_rule(self):
        from arodam import i18n

        ko = i18n.MESSAGES["ko"]["instructions"]
        en = i18n.MESSAGES["en"]["instructions"]
        self.assertIn("묻지 말고 즉시 {p}save", ko)
        self.assertIn("API 키", ko)
        self.assertIn("immediately without asking", en)
        self.assertIn("never save secrets or API keys", en)

class TestHookWrapper(unittest.TestCase):
    def test_env_relative_is_pure_ascii(self):
        env = {"LOCALAPPDATA": "C:/Users/홍 길동/AppData/Local", "USERPROFILE": "C:/Users/홍 길동"}
        py = "C:/Users/홍 길동/AppData/Local/arodam/venv/Scripts/python.exe"
        if os.name != "nt":
            self.skipTest("Windows 경로 표현 전용")
        data, method = connect.build_wrapper(py, env)
        self.assertEqual(method, "env_relative")
        text = data.decode("ascii")
        self.assertIn('"%LOCALAPPDATA%\\arodam\\venv\\Scripts\\python.exe" -P -B -m arodam.hooks %*', text)

    def test_non_env_korean_path_uses_mbcs(self):
        if os.name != "nt":
            self.skipTest("Windows 전용")
        try:
            "홍 길동".encode("mbcs", errors="strict")
            ok = "?" not in "홍 길동".encode("mbcs", errors="replace").decode("mbcs")
        except (LookupError, UnicodeEncodeError):
            ok = False
        if not ok:
            self.skipTest("시스템 코드 페이지가 한글을 표현하지 못함")
        data, method = connect.build_wrapper("E:/도구/홍 길동/python.exe", {})
        self.assertEqual(method, "mbcs")
        self.assertIn('"E:/도구/홍 길동/python.exe"', data.decode("mbcs"))


class TestE2E(IsolatedTestCase):
    """완전 격리 홈(한글+공백 '홍 길동')에서 CLI 전체 흐름."""

    def setUp(self):
        super().setUp()
        self.khome = self.tmp / "홍 길동"
        iso = {
            "ARODAM_HOME": self.khome / ".arodam", "USERPROFILE": self.khome, "HOME": self.khome,
            "APPDATA": self.khome / "AppData" / "Roaming", "LOCALAPPDATA": self.khome / "AppData" / "Local",
            "CLAUDE_CONFIG_DIR": self.khome / ".claude", "CODEX_HOME": self.khome / ".codex",
        }
        for k, v in iso.items():
            Path(v).mkdir(parents=True, exist_ok=True)
            os.environ[k] = str(v)
        # E2E는 3대장(Claude Code · Antigravity · Codex)이 모두 설치된 환경을 시뮬레이션한다
        (self.khome / ".gemini" / "antigravity").mkdir(parents=True, exist_ok=True)
        self.fakebin = self.tmp / "fakebin"
        self.fakebin.mkdir()
        (self.fakebin / "fake_cli.py").write_text(FAKE_CLI, encoding="utf-8")
        self.log = self.tmp / "cli.log"
        if os.name == "nt":
            (self.fakebin / "claude.cmd").write_text(
                f'@"{sys.executable}" -B "{self.fakebin / "fake_cli.py"}" %*\r\n', encoding="ascii")
        self.cloud = self.tmp / "클라우드 드라이브" / "My Brain"

    def sub_env(self) -> Dict[str, str]:
        env = super().sub_env()
        env["PATH"] = os.pathsep.join([str(self.fakebin)] + system_path())
        env.pop("Path", None)
        env["FAKE_CLI_LOG"] = str(self.log)
        return env

    def cli(self, *args: str, ok: bool = True) -> subprocess.CompletedProcess:
        cp = self.run_py(["-m", "arodam.cli", *args], timeout=120)
        if ok:
            self.assertEqual(cp.returncode, 0, f"{args}: {cp.stderr.decode('utf-8', 'replace')}\n{cp.stdout.decode('utf-8', 'replace')}")
        return cp

    def test_full_flow_korean_space_home(self):
        from test_converter import make_docx, make_xlsx, snapshot

        docs = self.cloud / "참고 문서"
        docs.mkdir(parents=True)
        make_docx(docs / "설계 보고서.docx")
        make_xlsx(docs / "자료.xlsx")
        (docs / "메모.md").write_text("# 메모\n설치 절차 체크리스트", encoding="utf-8")
        out = json.loads(self.cli("init", "--knowledge-dir", str(self.cloud / "KNOWLEDGE"), "--doc-root", str(docs),
                                  "--non-interactive", "--device-name", "pc-1").stdout)
        self.assertTrue(out["manifest_created"])
        self.assertEqual(out["doc_roots"], ["참고 문서"])
        self.assertTrue(out["writable_canonical"])
        manifest = json.loads((self.cloud / "arodam.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["min_writer_version"], "0.0.0", "min_writer_version 임의 상향 금지")
        kb = self.cloud / "KNOWLEDGE"
        for sub in ("01_memory", "_inbox", "02_templates"):
            self.assertTrue((kb / sub).is_dir())
        self.assertEqual(sorted(p.name for p in kb.iterdir() if p.is_file()), ["00_INDEX.md", "README.md", "routing_rules.json"])
        self.assertEqual(list((kb / "_inbox").iterdir()), [], "빈 폴더는 placeholder 없이 mkdir")
        extra = self.cloud / "추가 폴더"
        extra.mkdir()
        m_ino = os.stat(self.cloud / "arodam.manifest.json").st_ino
        self.cli("add-root", str(extra))
        self.assertEqual(os.stat(self.cloud / "arodam.manifest.json").st_ino, m_ino, "매니페스트 in-place")
        roots = json.loads(self.cli("list-roots").stdout)["doc_roots"]
        self.assertEqual([r["doc_root"] for r in roots], ["참고 문서", "추가 폴더"])
        before = snapshot(self.cloud)
        conv = json.loads(self.cli("convert").stdout)
        self.assertEqual(conv["converted"], 2)
        self.assertEqual(snapshot(self.cloud), before, "로컬 기본 변환: 클라우드 쓰기 0회")
        scan = json.loads(self.cli("scan", "--json").stdout)
        self.assertEqual(scan["opened_files"], 0)
        self.assertEqual(scan["totals"]["unconverted"], 0)
        rx = json.loads(self.cli("reindex").stdout)
        self.assertGreaterEqual(rx["manuals"]["total"], 3)
        conn = json.loads(self.cli("connect", "all").stdout)
        hook = conn["hook"]
        if str(hook.get("method", "")).startswith("wrapper"):  # wrapper:env_relative|ascii|mbcs (콘솔 진입점 미설치 환경)
            self.assertIn("홍 길동", hook["path"])
        else:
            self.assertEqual(hook.get("method"), "console_script")
            self.assertTrue(Path(hook["path"]).is_file())
        cl = self.khome / ".claude"
        s = json.loads((cl / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(connect.claude_count_ours(s), 4)
        if os.name == "nt":
            calls = [json.loads(ln) for ln in self.log.read_text(encoding="utf-8").splitlines()]
            add = next(c for c in calls if c[1:3] == ["mcp", "add-json"])
            self.assertEqual(add[3], "arodam")
            self.assertEqual(add[-2:], ["-s", "user"])
            self.assertIn("serve", json.loads(add[4])["args"])
        self.assertTrue((self.khome / ".gemini" / "config" / "mcp_config.json").is_file())
        toml = tomllib.loads((self.khome / ".codex" / "config.toml").read_text(encoding="utf-8"))
        self.assertIn("arodam", toml["mcp_servers"])
        # 훅을 등록된 exec 형식(command + args) 그대로 실행해 본다
        route_hook = next(g["hooks"][0] for g in s["hooks"]["UserPromptSubmit"] if "args" in g["hooks"][0])
        r_idx = route_hook["args"].index("route")
        self.assertEqual(route_hook["args"][r_idx:r_idx + 3], ["route", "--agent", "claude"])
        payload = json.dumps({
            "prompt": "설치 절차 체크리스트 어떻게 해?", "session_id": "e2e", "cwd": str(self.cloud),
            "hook_event_name": "UserPromptSubmit",
        }).encode()
        hp = subprocess.run([route_hook["command"], *route_hook["args"]], input=payload, capture_output=True,
                            timeout=60, env=self.sub_env())
        self.assertEqual(hp.returncode, 0, hp.stderr.decode("utf-8", "replace"))
        self.assertIn("ARODAM-ROUTE", json.loads(hp.stdout)["hookSpecificOutput"]["additionalContext"])
        # Claude Code < 2.1.139 호환: route 인자가 빠져도 stdin hook_event_name으로 폴백 동작
        base_args = route_hook["args"][:r_idx]
        payload2 = payload.replace(b'"e2e"', b'"e2e-stdin-fallback"')
        bp = subprocess.run([route_hook["command"], *base_args], input=payload2, capture_output=True,
                            timeout=60, env=self.sub_env())
        self.assertEqual(bp.returncode, 0, bp.stderr.decode("utf-8", "replace"))
        self.assertIn("ARODAM-ROUTE", json.loads(bp.stdout)["hookSpecificOutput"]["additionalContext"])
        atlas_out = Path(self.cli("atlas").stdout.decode("utf-8").strip())
        self.assertTrue(atlas_out.is_file())
        self.assertNotIn(str(self.cloud), str(atlas_out))
        doc = json.loads(self.cli("doctor", "--json", ok=False).stdout)
        self.assertNotEqual(doc["status"], "fail", doc)
        self.cli("disconnect", "all")
        s = json.loads((cl / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(connect.claude_count_ours(s), 0)
        self.assertFalse((cl / "CLAUDE.md").exists())
        self.assertNotIn("arodam", json.loads((self.khome / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8")).get("mcpServers", {}))
        self.assertNotIn(connect.CODEX_BEGIN, (self.khome / ".codex" / "config.toml").read_text(encoding="utf-8"))
        if os.name == "nt":
            self.assertTrue(any(c[1:3] == ["mcp", "remove"] for c in
                                (json.loads(ln) for ln in self.log.read_text(encoding="utf-8").splitlines())))
        before_files = sorted(p.name for p in extra.iterdir())
        self.cli("remove-root", "추가 폴더")
        self.assertTrue(extra.is_dir(), "원본 폴더는 지우지 않음")
        self.assertEqual(sorted(p.name for p in extra.iterdir()), before_files)

    def test_paths_outside_isolated_root_untouched(self):
        for k in ISOLATED_KEYS:
            self.assertTrue(str(os.environ[k]).startswith(str(self.tmp)), k)


class TestLayering(unittest.TestCase):
    def test_hook_tier_never_imports_3b_modules(self):
        from test_layers import _imports

        pkg = SRC / "arodam"
        for name in ("hooks.py", "route_shim.py"):
            deps = _imports(pkg / name)
            for banned in ("converter", "scanner", "connect", "rules"):
                self.assertNotIn(banned, deps, f"{name} → {banned} import 금지")


if __name__ == "__main__":
    unittest.main()
