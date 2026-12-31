"""``arodam`` 명령줄 진입점 (Tier 6).

명령: init · quickstart · gui · add-root · list-roots · remove-root · convert · scan · rules apply ·
connect · disconnect · serve · atlas · doctor · reindex · tidy (``--version``은 ``arodam 1.0.0``)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import __version__



def _safe_write(stream: Any, text: str) -> None:
    """pythonw.exe에서는 sys.stdout/sys.stderr가 None이다 — 그때는 조용히 건너뛴다.

    cp949 등 비-UTF-8 파이프에서 인코딩 불가 문자가 섞여도 전체 출력이 증발하지 않게 대체 출력한다.
    """
    if stream is None:
        return
    try:
        stream.write(text)
        stream.flush()
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "utf-8"
        safe = text.encode(enc, errors="replace").decode(enc, errors="replace")
        try:
            stream.write(safe)
            stream.flush()
        except (OSError, ValueError, AttributeError, UnicodeEncodeError):
            pass
    except (OSError, ValueError, AttributeError):
        pass


def _err(text: str) -> None:
    _safe_write(sys.stderr, text if text.endswith("\n") else text + "\n")


def _out(obj: Any, as_json: bool) -> None:
    if as_json:
        if sys.stdout is None:
            return
        text = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except UnicodeEncodeError:
            # JSON은 데이터·파일명 무손실이 중요하므로 \uXXXX 이스케이프로 재출력한다
            _safe_write(sys.stdout, json.dumps(obj, ensure_ascii=True, indent=2) + "\n")
        except (OSError, ValueError, AttributeError):
            pass
    else:
        _safe_write(sys.stdout, (obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=2)) + "\n")


def _load_cfg(args: argparse.Namespace, *, allow_reader_error: bool = False) -> Any:
    from . import config as _config

    cfg = _config.load_config(getattr(args, "config", None), getattr(args, "profile", None),
                              allow_reader_error=allow_reader_error)
    for w in cfg.warnings:
        _err(f"경고: {w}")
    return cfg


def cmd_serve(args: argparse.Namespace) -> int:
    from . import server

    return server.run_stdio(_load_cfg(args))


def live_banner(url: str) -> str:
    """``arodam atlas --live`` 시작 배너(버전은 패키지 ``__version__``에서 동적으로 읽는다)."""
    return (
        f"Arodam Atlas v{__version__} — Live viewer running at {url} "
        "(Close this window to stop · read-only · Ctrl+C)"
    )


def atlas_error_log_path() -> Path:
    """앱 창 모드 미처리 예외 로그(ARODAM_HOME → Windows %LOCALAPPDATA%\\arodam → ~/.arodam, 그 아래 logs/)."""
    import os  # noqa: PLC0415

    home = (os.environ.get("ARODAM_HOME") or "").strip()
    lad = (os.environ.get("LOCALAPPDATA") or "").strip() if os.name == "nt" else ""
    if home:
        base = Path(home)
    elif lad:
        base = Path(lad) / "arodam"
    else:
        base = Path.home() / ".arodam"
    return base / "logs" / "atlas_error.log"


def _write_atlas_error(exc: BaseException) -> Optional[Path]:
    """pythonw에는 콘솔이 없으므로 traceback을 UTF-8 로그에 남긴다(실패해도 다시 죽지 않는다)."""
    import traceback  # noqa: PLC0415
    from datetime import datetime  # noqa: PLC0415

    try:
        path = atlas_error_log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"===== {datetime.now().isoformat(timespec='seconds')} arodam {__version__} atlas --app =====\n")
            f.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
        return path
    except Exception:  # noqa: BLE001
        return None


def _serve_until_interrupt(srv: Any) -> None:
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


# ── --app 창(Edge/Chrome) 작업표시줄 아이콘: 다른 프로세스 창에 WM_SETICON (Windows 전용 · fail-open) ──
# Chromium은 --app 창 아이콘으로 16 DIP 파비콘을 쓰고 작업표시줄이 그것을 늘려 흐려진다.
# HICON은 세션 전역 USER 객체라 다른 프로세스 창에도 걸 수 있으므로 9프레임 .ico를 DPI 크기로 직접 건다.
APP_WINDOW_CLASS = "Chrome_WidgetWin_1"
APP_WINDOW_TITLES = frozenset({"아로담 성도 (Arodam Atlas)", "Arodam Atlas"})
APP_BROWSER_IMAGES = frozenset({"msedge.exe", "chrome.exe"})
_WM_SETICON, _WM_GETICON = 0x0080, 0x007F
_ICON_SMALL, _ICON_BIG = 0, 1
_SMTO_BLOCK_ABORTIFHUNG = 0x0002 | 0x0001
_SEND_TIMEOUT_MS = 500
_GW_OWNER = 4
_HWND_MESSAGE = -3
_WM_CLOSE = 0x0010
_SW_RESTORE = 9
_HWND_TOPMOST, _HWND_NOTOPMOST = -1, -2
_SWP_NOSIZE_NOMOVE_NOACTIVATE = 0x0013
_SM_CXICON, _SM_CYICON, _SM_CXSMICON, _SM_CYSMICON = 11, 12, 49, 50
_IMAGE_ICON, _LR_LOADFROMFILE = 1, 0x10
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
HANDOFF_SECONDS = 3.0


def _typed_win32() -> Optional[Any]:
    """타입을 엄격히 지정한 private user32/kernel32(64비트 HICON·HWND 잘림 방지). Windows가 아니면 None."""
    import ctypes  # noqa: PLC0415
    import os  # noqa: PLC0415

    if os.name != "nt":
        return None
    from ctypes import wintypes as w  # noqa: PLC0415

    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    lparam = ctypes.c_ssize_t
    enum_proto = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, lparam)
    u._arodam_enum_proto = enum_proto  # AppWindowIcon이 같은 프로토타입으로 콜백을 만든다(형 불일치 방지)
    u.EnumWindows.argtypes = [enum_proto, lparam]
    u.EnumWindows.restype = w.BOOL
    u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
    u.GetWindowThreadProcessId.restype = w.DWORD
    for fn in (u.GetClassNameW, u.GetWindowTextW):
        fn.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        fn.restype = ctypes.c_int
    for fn in (u.IsWindowVisible, u.IsWindow):
        fn.argtypes = [w.HWND]
        fn.restype = w.BOOL
    u.GetWindow.argtypes = [w.HWND, w.UINT]
    u.GetWindow.restype = w.HWND
    u.GetSystemMetrics.argtypes = [ctypes.c_int]
    u.GetSystemMetrics.restype = ctypes.c_int
    if hasattr(u, "GetDpiForWindow"):  # Windows 10 1607+
        u.GetDpiForWindow.argtypes = [w.HWND]
        u.GetDpiForWindow.restype = w.UINT
    if hasattr(u, "GetSystemMetricsForDpi"):
        u.GetSystemMetricsForDpi.argtypes = [ctypes.c_int, w.UINT]
        u.GetSystemMetricsForDpi.restype = ctypes.c_int
    u.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT]
    u.LoadImageW.restype = w.HANDLE
    u.DestroyIcon.argtypes = [w.HICON]
    u.DestroyIcon.restype = w.BOOL
    u.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
                                      ctypes.POINTER(ctypes.c_size_t)]
    u.SendMessageTimeoutW.restype = w.LPARAM
    u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    u.PostMessageW.restype = w.BOOL
    u.FindWindowExW.argtypes = [w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR]
    u.FindWindowExW.restype = w.HWND
    u.IsIconic.argtypes = [w.HWND]
    u.IsIconic.restype = w.BOOL
    u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
    u.ShowWindow.restype = w.BOOL
    u.SetWindowPos.argtypes = [w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT]
    u.SetWindowPos.restype = w.BOOL
    u.SetForegroundWindow.argtypes = [w.HWND]
    u.SetForegroundWindow.restype = w.BOOL
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    k.QueryFullProcessImageNameW.restype = w.BOOL
    k.CloseHandle.argtypes = [w.HANDLE]
    k.CloseHandle.restype = w.BOOL
    return u, k


class AppWindowIcon:
    """Edge/Chrome --app 창 찾기 + 아로담 대표 아이콘 적용. user32/kernel32는 단위 테스트에서 가짜로 주입한다."""

    def __init__(self, ico_path: Path, user32: Any, kernel32: Any) -> None:
        import ctypes  # noqa: PLC0415

        self.ico = str(ico_path)
        self.u, self.k = user32, kernel32
        self.h_big: Optional[int] = None
        self.h_small: Optional[int] = None
        self.profile_dir: Optional[Path] = None  # 이 성도 전용 브라우저 프로필(창을 정확히 짚는 기준)
        self._ct = ctypes
        self._enum_proto = getattr(user32, "_arodam_enum_proto", None) or \
            ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_ssize_t)

    # --- 창 찾기 ------------------------------------------------------------------
    def _text(self, fn: Any, hwnd: int) -> str:
        buf = self._ct.create_unicode_buffer(512)
        fn(hwnd, buf, 512)
        return buf.value

    def _pid_of(self, hwnd: int) -> int:
        pid = self._ct.c_ulong(0)
        self.u.GetWindowThreadProcessId(hwnd, self._ct.pointer(pid))
        return int(pid.value)

    def _image_name(self, pid: int) -> str:
        h = self.k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            buf = self._ct.create_unicode_buffer(1024)
            size = self._ct.c_ulong(1024)
            if not self.k.QueryFullProcessImageNameW(h, 0, buf, self._ct.pointer(size)):
                return ""
            return buf.value.replace("/", "\\").rsplit("\\", 1)[-1].lower()
        finally:
            self.k.CloseHandle(h)

    def _top_app_windows(self) -> List[int]:
        """보이는 · 소유자 없는 Chrome_WidgetWin_1 최상위 창."""
        found: List[int] = []

        def cb(hwnd: Any, _lp: Any) -> int:
            try:
                if (hwnd and self.u.IsWindowVisible(hwnd) and not self.u.GetWindow(hwnd, _GW_OWNER)
                        and self._text(self.u.GetClassNameW, hwnd) == APP_WINDOW_CLASS):
                    found.append(int(hwnd))
            except Exception:  # noqa: BLE001
                pass
            return 1

        self.u.EnumWindows(self._enum_proto(cb), 0)
        return found

    def windows_by_pid(self, pid: int) -> List[int]:
        return [h for h in self._top_app_windows() if self._pid_of(h) == int(pid)]

    def windows_by_title(self) -> List[int]:
        """핸드오프 보조 매칭: 제목 정확 일치(일반 탭 창은 ' - Microsoft Edge'가 붙어 제외) + 브라우저 실행 파일."""
        out = []
        for h in self._top_app_windows():
            if self._text(self.u.GetWindowTextW, h) in APP_WINDOW_TITLES and \
                    self._image_name(self._pid_of(h)) in APP_BROWSER_IMAGES:
                out.append(h)
        return out

    def browser_pid(self, profile_dir: Path) -> int:
        """그 프로필로 실행 중인 Edge/Chrome 본체의 PID(없으면 0). 브라우저는 프로필 경로를 이름으로 한 메시지 창을 둔다."""
        if not hasattr(self.u, "FindWindowExW"):
            return 0
        h = self.u.FindWindowExW(_HWND_MESSAGE, None, "Chrome_MessageWindow", str(profile_dir))
        return self._pid_of(h) if h else 0

    def app_windows(self) -> List[int]:
        """이 성도의 창: 전용 프로필의 브라우저로 찾고, 브라우저를 짚지 못할 때만 제목으로 찾는다."""
        pid = self.browser_pid(self.profile_dir) if self.profile_dir is not None else 0
        return self.windows_by_pid(pid) if pid else self.windows_by_title()

    def is_window(self, hwnd: int) -> bool:
        return bool(self.u.IsWindow(hwnd))

    # --- 앞으로 가져오기 · 닫기 ---------------------------------------------------------
    def bring_up(self, hwnd: int) -> None:
        """최소화돼 있으면 되돌리고 맨 앞으로 올린다. 잠깐 '항상 위'로 두었다가 바로 푼다(다른 창 뒤에 숨지 않게)."""
        if self.u.IsIconic(hwnd):
            self.u.ShowWindow(hwnd, _SW_RESTORE)
        for place in (_HWND_TOPMOST, _HWND_NOTOPMOST):
            self.u.SetWindowPos(hwnd, place, 0, 0, 0, 0, _SWP_NOSIZE_NOMOVE_NOACTIVATE)
        self.u.SetForegroundWindow(hwnd)

    def post_close(self, hwnd: int) -> None:
        self.u.PostMessageW(hwnd, _WM_CLOSE, 0, 0)

    # --- 아이콘 -------------------------------------------------------------------
    def _metric(self, idx: int, dpi: int) -> int:
        if dpi and hasattr(self.u, "GetSystemMetricsForDpi"):
            v = int(self.u.GetSystemMetricsForDpi(idx, dpi))
            if v > 0:
                return v
        return int(self.u.GetSystemMetrics(idx))

    def _load(self, hwnd: int) -> bool:
        if self.h_big and self.h_small:
            return True
        # 이 CLI는 DPI 비인식이라 GetSystemMetrics가 125%에서도 32를 준다 → 창의 DPI 기준으로 크기를 정한다
        dpi = int(self.u.GetDpiForWindow(hwnd)) if hasattr(self.u, "GetDpiForWindow") else 0
        for attr, cx_i, cy_i in (("h_big", _SM_CXICON, _SM_CYICON), ("h_small", _SM_CXSMICON, _SM_CYSMICON)):
            if not getattr(self, attr):
                h = self.u.LoadImageW(None, self.ico, _IMAGE_ICON, self._metric(cx_i, dpi), self._metric(cy_i, dpi),
                                      _LR_LOADFROMFILE)
                setattr(self, attr, int(h) if h else None)
        return bool(self.h_big and self.h_small)

    def _send(self, hwnd: int, msg: int, wparam: int, lparam: int) -> Optional[int]:
        res = self._ct.c_size_t(0)
        ok = self.u.SendMessageTimeoutW(hwnd, msg, wparam, lparam, _SMTO_BLOCK_ABORTIFHUNG, _SEND_TIMEOUT_MS,
                                        self._ct.pointer(res))
        return int(res.value) if ok else None  # 0 = 시간 초과·창 소멸 → 이번 주기는 건너뜀

    def ensure(self, hwnd: int) -> bool:
        """현재 큰 아이콘이 우리 것이 아니면 다시 건다(Chromium이 파비콘 갱신 때 덮어쓴다)."""
        if not self._load(hwnd):
            return False
        cur = self._send(hwnd, _WM_GETICON, _ICON_BIG, 0)
        if cur is None:
            return False
        if cur == self.h_big:
            return True
        self._send(hwnd, _WM_SETICON, _ICON_BIG, self.h_big or 0)
        self._send(hwnd, _WM_SETICON, _ICON_SMALL, self.h_small or 0)
        return True

    def close(self) -> None:
        for attr in ("h_big", "h_small"):
            h = getattr(self, attr)
            if h:
                try:
                    self.u.DestroyIcon(h)
                except Exception:  # noqa: BLE001
                    pass
            setattr(self, attr, None)


def make_app_window_icon() -> Optional[AppWindowIcon]:
    try:
        from . import atlas  # noqa: PLC0415

        if not atlas.BRAND_ICO_PATH.is_file():
            return None
        libs = _typed_win32()
        return AppWindowIcon(atlas.BRAND_ICO_PATH, *libs) if libs else None
    except Exception:  # noqa: BLE001
        return None


def _watch_app_icon(binder: AppWindowIcon, pid: int, state: Dict[str, Any], stop: Any, clock: Any) -> None:
    """초기 10초는 0.5초, 이후 2초 간격으로 --app 창 아이콘을 유지한다(창이 모두 닫히면 끝)."""
    t0 = clock()
    while not stop.is_set():
        try:
            wins = binder.windows_by_pid(pid)
            if not wins and (state.get("handoff") or clock() - t0 > HANDOFF_SECONDS):
                wins = binder.app_windows()
            for h in wins:
                binder.ensure(h)
            if wins:
                state["seen"] = True
        except Exception:  # noqa: BLE001 — 아이콘은 꾸밈이므로 실패해도 성도는 계속
            pass
        stop.wait(0.5 if clock() - t0 < 10.0 else 2.0)


def _wait_handoff_window(binder: AppWindowIcon, sleep: Any, clock: Any, find_timeout: float = 10.0) -> None:
    """다른 프로세스로 넘겨진(핸드오프) 성도 창이 닫힐 때까지 기다린다 — 서버가 먼저 꺼지지 않게."""
    t0 = clock()
    wins: List[int] = []
    while clock() - t0 < find_timeout:
        wins = binder.app_windows()
        if wins:
            break
        sleep(0.5)
    while wins:
        sleep(1.0)
        wins = [h for h in wins if binder.is_window(h)]


def _atlas_app(args: argparse.Namespace) -> int:
    """전용 앱 창으로 성도를 연다. 창은 하나만 유지하고, 창을 닫으면 라이브 서버도 함께 끝난다."""
    from . import atlas
    from . import atlas_window as aw

    cfg = _load_cfg(args)
    port = int(args.port or 0)
    key = aw.key_for(cfg, no_body=args.no_body, include_manuals=not args.no_manuals, port=port)
    lock = aw.acquire_instance(key)
    if lock is None and aw.request_raise(key):
        _err("이미 열려 있는 아로담 성도 창을 앞으로 가져왔습니다.")
        return 0
    try:
        # 서버 없이 화면만 남은 예전 Edge/Chrome 창이 있으면 먼저 닫는다(창이 둘로 늘어나는 원인)
        if lock is not None and aw.close_browser_window(key) and port == 0:
            _wait_old_server(atlas.DEFAULT_APP_PORT, atlas.cfg_brain_id(cfg))
        return _run_atlas_window(args, cfg, key, port)
    finally:
        if lock is not None:
            lock.release()


def _wait_old_server(port: int, brain_id: str, timeout: float = 3.0) -> None:
    """방금 닫은 창에 딸린 서버가 스스로 끝날 때까지 잠깐 기다린다."""
    from . import atlas

    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout and atlas.probe_existing_live(port, brain_id):
        time.sleep(0.1)


class _AtlasBrowserWindow:
    """Edge/Chrome 전용 창(--app). 자체 창을 쓸 수 없는 PC에서 쓴다."""

    def __init__(self, url: str, key: str) -> None:
        from . import atlas

        self.url = url
        self.profile_dir = atlas.app_profile_dir(key)
        self.proc: Optional[Any] = None
        self.binder: Optional[AppWindowIcon] = None

    def start(self) -> bool:
        import os  # noqa: PLC0415
        import subprocess  # noqa: PLC0415

        from . import atlas

        browser = atlas.find_app_browser()
        if not browser:
            return False
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            self.proc = subprocess.Popen(atlas.build_app_browser_cmd(browser, self.url, self.profile_dir),
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         creationflags=flags)
        except OSError as exc:
            _err(f"경고: 앱 창 실행 실패({exc}) — 기본 브라우저로 엽니다.")
            return False
        return True

    def windows(self) -> List[int]:
        if self.binder is None or self.proc is None:
            return []
        return self.binder.windows_by_pid(self.proc.pid) or self.binder.app_windows()

    def bring_up(self) -> None:
        binder = self.binder
        for h in self.windows():
            binder.bring_up(h)

    def close(self) -> None:
        binder, wins = self.binder, self.windows()
        for h in wins:
            binder.post_close(h)
        t0 = time.monotonic()
        while wins and time.monotonic() - t0 < 3.0:
            time.sleep(0.1)
            wins = [h for h in wins if binder.is_window(h)]
        if self.proc is not None and self.proc.poll() is None:  # 창이 없거나 닫히지 않으면 전용 브라우저를 끝낸다
            self.proc.terminate()

    def wait(self) -> None:
        import threading  # noqa: PLC0415

        self.binder = binder = make_app_window_icon()
        stop = threading.Event()
        icon_state: Dict[str, Any] = {}
        watcher = None
        if binder is not None:
            binder.profile_dir = self.profile_dir
            watcher = threading.Thread(target=_watch_app_icon, args=(binder, self.proc.pid, icon_state, stop, time.monotonic),
                                       name="arodam-atlas-icon", daemon=True)
            watcher.start()
        t_launch = time.monotonic()
        try:
            self.proc.wait()  # 사용자가 앱 창 X를 누르면 반환
            if binder is not None and time.monotonic() - t_launch < HANDOFF_SECONDS:
                # 3초 안에 끝났다 = 같은 프로필의 기존 브라우저로 창이 넘어갔다 → 그 창이 닫힐 때까지 서버 유지
                icon_state["handoff"] = True
                _wait_handoff_window(binder, time.sleep, time.monotonic)
        finally:
            stop.set()
            if watcher is not None:
                watcher.join(timeout=3)
            self.binder = None
            if binder is not None:
                binder.close()


def _run_atlas_window(args: argparse.Namespace, cfg: Any, key: str, port: int) -> int:
    """서버(이미 떠 있으면 그 서버)에 창을 하나 붙이고, 창이 닫힐 때까지 기다린다."""
    import threading  # noqa: PLC0415
    import webbrowser  # noqa: PLC0415

    from . import atlas
    from . import atlas_window as aw

    kw = {"no_body": args.no_body, "include_manuals": not args.no_manuals}
    srv: Optional[Any] = None
    url = None
    if port == 0:
        # 같은 브레인의 서버가 같은 노출 옵션으로 이미 떠 있으면(예: 터미널의 --live) 서버를 새로 띄우지 않는다
        url = atlas.probe_existing_live(atlas.DEFAULT_APP_PORT, atlas.cfg_brain_id(cfg), **kw)
    if url:
        _err(f"이미 실행 중인 아로담 성도에 연결합니다: {url}")
    else:
        try:
            srv = atlas.make_live_server(cfg, port or atlas.DEFAULT_APP_PORT, **kw)
        except OSError:
            if port:
                raise
            srv = atlas.make_live_server(cfg, 0, **kw)  # 기본 포트 사용 중 → 임의 포트
        url = f"http://127.0.0.1:{srv.server_address[1]}/"
        _err(live_banner(url))

    threads: List[Any] = []

    def serve() -> None:
        if srv is not None and not threads:
            th = threading.Thread(target=srv.serve_forever, name="arodam-atlas-live", daemon=True)
            th.start()
            threads.append(th)
            current["serving"] = True

    current: Dict[str, Any] = {"win": None, "stop": False, "serving": False}

    def on_stop() -> None:
        current["stop"] = True
        if current["win"] is not None:
            current["win"].close()
        elif srv is not None and current["serving"]:
            srv.shutdown()  # 기본 브라우저로 연 경우: 탭은 닫을 수 없으므로 서버만 끝낸다

    def on_raise() -> None:
        if current["win"] is not None:
            current["win"].bring_up()

    signals = aw.SignalWatcher(key, on_raise, on_stop).start()
    try:
        mode = aw.resolve_mode(getattr(args, "window", None))
        if mode != "browser" and aw.native_ready():
            serve()
            if _run_native_window(url, key, current) or current["stop"]:
                return 0
            _err("자체 창을 띄우지 못해 브라우저 창으로 엽니다.")
        elif mode == "native":
            _err("자체 창(pywebview · WebView2)을 쓸 수 없는 PC라 브라우저 창으로 엽니다.")
        win = _AtlasBrowserWindow(url, key)
        if win.start():
            serve()  # 소켓은 이미 listen 중이라 창이 먼저 요청해도 대기열에 남는다
            current["win"] = win
            if current["stop"]:
                win.close()
            win.wait()
            return 0
        webbrowser.open(url)
        if srv is None:
            return 0
        if not threads:
            current["serving"] = True
            _serve_until_interrupt(srv)
        else:
            while threads[0].is_alive():
                threads[0].join(0.5)
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        current["win"] = None
        signals.close()
        if srv is not None:
            if threads:
                srv.shutdown()
            srv.server_close()


def _run_native_window(url: str, key: str, current: Dict[str, Any]) -> bool:
    """자체 창을 띄우고 닫힐 때까지 기다린다. 띄우지 못하면 기록을 남기고 False(브라우저 창으로 넘어간다)."""
    from . import atlas
    from . import atlas_window as aw

    binder = make_app_window_icon()
    win = aw.NativeWindow(url, atlas.app_profile_dir(f"{key}_window"), icon=atlas.BRAND_ICO_PATH, binder=binder)
    current["win"] = win
    try:
        return win.run()
    except Exception as exc:  # noqa: BLE001 — 선택 설치 패키지의 오류로 성도를 못 여는 일이 없게 한다
        _write_atlas_error(exc)
        return False
    finally:
        current["win"] = None
        if binder is not None:
            binder.close()


def cmd_atlas(args: argparse.Namespace) -> int:
    from . import atlas

    if getattr(args, "app", False):
        try:
            return _atlas_app(args)
        except Exception as exc:
            logged = _write_atlas_error(exc)
            if logged is not None:
                _err(f"오류 기록: {logged}")
            raise
    cfg = _load_cfg(args)
    if args.live:
        srv = atlas.make_live_server(cfg, args.port, no_body=args.no_body, include_manuals=not args.no_manuals)
        url = f"http://127.0.0.1:{srv.server_address[1]}/"
        _err(live_banner(url))
        if args.open:
            import webbrowser

            webbrowser.open(url)
        _serve_until_interrupt(srv)
        return 0
    out = atlas.write_atlas(cfg, args.out, no_body=args.no_body, include_manuals=not args.no_manuals)
    _safe_write(sys.stdout, f"{out}\n")
    if args.open:
        import webbrowser

        webbrowser.open(out.resolve().as_uri())
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from . import doctor

    cfg = _load_cfg(args, allow_reader_error=True)  # 상위 schema도 크래시 없이 config_version: fail로 보고
    rep = doctor.run_doctor(cfg)
    _out(rep if args.json else doctor.format_text(rep, lang=cfg.lang), args.json)
    return 1 if rep["status"] == "fail" else 0


def _refresh_plugin_cache(cfg: Any) -> List[str]:
    """reindex 시점에만 entry_points를 스캔해 로컬 프로필의 plugin_cache를 갱신한다."""
    from . import config as _config
    from . import plugins as _plugins
    from . import secrets as _secrets

    notes: List[str] = []
    if not cfg.profile_name:
        return notes
    wanted_dp = cfg.profile.get("domain_plugin")
    wanted_sp = cfg.profile.get("secret_providers") or []
    if (not wanted_dp or wanted_dp == "general") and not wanted_sp:
        return notes
    data = _config.load_profiles(cfg.home) or {"profiles": {}}
    prof = data["profiles"].get(cfg.profile_name)
    if prof is None:
        return notes
    cache = dict(prof.get("plugin_cache") or {})
    found_p = _plugins.discover_plugins()
    found_s = _secrets.discover_secret_providers()
    plugins_map = {k: v for k, v in found_p.items() if k == wanted_dp}
    sp_map = {k: v for k, v in found_s.items() if k in wanted_sp}
    if plugins_map != (cache.get("plugins") or {}) or sp_map != (cache.get("secret_providers") or {}):
        cache["plugins"] = plugins_map
        cache["secret_providers"] = sp_map
        prof["plugin_cache"] = cache
        _config.save_profiles(cfg.home, data)
        notes.append("plugin_cache 갱신")
    if wanted_dp and wanted_dp != "general" and wanted_dp not in plugins_map:
        notes.append(f"domain_plugin '{wanted_dp}' 미설치 — general 사용")
    return notes


def cmd_reindex(args: argparse.Namespace) -> int:
    from . import config as _config
    from .manuals import ManualIndex
    from .plugins import plugin_for_config
    from .store import KnowledgeStore

    cfg = _load_cfg(args)
    _config.save_manifest_cache(cfg)
    result: dict = {}
    notes = _refresh_plugin_cache(cfg)
    if notes:
        cfg = _config.load_config(args.config, cfg.profile_name)
        _config.save_manifest_cache(cfg)
        result["plugin_cache"] = notes
    both = not args.kb and not args.manuals
    if args.kb or both:
        st = KnowledgeStore.from_config(cfg)
        try:
            result["kb"] = st.reindex(full=args.full)
        finally:
            st.close()
    if (args.manuals or both) and cfg.has_doc_roots:
        if getattr(args, "with_convert", False):
            from . import converter

            result["convert"] = converter.convert_roots(cfg)
        else:
            from . import converter

            pending = converter.pending_count(cfg)
            if pending:
                result["convert_hint"] = f"변환이 필요해 보이는 문서 {pending}건 — arodam reindex --manuals --with-convert"
        warns: List[str] = []
        mi = ManualIndex.from_config(cfg, plugin_for_config(cfg, warns))
        try:
            result["manuals"] = mi.reindex(full=args.full, allow_downgrade=bool(args.full))
        finally:
            mi.close()
        if warns:
            result["warnings"] = warns
    changed = 0
    unavail = False
    for k in ("kb", "manuals"):
        r = result.get(k)
        if isinstance(r, dict):
            if r.get("skipped_unavailable") or r.get("skipped_unavailable_roots"):
                unavail = True
            if not r.get("skipped_locked"):
                changed += int(r.get("added", 0)) + int(r.get("updated", 0)) + int(r.get("removed", 0))
    if not unavail and (changed >= 1 or not Path(cfg.atlas_out).is_file()):
        try:
            from . import atlas

            atlas.write_atlas(cfg)
            result["atlas_updated"] = True
        except Exception:  # noqa: BLE001 — fail-open
            result["atlas_updated"] = False
    locked = [k for k in ("kb", "manuals") if isinstance(result.get(k), dict) and result[k].get("skipped_locked")]
    if locked:
        result["error"] = f"색인 잠금으로 건너뜀: {', '.join(locked)}"
    _out(result, True)
    return 3 if locked else 0


def cmd_tidy(args: argparse.Namespace) -> int:
    from . import tidy

    cfg = _load_cfg(args)
    if args.tidy_cmd == "preflight":
        _out(tidy.preflight(cfg), True)
    elif args.tidy_cmd == "record":
        _out(tidy.record(cfg, args.file, args.result, args.target, args.note), True)
    elif args.tidy_cmd == "health":
        rep = tidy.health(cfg)
        _out(rep, True)
        return 0 if rep["ok"] else 1
    elif args.tidy_cmd == "review":
        if args.approve:
            if not args.yes:
                _err("출처 승인은 사용자 확인이 필요합니다: --yes를 함께 지정하세요.")
                return 2
            _out(tidy.record(cfg, args.approve, "approved", "-", "user approved provenance"), True)
        else:
            _out(tidy.review(cfg), True)
    return 0


# ---------------------------------------------------------------------------
# 3-B 명령: 온보딩 · doc_roots · 변환 · 스캔 · 규칙 · 연동
# ---------------------------------------------------------------------------

def _rel_under(root: Path, value: str, what: str) -> str:
    """절대경로 또는 클라우드 루트 기준 상대경로 → 루트 기준 상대경로(NFC · '/')."""
    from . import _paths
    from . import config as _config

    p = Path(value).expanduser()
    if p.is_absolute():
        if not _paths.is_under(p, root):
            raise _config.ConfigError(f"{what}은(는) 클라우드 루트 안에 있어야 합니다: {value}")
        import os

        rel = os.path.relpath(os.path.realpath(p), os.path.realpath(root))
    else:
        rel = value
    rel = unicodedata.normalize("NFC", rel).replace("\\", "/").strip("/")
    if not rel:
        raise _config.ConfigError(f"{what}이(가) 클라우드 루트 자체일 수는 없습니다.")
    return _config.check_relative_path(rel, what)


def _manifest_inplace(cfg: Any, mutate: Any) -> dict:
    """클라우드 매니페스트를 검증 후 in-place로 다시 쓴다(파일 ID·소유자 유지 · 미지 키 보존)."""
    from . import _paths
    from . import config as _config

    if not cfg.write_allowed:
        raise _config.ConfigError(cfg.read_only_reason or "읽기 전용입니다.")
    if cfg.writable_canonical is False:
        raise _config.ConfigError("이 기기는 writable_canonical: false라 매니페스트를 고칠 수 없습니다.")
    mp = cfg.manifest_path or _config.resolve_manifest_path(Path(cfg.cloud_root))
    if not Path(mp).is_file():
        raise _config.ConfigError(f"매니페스트가 없습니다: {mp} (먼저 arodam init)")
    raw_bytes = Path(mp).read_bytes()
    data = json.loads(raw_bytes.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise _config.ConfigError("매니페스트 최상위는 객체여야 합니다.")
    newer = _config.unsupported_schema_message(data)  # 설정을 읽은 뒤 다른 PC가 형식을 올렸을 수 있다
    if newer:
        raise _config.ConfigVersionError(newer)
    changed = mutate(data)
    if not changed:
        return {"changed": False, "manifest": str(mp)}
    _config.validate_manifest(data, _config.MANIFEST_NAME)
    new = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    res = _paths.inplace_rewrite(mp, new, expected_sha256=_paths.sha256_bytes(raw_bytes))
    return {"changed": True, "manifest": str(mp), **res}


def _profile_mutate(cfg: Any, mutate: Any) -> dict:
    """로컬 ~/.arodam/profiles.json의 현재 프로필 항목을 안전하게 갱신한다(클라우드 무수정)."""
    from . import _paths
    from . import config as _config

    home = Path(cfg.home)
    data = _config.load_profiles(home) or {"profiles": {}}
    profiles = data.setdefault("profiles", {})
    pname = cfg.profile_name
    if not pname:
        for n, p in profiles.items():
            if _paths.norm_path(p.get("cloud_root", "")) == _paths.norm_path(cfg.cloud_root):
                pname = n
                break
    if not pname or pname not in profiles:
        raise _config.ConfigError("로컬 외부 폴더를 등록하려면 활성 프로필이 필요합니다(먼저 arodam init).")
    prof = profiles[pname]
    changed = mutate(prof)
    if not changed:
        return {"changed": False, "profile": pname}
    _config.save_profiles(home, data)
    return {"changed": True, "profile": pname}


def _add_local_doc_root(cfg: Any, raw_path: str, alias: Optional[str] = None) -> dict:
    """클라우드 밖 외부 폴더(팀 GitHub 로컬 클론 등)를 PC 전용 읽기 전용 local_doc_roots에 등록한다."""
    from . import _paths
    from . import config as _config

    p = Path(raw_path).expanduser().resolve()
    if not p.is_absolute():
        raise _config.ConfigError(f"로컬 문서 루트는 절대경로여야 합니다: {raw_path}")
    target_norm = _paths.norm_path(p)
    info: dict = {}

    def mutate(prof: dict) -> bool:
        cur = _config.validate_local_doc_roots(prof.get("local_doc_roots") or [], "profile.local_doc_roots")
        for existing in cur:
            if _paths.norm_path(existing["path"]) == target_norm:
                info["alias"] = existing["alias"]
                info["path"] = existing["path"]
                return False
        aliases = [x["alias"] for x in cur]
        chosen = _config.normalize_local_alias(alias or p.name, aliases)
        if alias and not _config.RE_LOCAL_ALIAS.match(unicodedata.normalize("NFC", alias.strip())):
            raise _config.ConfigError(f"alias 형식 오류: {alias!r}")
        if alias:
            chosen = unicodedata.normalize("NFC", alias.strip())
            if chosen.lower() in {a.lower() for a in aliases}:
                raise _config.ConfigError(f"이미 사용 중인 alias입니다: {chosen}")
        cur.append({"alias": chosen, "path": str(p)})
        prof["local_doc_roots"] = cur
        info["alias"] = chosen
        info["path"] = str(p)
        return True

    res = _profile_mutate(cfg, mutate)
    res.update({
        "scope": "local",
        "alias": info.get("alias"),
        "doc_root": f"{_config.LOCAL_DOC_PREFIX}{info.get('alias')}",
        "path": info.get("path", str(p)),
        "read_only": True,
        "note": "외부 폴더는 이 PC 전용 읽기 전용 로컬 문서 루트로 등록됩니다(원본 폴더에 파일 생성 0건).",
    })
    return res


def _remove_local_doc_root(cfg: Any, raw_key: str) -> dict:
    from . import _paths
    from . import config as _config

    key = unicodedata.normalize("NFC", raw_key.strip())
    key_slash = key.replace("\\", "/").strip("/")
    alias_want = key_slash[len(_config.LOCAL_DOC_PREFIX):] if key_slash.startswith(_config.LOCAL_DOC_PREFIX) else key_slash
    abs_want = _paths.norm_path(Path(key).expanduser()) if Path(key).expanduser().is_absolute() else None
    removed_item: dict = {}

    def mutate(prof: dict) -> bool:
        cur = _config.validate_local_doc_roots(prof.get("local_doc_roots") or [], "profile.local_doc_roots")
        kept = []
        changed = False
        for item in cur:
            match = (
                item["alias"].lower() == alias_want.lower()
                or (abs_want is not None and _paths.norm_path(item["path"]) == abs_want)
            )
            if match and not changed:
                removed_item.update(item)
                changed = True
                continue
            kept.append(item)
        if changed:
            if kept:
                prof["local_doc_roots"] = kept
            else:
                prof.pop("local_doc_roots", None)
        return changed

    res = _profile_mutate(cfg, mutate)
    res.update({
        "scope": "local",
        "doc_root": f"{_config.LOCAL_DOC_PREFIX}{removed_item['alias']}" if removed_item else raw_key,
        "note": "원본 파일은 삭제하지 않았습니다(등록만 해제).",
    })
    return res


def cmd_init(args: argparse.Namespace) -> int:
    from importlib import resources

    from . import _paths
    from . import config as _config
    from . import connect as _connect
    from .hooks import sync_rules_cache

    ce = _connect.ClientEnv()
    found = _connect.detect_legacy_kb(ce)
    if found and not args.force_coexist:
        _err("기존 운영 메모리 서버(kb) 또는 구버전 프로필이 감지되어 중단했습니다:")
        for f in found[:10]:
            _err(f"  - {f}")
        _err("함께 쓰려면 --force-coexist를 지정하세요.")
        return 2
    out: dict = {"coexist_with": found}
    if args.cloud_scan:
        out["cloud_candidates"] = _paths.discover_cloud_roots()
    kdir_s = args.knowledge_dir
    if not kdir_s:
        if args.non_interactive or not sys.stdin.isatty():
            out["error"] = "--knowledge-dir가 필요합니다(클라우드 또는 로컬 폴더 안의 KNOWLEDGE 폴더 경로)."
            _out(out, True)
            return 2
        for i, c in enumerate(out.get("cloud_candidates") or []):
            _err(f"[{i}] {c['kind']}: {c['path']}")
        kdir_s = input("KNOWLEDGE 폴더 경로(클라우드 또는 로컬 폴더 안): ").strip()
        if not kdir_s:
            return 2
    kdir = Path(kdir_s).expanduser().absolute()
    cloud = Path(args.cloud_root).expanduser().absolute() if args.cloud_root else kdir.parent
    if not _paths.is_under(kdir, cloud) or _paths.norm_path(kdir) == _paths.norm_path(cloud):
        raise _config.ConfigError("KNOWLEDGE 폴더는 클라우드 루트 아래의 하위 폴더여야 합니다.")
    _config.assert_schema_supported(cloud)  # 상위 schema 브레인에는 폴더·프로필을 만들기 전에 멈춘다
    cloud.mkdir(parents=True, exist_ok=True)
    knowledge_rel = _rel_under(cloud, str(kdir), "knowledge-dir")
    doc_roots: List[str] = []
    external_roots: List[str] = []
    for d in (args.doc_root or []):
        dp = Path(d).expanduser()
        if dp.is_absolute() and not _paths.is_under(dp, cloud):
            external_roots.append(str(dp.resolve()))
        else:
            doc_roots.append(_rel_under(cloud, d, "doc-root"))
    created: List[str] = []
    for sub in ("", "01_memory", "02_templates", "_inbox"):
        d = kdir / sub if sub else kdir
        if not d.is_dir():
            d.mkdir(parents=True, exist_ok=True)
            created.append(str(d))
    starter = resources.files("arodam").joinpath("starter_kit")
    for name in ("README.md", "00_INDEX.md", "routing_rules.json"):
        dst = kdir / name
        if not dst.exists():
            with open(dst, "xb") as fp:
                fp.write(starter.joinpath("KNOWLEDGE", name).read_bytes())
            created.append(str(dst))
    mp = _config.resolve_manifest_path(cloud)  # 구 이름 매니페스트만 있으면 그대로 쓰고 새로 만들지 않는다
    manifest_created = False
    if not mp.exists():
        data = json.loads(starter.joinpath(_config.MANIFEST_NAME).read_text(encoding="utf-8"))
        data["name"] = (args.name or "my-brain")[:60]
        data["knowledge_rel"] = knowledge_rel
        data["doc_roots"] = doc_roots
        _config.validate_manifest(data, _config.MANIFEST_NAME)  # min_writer_version은 스타터 값 그대로(상향 금지)
        with open(mp, "xb") as fp:
            fp.write((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        manifest_created = True
        created.append(str(mp))
    home = _paths.arodam_home()
    prof_data = _config.load_profiles(home) or {"profiles": {}}
    profiles = prof_data.setdefault("profiles", {})
    pname = None
    for n, p in profiles.items():
        if _paths.norm_path(p.get("cloud_root", "")) == _paths.norm_path(cloud):
            pname = n
            break
    if pname is None:
        pname = args.profile or "main"
        k = 2
        while pname in profiles:
            pname = f"{args.profile or 'main'}-{k}"
            k += 1
        dev = args.device_name or _config.default_device_name()
        if not _config.is_valid_device_name(dev):
            raise _config.ConfigError("기기명은 1~32자 영문·숫자·한글·점·하이픈만 허용됩니다(밑줄 금지).")
        prof = {"cloud_root": str(cloud), "device_name": dev}
        if manifest_created:
            prof["writable_canonical"] = True
        profiles[pname] = prof
    if not prof_data.get("active_profile") or args.profile:
        prof_data["active_profile"] = pname
    _config.save_profiles(home, prof_data)
    cfg = _config.load_config(profile=pname)
    if not manifest_created and doc_roots:
        def add(d: dict) -> bool:
            cur = list(d.get("doc_roots") or [])
            extra = [r for r in doc_roots if r not in cur]
            d["doc_roots"] = cur + extra
            return bool(extra)

        out["manifest_update"] = _manifest_inplace(cfg, add)
        cfg = _config.load_config(profile=pname)
    if external_roots:
        for ext_p in external_roots:
            _add_local_doc_root(cfg, ext_p)
        cfg = _config.load_config(profile=pname)
    _config.save_manifest_cache(cfg)
    # K6 1단계: init 직후 KNOWLEDGE 기억을 즉시 색인하고 초기 성도를 준비한다(<1초)
    knowledge_index_res: dict = {}
    try:
        from .store import KnowledgeStore

        st = KnowledgeStore.from_config(cfg)
        try:
            knowledge_index_res = st.reindex()
        finally:
            st.close()
    except Exception as exc:  # noqa: BLE001
        knowledge_index_res = {"error": type(exc).__name__}
    atlas_ready = False
    try:
        from . import atlas

        atlas.write_atlas(cfg)
        atlas_ready = True
    except Exception:  # noqa: BLE001
        atlas_ready = False
    out.update({
        "profile": pname, "cloud_root": str(cloud), "knowledge_rel": knowledge_rel,
        "doc_roots": list(cfg.doc_roots),
        "local_doc_roots": [dict(x) for x in cfg.local_doc_roots],
        "manifest_created": manifest_created, "created": created, "writable_canonical": cfg.writable_canonical,
        "rules_cache": sync_rules_cache(cfg.kb_root, cfg.rules_cache_path),
        "knowledge_index": knowledge_index_res,
        "atlas_ready": atlas_ready,
        "next": ["arodam convert", "arodam reindex --manuals", "arodam connect claude|claude-desktop|antigravity|codex", "arodam atlas --open"],
    })
    _out(out, True)
    return 0


def cmd_add_root(args: argparse.Namespace) -> int:
    from . import _paths

    cfg = _load_cfg(args)
    p = Path(args.path).expanduser()
    want_local = bool(getattr(args, "local", False)) or (p.is_absolute() and not _paths.is_under(p, Path(cfg.cloud_root)))
    if want_local:
        if not p.is_absolute():
            p = p.resolve()
        if not p.is_dir():
            _err(f"경고: 폴더가 아직 없습니다: {p}")
        res = _add_local_doc_root(cfg, str(p), alias=getattr(args, "alias", None))
        _out(res, True)
        return 0
    rel = _rel_under(Path(cfg.cloud_root), args.path, "doc-root")
    target = Path(cfg.cloud_root) / rel
    if not target.is_dir():
        _err(f"경고: 폴더가 아직 없습니다: {target}")

    def add(d: dict) -> bool:
        cur = list(d.get("doc_roots") or [])
        if rel in cur:
            return False
        d["doc_roots"] = cur + [rel]
        return True

    res = _manifest_inplace(cfg, add)
    res["scope"] = "cloud"
    res["doc_root"] = rel
    if res.get("changed"):
        from . import config as _config

        _config.save_manifest_cache(_config.load_config(getattr(args, "config", None), cfg.profile_name))
    _out(res, True)
    return 0


def cmd_remove_root(args: argparse.Namespace) -> int:
    from . import _paths
    from . import config as _config

    cfg = _load_cfg(args)
    raw = args.path.strip()
    raw_slash = unicodedata.normalize("NFC", raw).replace("\\", "/").strip("/")
    p = Path(raw).expanduser()
    is_local_hint = (
        raw_slash.startswith(_config.LOCAL_DOC_PREFIX)
        or (p.is_absolute() and not _paths.is_under(p, Path(cfg.cloud_root)))
        or any(x["alias"].lower() == raw_slash.lower() for x in cfg.local_doc_roots)
    )
    if is_local_hint and cfg.local_doc_roots:
        res = _remove_local_doc_root(cfg, raw)
        _out(res, True)
        return 0 if res["changed"] else 1
    rel = raw_slash
    if p.is_absolute():
        rel = _rel_under(Path(cfg.cloud_root), args.path, "doc-root")

    def rm(d: dict) -> bool:
        cur = list(d.get("doc_roots") or [])
        if rel not in cur:
            return False
        d["doc_roots"] = [r for r in cur if r != rel]
        return True

    res = _manifest_inplace(cfg, rm)
    res["scope"] = "cloud"
    res["doc_root"] = rel
    res["note"] = "원본 파일은 삭제하지 않았습니다(등록만 해제)."
    if res.get("changed"):
        _config.save_manifest_cache(_config.load_config(getattr(args, "config", None), cfg.profile_name))
    _out(res, True)
    return 0 if res["changed"] else 1


def cmd_list_roots(args: argparse.Namespace) -> int:
    from . import config as _config

    cfg = _load_cfg(args)
    rows = [{"doc_root": r, "exists": (Path(cfg.cloud_root) / r).is_dir(), "scope": "cloud"} for r in cfg.doc_roots]
    local_rows = [
        {
            "alias": item["alias"],
            "doc_root": f"{_config.LOCAL_DOC_PREFIX}{item['alias']}",
            "path": item["path"],
            "exists": Path(item["path"]).is_dir(),
            "scope": "local",
            "read_only": True,
        }
        for item in cfg.local_doc_roots
    ]
    _out({"cloud_root": str(cfg.cloud_root), "doc_roots": rows, "local_doc_roots": local_rows}, True)
    return 0


def cmd_convert(args: argparse.Namespace) -> int:
    from . import config as _config
    from . import converter

    cfg = _load_cfg(args)
    _config.save_manifest_cache(cfg)
    if getattr(args, "prune_local", False):
        rep = converter.prune_local_cache(cfg)
        _out(rep, True)
        return 0
    show_prog = bool(getattr(args, "progress", False)) or sys.stderr.isatty()

    def _on_progress(idx: int, total: int, rel: str) -> None:
        if show_prog and total > 0:
            _err(f"[convert] {idx}/{total} {rel}")

    rep = converter.convert_roots(
        cfg, root=args.root, force=args.force, publish=args.publish, hydrate=args.hydrate,
        progress_cb=_on_progress if show_prog else None,
    )
    for k in ("hydrate_hint", "pdf_hint", "oversized_hint", "unsupported_hint"):
        if rep.get(k):
            _err(rep[k])
    _out(rep, True)
    return 1 if rep["errors"] else 0


def run_quickstart(
    *,
    force_coexist: bool = False,
    no_open: bool = False,
    input_fn: Any = input,
    out_fn: Any = None,
) -> int:
    """터미널 대화형 온보딩 마법사(Windows · macOS · Linux 공용)."""
    from . import _paths
    from . import config as _config
    from . import connect as _connect

    emit = out_fn if out_fn is not None else _err
    emit(f"=== Arodam {__version__} 빠른 시작 마법사 ===")
    emit("권장 구성: KNOWLEDGE/는 개인 폴더(또는 개인 클라우드)에 두고,")
    emit("팀 GitHub 로컬 클론·회사 문서 폴더는 읽기 전용 doc_root로 분리 등록하세요.")
    emit("")

    # 공유 문서함 바로가기 폴더(gdrive_shared) 바로 아래는 KNOWLEDGE를 만들 자리가 아니다
    cands = [c for c in _paths.discover_cloud_roots() if c.get("kind") != "gdrive_shared"]
    default_personal = _paths.user_home() / "Documents" / "Arodam"
    options = [f"{c['kind']}: {c['path']}" for c in cands]
    emit("[1/4] KNOWLEDGE 폴더 위치 선택:")
    for i, label in enumerate(options, start=1):
        emit(f"  [{i}] {label}")
    emit(f"  [0] 개인 로컬 폴더 사용 ({default_personal})")
    emit("  (또는 원하는 폴더 경로를 직접 입력)")
    choice = str(input_fn("번호 또는 경로 입력 [기본 0]: ")).strip()
    if not choice or choice == "0":
        kdir = default_personal / "KNOWLEDGE"
    elif choice.isdigit() and 1 <= int(choice) <= len(cands):
        base = Path(cands[int(choice) - 1]["path"])
        sub = str(input_fn("클라우드 안 브레인 폴더명 [기본 Arodam]: ")).strip() or "Arodam"
        kdir = base / sub / "KNOWLEDGE"
    else:
        p = Path(choice).expanduser()
        kdir = p if p.name.lower() == "knowledge" else (p / "KNOWLEDGE")

    init_ns = build_parser().parse_args(
        ["init", "--knowledge-dir", str(kdir), "--non-interactive"]
        + (["--force-coexist"] if force_coexist else [])
    )
    rc = cmd_init(init_ns)
    if rc != 0:
        return rc

    emit("")
    emit("[2/4] 참고 문서 폴더 등록 (읽기 전용 · 팀 GitHub 로컬 클론 등 외부 폴더 가능, 엔터로 건너뛰기):")
    while True:
        raw_root = str(input_fn("참고 문서 폴더 경로 (없으면 Enter): ")).strip()
        if not raw_root:
            break
        add_ns = build_parser().parse_args(["add-root", raw_root])
        try:
            cmd_add_root(add_ns)
        except _config.ConfigError as exc:
            emit(f"경고: {exc}")

    cfg = _config.load_config()
    if cfg.has_doc_roots:
        emit("")
        emit("[3/4] 문서 변환(로컬 캐시) 및 색인 실행 중...")
        cmd_convert(build_parser().parse_args(["convert", "--progress"]))
        cmd_reindex(build_parser().parse_args(["reindex"]))

    emit("")
    emit("[4/4] AI 도구 연결:")
    ce = _connect.ClientEnv()
    detected = []
    if ce.find_cli("claude") or ce.claude_dir.is_dir():
        detected.append("claude")
    if ce.antigravity_detected:
        detected.append("antigravity")
    if ce.claude_desktop_detected:
        detected.append("claude-desktop")
    if ce.codex_detected:
        detected.append("codex")
    emit(f"  감지된 클라이언트: {', '.join(detected) if detected else '없음(나중에 arodam connect로 연결 가능)'}")
    choices = ("all",) + tuple(_connect.CLIENTS)
    pick = str(input_fn(f"연결할 AI ({' / '.join(choices)} / Enter 건너뛰기): ")).strip().lower()
    if pick in choices:
        conn_args = ["connect", pick] + (["--force-coexist"] if force_coexist else [])
        cmd_connect(build_parser().parse_args(conn_args))

    if not no_open:
        ans = str(input_fn("지금 브라우저로 아로담 성도(Arodam Atlas)를 열까요? [Y/n]: ")).strip().lower()
        if ans in ("", "y", "yes"):
            cmd_atlas(build_parser().parse_args(["atlas", "--open"]))
    emit("완료! 다음부터는 `arodam gui` 또는 `arodam atlas --live --app`으로 바로 열 수 있습니다.")
    return 0


def cmd_quickstart(args: argparse.Namespace) -> int:
    if not sys.stdin.isatty():
        _err("quickstart는 대화형 터미널에서 실행하세요(비대화형은 `arodam init --non-interactive` 사용).")
        return 2
    return run_quickstart(force_coexist=bool(args.force_coexist), no_open=bool(args.no_open))


def cmd_gui(args: argparse.Namespace) -> int:
    from . import gui

    return gui.launch(profile=getattr(args, "profile", None), config_path=getattr(args, "config", None))


def cmd_scan(args: argparse.Namespace) -> int:
    from . import scanner

    cfg = _load_cfg(args)
    rep = scanner.scan(cfg, path=args.path, cursor=args.cursor, max_lines=args.max_lines)
    _out(rep if args.json else scanner.format_text(rep), args.json)
    return 0


def cmd_rules(args: argparse.Namespace) -> int:
    from . import rules

    cfg = _load_cfg(args)
    rep = rules.apply(cfg, dry_run=args.dry_run, allow_proposals=getattr(args, "proposal", None))
    _out(rep, True)
    if rep.get("refused"):
        return 2
    return 1 if rep["rejected"] else 0


def cmd_connect(args: argparse.Namespace) -> int:
    from . import connect as _connect

    cfg = _load_cfg(args)
    try:
        rep = _connect.connect(cfg, args.client, agents_md=args.agents_md, force_coexist=args.force_coexist)
    except _connect.ConnectError as exc:
        _err(f"연동 중단: {exc}")
        return 2
    for r in rep["results"]:
        for w in r.get("warnings", []):
            _err(f"경고({r['client']}): {w}")
    _out(rep, True)
    return 0


def cmd_disconnect(args: argparse.Namespace) -> int:
    from . import config as _config
    from . import connect as _connect

    try:
        cfg = _config.load_config(getattr(args, "config", None), getattr(args, "profile", None))
    except _config.ConfigError:
        cfg = None  # 브레인을 못 찾아도 원복은 연동 기록으로 진행한다
    try:
        rep = _connect.disconnect(args.client, cfg=cfg, agents_md=args.agents_md)
    except _connect.ConnectError as exc:
        _err(f"원복 중단: {exc}")
        return 2
    _out(rep, True)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="arodam", description="Arodam — 여러 AI가 공유하는 장기기억")
    p.add_argument("--version", action="version", version=f"arodam {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--profile", help="profiles.json의 프로필 이름")
    common.add_argument("--config", help="매니페스트 또는 profiles 형식 설정 파일 경로")
    sub = p.add_subparsers(dest="cmd", metavar="<command>")

    s = sub.add_parser("init", help="클라우드 또는 로컬 폴더에 새 브레인 만들기(또는 이 PC에 연결)")
    s.add_argument("--knowledge-dir", help="클라우드 또는 로컬 폴더 안 KNOWLEDGE 폴더 경로")
    s.add_argument("--cloud-root", help="브레인 루트(기본: KNOWLEDGE의 상위 폴더)")
    s.add_argument("--doc-root", action="append", help="참고 문서 폴더(여러 번 지정 가능 · 읽기 전용)")
    s.add_argument("--cloud-scan", action="store_true", help="클라우드 동기화 루트 후보 탐색")
    s.add_argument("--non-interactive", action="store_true", help="질문 없이 실행")
    s.add_argument("--force-coexist", action="store_true", help="기존 운영 kb 서버와 공존 허용")
    s.add_argument("--profile", help="만들 프로필 이름(기본 main)")
    s.add_argument("--device-name", help="이 PC의 기기명(영문·숫자·한글·점·하이픈)")
    s.add_argument("--name", help="브레인 이름")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("quickstart", help="대화형 빠른 시작 마법사(폴더 선택·문서 등록·AI 연결·성도 열기)")
    s.add_argument("--force-coexist", action="store_true", help="기존 운영 kb 서버와 공존 허용")
    s.add_argument("--no-open", action="store_true", help="마지막 브라우저 열기 생략")
    s.set_defaults(func=cmd_quickstart)

    s = sub.add_parser("gui", parents=[common], help="비개발자용 초경량 GUI 런처(Tkinter)")
    s.set_defaults(func=cmd_gui)

    s = sub.add_parser("add-root", parents=[common], help="참고 문서 폴더(doc_roots / 외부 로컬 읽기전용) 추가")
    s.add_argument("path")
    s.add_argument("--alias", help="외부 로컬 폴더 별칭(기본: 폴더 이름)")
    s.add_argument("--local", action="store_true", help="PC 전용 읽기 전용 로컬 문서 루트로 강제 등록")
    s.set_defaults(func=cmd_add_root)
    s = sub.add_parser("list-roots", parents=[common], help="등록된 doc_roots 및 로컬 읽기전용 폴더 보기")
    s.set_defaults(func=cmd_list_roots)
    s = sub.add_parser("remove-root", parents=[common], help="문서 루트 등록 해제(원본 파일 미삭제)")
    s.add_argument("path")
    s.set_defaults(func=cmd_remove_root)

    s = sub.add_parser("convert", parents=[common], help="docx·hwpx·xlsx·pdf를 로컬 캐시로 변환")
    s.add_argument("--root", help="이 doc_root만 변환")
    s.add_argument("--force", action="store_true", help="변경이 없어도 다시 변환")
    s.add_argument("--publish", action="store_true", help="클라우드 <doc_root>/_converted/에 공유(writable_canonical 전용)")
    s.add_argument("--hydrate", action="store_true", help="온라인 전용 파일도 열기(다운로드 발생)")
    s.add_argument("--prune-local", action="store_true", help="원본이 사라진 불필요한 로컬 캐시(converted/)만 안전하게 정리")
    s.add_argument("--progress", action="store_true", help="변환 진행률(i/N)을 stderr에 출력")
    s.set_defaults(func=cmd_convert)

    s = sub.add_parser("scan", parents=[common], help="온라인 전용 파일을 내려받지 않고 폴더 구조만 빠르게 스캔(메타데이터만 사용)")
    s.add_argument("--path", help="드릴다운할 폴더(클라우드 루트 기준 상대 또는 절대경로)")
    s.add_argument("--cursor", type=int, default=0, help="페이지 시작 위치")
    s.add_argument("--max-lines", type=int, default=200)
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_scan)

    s = sub.add_parser("rules", help="routing_rules.json 관리")
    rsub = s.add_subparsers(dest="rules_cmd", required=True)
    ra = rsub.add_parser("apply", parents=[common], help="_inbox의 rule_proposal 카드를 검증 후 반영")
    ra.add_argument("--dry-run", action="store_true")
    ra.add_argument("--proposal", action="append",
                    help="외부 문서 유래 또는 숨김문자 보류 제안을 검토 후 명시 승인할 파일명·ID(여러 번 지정 가능)")
    ra.set_defaults(func=cmd_rules)

    from . import connect as _connect_mod  # 클라이언트 목록의 단일 원천(표준 라이브러리만 쓰는 가벼운 모듈)

    for name, fn, hp in (("connect", cmd_connect, "Claude Code · Claude Desktop · Antigravity · Codex 연동"),
                         ("disconnect", cmd_disconnect, "연동 정밀 원복")):
        s = sub.add_parser(name, parents=[common], help=hp)
        s.add_argument("client", choices=list(_connect_mod.CLIENTS) + ["all"],
                       help="|".join(_connect_mod.CLIENTS) + "|all (all은 설치가 감지된 Claude Desktop만 포함)")
        s.add_argument("--agents-md", help="Antigravity용 AGENTS.md 경로(기본: 전역 GEMINI.md)")
        if name == "connect":
            s.add_argument("--force-coexist", action="store_true", help="기존 운영 kb 서버와 공존 허용")
        s.set_defaults(func=fn)

    s = sub.add_parser("serve", parents=[common], help="MCP stdio 서버 실행")
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("atlas", parents=[common], help="Arodam Atlas(3D 성도) HTML 생성")
    s.add_argument("--out", help="출력 HTML 경로(기본: 로컬 캐시)")
    s.add_argument("--live", action="store_true", help="127.0.0.1 읽기 전용 라이브 서버")
    s.add_argument("--port", type=int, default=0)
    s.add_argument("--open", action="store_true", help="브라우저로 열기")
    s.add_argument("--app", action="store_true",
                   help="전용 앱 창으로 실행(이미 떠 있으면 그 창을 앞으로); 창을 닫으면 라이브 서버 자동 종료")
    s.add_argument("--window", choices=["auto", "native", "browser"], default="auto",
                   help="--app 창 방식: auto=자체 창(pywebview) 우선, native=자체 창, browser=Edge/Chrome 창")
    s.add_argument("--no-body", action="store_true", help="설명·발췌를 싣지 않음")
    s.add_argument("--no-manuals", action="store_true", help="doc_roots 문서 노드 제외")
    s.set_defaults(func=cmd_atlas)

    s = sub.add_parser("doctor", parents=[common], help="읽기 전용 진단")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_doctor)

    s = sub.add_parser("reindex", parents=[common], help="로컬 색인 갱신")
    s.add_argument("--full", action="store_true")
    s.add_argument("--kb", action="store_true", help="장기기억 노트만")
    s.add_argument("--manuals", action="store_true", help="참고 문서만")
    s.add_argument("--with-convert", action="store_true", help="참고 문서 색인 전에 로컬 변환 실행")
    s.set_defaults(func=cmd_reindex)

    s = sub.add_parser("tidy", parents=[common], help="아로담 정돈(인박스→정본 병합·점검) 도우미")
    tsub = s.add_subparsers(dest="tidy_cmd", required=True)
    tsub.add_parser("preflight", help="미병합 _inbox 요약")
    r = tsub.add_parser("record", help="_merged.log에 처리 결과 기록")
    r.add_argument("--file", required=True)
    r.add_argument("--result", required=True, choices=["merged", "dup", "rejected", "expired", "kept"])
    r.add_argument("--target", default="-")
    r.add_argument("--note", default="")
    tsub.add_parser("health", help="정본 노트 건강검진")
    rv = tsub.add_parser("review", help="external_doc 출처 노트 검토")
    rv.add_argument("--approve", metavar="FILE", help="출처 표시 해제 승인 기록(파일은 고치지 않음)")
    rv.add_argument("--yes", action="store_true")
    s.set_defaults(func=cmd_tidy)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    from ._paths import InPlaceWriteError, SyncDirError
    from .config import ConfigError

    try:
        return int(args.func(args) or 0)
    except ConfigError as exc:
        _err(f"설정 오류: {exc}")
        return 2
    except (SyncDirError, InPlaceWriteError) as exc:
        _err(f"오류: {exc}")
        return 2
    except ValueError as exc:
        _err(f"오류: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
