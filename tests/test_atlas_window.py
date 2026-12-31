"""성도 창: 하나만 유지 · 앞으로 가져오기 · 런처 중지로 함께 닫기 · 자체 창과 브라우저 창 선택."""

from __future__ import annotations

import os
import subprocess
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from _support import IsolatedTestCase
from arodam import atlas, atlas_window as aw, cli, gui
from test_v092_parity import _FakeWin32


class _WindowCase(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain("winbrain")
        self.write_profiles(self.cloud)
        self.cfg = self.load_cfg()
        self.key = aw.key_for(self.cfg)
        self.args = cli.build_parser().parse_args(["atlas", "--live", "--app"])


class TestInstanceSignals(_WindowCase):
    def test_key_separates_options_and_port(self):
        bid = atlas.cfg_brain_id(self.cfg)
        self.assertEqual(self.key, bid, "기본 창은 기존 브라우저 프로필 폴더를 그대로 쓴다")
        keys = {aw.instance_key(bid), aw.instance_key(bid, no_body=True), aw.instance_key(bid, include_manuals=False),
                aw.instance_key(bid, port=5000)}
        self.assertEqual(len(keys), 4)
        self.assertEqual(aw.instance_key("../evil"), "default")

    def test_lock_reports_running_and_releases(self):
        self.assertFalse(aw.is_running(self.key))
        lock = aw.acquire_instance(self.key)
        self.assertIsNotNone(lock)
        self.assertTrue(aw.is_running(self.key))
        self.assertIsNone(aw.acquire_instance(self.key, _sleep=lambda _s: None))
        lock.release()
        self.assertFalse(aw.is_running(self.key))

    def test_raise_is_acknowledged_only_when_consumed(self):
        t = [0.0]

        def sleep(s):
            t[0] += s

        with mock.patch.object(aw, "_allow_foreground", lambda: None):
            self.assertFalse(aw.request_raise(self.key, wait=1.0, _sleep=sleep, _clock=lambda: t[0]))
            self.assertFalse((aw.state_dir() / f"{self.key}.raise").exists(), "응답이 없으면 신호를 남기지 않는다")
            self.assertTrue(aw.request_raise(self.key, wait=1.0, _clock=lambda: 0.0,
                                             _sleep=lambda _s: aw.take_signal(self.key, "raise")))

    def test_watcher_drops_stale_signals_and_survives_callback_errors(self):
        aw.request_stop(self.key)
        got = []

        def boom():
            got.append("raise")
            raise RuntimeError("x")

        w = aw.SignalWatcher(self.key, boom, lambda: got.append("stop")).start()
        try:
            self.assertFalse((aw.state_dir() / f"{self.key}.stop").exists())
            aw.send_signal(self.key, "raise")
            t0 = time.monotonic()
            while not got and time.monotonic() - t0 < 5:
                time.sleep(0.02)
            aw.request_stop(self.key)
            while len(got) < 2 and time.monotonic() - t0 < 5:
                time.sleep(0.02)
        finally:
            w.close()
        self.assertEqual(got, ["raise", "stop"])

    def test_mode_resolution(self):
        self.assertEqual(aw.resolve_mode("native", {}), "native")
        self.assertEqual(aw.resolve_mode("auto", {aw.WINDOW_MODE_ENV: "browser"}), "browser")
        self.assertEqual(aw.resolve_mode("native", {aw.WINDOW_MODE_ENV: "browser"}), "native", "명령 인자가 우선")
        self.assertEqual(aw.resolve_mode(None, {aw.WINDOW_MODE_ENV: "이상한값"}), "auto")


class TestOneWindow(_WindowCase):
    def test_second_open_raises_first_without_new_window(self):
        lock = aw.acquire_instance(self.key)
        self.addCleanup(lock.release)
        with mock.patch.object(aw, "request_raise", return_value=True) as rr, \
                mock.patch.object(atlas, "make_live_server", side_effect=AssertionError("새 서버 금지")), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("새 창 금지")):
            self.assertEqual(cli.cmd_atlas(self.args), 0)
        rr.assert_called_once_with(self.key)

    def test_leftover_window_is_closed_before_opening(self):
        order = []

        class FakeProc:
            pid = 1

            def __init__(self, cmd, **kw):
                order.append("open")

            def wait(self):
                return 0

        with mock.patch.object(aw, "close_browser_window", side_effect=lambda *a, **k: order.append("close") or 0), \
                mock.patch.object(atlas, "find_app_browser", lambda **k: "C:/fake/msedge.exe"), \
                mock.patch.object(atlas, "probe_existing_live", lambda *a, **k: None), \
                mock.patch.object(cli, "make_app_window_icon", lambda: None), \
                mock.patch("subprocess.Popen", FakeProc):
            self.assertEqual(cli.cmd_atlas(self.args), 0)
        self.assertEqual(order, ["close", "open"])

    def test_stop_signal_closes_window_and_server(self):
        gone, seen = threading.Event(), {}

        class FakeProc:
            pid = 77

            def __init__(self, cmd, **kw):
                seen["url"] = [c for c in cmd if c.startswith("--app=")][0][6:]

            def wait(self):
                seen["running"] = aw.is_running(seen["key"])
                aw.request_stop(seen["key"])
                if not gone.wait(10):
                    raise AssertionError("중지 신호로 창이 닫히지 않음")
                return 0

            def poll(self):
                return 0 if gone.is_set() else None

            def terminate(self):
                gone.set()

        seen["key"] = self.key
        with mock.patch.object(atlas, "find_app_browser", lambda **k: "C:/fake/msedge.exe"), \
                mock.patch.object(atlas, "probe_existing_live", lambda *a, **k: None), \
                mock.patch.object(cli, "make_app_window_icon", lambda: None), \
                mock.patch("subprocess.Popen", FakeProc):
            self.assertEqual(cli.cmd_atlas(self.args), 0)
        self.assertTrue(seen["running"])
        self.assertFalse(aw.is_running(self.key), "끝나면 잠금 해제")
        with self.assertRaises(OSError):
            __import__("socket").create_connection(("127.0.0.1", int(seen["url"].rsplit(":", 1)[1].strip("/"))), 1).close()

    def test_native_window_first_then_browser_fallback(self):
        calls = []

        class Native:
            def __init__(self, url, storage, **kw):
                calls.append(("native", Path(storage).name))

            def run(self):
                if calls[-1][0] == "native" and self.fail:
                    raise RuntimeError("no-dotnet")
                return True

            def close(self):
                pass

        class FakeProc:
            pid = 5

            def __init__(self, cmd, **kw):
                calls.append(("browser", ""))

            def wait(self):
                return 0

        for fail, want in ((False, ["native"]), (True, ["native", "browser"])):
            calls.clear()
            Native.fail = fail
            with self.subTest(fail=fail), mock.patch.dict(os.environ, {aw.WINDOW_MODE_ENV: "auto"}), \
                    mock.patch.object(aw, "native_ready", lambda: True), mock.patch.object(aw, "NativeWindow", Native), \
                    mock.patch.object(atlas, "find_app_browser", lambda **k: "C:/fake/msedge.exe"), \
                    mock.patch.object(atlas, "probe_existing_live", lambda *a, **k: None), \
                    mock.patch.object(cli, "make_app_window_icon", lambda: None), \
                    mock.patch("subprocess.Popen", FakeProc):
                self.assertEqual(cli.cmd_atlas(self.args), 0)
            self.assertEqual([c[0] for c in calls], want)
            self.assertEqual(calls[0][1], f"{self.key}_window")
        self.assertIn("no-dotnet", cli.atlas_error_log_path().read_text(encoding="utf-8"))


