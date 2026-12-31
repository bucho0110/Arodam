"""성도 창 관리: 창 하나만 유지하기(신호 파일)와 자체 창(pywebview · 선택 설치).

- 같은 브레인·같은 옵션의 성도는 창을 하나만 띄운다. 이미 떠 있으면 새로 열지 않고 그 창을 앞으로 가져온다.
- 런처의 [성도 중지]는 종료 신호만 남기고, 성도 프로세스가 자기 창과 서버를 함께 닫는다.
  (서버 프로세스만 강제로 끝내면 화면이 그려진 창이 그대로 남아 중지되지 않은 것처럼 보인다.)
- pywebview와 WebView2 런타임이 있으면 자체 창으로, 없으면 Edge/Chrome 전용 창(--app)으로 연다.
- 신호·잠금 파일은 PC 로컬(``atlas_app`` 폴더)에만 두며 경로·비밀값을 담지 않는다.
"""

from __future__ import annotations

import importlib.util
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

# 버전을 넣지 않는다: 버전마다 작업표시줄 그룹이 갈라지면 고정(pin)한 아이콘과 묶이지 않는다
WINDOW_APP_ID = "BC.Arodam.Atlas"
WINDOW_TITLE = "아로담 성도 (Arodam Atlas)"
WINDOW_SIZE = (1360, 860)
WINDOW_MIN_SIZE = (900, 600)
WINDOW_BG = "#070b16"
WINDOW_MODES = ("auto", "native", "browser")
WINDOW_MODE_ENV = "ARODAM_ATLAS_WINDOW"
POLL_SECONDS = 0.2
RAISE_WAIT_SECONDS = 3.0
_ASFW_ANY = 0xFFFFFFFF


# ── 창 하나만 유지하기: 잠금 + 신호 파일 ─────────────────────────────────────────

def state_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    from . import atlas  # noqa: PLC0415

    return atlas.app_profile_dir("", env).parent


def instance_key(brain_id: str, *, no_body: bool = False, include_manuals: bool = True, port: int = 0) -> str:
    """성도 창 하나를 가리키는 이름. 노출 옵션이나 포트를 따로 준 창은 기본 창과 섞지 않는다."""
    from . import atlas  # noqa: PLC0415

    key = atlas.app_profile_dir(brain_id).name
    if no_body:
        key += "_nobody"
    if not include_manuals:
        key += "_nomanuals"
    if port:
        key += f"_p{int(port)}"
    return key


def key_for(cfg: Any, **opts: Any) -> str:
    from . import atlas  # noqa: PLC0415

    return instance_key(atlas.cfg_brain_id(cfg), **opts)


def acquire_instance(key: str, *, _sleep: Callable[[float], None] = time.sleep) -> Optional[Any]:
    """이 성도 창의 단일 실행 잠금. 이미 떠 있으면 None(런처가 상태를 확인하는 순간과 겹치면 잠깐 뒤 다시 시도)."""
    from . import gui  # noqa: PLC0415

    for i in range(4):
        lock = gui.acquire_launcher_lock(state_dir(), name=f"{key}.lock")
        if lock is not None:
            return lock
        if i < 3:
            _sleep(0.05)
    return None


def is_running(key: str) -> bool:
    """잠금이 잡혀 있으면 성도가 떠 있는 것이다(프로세스가 죽으면 운영체제가 잠금을 푼다)."""
    from . import gui  # noqa: PLC0415

    base = state_dir()
    if not (base / f"{key}.lock").is_file():
        return False
    lock = gui.acquire_launcher_lock(base, name=f"{key}.lock")
    if lock is None:
        return True
    lock.release()
    return False


def _signal(key: str, kind: str) -> Path:
    return state_dir() / f"{key}.{kind}"


def send_signal(key: str, kind: str) -> bool:
    try:
        p = _signal(key, kind)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"{time.time():.6f}\n", encoding="utf-8")
        return True
    except OSError:
        return False


def take_signal(key: str, kind: str) -> bool:
    p = _signal(key, kind)
    if not p.exists():
        return False
    try:
        p.unlink()
        return True
    except OSError:  # 쓰는 중이면 다음 주기에 다시 본다
        return False


def request_stop(key: str) -> bool:
    return send_signal(key, "stop")


def request_raise(key: str, *, wait: float = RAISE_WAIT_SECONDS, _sleep: Callable[[float], None] = time.sleep,
                  _clock: Callable[[], float] = time.monotonic) -> bool:
    """떠 있는 성도에 '앞으로 나와 달라'고 알린다. 성도가 신호를 가져가면 True, 응답이 없으면 False."""
    _allow_foreground()
    if not send_signal(key, "raise"):
        return False
    p = _signal(key, "raise")
    t0 = _clock()
    while _clock() - t0 < wait:
        if not p.exists():
            return True
        _sleep(0.05)
    return not take_signal(key, "raise")


def _allow_foreground() -> None:
    """윈도우는 뒤에 있는 프로그램이 스스로 앞으로 나서는 것을 막으므로, 요청하는 쪽이 허락해 준다."""
    if os.name != "nt":
        return
    try:
        import ctypes  # noqa: PLC0415

        ctypes.WinDLL("user32").AllowSetForegroundWindow(ctypes.c_uint(_ASFW_ANY))
    except Exception:  # noqa: BLE001 — 실패해도 창은 위로 올라온다
        pass


