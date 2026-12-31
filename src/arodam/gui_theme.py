"""아로담 런처 테마 도우미 (표준 라이브러리 전용 · 헤드리스 단위 테스트 가능한 순수 함수 위주).

- 다크/라이트 팔레트(아로담 성도와 같은 딥스페이스 색) · Windows 앱 테마 자동 감지
- 런처 설정(gui_prefs.json: 테마) 로컬 저장 — 클라우드 브레인 폴더에는 쓰지 않는다
- ``clam`` 기반 ttk 스타일(Primary/Secondary/Ghost 버튼 · 읽기 전용 콤보박스 · 체크박스 · 납작한 스크롤바)
- tk 위젯(Frame·Label·Listbox·Text)과 콤보박스 드롭다운 목록 색 일괄 갱신
- Windows 10/11 다크 제목표시줄(DwmSetWindowAttribute 20 → 19 폴백)
모든 함수는 실패해도 예외를 밖으로 내지 않는다(fail-open).
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import struct
import zlib
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

PALETTES: Dict[str, Dict[str, str]] = {
    "dark": {
        "bg": "#0b1220", "card": "#111c32", "card2": "#182744", "border": "#22314f",
        "fg": "#f8fafc", "muted": "#94a3b8", "accent": "#38bdf8", "accent_hover": "#0ea5e9",
        "accent_fg": "#06121f", "ok": "#22c55e", "warn": "#f59e0b", "input_bg": "#0f172a",
    },
    "light": {
        "bg": "#f3f6fb", "card": "#ffffff", "card2": "#e9eff7", "border": "#cbd5e1",
        "fg": "#0f172a", "muted": "#475569", "accent": "#0284c7", "accent_hover": "#0369a1",
        "accent_fg": "#ffffff", "ok": "#16a34a", "warn": "#d97706", "input_bg": "#ffffff",
    },
}
THEMES = tuple(PALETTES)
PREFS_NAME = "gui_prefs.json"
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19  # Windows 10 1809~1909
HEADER_ICON_SIZES = (32, 40, 48, 64)


def palette(theme: str) -> Dict[str, str]:
    return dict(PALETTES.get(theme, PALETTES["dark"]))


def other_theme(theme: str) -> str:
    return "light" if theme == "dark" else "dark"


def detect_system_theme(*, _reader: Any = None) -> str:
    """Windows '앱 모드'(AppsUseLightTheme) → 'light'/'dark'. 읽을 수 없으면 'dark'(아로담 성도 기본과 같음)."""
    try:
        if _reader is not None:
            val = _reader()
        else:
            if os.name != "nt":
                return "dark"
            import winreg  # noqa: PLC0415

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                val, _typ = winreg.QueryValueEx(k, "AppsUseLightTheme")
        return "light" if int(val) == 1 else "dark"
    except Exception:  # noqa: BLE001 — fail-open
        return "dark"


def gui_prefs_path(env: Optional[Mapping[str, str]] = None) -> Path:
    """ARODAM_HOME 우선 → Windows %LOCALAPPDATA%\\arodam → 그 밖 ~/.arodam (PC 로컬 전용)."""
    e = os.environ if env is None else env
    home = (e.get("ARODAM_HOME") or "").strip()
    if home:
        return Path(home) / PREFS_NAME
    if os.name == "nt":
        lad = (e.get("LOCALAPPDATA") or "").strip()
        if lad:
            return Path(lad) / "arodam" / PREFS_NAME
    user = (e.get("USERPROFILE") or e.get("HOME") or "").strip()
    return (Path(user) if user else Path.home()) / ".arodam" / PREFS_NAME


def load_gui_prefs(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    try:
        data = json.loads(gui_prefs_path(env).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 — 없거나 깨졌으면 기본값
        return {}


def save_gui_prefs(prefs: Mapping[str, Any], env: Optional[Mapping[str, str]] = None) -> bool:
    """임시 파일에 쓴 뒤 바꿔치기(atomic). 실패하면 False."""
    try:
        p = gui_prefs_path(env)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(dict(prefs), f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, p)
        return True
    except Exception:  # noqa: BLE001
        return False


def resolve_theme(prefs: Mapping[str, Any], *, system: Optional[str] = None) -> str:
    """저장된 사용자 선택 → 없으면 다크(아로담 성도 기본과 통일).

    ``system``·``detect_system_theme()``은 향후 '시스템 테마 따라가기' 옵션용으로 남겨 두며 지금은 쓰지 않는다.
    """
    del system
    t = prefs.get("theme")
    if t in PALETTES:
        return str(t)
    return "dark"


def header_icon_size(scale: float) -> int:
    """DPI 배율에 맞는 1:1 헤더 아이콘 크기(Tk 그림은 DPI를 따라 커지지 않으므로 원본을 고른다)."""
    if scale <= 1.12:
        return 32
    if scale <= 1.37:
        return 40
    if scale <= 1.75:
        return 48
    return 64


def pick_header_icon(assets_dir: Path, scale: float, prefix: str = "arodam_launcher") -> Optional[Path]:
    """배율에 맞는 ``<prefix>_<n>.png``(런처 전용 에메랄드) → 대표 ``arodam_<n>.png`` → 32px 순. 없으면 None."""
    for size in (header_icon_size(scale), 32):
        for pre in dict.fromkeys((prefix, "arodam")):
            p = assets_dir / f"{pre}_{size}.png"
            if p.is_file():
                return p
    return None


# ── 체크박스 표시기(clam 기본 X 대신 둥근 ✓) — zlib+struct PNG, 4× 슈퍼샘플링 ──

CHECKBOX_ELEMENT = "Arodam.Checkbutton.indicator"
_SS = 4  # 슈퍼샘플링 배수


def checkbox_size(scale: float) -> int:
    return max(16, min(24, int(round(16 * float(scale or 1.0)))))


def _hex_rgb(c: str) -> Tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def encode_png_rgba(width: int, height: int, rows: Sequence[bytes]) -> bytes:
    """8비트 RGBA 비압축 행 → PNG 바이트(필터 0)."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + r for r in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _in_round_rect(x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float) -> bool:
    if x < x0 or x > x1 or y < y0 or y > y1:
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _seg_dist2(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    qx, qy = ax + t * dx - px, ay + t * dy - py
    return qx * qx + qy * qy


def render_checkbox_png(size: int, *, checked: bool, disabled: bool, palette: Mapping[str, str]) -> bytes:
    """둥근 사각 체크박스 PNG. 체크됨 = accent 채움 + 흰 ✓, 미체크 = input_bg 채움 + border 1px 테두리."""
    n = int(size)
    sc = n / 16.0
    rad, bw = 3.0 * sc, max(1.0, round(sc))
    fill = _hex_rgb(palette["accent"] if checked else palette["input_bg"])
    edge = _hex_rgb(palette["accent"] if checked else palette.get("muted", palette["border"]))
    mark = (255, 255, 255)
    half_w = max(1.0, 1.0 * sc) + 0.15  # ✓ 선 굵기 약 2px(16 기준)
    pts = ((0.26 * n, 0.53 * n), (0.43 * n, 0.70 * n), (0.75 * n, 0.33 * n))
    alpha_mul = 0.5 if disabled else 1.0
    rows: List[bytes] = []
    sub = [(i + 0.5) / _SS for i in range(_SS)]
    for y in range(n):
        row = bytearray()
        for x in range(n):
            a_out = a_in = a_mark = 0
            for fy in sub:
                py = y + fy
                for fx in sub:
                    px = x + fx
                    if not _in_round_rect(px, py, 0.0, 0.0, float(n), float(n), rad):
                        continue
                    a_out += 1
                    if _in_round_rect(px, py, bw, bw, n - bw, n - bw, max(0.0, rad - bw)):
                        a_in += 1
                    if checked and min(_seg_dist2(px, py, *pts[0], *pts[1]),
                                       _seg_dist2(px, py, *pts[1], *pts[2])) <= half_w * half_w:
                        a_mark += 1
            if a_out == 0:
                row += b"\x00\x00\x00\x00"
                continue
            # 테두리(바깥-안쪽) · 채움(안쪽) · ✓ 순으로 섞는다(색은 바깥 면적 기준 가중 평균)
            w_edge, w_fill = (a_out - a_in), a_in
            col = [(edge[k] * w_edge + fill[k] * w_fill) / a_out for k in range(3)]
            if a_mark:
                m = a_mark / a_out
                col = [col[k] * (1 - m) + mark[k] * m for k in range(3)]
            alpha = int(round(255 * (a_out / (_SS * _SS)) * alpha_mul))
            row += bytes((int(round(col[0])), int(round(col[1])), int(round(col[2])), alpha))
        rows.append(bytes(row))
    return encode_png_rgba(n, n, rows)


def checkbox_images_b64(pal: Mapping[str, str], scale: float) -> Dict[str, str]:
    n = checkbox_size(scale)
    out = {}
    for key, chk, dis in (("off", False, False), ("on", True, False), ("off_dis", False, True), ("on_dis", True, True)):
        out[key] = base64.b64encode(render_checkbox_png(n, checked=chk, disabled=dis, palette=pal)).decode("ascii")
    return out


def _swap_indicator(layout: Any) -> Any:
    """ttk 레이아웃 트리에서 '*indicator' 요소 이름만 아로담 표시기로 바꾼다."""
    out = []
    for name, opts in layout or []:
        opts = dict(opts or {})
        if "children" in opts:
            opts["children"] = _swap_indicator(opts["children"])
        out.append((CHECKBOX_ELEMENT if str(name).endswith("indicator") else name, opts))
    return out


def install_checkbox_indicator(root: Any, style: Any, tk_mod: Any, pal: Mapping[str, str], scale: float) -> bool:
    """clam 체크박스 X를 둥근 ✓ 이미지 요소로 바꾼다. 반드시 ``theme_use('clam')`` 뒤에 부른다.

    요소는 프로세스에 한 번만 만든다(재생성하면 Duplicate element 오류). 테마를 바꿀 때는
    같은 이름의 PhotoImage 4장에 새 팔레트 PNG를 ``configure(data=...)``로 넣기만 하면 즉시 다시 그려진다.
    """
    try:
        datas = checkbox_images_b64(pal, scale)
        imgs = getattr(root, "_arodam_cb_imgs", None)
        if imgs is None:
            imgs = {k: tk_mod.PhotoImage(master=root, data=v, format="png") for k, v in datas.items()}
            root._arodam_cb_imgs = imgs  # GC 방지
        else:
            for k, v in datas.items():
                imgs[k].configure(data=v, format="png")
        if CHECKBOX_ELEMENT not in style.element_names():
            n = checkbox_size(scale)
            style.element_create(CHECKBOX_ELEMENT, "image", imgs["off"],
                                 ("selected", "disabled", imgs["on_dis"]), ("selected", imgs["on"]),
                                 ("disabled", imgs["off_dis"]), width=n + max(4, int(round(5 * scale))), sticky="w")
        lay = style.layout("TCheckbutton")
        new = _swap_indicator(lay)
        if new != lay:
            style.layout("TCheckbutton", new)
        return True
    except Exception:  # noqa: BLE001 — 실패하면 clam 기본 표시기로 남는다(fail-open)
        return False


def apply_style(style: Any, pal: Mapping[str, str], font_fam: str) -> None:
    """ttk 스타일. vista/xpnative는 색 지정을 무시하므로 반드시 clam 위에서 칠한다."""
    try:
        style.theme_use("clam")
    except Exception:  # noqa: BLE001
        pass
    bg, card, card2, border = pal["bg"], pal["card"], pal["card2"], pal["border"]
    fg, muted, accent = pal["fg"], pal["muted"], pal["accent"]

    def conf(name: str, **kw: Any) -> None:
        try:
            style.configure(name, **kw)
        except Exception:  # noqa: BLE001
            pass

    def smap(name: str, **kw: Any) -> None:
        try:
            style.map(name, **kw)
        except Exception:  # noqa: BLE001
            pass

    conf(".", background=card, foreground=fg, font=(font_fam, 9), bordercolor=border,
         focuscolor=card, troughcolor=bg, lightcolor=card, darkcolor=card)
    conf("TFrame", background=card)
    conf("Bg.TFrame", background=bg)
    conf("TLabel", background=card, foreground=fg)
    conf("Title.TLabel", background=bg, foreground=fg, font=(font_fam, 14, "bold"))
    conf("Muted.TLabel", background=card, foreground=muted, font=(font_fam, 8))
    conf("Head.TLabel", background=card, foreground=fg, font=(font_fam, 10, "bold"))
    # 버튼 3계층: 포커스 점선은 focuscolor를 배경과 같게 해 숨긴다
    for nm, base, fgc, hov in (("Primary.TButton", accent, pal["accent_fg"], pal["accent_hover"]),
                               ("Secondary.TButton", card2, fg, border),
                               ("Ghost.TButton", card, muted, card2)):
        conf(nm, background=base, foreground=fgc, bordercolor=base, lightcolor=base, darkcolor=base,
             focuscolor=base, focusthickness=0, padding=(12, 5), relief="flat", font=(font_fam, 9))
        smap(nm, background=[("disabled", card2), ("pressed", hov), ("active", hov)],
             foreground=[("disabled", muted)], bordercolor=[("active", hov)],
             lightcolor=[("active", hov)], darkcolor=[("active", hov)], focuscolor=[("active", hov)])
    conf("Primary.TButton", font=(font_fam, 9, "bold"))
    conf("TCheckbutton", background=card, foreground=fg, indicatorbackground=pal["input_bg"],
         indicatorforeground=accent, focuscolor=card)
    smap("TCheckbutton", background=[("active", card)],
         indicatorbackground=[("selected", accent), ("active", card2)],
         indicatorforeground=[("selected", pal["accent_fg"])], foreground=[("disabled", muted)])
    # 감지되지 않은 AI 클라이언트: 흐린 글씨('· 미감지' 글자와 함께 써서 색만으로 구분하지 않는다)
    conf("Dim.TCheckbutton", background=card, foreground=muted, indicatorbackground=pal["input_bg"],
         indicatorforeground=accent, focuscolor=card)
    smap("Dim.TCheckbutton", background=[("active", card)],
         indicatorbackground=[("selected", accent), ("active", card2)],
         indicatorforeground=[("selected", pal["accent_fg"])])
    conf("TEntry", fieldbackground=pal["input_bg"], foreground=fg, insertcolor=fg, bordercolor=border,
         lightcolor=border, darkcolor=border)
    conf("TCombobox", fieldbackground=pal["input_bg"], background=card2, foreground=fg, arrowcolor=muted,
         bordercolor=border, lightcolor=border, darkcolor=border, selectbackground=pal["input_bg"],
         selectforeground=fg)
    # 읽기 전용 콤보박스는 포커스 때 파란 반전 선택이 생기므로 배경과 같은 색으로 맞춘다
    smap("TCombobox", fieldbackground=[("readonly", pal["input_bg"])], foreground=[("readonly", fg)],
         selectbackground=[("readonly", pal["input_bg"])], selectforeground=[("readonly", fg)],
         arrowcolor=[("active", accent)])
    conf("Vertical.TScrollbar", troughcolor=card, background=card2, bordercolor=card, arrowcolor=muted,
         lightcolor=card2, darkcolor=card2, gripcount=0, relief="flat")
    smap("Vertical.TScrollbar", background=[("active", border)])
    conf("TProgressbar", troughcolor=card2, background=accent, bordercolor=card2, lightcolor=accent,
         darkcolor=accent, thickness=6)


def combobox_list_options(pal: Mapping[str, str]) -> Tuple[Tuple[str, str], ...]:
    """콤보박스 드롭다운(Toplevel 안의 tk Listbox)용 option_add 항목 — 콤보박스를 만들기 전에 넣어야 한다."""
    return (
        ("*TCombobox*Listbox.background", pal["input_bg"]),
        ("*TCombobox*Listbox.foreground", pal["fg"]),
        ("*TCombobox*Listbox.selectBackground", pal["accent"]),
        ("*TCombobox*Listbox.selectForeground", pal["accent_fg"]),
    )


ROLE_OPTIONS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    # 역할 → (옵션 이름, 팔레트 키)
    "bg": (("bg", "bg"),),
    "card": (("bg", "card"), ("highlightbackground", "border"), ("highlightcolor", "border")),
    "label": (("bg", "card"), ("fg", "fg")),
    "label_bg": (("bg", "bg"), ("fg", "fg")),
    "muted": (("bg", "card"), ("fg", "muted")),
    "muted_bg": (("bg", "bg"), ("fg", "muted")),
    "badge": (("bg", "card2"), ("fg", "muted")),
    "accent_badge": (("bg", "card2"), ("fg", "accent")),
    "listbox": (("bg", "input_bg"), ("fg", "fg"), ("selectbackground", "accent"),
                ("selectforeground", "accent_fg"), ("highlightbackground", "border")),
    "text": (("bg", "input_bg"), ("fg", "fg"), ("insertbackground", "fg"), ("highlightbackground", "border")),
}