@unittest.skipUnless(os.name == "nt", "Windows Win32 창 제어")
class TestExactWindow(IsolatedTestCase):
    def test_profile_browser_is_matched_before_title(self):
        prof = Path(r"C:\x\atlas_app\abc")

        class Fake(_FakeWin32):
            closed = []

            def FindWindowExW(self, parent, after, cls, name):
                return 900 if (parent, cls, name) == (-3, "Chrome_MessageWindow", str(prof)) else None

            def PostMessageW(self, h, msg, wp, lp):
                self.closed.append((h, msg))
                self.windows.pop(h)
                return 1

        fake = Fake({900: (500, "Chrome_MessageWindow", str(prof), False, None),
                     101: (500, "Chrome_WidgetWin_1", "Arodam Atlas", True, None),
                     201: (700, "Chrome_WidgetWin_1", "Arodam Atlas", True, None)})
        b = cli.AppWindowIcon(atlas.BRAND_ICO_PATH, fake, fake)
        self.assertEqual(sorted(b.app_windows()), [101, 201], "프로필을 모르면 제목으로")
        b.profile_dir = prof
        self.assertEqual(b.app_windows(), [101], "다른 브레인의 성도 창은 건드리지 않는다")
        with mock.patch.object(atlas, "app_profile_dir", lambda *_a, **_k: prof):
            self.assertEqual(aw.close_browser_window("abc", binder=b, _sleep=lambda _s: None), 1)
        self.assertEqual(fake.closed, [(101, 0x0010)])
        self.assertIn(201, fake.windows)


