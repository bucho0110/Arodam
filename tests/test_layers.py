"""계층 격리 · import 비용 · 정적 규칙 테스트."""

from __future__ import annotations

import ast
import json
import re
import unittest

from _support import SRC, IsolatedTestCase

PKG = SRC / "arodam"
TIERS = {
    "__init__": 0, "_paths": 1, "config": 1, "i18n": 1, "secrets": 1, "plugins": 1,
    "store": 2, "writer": 2, "manual_search": 2,
    "manuals": 3, "router": 3,
    "hooks": 4, "route_shim": 4,
    "server": 5, "atlas": 5, "tidy": 5, "doctor": 5,
    "converter": 5, "scanner": 5, "rules": 5, "connect": 5,
    "cli": 6, "gui": 6, "gui_theme": 6, "atlas_window": 6,
    "__main__": 7,
}
HOOK_BUDGET_US = 150_000  # 콜드 import 상한(실측값은 테스트 출력에 기록)


def _imports(path):
    """모듈이 import하는 arodam 하위 모듈 이름(상대 import 포함, 함수 안 지연 import 포함)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level >= 1:
                if node.module:
                    out.add(node.module.split(".")[0])
                else:
                    out.update(a.name for a in node.names)
            elif node.module and node.module.startswith("arodam."):
                out.add(node.module.split(".")[1])
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith("arodam."):
                    out.add(a.name.split(".")[1])
    return out


class TestStaticLayers(unittest.TestCase):
    def test_every_module_has_a_tier(self):
        mods = {p.stem for p in PKG.glob("*.py")} | {"plugins"}
        self.assertEqual(mods, set(TIERS), "새 모듈은 TIERS 표에 계층을 등록해야 합니다")

    def test_no_upward_imports(self):
        for p in list(PKG.glob("*.py")) + list((PKG / "plugins").glob("*.py")):
            mod = "plugins" if p.parent.name == "plugins" else p.stem
            for dep in _imports(p):
                if dep in ("base", "general") and mod == "plugins":
                    continue
                if dep not in TIERS:
                    continue
                self.assertLessEqual(TIERS[dep], TIERS[mod], f"{p.name} → {dep}: 상위 계층 import 금지")

    def test_hook_tier_never_imports_heavy_modules(self):
        for name in ("hooks.py", "route_shim.py"):
            deps = _imports(PKG / name)
            for banned in ("store", "manuals", "server", "manual_search", "writer", "atlas", "tidy", "doctor", "cli",
                           "gui", "gui_theme", "converter", "scanner", "rules", "connect"):
                self.assertNotIn(banned, deps, f"{name}는 {banned}를 import하면 안 됩니다")

    def test_no_sys_path_hacks_and_pure_init(self):
        for p in PKG.rglob("*.py"):
            text = p.read_text(encoding="utf-8")
            self.assertNotIn("sys.path.insert", text, p.name)
            self.assertNotIn("sys.path.append", text, p.name)
        init = ast.parse((PKG / "__init__.py").read_text(encoding="utf-8"))
        stmts = [n for n in init.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
        self.assertEqual(len(stmts), 1)
        self.assertIsInstance(stmts[0], ast.Assign)
        self.assertEqual(stmts[0].targets[0].id, "__version__")

    def test_entry_points_only_in_discovery_functions(self):
        for p in PKG.rglob("*.py"):
            text = p.read_text(encoding="utf-8")
            if "entry_points" not in text:
                continue
            tree = ast.parse(text)
            for fn in ast.walk(tree):
                if isinstance(fn, ast.FunctionDef):
                    src = ast.get_source_segment(text, fn) or ""
                    if "entry_points(" in src:
                        self.assertTrue(fn.name.startswith("discover_"), f"{p.name}:{fn.name}")

    def test_no_self_sync_remnants(self):
        for p in PKG.rglob("*.py"):
            low = p.read_text(encoding="utf-8").lower()
            for word in ("self_sync", "self-sync", "canonical_pin", "deploy_manifest"):
                self.assertNotIn(word, low, f"{p.name}에 {word} 잔재")


class TestRuntimeIsolation(IsolatedTestCase):
    def test_sys_modules_after_hook_imports(self):
        code = (
            "import sys, json\n"
            "import arodam.hooks, arodam.route_shim\n"
            "bad=[m for m in ('arodam.store','arodam.manuals','arodam.server','arodam.manual_search','arodam.writer') if m in sys.modules]\n"
            "print(json.dumps(bad))\n"
        )
        cp = self.run_py(["-c", code])
        self.assertEqual(cp.returncode, 0, cp.stderr.decode("utf-8", "replace"))
        self.assertEqual(json.loads(cp.stdout), [])

    def test_hook_route_run_keeps_heavy_modules_unloaded_and_skips_entry_points(self):
        cloud = self.make_brain()
        self.write_profiles(cloud)
        code = (
            "import sys, json, io, importlib.metadata as md\n"
            "def boom(*a, **k): raise AssertionError('entry_points called')\n"
            "md.entry_points = boom\n"
            "from arodam import hooks\n"
            "payload = json.dumps({'prompt': '설치 절차 checklist 어떻게 해?', 'session_id': 's1'}).encode()\n"
            "for ev in ('session-start', 'route'):\n"
            "    sys.stdin = io.TextIOWrapper(io.BytesIO(payload))\n"
            "    hooks.main([ev, '--agent', 'claude'])\n"
            "bad=[m for m in ('arodam.store','arodam.manuals','arodam.server','arodam.writer') if m in sys.modules]\n"
            "sys.stderr.write('BAD=' + json.dumps(bad) + '\\n')\n"
        )
        cp = self.run_py(["-c", code])
        err = cp.stderr.decode("utf-8", "replace")
        self.assertEqual(cp.returncode, 0, err)
        self.assertIn("BAD=[]", err)
        lines = [ln for ln in cp.stdout.decode("utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 2)
        route = json.loads(lines[1])
        self.assertIn("ARODAM-ROUTE", route["hookSpecificOutput"]["additionalContext"])

    def test_importtime_budget(self):
        runs = []
        for _ in range(3):  # 디스크 캐시 영향을 줄이려고 3회 측정 중 최솟값을 쓴다
            cp = self.run_py(["-c", "import arodam.hooks"], extra_flags=["-X", "importtime"])
            self.assertEqual(cp.returncode, 0)
            own = {}
            cum = None
            for ln in cp.stderr.decode("utf-8", "replace").splitlines():
                m = re.match(r"import time:\s+(\d+)\s+\|\s+(\d+)\s+\|\s+(\s*)(\S+)", ln)
                if m:
                    own[m.group(4)] = int(m.group(1))
                    if m.group(4) == "arodam.hooks":
                        cum = int(m.group(2))
            self.assertIsNotNone(cum)
            runs.append((cum, own))
        cum, own = min(runs, key=lambda r: r[0])
        arodam_self = sum(v for k, v in own.items() if k.startswith("arodam"))
        print(f"\n[importtime] arodam.hooks cumulative={cum}us arodam-own={arodam_self}us budget={HOOK_BUDGET_US}us")
        self.assertLess(cum, HOOK_BUDGET_US)
        self.assertNotIn("arodam.store", own)
        self.assertNotIn("arodam.server", own)
        self.assertNotIn("sqlite3", own)


if __name__ == "__main__":
    unittest.main()