def role_config(role: str, pal: Mapping[str, str]) -> Dict[str, str]:
    return {opt: pal[key] for opt, key in ROLE_OPTIONS.get(role, ())}


def apply_palette(root: Any, pal: Mapping[str, str], widget_roles: Iterable[Tuple[Any, str]],
                  comboboxes: Sequence[Any] = ()) -> None:
    """tk 위젯은 ttk 스타일을 따르지 않으므로 하나씩 칠한다(테마 전환 때마다 호출)."""
    try:
        root.configure(bg=pal["bg"])
    except Exception:  # noqa: BLE001
        pass
    for k, v in combobox_list_options(pal):
        try:
            root.option_add(k, v)
        except Exception:  # noqa: BLE001
            pass
    for w, role in widget_roles:
        try:
            w.configure(**role_config(role, pal))
        except Exception:  # noqa: BLE001
            pass
    # 이미 만들어진 콤보박스의 드롭다운 목록은 option_add가 반영되지 않으므로 직접 칠한다
    for cb in comboboxes:
        try:
            pop = cb.tk.eval(f"ttk::combobox::PopdownWindow {cb}")
            cb.tk.eval(f"{pop}.f.l configure -background {pal['input_bg']} -foreground {pal['fg']} "
                       f"-selectbackground {pal['accent']} -selectforeground {pal['accent_fg']}")
        except Exception:  # noqa: BLE001
            pass