def close_browser_window(key: str, *, binder: Any = None, wait: float = 3.0,
                         _sleep: Callable[[float], None] = time.sleep) -> int:
    """이 성도 전용 프로필로 떠 있는 Edge/Chrome 창을 닫고 닫은 개수를 돌려준다(다른 브라우저 창은 건드리지 않는다)."""
    from . import atlas, cli  # noqa: PLC0415

    own = binder is None
    b = cli.make_app_window_icon() if own else binder
    if b is None:
        return 0
    try:
        pid = b.browser_pid(atlas.app_profile_dir(key))
        wins = b.windows_by_pid(pid) if pid else []
        for h in wins:
            b.post_close(h)
        waited = 0.0
        while waited < wait and any(b.is_window(h) for h in wins):
            _sleep(0.1)
            waited += 0.1
        return len(wins)
    except Exception:  # noqa: BLE001 — 정리는 fail-open
        return 0
    finally:
        if own:
            b.close()


class SignalWatcher:
    """성도 프로세스 쪽에서 신호 파일을 살펴 콜백을 부른다."""

    def __init__(self, key: str, on_raise: Callable[[], None], on_stop: Callable[[], None]) -> None:
        self.key, self.on_raise, self.on_stop = key, on_raise, on_stop
        self._end = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def poll_once(self) -> None:
        for kind, fn in (("raise", self.on_raise), ("stop", self.on_stop)):
            if take_signal(self.key, kind):
                try:
                    fn()
                except Exception:  # noqa: BLE001 — 신호 처리 실패로 성도가 죽지 않게 한다
                    pass

    def _loop(self) -> None:
        while not self._end.wait(POLL_SECONDS):
            self.poll_once()

    def start(self) -> "SignalWatcher":
        for kind in ("raise", "stop"):  # 이전 실행에서 남은 신호는 버린다
            take_signal(self.key, kind)
        self._thread = threading.Thread(target=self._loop, name="arodam-atlas-signal", daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        self._end.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)


# ── 자체 창(pywebview) ─────────────────────────────────────────────────────────

def resolve_mode(arg: Optional[str], env: Optional[Mapping[str, str]] = None) -> str:
    """명령 인자 → 환경 변수 → auto 순서로 창 방식을 정한다. 모르는 값은 auto."""
    e = os.environ if env is None else env
    for v in (arg, e.get(WINDOW_MODE_ENV)):
        s = str(v or "").strip().lower()
        if s in WINDOW_MODES and s != "auto":
            return s
    return "auto"


def webview2_version() -> str:
    """설치된 WebView2 런타임 버전. 없으면 빈 문자열."""
    if os.name != "nt":
        return ""
    import winreg  # noqa: PLC0415

    sub = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\{sub}"),
                       (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\{sub}"),
                       (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\{sub}")):
        try:
            with winreg.OpenKey(root, path) as k:
                pv = str(winreg.QueryValueEx(k, "pv")[0]).strip()
            if pv and pv != "0.0.0.0":
                return pv
        except OSError:
            continue
    return ""


def native_ready() -> bool:
    """자체 창을 띄울 수 있는 PC인지(Windows · pywebview · WebView2 런타임)."""
    if os.name != "nt":
        return False
    try:
        return all(importlib.util.find_spec(m) is not None for m in ("webview", "clr")) and bool(webview2_version())
    except (ImportError, ValueError):
        return False


class NativeWindow:
    """성도 자체 창. ``run()``은 창이 닫힐 때까지 막고, 창을 띄우지 못했으면 False를 돌려준다."""

    def __init__(self, url: str, storage: Path, *, icon: Optional[Path] = None, binder: Any = None) -> None:
        self.url, self.storage, self.icon, self.binder = url, Path(storage), icon, binder
        self.window: Any = None
        self.hwnd = 0
        self.failed = False
        self._close_asked = False

    # --- 창 이벤트(모두 창 스레드에서 불린다) -----------------------------------------
    def _before_show(self) -> None:
        form = self.window.native
        # 윈도우가 밝은 테마여도 제목 줄을 어둡게 한다. 창이 뜬 뒤에 바꾸면 바탕이 흰 채로 남는다
        form.is_dark_theme = lambda: True
        form.update_title_bar_theme()
        form.webview.CoreWebView2InitializationCompleted += self._engine_ready

    def _engine_ready(self, sender: Any, args: Any) -> None:
        if not args.IsSuccess:
            self.failed = True
            self.window.native.Close()
            return

        def sync_title(core: Any, _args: Any) -> None:
            self.window.native.Text = str(core.DocumentTitle) or WINDOW_TITLE

        sender.CoreWebView2.DocumentTitleChanged += sync_title

    def _shown(self) -> None:
        self.hwnd = int(self.window.native.Handle.ToInt64())
        if self._close_asked:  # 창이 뜨기 전에 들어온 중지 요청
            self.window.native.Close()
            return
        self.bring_up()

    # --- 바깥에서 부르는 동작 -------------------------------------------------------
    def bring_up(self) -> None:
        if self.binder is not None and self.hwnd:
            self.binder.ensure(self.hwnd)
            self.binder.bring_up(self.hwnd)

    def close(self) -> None:
        self._close_asked = True
        if self.hwnd:
            self.window.destroy()

    def run(self) -> bool:
        import webview  # noqa: PLC0415 — 선택 설치 패키지

        try:
            import ctypes  # noqa: PLC0415

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(WINDOW_APP_ID)
        except Exception:  # noqa: BLE001
            pass
        self.storage.mkdir(parents=True, exist_ok=True)
        self.window = webview.create_window(
            WINDOW_TITLE, self.url, width=WINDOW_SIZE[0], height=WINDOW_SIZE[1], min_size=WINDOW_MIN_SIZE,
            background_color=WINDOW_BG, text_select=True)
        self.window.events.before_show += self._before_show
        self.window.events.shown += self._shown
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(self.storage),
                      icon=str(self.icon) if self.icon else None)
        return bool(self.hwnd) and not self.failed