class TestLauncherButton(_WindowCase):
    def _ui(self):
        try:
            import tkinter as tk
            from tkinter import filedialog, messagebox, ttk

            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"SKIP: Tk 사용 불가 ({type(exc).__name__})")
        self.addCleanup(root.destroy)
        root.withdraw()
        from arodam import gui_theme as gt

        with mock.patch.object(gt, "apply_dwm_dark_titlebar", lambda *a, **k: False):
            return gui._build_ui(root, tk, ttk, filedialog, messagebox, profile=None, config_path=None,
                                 cur_lang="ko", theme="dark", state_dir=self.arodam_home)

    def _tick(self, ui):
        ui["atlas_state"]["checked"] = 0.0
        ui["poll_once"]()

    def test_atlas_opened_elsewhere_can_be_stopped(self):
        ui = self._ui()
        btn = ui["widgets"]["btn_atlas"]
        self.assertEqual(ui["atlas_state"]["key"], self.key)
        self.assertEqual(btn.cget("text"), "아로담 성도 열기")
        lock = aw.acquire_instance(self.key)  # 시작 메뉴로 연 성도
        self._tick(ui)
        self.assertEqual(btn.cget("text"), "성도 중지")
        with mock.patch("subprocess.Popen", side_effect=AssertionError("중지가 새 창을 열면 안 됨")):
            ui["on_atlas"]()
            ui["on_atlas"]()  # 닫히는 중에 다시 눌러도 아무 일 없음
        self.assertTrue(aw.take_signal(self.key, "stop"))
        self.assertEqual(str(btn.cget("state")), "disabled")
        self._tick(ui)
        self.assertEqual(btn.cget("text"), "성도 중지", "창이 실제로 닫히기 전에는 중지됐다고 하지 않는다")
        lock.release()
        self._tick(ui)
        self.assertEqual((btn.cget("text"), str(btn.cget("state"))), ("아로담 성도 열기", "normal"))

    def test_no_response_is_reported_not_hidden(self):
        ui = self._ui()
        lock = aw.acquire_instance(self.key)
        self.addCleanup(lock.release)
        self._tick(ui)
        with mock.patch.object(aw, "close_browser_window", return_value=0) as cb:
            ui["on_atlas"]()
            ui["atlas_state"]["deadline"] = 0.0
            self._tick(ui)
        cb.assert_called_once_with(self.key)
        btn = ui["widgets"]["btn_atlas"]
        self.assertEqual((btn.cget("text"), str(btn.cget("state"))), ("성도 중지", "normal"))


if __name__ == "__main__":
    unittest.main()