def _typed(dwm: Any, u: Any) -> Tuple[Any, Any]:
    from ctypes import wintypes as w  # noqa: PLC0415

    if isinstance(dwm, ctypes.CDLL):
        dwm.DwmSetWindowAttribute.argtypes = [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
    if isinstance(u, ctypes.CDLL):
        u.GetParent.argtypes = [w.HWND]
        u.GetParent.restype = w.HWND
    return dwm, u


def apply_dwm_dark_titlebar(root: Any, dark: bool, *, _dwmapi: Any = None, _user32: Any = None) -> bool:
    """Windows 10(19041+)/11 제목표시줄을 다크/라이트로. 구버전은 19번 속성으로 재시도. 성공하면 True.

    Windows 10은 이미 보이는 창의 제목표시줄을 즉시 다시 그리지 않으므로, 호출하는 쪽에서
    창을 숨긴 상태(withdraw)에서 부르거나 부른 뒤 withdraw/deiconify로 다시 그리게 한다.
    """
    if os.name != "nt" and _dwmapi is None:
        return False
    try:
        if _dwmapi is None or _user32 is None:
            dwm, u = _typed(ctypes.WinDLL("dwmapi"), ctypes.WinDLL("user32"))
        else:
            dwm, u = _dwmapi, _user32
        root.update_idletasks()
        hwnd = u.GetParent(root.winfo_id()) or root.winfo_id()
        val = ctypes.c_int(1 if dark else 0)
        for attr in (DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD):
            hr = dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
            if int(hr) == 0:
                return True
    except Exception:  # noqa: BLE001 — fail-open
        pass
    return False
