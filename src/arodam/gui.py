"""비개발자용 초경량 Tkinter GUI 런처 (Tier 6 · 비즈니스 로직 0줄 Thin Shell).

- 모든 버튼은 동일한 ``arodam`` CLI 서브프로세스만 호출한다(비즈니스 로직 중복 0줄).
- 4대 액션 집중:
  1. 지식 폴더(KNOWLEDGE) 선택/초기화 (클라우드 자동 추천 · 팀 저장소 분리 안내)
  2. 참고 문서 폴더 ``+``/``-`` 관리 (클라우드 내부 + 팀 GitHub 로컬 클론 등 외부 읽기전용)
  3. AI 3대장(Claude Code · Antigravity · Codex) 원클릭 연결/해제 & 자가진단
  4. 문서 변환(진행률 ``12/85``)·색인·캐시 정리 & 아로담 성도(Arodam Atlas) 라이브 열기
- 세션 불일치 혼란 방지를 위해 런처 내 실시간 프로필 전환 버튼은 두지 않는다.
- ``tkinter`` 미내장 또는 헤드리스 환경에서는 오류 없이 CLI ``quickstart``(또는 안내)로 자동 폴백한다.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from . import __version__
from . import _paths
from . import atlas_window
from . import config as _config
from . import connect as _connect
from . import gui_theme
from . import i18n

# 버전을 넣지 않는다: 버전마다 작업표시줄 그룹이 갈라지면 고정(pin)한 아이콘과 묶이지 않는다
APP_USER_MODEL_ID = "BC.Arodam.Launcher"
ASSETS_DIR = Path(__file__).resolve().parent / "assets"


def _launcher_asset(name: str) -> Path:
    """런처 전용(에메랄드 별) ``arodam_launcher*`` 우선, 없으면 대표(황금 길잡이별) ``arodam*``로 폴백."""
    own = ASSETS_DIR / name.replace("arodam", "arodam_launcher", 1)
    return own if own.is_file() else ASSETS_DIR / name


ICON_PNG_64 = _launcher_asset("arodam_64.png")
ICON_PNG_32 = _launcher_asset("arodam_32.png")
ICON_PNG_16 = _launcher_asset("arodam_16.png")
ICON_ICO = _launcher_asset("arodam.ico")
WM_SETICON = 0x0080
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
SM_CXICON, SM_CYICON, SM_CXSMICON, SM_CYSMICON = 11, 12, 49, 50
ATLAS_STOP_SECONDS = 6.0  # 성도가 스스로 닫히기를 기다리는 시간


def _tk_module(tk_mod: Any = None) -> Any:
    if tk_mod is not None:
        return tk_mod
    import tkinter  # noqa: PLC0415 — 필요할 때만

    return tkinter


def _typed_user32(u: Any) -> Any:
    """실제 ctypes user32일 때만 인자·반환 타입을 지정한다(64비트 핸들이 int로 잘리지 않게)."""
    if not isinstance(u, ctypes.CDLL):
        return u
    from ctypes import wintypes as w  # noqa: PLC0415

    u.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT]
    u.LoadImageW.restype = w.HANDLE
    u.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    u.SendMessageW.restype = w.LPARAM
    u.GetParent.argtypes = [w.HWND]
    u.GetParent.restype = w.HWND
    u.GetSystemMetrics.argtypes = [ctypes.c_int]
    u.GetSystemMetrics.restype = ctypes.c_int
    return u


def _apply_win32_icon(root: Any, u: Any) -> bool:
    """제목표시줄(작은)·작업표시줄(큰) 아이콘을 .ico에서 시스템 크기로 꺼내 WM_SETICON으로 붙인다.

    Tk는 창이 다시 뜰 때(처음 표시·최소화 후 복원) 자기 아이콘을 다시 붙이므로 ``<Map>``마다 재적용한다.
    핸들은 창이 사는 동안 계속 쓰이므로 DestroyIcon하지 않는다(프로세스 종료 시 OS가 회수).
    """
    ico = str(ICON_ICO)
    hs = u.LoadImageW(None, ico, IMAGE_ICON, u.GetSystemMetrics(SM_CXSMICON), u.GetSystemMetrics(SM_CYSMICON), LR_LOADFROMFILE)
    hl = u.LoadImageW(None, ico, IMAGE_ICON, u.GetSystemMetrics(SM_CXICON), u.GetSystemMetrics(SM_CYICON), LR_LOADFROMFILE)
    root._arodam_win_icons = (hs, hl)
    if not (hs or hl):
        return False

    def put(_ev: Any = None) -> None:
        try:
            hwnd = u.GetParent(root.winfo_id()) or root.winfo_id()
            if hs:
                u.SendMessageW(hwnd, WM_SETICON, 0, hs)
            if hl:
                u.SendMessageW(hwnd, WM_SETICON, 1, hl)
        except Exception:  # noqa: BLE001 — fail-open
            pass

    def on_map(ev: Any) -> None:
        if getattr(ev, "widget", None) is root:  # 자식 위젯의 Map 이벤트는 무시
            root.after_idle(put)  # Tk가 자기 아이콘을 붙인 다음에 다시 덮는다

    root.update_idletasks()  # 래퍼 HWND가 생긴 뒤에 보낸다
    put()
    root.bind("<Map>", on_map, add="+")
    return True


def _apply_window_icon(root: Any, tk_mod: Any = None, *, _user32: Any = None) -> bool:
    """창·작업 표시줄 아이콘을 아로담 브랜드 아이콘으로 바꾼다(기본 Tk 깃털·파이썬 아이콘 대체).

    ① 크기별 PNG(64·32·16)를 iconphoto로 넘긴다(Tk가 아이콘을 다시 붙일 때도 선명하게).
    ② Windows에서는 .ico를 LoadImageW + WM_SETICON으로 직접 붙인다.
    ``iconbitmap``은 쓰지 않는다: Tk가 .ico를 자체 파싱하면서 PNG 압축 프레임을 깨뜨린다.
    아이콘 파일이 없거나 최소 Tk·헤드리스여도 예외를 밖으로 내지 않는다(fail-open). 하나라도 적용되면 True.
    """
    applied = False
    try:
        tkm = _tk_module(tk_mod)
        photos = [tkm.PhotoImage(master=root, file=str(p)) for p in (ICON_PNG_64, ICON_PNG_32, ICON_PNG_16) if p.is_file()]
        if photos:
            root.iconphoto(True, *photos)
            root._arodam_icon_imgs = photos  # 참조를 붙잡아 두어야 GC로 사라지지 않는다
            root._arodam_icon_img = photos[0]
            applied = True
    except Exception:  # noqa: BLE001 — fail-open
        pass
    if (os.name == "nt" or _user32 is not None) and ICON_ICO.is_file():
        try:
            # 전역 windll.user32의 타입 선언을 바꾸지 않도록 전용 인스턴스를 쓴다
            u = _user32 if _user32 is not None else _typed_user32(ctypes.WinDLL("user32"))
            applied = _apply_win32_icon(root, u) or applied
        except Exception:  # noqa: BLE001 — fail-open
            pass
    return applied


def _load_header_icon(root: Any, tk_mod: Any = None) -> Any:
    """헤더 제목 옆에 둘 32px 브랜드 이미지. 실패하면 None(fail-open)."""
    try:
        if not ICON_PNG_32.is_file():
            return None
        tkm = _tk_module(tk_mod)
        img = tkm.PhotoImage(master=root, file=str(ICON_PNG_32))
        root._arodam_header_icon_img = img
        return img
    except Exception:  # noqa: BLE001 — fail-open
        return None
RE_PROGRESS = re.compile(r"^\[convert\]\s+(\d+)/(\d+)\s*(.*)$")

TEXTS: Dict[str, Dict[str, str]] = {
    "ko": {
        "title": f"아로담 런처 v{__version__}",
        "app_name": "아로담 런처",
        "subtitle": "내 AI의 기억과 내 문서의 지도를, 내 클라우드·로컬에",
        "lang_btn": "EN",
        "theme": "테마",
        "mode_cloud": "클라우드",
        "mode_local": "로컬",
        "detected": "감지됨",
        "not_detected": "미감지",
        "sec_brain": "① 지식 폴더",
        "brain_tip": "여러 PC 동기화는 개인 클라우드 폴더를, 단독·보안 PC는 로컬 폴더를 권장합니다. 팀 저장소는 ② 참고 폴더에 추가하세요.",
        "lbl_cloud": "추천 폴더",
        "lbl_kdir": "KNOWLEDGE 경로",
        "btn_browse": "찾아보기",
        "btn_init": "이 폴더 사용",
        "role_primary": "역할: 아로담 정돈 가능 (메인 기기)",
        "role_secondary": "역할: 기억 추가·검색 전용 (보조 기기)",
        "role_none": "역할: 지식 폴더를 연결하면 표시됩니다",
        "chk_canon": "이 PC에서 아로담 정돈 허용",
        "canon_tip": "아로담 정돈: 임시 기억(_inbox/)의 중복·구식을 걸러내어 정본(01_memory/)에 합치는 기능입니다. "
                     "새 기억 추가·검색은 모든 PC에서 가능하며, 충돌 방지를 위해 정돈은 1대 PC에서만 켜 두세요.",
        "canon_confirm_title": "아로담 정돈 켜기",
        "canon_confirm": "아로담 정돈(임시 기억 _inbox → 정본 01_memory 병합·점검)은 클라우드 동기화 충돌을 막기 위해 "
                         "한 번에 1대 PC에서만 켜는 것을 권장합니다. 평소 기억 저장과 검색은 보조 기기에서도 항상 가능합니다. "
                         "이 PC에서 아로담 정돈을 켤까요?",
        "log_canon_on": "이 PC에서 아로담 정돈을 켰습니다 (프로필 {profile}).",
        "log_canon_off": "이 PC의 아로담 정돈을 껐습니다 (프로필 {profile}) — 기억 추가·검색은 그대로 쓸 수 있습니다.",
        "sec_roots": "② 참고 폴더",
        "badge_ro": "읽기 전용",
        "roots_tip": "원본 폴더에는 파일을 만들거나 고치지 않습니다.",
        "btn_add_root": "+ 추가",
        "btn_rm_root": "목록에서 빼기",
        "btn_refresh": "새로고침",
        "sec_ai": "③ AI 연결",
        "ai_tip": "Claude Code는 터미널·편집기용, Claude Desktop은 일반 채팅 앱입니다. 둘 다 쓰면 함께 체크하세요.",
        "chk_coexist": "기존 kb 서버와 함께 쓰기",
        "coexist_hint": "이전에 등록한 kb 메모리 서버가 발견되었습니다. 함께 쓰려면 체크하세요.",
        "cand_current": "현재",
        "err_title": "아로담 런처 오류",
        "err_body": "런처 실행 중 오류가 발생했습니다.\n자세한 내용: {path}",
        "btn_connect": "AI에 연결",
        "btn_disconnect": "연결 해제",
        "btn_doctor": "상태 점검",
        "sec_run": "④ 실행",
        "btn_convert_reindex": "문서 반영",
        "tip_convert": "새로 추가·수정된 문서를 찾아볼 수 있게 정리합니다",
        "btn_prune": "임시 파일 정리",
        "tip_prune": "원본 문서는 지우지 않습니다",
        "btn_atlas": "아로담 성도 열기",
        "btn_atlas_stop": "성도 중지",
        "log_show": "로그 보기 ▸",
        "log_hide": "로그 접기 ▾",
        "ready": "준비됨",
        "running": "실행 중: {cmd}",
        "done_ok": "완료",
        "done_warn": "완료 (일부 문서 오류 — 로그를 확인하세요)",
        "warn_conv_continue": "[경고] 일부 문서 변환에 오류가 있었지만 색인을 계속 진행합니다.",
        "done_err": "실패 (종료 코드 {rc}) — 로그를 확인하세요",
        "warn_no_kdir": "먼저 KNOWLEDGE 폴더 경로를 선택하거나 입력하세요.",
        "warn_no_sel": "목록에서 뺄 폴더를 먼저 선택하세요.",
        "warn_no_ai": "연결할 AI를 1개 이상 체크하세요.",
        "confirm_rm": "선택한 폴더를 목록에서 뺄까요?\n(원본 파일은 절대 삭제되지 않습니다)",
        "confirm_close_busy": "현재 작업이 진행 중입니다. 작업을 중단하고 런처를 닫을까요?",
        "atlas_running": "아로담 성도를 열었습니다.",
        "atlas_stopping": "아로담 성도를 닫는 중입니다.",
        "atlas_no_response": "아로담 성도가 응답하지 않습니다. 성도 창을 직접 닫아 주세요.",
        "atlas_stopped": "아로담 성도를 중지했습니다.",
        "status_profile": "[{mode}] {profile} · {cloud}",
        "status_no_brain": "아직 지식 폴더가 없습니다 — ①에서 폴더를 고르고 [이 폴더 사용]을 누르세요.",
        "pick_kdir": "KNOWLEDGE를 둘 폴더(또는 기존 KNOWLEDGE 폴더) 선택",
        "pick_doc": "읽기 전용으로 연결할 참고 폴더 선택",
        "fallback_msg": "GUI(tkinter)를 열 수 없는 환경입니다. 터미널 마법사(`arodam quickstart`)를 사용하세요.",
    },
    "en": {
        "title": f"Arodam Launcher v{__version__}",
        "app_name": "Arodam Launcher",
        "subtitle": "Your AI's memory and your documents' map — cloud or local",
        "lang_btn": "한",
        "theme": "Theme",
        "mode_cloud": "Cloud",
        "mode_local": "Local",
        "detected": "Detected",
        "not_detected": "Not found",
        "sec_brain": "① Knowledge",
        "brain_tip": "Use a personal cloud folder to sync across PCs, or a local folder for a standalone/restricted PC. Add team repos in ② Reference Folders.",
        "lbl_cloud": "Suggested",
        "lbl_kdir": "KNOWLEDGE path",
        "btn_browse": "Browse",
        "btn_init": "Use Folder",
        "role_primary": "Role: Arodam Tidy enabled (Primary PC)",
        "role_secondary": "Role: Capture & search only (Secondary PC)",
        "role_none": "Role: shown once a knowledge folder is connected",
        "chk_canon": "Allow Arodam Tidy on this PC",
        "canon_tip": "Arodam Tidy: reviews temporary inbox cards (_inbox/) and merges approved notes into canonical memory (01_memory/). "
                     "Capture and search work on every PC; keep Tidy enabled on one PC to avoid sync conflicts.",
        "canon_confirm_title": "Enable Arodam Tidy",
        "canon_confirm": "Arodam Tidy (merging _inbox cards into canonical 01_memory notes) should stay enabled on only one PC at a time "
                         "to avoid cloud sync conflicts. Saving memories (_inbox) and searching always work on secondary PCs too. "
                         "Enable Arodam Tidy on this PC?",
        "log_canon_on": "Arodam Tidy enabled on this PC (profile {profile}).",
        "log_canon_off": "Arodam Tidy disabled on this PC (profile {profile}) — capture and search still work.",
        "sec_roots": "② Reference Folders",
        "badge_ro": "Read-only",
        "roots_tip": "Arodam never creates or edits files in the original folders.",
        "btn_add_root": "+ Add folder",
        "btn_rm_root": "Remove from list",
        "btn_refresh": "Refresh",
        "sec_ai": "③ AI Clients",
        "ai_tip": "Claude Code is for terminals/editors; Claude Desktop is the chat app. Check both if you use both.",
        "chk_coexist": "Use together with legacy kb server",
        "coexist_hint": "A previously registered kb memory server was found. Tick to keep using both.",
        "cand_current": "current",
        "err_title": "Arodam launcher error",
        "err_body": "The launcher hit an error.\nDetails: {path}",
        "btn_connect": "Connect AI",
        "btn_disconnect": "Disconnect",
        "btn_doctor": "Check Status",
        "sec_run": "④ Run",
        "btn_convert_reindex": "Update Docs",
        "tip_convert": "Prepares new or changed documents so they can be found",
        "btn_prune": "Clean Cache",
        "tip_prune": "Original documents are never deleted",
        "btn_atlas": "Open Atlas",
        "btn_atlas_stop": "Stop Atlas",
        "log_show": "Show log ▸",
        "log_hide": "Hide log ▾",
        "ready": "Ready",
        "running": "Running: {cmd}",
        "done_ok": "Done",
        "done_warn": "Done with warnings — see the log",
        "warn_conv_continue": "[warn] Some documents failed to convert; continuing with reindex.",
        "done_err": "Failed (exit {rc}) — see the log",
        "warn_no_kdir": "Please choose or enter a KNOWLEDGE folder path first.",
        "warn_no_sel": "Please select a folder from the list first.",
        "warn_no_ai": "Check at least one AI client.",
        "confirm_rm": "Remove the selected folder from the list?\n(Original files are never deleted.)",
        "confirm_close_busy": "A task is still running. Stop it and close Launcher?",
        "atlas_running": "Arodam Atlas is open.",
        "atlas_stopping": "Closing Arodam Atlas.",
        "atlas_no_response": "Arodam Atlas is not responding. Please close its window directly.",
        "atlas_stopped": "Arodam Atlas stopped.",
        "status_profile": "[{mode}] {profile} · {cloud}",
        "status_no_brain": "No knowledge folder yet — pick one in ① and click [Use Folder].",
        "pick_kdir": "Select folder for KNOWLEDGE (or existing KNOWLEDGE folder)",
        "pick_doc": "Select a reference folder (read-only)",
        "fallback_msg": "GUI (tkinter) is unavailable in this environment. Use `arodam quickstart` in the terminal.",
    },
}


# ---------------------------------------------------------------------------
# 순수 도우미(헤드리스 단위 테스트 가능)
# ---------------------------------------------------------------------------

def build_cli_cmd(
    sub_args: Sequence[str],
    *,
    profile: Optional[str] = None,
    config_path: Optional[str] = None,
    python_exe: Optional[str] = None,
) -> List[str]:
    """모든 GUI 버튼이 호출하는 단일 CLI 서브프로세스 명령을 조립한다."""
    cmd = [python_exe or sys.executable, "-P", "-B", "-X", "utf8", "-m", "arodam.cli", *sub_args]
    sub = sub_args[0] if sub_args else ""
    if sub not in ("init", "quickstart"):
        if profile and "--profile" not in sub_args:
            cmd.extend(["--profile", profile])
        if config_path and "--config" not in sub_args:
            cmd.extend(["--config", config_path])
    return cmd


def parse_progress_line(line: str) -> Optional[Tuple[int, int, str]]:
    """``[convert] 12/85 path`` 진행률 줄을 파싱한다."""
    m = RE_PROGRESS.match((line or "").strip())
    if not m:
        return None
    cur, total = int(m.group(1)), int(m.group(2))
    return (cur, total, m.group(3).strip()) if total > 0 else None


def should_continue_after_error(step: Sequence[str], rc: int) -> bool:
    """``convert`` 단계의 부분 문서 오류(rc=1)만 후속 ``reindex``를 계속 진행하고, 설정 오류(rc=2) 등은 즉시 중단한다."""
    return bool(step) and step[0] == "convert" and int(rc) == 1


def _work_area_height(root: Any) -> int:
    """창이 잘리지 않는 화면 작업영역 높이(작업표시줄·제목표시줄 여유 제외)."""
    if os.name == "nt":
        try:
            from ctypes import wintypes  # noqa: PLC0415

            rect = wintypes.RECT()
            u = ctypes.WinDLL("user32")
            u.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
            u.SystemParametersInfoW.restype = wintypes.BOOL
            if u.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                h = int(rect.bottom - rect.top) - 48
                if h >= 320:
                    return h
        except Exception:  # noqa: BLE001 — fail-open
            pass
    try:
        sh = int(root.winfo_screenheight())
        if sh >= 400:
            return sh - 80
    except Exception:  # noqa: BLE001
        pass
    return 720


AI_CLIENT_ORDER = ("claude", "claude-desktop", "antigravity", "codex")  # 2×2: 위 Claude 둘 · 아래 나머지


def detect_clients(env: Optional[Dict[str, str]] = None) -> Dict[str, bool]:
    ce = _connect.ClientEnv(env)
    return {
        "claude": bool(ce.find_cli("claude") or ce.claude_dir.is_dir()),
        "claude-desktop": bool(ce.claude_desktop_detected),
        "antigravity": bool(ce.antigravity_detected),
        "codex": bool(ce.codex_detected),
    }


ROOT_TAGS: Dict[str, Tuple[str, str, str]] = {
    "ko": ("[클라우드]", "[로컬]", "[없음]"),
    "en": ("[Cloud]", "[Local]", "[missing]"),
}


def format_root_entries(payload: Dict[str, Any], lang: str = "ko") -> List[Tuple[str, str]]:
    """``arodam list-roots`` JSON 출력 → ``[(표시 라벨, remove-root 인자)]``. 라벨만 언어를 따른다."""
    t_cloud, t_local, t_missing = ROOT_TAGS.get(lang, ROOT_TAGS["ko"])
    out: List[Tuple[str, str]] = []
    for row in payload.get("doc_roots") or []:
        rel = str(row.get("doc_root") or "")
        mark = "" if row.get("exists", True) else f" {t_missing}"
        out.append((f"{t_cloud} {rel}{mark}", rel))
    for row in payload.get("local_doc_roots") or []:
        key = str(row.get("doc_root") or "")
        path = str(row.get("path") or "")
        mark = "" if row.get("exists", True) else f" {t_missing}"
        out.append((f"{t_local} {key}  ({path}){mark}", key))
    return out


def knowledge_candidates(
    cloud_cands: Sequence[Dict[str, str]],
    *,
    current_cloud_root: Optional[str] = None,
    current_kb_root: Optional[str] = None,
    current_tag: str = "현재",
) -> List[Tuple[str, str]]:
    """1번 '추천 폴더' 콤보박스 항목 ``[(라벨, KNOWLEDGE 경로)]``.

    - 공유 문서함 바로가기(gdrive_shared)는 KNOWLEDGE를 만들 자리가 아니므로 뺀다.
    - 활성 프로필이 있으면 맨 위, 이미 ``Arodam/KNOWLEDGE``가 있는 후보가 그다음.
    """
    out: List[Tuple[str, str]] = []
    if current_cloud_root and current_kb_root:
        out.append((f"[{current_tag}] {current_cloud_root}", str(current_kb_root)))
    existing: List[Tuple[str, str]] = []
    others: List[Tuple[str, str]] = []
    for c in cloud_cands:
        if c.get("kind") == "gdrive_shared":
            continue
        kdir = Path(c["path"]) / "Arodam" / "KNOWLEDGE"
        item = (f"[{c['kind']}] {c['path']}", str(kdir))
        try:
            (existing if kdir.is_dir() else others).append(item)
        except OSError:
            others.append(item)
    return out + existing + others


def storage_mode(cloud_root: Any) -> str:
    """브레인 루트가 클라우드 동기화 폴더이면 ``cloud``, 일반 로컬 폴더이면 ``local``."""
    try:
        target = Path(cloud_root)
        if _paths.sync_dir_reason(target):
            return "cloud"
        for cand in _paths.discover_cloud_roots():
            cp = cand.get("path")
            if cp and _paths.is_under(target, Path(cp)):
                return "cloud"
        return "local"
    except Exception:  # noqa: BLE001 — fail-open
        return "local"


class LauncherInstanceLock:
    """런처 단일 인스턴스 OS 파일 잠금(프로세스 종료 시 커널이 자동 해제)."""

    def __init__(self, fd: Optional[int], path: Path) -> None:
        self._fd: Optional[int] = fd
        self.path = path

    def release(self) -> None:
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        try:
            if os.name == "nt":
                import msvcrt  # noqa: PLC0415

                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl  # noqa: PLC0415

                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass


def acquire_launcher_lock(state_dir: Optional[Path] = None, *, name: str = "launcher.lock") -> Optional[LauncherInstanceLock]:
    """단일 인스턴스 잠금을 논블로킹으로 획득한다. 이미 다른 런처(또는 같은 이름의 잠금)가 있으면 None."""
    base = Path(state_dir) if state_dir is not None else _paths.arodam_home()
    try:
        base.mkdir(parents=True, exist_ok=True)
        lock_path = base / name
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        # 잠금 파일을 만들 수 없는 읽기 전용/특수 환경에서는 단일 실행 보장 없이 창을 연다(fail-open)
        return LauncherInstanceLock(None, base / name)
    try:
        if os.name == "nt":
            import msvcrt  # noqa: PLC0415

            if os.fstat(fd).st_size == 0:
                os.write(fd, b"0")
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl  # noqa: PLC0415

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return LauncherInstanceLock(fd, lock_path)
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        return None


def signal_launcher_raise(state_dir: Optional[Path] = None) -> bool:
    """실행 중인 런처에 '창을 앞으로 올려 달라'는 신호 파일을 남긴다."""
    base = Path(state_dir) if state_dir is not None else _paths.arodam_home()
    try:
        base.mkdir(parents=True, exist_ok=True)
        (base / "launcher.raise").write_text(f"{time.time():.6f}\n", encoding="utf-8")
        return True
    except OSError:
        return False


def consume_launcher_raise(state_dir: Optional[Path] = None) -> bool:
    """대기 중인 창 복원 신호가 있으면 소비하고 True를 돌려준다."""
    base = Path(state_dir) if state_dir is not None else _paths.arodam_home()
    sig = base / "launcher.raise"
    if not sig.exists():
        return False
    try:
        sig.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def _clear_topmost(root: Any) -> None:
    try:
        root.attributes("-topmost", False)
    except Exception:  # noqa: BLE001
        pass


def bring_window_to_front(root: Any) -> None:
    """최소화·뒤에 가린 런처 창을 앞으로 복원한다(최대화 상태는 유지, Windows 포그라운드 제한 우회 후 topmost 해제)."""
    try:
        st = root.state()
        if st in ("iconic", "withdrawn"):
            root.deiconify()
            root.state("normal")
    except Exception:  # noqa: BLE001
        try:
            root.deiconify()
        except Exception:  # noqa: BLE001
            pass
    try:
        root.lift()
        root.attributes("-topmost", True)
        root.after(150, lambda: _clear_topmost(root))
        root.focus_force()
    except Exception:  # noqa: BLE001
        pass


def device_role(writable_canonical: Optional[bool]) -> str:
    """``writable_canonical`` → ``primary``(정본 정리 가능) / ``secondary``(기억 추가·검색 전용)."""
    return "primary" if writable_canonical is True else "secondary"


def set_writable_canonical(profile_name: str, value: bool, *, env: Optional[Mapping[str, str]] = None) -> Path:
    """로컬 profiles.json에서 한 프로필의 ``writable_canonical``만 바꿔 원자적으로 저장한다(다른 키·프로필 보존)."""
    home = _paths.arodam_home(os.environ if env is None else env)
    data = _config.load_profiles(home)
    if data is None or profile_name not in data["profiles"]:
        raise _config.ConfigError(f"profiles.json에 '{profile_name}' 프로필이 없습니다.")
    data["profiles"][profile_name]["writable_canonical"] = bool(value)
    return _config.save_profiles(home, data)


def apply_canonical_toggle(
    profile_name: str,
    want: bool,
    confirm: Callable[[], bool],
    *,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[bool]:
    """정본 정리 전환. 켜기(false→true)는 ``confirm()``이 승인할 때만 저장하고, 끄기는 바로 저장한다.

    저장한 새 값을 돌려주며, 사용자가 취소하면 아무것도 쓰지 않고 None을 돌려준다.
    """
    if want and not confirm():
        return None
    set_writable_canonical(profile_name, want, env=env)
    return bool(want)


def detect_legacy_kb_safe() -> bool:
    """기존 kb MCP 등록이 있는지(읽기 전용 탐지 · 실패하면 False)."""
    try:
        return bool(_connect.detect_legacy_kb(_connect.ClientEnv()))
    except Exception:  # noqa: BLE001 — fail-open
        return False


def gui_error_log_path() -> Path:
    """GUI 미처리 예외 로그 위치(Windows ``%LOCALAPPDATA%\\arodam\\logs``, 그 밖 ``~/.arodam/logs``)."""
    lad = (os.environ.get("LOCALAPPDATA") or "").strip() if os.name == "nt" else ""
    base = Path(lad) / "arodam" if lad else _paths.user_home() / ".arodam"
    return base / "logs" / "gui_error.log"


def _write_gui_error(exc: BaseException) -> Optional[Path]:
    """traceback을 UTF-8 로그에 덧붙인다. pythonw에는 콘솔이 없어 이것이 유일한 진단 단서다."""
    import traceback  # noqa: PLC0415
    from datetime import datetime  # noqa: PLC0415

    try:
        p = gui_error_log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"===== {datetime.now().isoformat(timespec='seconds')} arodam {__version__} =====\n")
            f.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
        return p
    except Exception:  # noqa: BLE001 — 로그 실패로 다시 죽지 않는다
        return None


def setup_windows_dpi_and_appid() -> None:
    """Windows HiDPI 선명도 + 작업표시줄 AppUserModelID 설정(실패 시 조용히 무시)."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:  # noqa: BLE001
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def _cli_env() -> Dict[str, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


# ---------------------------------------------------------------------------
# Tkinter Thin Shell 창
# ---------------------------------------------------------------------------

def _default_font_family() -> str:
    if sys.platform.startswith("win"):
        return "Malgun Gothic"
    if sys.platform == "darwin":
        return "Apple SD Gothic Neo"
    return "Sans"


def launch(
    *,
    profile: Optional[str] = None,
    config_path: Optional[str] = None,
    lang: Optional[str] = None,
    headless_fallback: bool = True,
    single_instance: bool = True,
    _tk_loader: Any = None,
) -> int:
    """Tkinter 런처를 띄운다. tkinter 미내장/헤드리스면 CLI quickstart(또는 안내)로 폴백한다.

    이미 같은 ``ARODAM_HOME``에서 런처가 실행 중이면 새 창을 중복으로 띄우지 않고 기존 창을 앞으로 올린다.
    처리되지 않은 예외는 ``gui_error.log``에 남기고 가능하면 메시지 창으로 위치를 알린다
    (pythonw.exe로 실행되면 콘솔이 없어 그 밖에는 오류를 볼 방법이 없다).
    """
    cur_lang = i18n.resolve_lang(lang or "auto")
    try:
        return _launch(profile=profile, config_path=config_path, cur_lang=cur_lang,
                       headless_fallback=headless_fallback, single_instance=single_instance,
                       _tk_loader=_tk_loader)
    except Exception as exc:  # noqa: BLE001 — 최상위 방어선
        log_p = _write_gui_error(exc)
        tbl = TEXTS.get(cur_lang, TEXTS["en"])
        if sys.stderr is not None:
            try:
                sys.stderr.write(f"[arodam gui] {type(exc).__name__}: {exc} (log: {log_p})\n")
            except Exception:  # noqa: BLE001
                pass
        try:
            if _tk_loader is not None:
                _tk, _ttk, _fd, mb = _tk_loader()
            else:
                from tkinter import messagebox as mb  # noqa: PLC0415
            mb.showerror(tbl["err_title"], tbl["err_body"].format(path=log_p or "-"))
        except Exception:  # noqa: BLE001 — 표시할 수 없으면 로그만 남긴다
            pass
        return 1


def _launch(
    *,
    profile: Optional[str],
    config_path: Optional[str],
    cur_lang: str,
    headless_fallback: bool,
    single_instance: bool,
    _tk_loader: Any,
) -> int:
    state_dir = _paths.arodam_home()
    inst_lock: Optional[LauncherInstanceLock] = None
    if single_instance:
        inst_lock = acquire_launcher_lock(state_dir)
        if inst_lock is None:
            signal_launcher_raise(state_dir)
            return 0
    try:
        try:
            if _tk_loader is not None:
                tk, ttk, filedialog, messagebox = _tk_loader()
            else:
                import tkinter as tk  # type: ignore[no-redef]
                from tkinter import filedialog, messagebox, ttk  # type: ignore[no-redef]
            setup_windows_dpi_and_appid()
            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001 — ImportError / TclError 등
            msg = TEXTS.get(cur_lang, TEXTS["en"])["fallback_msg"]
            # pythonw.exe에서는 sys.stderr·sys.stdin이 None이다
            if sys.stderr is not None:
                sys.stderr.write(f"[arodam gui] {msg} ({type(exc).__name__})\n")
            if headless_fallback and sys.stdin is not None and sys.stdin.isatty():
                from . import cli

                return cli.run_quickstart()
            return 0

        root.withdraw()  # 다 그린 뒤 한 번에 보여 준다(다크 제목표시줄·크기 계산이 끝난 상태로)
        ui = _build_ui(root, tk, ttk, filedialog, messagebox,
                       profile=profile, config_path=config_path, cur_lang=cur_lang,
                       state_dir=state_dir)
        _apply_window_icon(root, tk)
        gui_theme.apply_dwm_dark_titlebar(root, ui["state"]["theme"] == "dark")
        ui["fit"]()
        root.deiconify()
        ui["refresh_roots"]()
        ui["start_polling"]()
        root.mainloop()
        return 0
    finally:
        if inst_lock is not None:
            inst_lock.release()


def _build_ui(
    root: Any,
    tk: Any,
    ttk: Any,
    filedialog: Any,
    messagebox: Any,
    *,
    profile: Optional[str],
    config_path: Optional[str],
    cur_lang: str,
    theme: Optional[str] = None,
    state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """런처 화면을 짓는다(창 표시·mainloop는 호출하는 쪽 몫). 숨김 Tk로 스모크 테스트할 수 있도록 조작 함수를 돌려준다."""
    prefs = gui_theme.load_gui_prefs()
    state: Dict[str, Any] = {"lang": cur_lang, "theme": theme or gui_theme.resolve_theme(prefs), "log_open": False}
    pal = gui_theme.palette(state["theme"])
    font_fam = _default_font_family()
    try:
        scale = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
    except Exception:  # noqa: BLE001
        scale = 1.0
    state["scale"] = scale
    # 카드 안쪽 여백 + 150% 배율 세로 스크롤바 폭을 고려해 안내문 줄바꿈 폭을 잡는다.
    wrap = int(560 * scale)

    # 콤보박스 드롭다운 색은 콤보박스를 만들기 전에 option_add로 넣어야 한다
    for k, v in gui_theme.combobox_list_options(pal):
        root.option_add(k, v)
    style = ttk.Style(root)
    gui_theme.apply_style(style, pal, font_fam)
    gui_theme.install_checkbox_indicator(root, style, tk, pal, scale)  # clam X → 둥근 ✓ (theme_use 뒤)

    roles: List[Tuple[Any, str]] = []
    texts: List[Tuple[Any, str]] = []  # (위젯, TEXTS 키) — 언어 전환 때 일괄 갱신
    q_events: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
    busy = {"on": False}
    closing = {"on": False}
    active_proc: Dict[str, Optional[subprocess.Popen]] = {"p": None}
    atlas_proc: Dict[str, Optional[subprocess.Popen]] = {"p": None}
    # 성도 창 상태: key=이 브레인의 창 이름 · on=떠 있음 · checked=마지막 확인 시각 · deadline=중지 응답 제한 시각
    atlas_state: Dict[str, Any] = {"key": "", "on": False, "checked": 0.0, "deadline": None}
    root_items: List[Tuple[str, str]] = []
    action_buttons: List[Any] = []
    last_roots_payload: Dict[str, Any] = {"p": None}

    def tr(key: str, **kw: Any) -> str:
        tbl = TEXTS.get(state["lang"], TEXTS["ko"])
        s = tbl.get(key, key)
        return s.format(**kw) if kw else s

    def tkw(widget: Any, role: str) -> Any:
        roles.append((widget, role))
        try:
            widget.configure(**gui_theme.role_config(role, pal))
        except Exception:  # noqa: BLE001
            pass
        return widget

    def label(parent: Any, key: Optional[str], role: str = "label", **kw: Any) -> Any:
        w = tkw(tk.Label(parent, anchor="w", bd=0, **kw), role)
        if key:
            texts.append((w, key))
        return w

    def button(parent: Any, key: str, kind: str = "Secondary", **kw: Any) -> Any:
        b = ttk.Button(parent, style=f"{kind}.TButton", **kw)
        texts.append((b, key))
        return b

    pad = int(14 * scale)
    gap = int(8 * scale)
    shell = tkw(tk.Frame(root, bd=0), "bg")
    shell.pack(fill="both", expand=True)

    # 하단 상태 바 + 접이식 로그 서랍은 항상 아래쪽에 고정(작은 화면에서도 가려지지 않게)
    bottom_box = tkw(tk.Frame(shell, bd=0, padx=pad, pady=int(8 * scale)), "bg")
    bottom_box.pack(side="bottom", fill="x")

    # 상단 스크롤 영역: 기존 outer 프레임을 Canvas 안쪽에 그대로 유지(위젯 계약·테마 동기화 보존)
    scroll_box = tkw(tk.Frame(shell, bd=0), "bg")
    scroll_box.pack(side="top", fill="both", expand=True)
    canvas = tkw(tk.Canvas(scroll_box, bd=0, highlightthickness=0), "bg")
    canvas.pack(side="left", fill="both", expand=True)
    sb_main = ttk.Scrollbar(scroll_box, orient="vertical", command=canvas.yview, style="Vertical.TScrollbar")
    canvas.configure(yscrollcommand=sb_main.set)
    outer = tkw(tk.Frame(canvas, bd=0, padx=pad, pady=int(10 * scale)), "bg")
    canvas_win = canvas.create_window((0, 0), window=outer, anchor="nw")

    def _sync_scrollbar() -> None:
        try:
            need = int(outer.winfo_reqheight()) > int(canvas.winfo_height()) + 2
            if need and not sb_main.winfo_manager():
                sb_main.pack(side="right", fill="y")
            elif not need and sb_main.winfo_manager():
                sb_main.pack_forget()
        except Exception:  # noqa: BLE001
            pass

    def _on_inner_configure(_ev: Any = None) -> None:
        try:
            bbox = canvas.bbox("all")
            if bbox:
                canvas.configure(scrollregion=bbox)
            _sync_scrollbar()
        except Exception:  # noqa: BLE001
            pass

    def _on_canvas_configure(ev: Any) -> None:
        try:
            if getattr(ev, "width", 0) > 1:
                canvas.itemconfigure(canvas_win, width=int(ev.width))
            _sync_scrollbar()
        except Exception:  # noqa: BLE001
            pass

    outer.bind("<Configure>", _on_inner_configure)
    canvas.bind("<Configure>", _on_canvas_configure)

    # ── 헤더: 아이콘 · 아로담 · 버전 배지 · 상태 점 · (오른쪽) 테마 · 언어 ──
    head = tkw(tk.Frame(outer, bd=0), "bg")
    head.pack(fill="x", pady=(0, gap))
    icon_path = gui_theme.pick_header_icon(ASSETS_DIR, scale)
    if icon_path is not None:
        try:
            img = tk.PhotoImage(master=root, file=str(icon_path))
            root._arodam_header_icon_img = img
            tkw(tk.Label(head, image=img, bd=0), "label_bg").pack(side="left", padx=(0, gap))
        except Exception:  # noqa: BLE001 — fail-open
            pass
    title_col = tkw(tk.Frame(head, bd=0), "bg")
    title_col.pack(side="left", fill="x", expand=True)
    title_row = tkw(tk.Frame(title_col, bd=0), "bg")
    title_row.pack(anchor="w")
    lbl_app = label(title_row, "app_name", "label_bg", font=(font_fam, 15, "bold"))
    lbl_app.pack(side="left")
    lbl_ver = tkw(tk.Label(title_row, text=f" v{__version__} ", bd=0, font=(font_fam, 8)), "accent_badge")
    lbl_ver.pack(side="left", padx=(gap, 0), pady=(int(3 * scale), 0))
    lbl_sub = label(title_col, "subtitle", "muted_bg", font=(font_fam, 9))
    lbl_sub.pack(anchor="w")
    status_row = tkw(tk.Frame(title_col, bd=0), "bg")
    status_row.pack(anchor="w", pady=(int(2 * scale), 0))
    lbl_dot = tkw(tk.Label(status_row, text="●", bd=0, font=(font_fam, 9)), "label_bg")
    lbl_dot.pack(side="left")
    lbl_profile = label(status_row, None, "muted_bg", font=(font_fam, 9))
    lbl_profile.pack(side="left", padx=(int(4 * scale), 0))
    btn_lang = ttk.Button(head, style="Ghost.TButton", width=4)
    btn_lang.pack(side="right")
    btn_theme = ttk.Button(head, style="Ghost.TButton", width=6)
    btn_theme.pack(side="right", padx=(0, int(4 * scale)))

    def card(title_key: str, badge_key: Optional[str] = None) -> Tuple[Any, Any]:
        """직각 플랫 카드(1px 테두리). (카드, 본문 프레임)을 돌려준다."""
        c = tkw(tk.Frame(outer, bd=0, highlightthickness=1), "card")
        c.pack(fill="x", pady=(0, gap))
        hrow = tkw(tk.Frame(c, bd=0), "card")
        hrow.pack(fill="x", padx=pad, pady=(int(10 * scale), int(4 * scale)))
        label(hrow, title_key, "label", font=(font_fam, 10, "bold")).pack(side="left")
        if badge_key:
            label(hrow, badge_key, "badge", font=(font_fam, 8), padx=int(6 * scale)).pack(side="left", padx=(gap, 0))
        body = tkw(tk.Frame(c, bd=0), "card")
        body.pack(fill="x", padx=pad, pady=(0, int(10 * scale)))
        return c, body

    # ── ① 지식 폴더 ──
    _c1, b1 = card("sec_brain")
    label(b1, "brain_tip", "muted", font=(font_fam, 8), wraplength=wrap, justify="left").pack(anchor="w", pady=(0, int(6 * scale)))
    try:
        cloud_cands = _paths.discover_cloud_roots()
    except Exception:  # noqa: BLE001 — 탐지 실패는 후보 없음으로
        cloud_cands = []
    cur_cloud = cur_kb = None
    try:
        _cfg0 = _config.load_config(config_path, profile)
        cur_cloud, cur_kb = str(_cfg0.cloud_root), str(_cfg0.kb_root)
    except Exception:  # noqa: BLE001 — 활성 프로필 없음·설정 손상은 생략(fail-open)
        pass
    personal_default = str(_paths.user_home() / "Documents" / "Arodam" / "KNOWLEDGE")
    cand_map: Dict[str, str] = {}
    cand_labels: List[str] = []
    for lbl_c, kdir in knowledge_candidates(cloud_cands, current_cloud_root=cur_cloud, current_kb_root=cur_kb,
                                            current_tag=TEXTS.get(cur_lang, TEXTS["ko"])["cand_current"]):
        cand_labels.append(lbl_c)
        cand_map[lbl_c] = kdir
    personal_lbl = f"[personal] {_paths.user_home() / 'Documents' / 'Arodam'}"
    cand_labels.append(personal_lbl)
    cand_map[personal_lbl] = personal_default
    lw = 15
    r1 = tkw(tk.Frame(b1, bd=0), "card")
    r1.pack(fill="x", pady=(0, int(4 * scale)))
    label(r1, "lbl_cloud", "muted", width=lw).pack(side="left", padx=(0, int(6 * scale)))
    var_cloud = tk.StringVar(value=cand_labels[0] if cand_labels else "")
    cmb_cloud = ttk.Combobox(r1, textvariable=var_cloud, values=cand_labels, state="readonly")
    cmb_cloud.pack(side="left", fill="x", expand=True)
    r2 = tkw(tk.Frame(b1, bd=0), "card")
    r2.pack(fill="x")
    label(r2, "lbl_kdir", "muted", width=lw).pack(side="left", padx=(0, int(6 * scale)))
    var_kdir = tk.StringVar(value=cand_map.get(var_cloud.get(), personal_default))
    ent_kdir = ttk.Entry(r2, textvariable=var_kdir)
    ent_kdir.pack(side="left", fill="x", expand=True, padx=(0, int(6 * scale)))
    btn_browse = button(r2, "btn_browse", "Ghost")
    btn_browse.pack(side="left", padx=(0, int(4 * scale)))
    btn_init = button(r2, "btn_init", "Secondary")
    btn_init.pack(side="left")
    action_buttons.extend([btn_browse, btn_init])

    def _on_cloud_pick(_ev: Any = None) -> None:
        picked = cand_map.get(var_cloud.get())
        if picked:
            var_kdir.set(picked)

    cmb_cloud.bind("<<ComboboxSelected>>", _on_cloud_pick)
    # 창을 스크롤하다가 추천 폴더 콤보박스 위에서 휠을 굴려 KNOWLEDGE 경로가 의도치 않게 바뀌는 것을 방지
    cmb_cloud.bind("<MouseWheel>", lambda _ev: "break")
    cmb_cloud.bind("<Button-4>", lambda _ev: "break")
    cmb_cloud.bind("<Button-5>", lambda _ev: "break")

    # 기기 역할: 정본 정리(01_memory) 허용 여부 — 기억 추가(_inbox)·검색은 모든 PC에서 항상 가능
    canon: Dict[str, Any] = {"profile": None, "value": False, "locked": True, "known": False}
    r3 = tkw(tk.Frame(b1, bd=0), "card")
    r3.pack(fill="x", pady=(int(8 * scale), 0))
    lbl_role = label(r3, None, "badge", font=(font_fam, 8), padx=int(6 * scale))
    lbl_role.pack(side="left", padx=(0, gap))
    var_canon = tk.BooleanVar(value=False)
    chk_canon = ttk.Checkbutton(r3, variable=var_canon)
    texts.append((chk_canon, "chk_canon"))
    chk_canon.pack(side="left")
    label(b1, "canon_tip", "muted", font=(font_fam, 8), wraplength=wrap, justify="left").pack(anchor="w", pady=(int(4 * scale), 0))

    def render_role() -> None:
        if not canon["known"]:
            lbl_role.configure(text=tr("role_none"))
        else:
            lbl_role.configure(text=tr("role_primary") if device_role(canon["value"]) == "primary" else tr("role_secondary"))
        var_canon.set(bool(canon["value"]))
        editable = bool(canon["profile"]) and not canon["locked"] and not busy["on"]
        chk_canon.configure(state="normal" if editable else "disabled")

    # ── ② 참고 폴더 ──
    _c2, b2 = card("sec_roots", "badge_ro")
    label(b2, "roots_tip", "muted", font=(font_fam, 8), wraplength=wrap, justify="left").pack(anchor="w", pady=(0, int(6 * scale)))
    r_box = tkw(tk.Frame(b2, bd=0), "card")
    r_box.pack(fill="x")
    lst_roots = tkw(tk.Listbox(r_box, height=4, font=(font_fam, 9), activestyle="none", highlightthickness=1,
                               borderwidth=0, exportselection=False), "listbox")
    lst_roots.pack(side="left", fill="x", expand=True)
    sb_r = ttk.Scrollbar(r_box, orient="vertical", command=lst_roots.yview, style="Vertical.TScrollbar")
    sb_r.pack(side="left", fill="y")
    lst_roots.config(yscrollcommand=sb_r.set)
    r_btns = tkw(tk.Frame(r_box, bd=0, padx=int(8 * scale)), "card")
    r_btns.pack(side="left", fill="y")
    btn_add_root = button(r_btns, "btn_add_root", "Secondary")
    btn_add_root.pack(fill="x", pady=(0, int(4 * scale)))
    btn_rm_root = button(r_btns, "btn_rm_root", "Ghost")
    btn_rm_root.pack(fill="x", pady=(0, int(4 * scale)))
    btn_refresh = button(r_btns, "btn_refresh", "Ghost")
    btn_refresh.pack(fill="x")
    action_buttons.extend([btn_add_root, btn_rm_root, btn_refresh])

    # ── ③ AI 연결 ──
    _c3, b3 = card("sec_ai")
    label(b3, "ai_tip", "muted", font=(font_fam, 8), wraplength=wrap, justify="left").pack(anchor="w", pady=(0, int(6 * scale)))
    det = detect_clients()
    ai_row = tkw(tk.Frame(b3, bd=0), "card")
    ai_row.pack(fill="x", pady=(0, int(6 * scale)))
    var_ai = {cid: tk.BooleanVar(value=bool(det.get(cid))) for cid in AI_CLIENT_ORDER}
    if not any(det.values()):
        var_ai["claude"].set(True)
    ai_names = {"claude": "Claude Code", "claude-desktop": "Claude Desktop", "antigravity": "Antigravity",
                "codex": "Codex"}
    chk_ai: Dict[str, Any] = {}

    def ai_label(cid: str) -> str:
        """'Claude Code · 감지됨' / 'Codex · 미감지' — 체크 표시와 겹치는 앞 기호 없이 글자로 상태를 밝힌다."""
        return f"{ai_names[cid]} · {tr('detected') if det.get(cid) else tr('not_detected')}"

    # 4개를 한 줄에 늘어놓으면 창 폭이 벌어지므로 2×2 격자로 둔다(미감지는 흐린 글씨 + '· 미감지')
    for i, cid in enumerate(AI_CLIENT_ORDER):
        cb = ttk.Checkbutton(ai_row, variable=var_ai[cid], text=ai_label(cid),
                             style="TCheckbutton" if det.get(cid) else "Dim.TCheckbutton")
        cb.grid(row=i // 2, column=i % 2, sticky="w", padx=(0, int(24 * scale)), pady=(0, int(4 * scale)))
        chk_ai[cid] = cb
    var_coexist = tk.BooleanVar(value=False)
    chk_coexist = ttk.Checkbutton(b3, variable=var_coexist)
    texts.append((chk_coexist, "chk_coexist"))
    lbl_coexist_hint = label(b3, "coexist_hint", "muted", font=(font_fam, 8), wraplength=wrap, justify="left")
    # 기존 kb 등록이 실제로 있을 때만 보인다(신규 사용자 화면에는 낯선 옵션을 두지 않는다)
    if detect_legacy_kb_safe():
        chk_coexist.pack(anchor="w")
        lbl_coexist_hint.pack(anchor="w", pady=(0, int(6 * scale)))
    ai_btns = tkw(tk.Frame(b3, bd=0), "card")
    ai_btns.pack(fill="x")
    btn_connect = button(ai_btns, "btn_connect", "Secondary")
    btn_connect.pack(side="left", padx=(0, int(6 * scale)))
    btn_disconnect = button(ai_btns, "btn_disconnect", "Ghost")
    btn_disconnect.pack(side="left")
    btn_doctor = button(ai_btns, "btn_doctor", "Ghost")
    btn_doctor.pack(side="right")
    action_buttons.extend([btn_connect, btn_disconnect, btn_doctor])

    # ── ④ 실행 ──
    _c4, b4 = card("sec_run")
    run_row = tkw(tk.Frame(b4, bd=0), "card")
    run_row.pack(fill="x")
    btn_conv = button(run_row, "btn_convert_reindex", "Secondary")
    btn_conv.pack(side="left", padx=(0, int(6 * scale)))
    btn_prune = button(run_row, "btn_prune", "Ghost")
    btn_prune.pack(side="left")
    btn_atlas = ttk.Button(run_row, style="Primary.TButton")
    btn_atlas.pack(side="right")
    action_buttons.extend([btn_conv, btn_prune])
    lbl_run_tip = label(b4, None, "muted", font=(font_fam, 8), wraplength=wrap, justify="left")
    lbl_run_tip.pack(anchor="w", pady=(int(6 * scale), 0))

    # ── 상태 바 + 접이식 로그 서랍(하단 고정 영역) ──
    bar = tkw(tk.Frame(bottom_box, bd=0), "bg")
    bar.pack(fill="x")
    lbl_status = label(bar, None, "muted_bg", font=(font_fam, 9))
    lbl_status.pack(side="left", fill="x", expand=True)
    btn_log = ttk.Button(bar, style="Ghost.TButton")
    btn_log.pack(side="right")
    pbar = ttk.Progressbar(bar, mode="determinate", length=int(160 * scale), maximum=100, style="TProgressbar")
    pbar.pack(side="right", padx=(0, gap))
    f_log = tkw(tk.Frame(bottom_box, bd=0, highlightthickness=1), "card")
    txt_log = tkw(tk.Text(f_log, height=10, wrap="word", state="disabled", borderwidth=0, highlightthickness=0,
                          padx=int(8 * scale), pady=int(6 * scale),
                          font=("Consolas" if os.name == "nt" else "Courier", 9)), "text")
    txt_log.pack(side="left", fill="both", expand=True)
    sb_log = ttk.Scrollbar(f_log, orient="vertical", command=txt_log.yview, style="Vertical.TScrollbar")
    sb_log.pack(side="right", fill="y")
    txt_log.config(yscrollcommand=sb_log.set)

    def _wheel_ignored(widget: Any) -> bool:
        cur = widget
        while cur is not None:
            if cur in (lst_roots, txt_log, cmb_cloud):
                return True
            try:
                if str(cur.winfo_class()) in ("Listbox", "Text", "TCombobox"):
                    return True
            except Exception:  # noqa: BLE001
                pass
            cur = getattr(cur, "master", None)
        return False

    def _on_mousewheel(ev: Any) -> None:
        try:
            if _wheel_ignored(getattr(ev, "widget", None)):
                return
            if int(outer.winfo_reqheight()) <= int(canvas.winfo_height()) + 2:
                return
            delta = getattr(ev, "delta", 0)
            if delta:
                step = -1 if delta > 0 else 1
            elif getattr(ev, "num", 0) == 4:
                step = -1
            elif getattr(ev, "num", 0) == 5:
                step = 1
            else:
                return
            canvas.yview_scroll(step, "units")
        except Exception:  # noqa: BLE001
            pass

    root.bind("<MouseWheel>", _on_mousewheel, add="+")
    root.bind("<Button-4>", _on_mousewheel, add="+")
    root.bind("<Button-5>", _on_mousewheel, add="+")

    def fit() -> None:
        """내용에 맞춰 창 크기를 잡되 작업영역 높이를 넘기지 않는다(초과분은 세로 스크롤)."""
        try:
            root.update_idletasks()
            work_h = max(360, int(_work_area_height(root)))
            inner_h = max(200, int(outer.winfo_reqheight()))
            bottom_h = max(24, int(bottom_box.winfo_reqheight()))
            avail_h = max(180, work_h - bottom_h)
            canvas_h = min(inner_h, avail_h)
            canvas.configure(height=canvas_h)
            bbox = canvas.bbox("all")
            if bbox:
                canvas.configure(scrollregion=bbox)
            if inner_h > canvas_h + 2:
                if not sb_main.winfo_manager():
                    sb_main.pack(side="right", fill="y")
            elif sb_main.winfo_manager():
                sb_main.pack_forget()
            root.geometry("")
            root.update_idletasks()
            req_h = int(root.winfo_reqheight())
            min_w = int(640 * scale)
            min_h = min(req_h, work_h)
            root.minsize(min_w, min_h)
            if req_h > work_h:
                root.geometry(f"{max(min_w, int(root.winfo_reqwidth()))}x{work_h}")
        except Exception:  # noqa: BLE001
            pass

    def set_log_open(on: bool) -> None:
        if on == state["log_open"]:
            return
        state["log_open"] = on
        if on:
            f_log.pack(fill="both", expand=True, pady=(gap, 0))
        else:
            f_log.pack_forget()
        btn_log.configure(text=tr("log_hide") if on else tr("log_show"))
        fit()

    def log_append(line: str) -> None:
        txt_log.configure(state="normal")
        txt_log.insert("end", line.rstrip("\n") + "\n")
        txt_log.see("end")
        txt_log.configure(state="disabled")

    def set_busy(on: bool, label_text: str = "") -> None:
        busy["on"] = on
        st = "disabled" if on else "normal"
        for b in action_buttons:
            b.configure(state=st)
        lbl_status.configure(text=label_text or tr("ready"))
        render_role()
        if on:
            pbar.configure(mode="indeterminate")
            pbar.start(12)
        else:
            pbar.stop()
            pbar.configure(mode="determinate", value=0)

    def refresh_brain_status() -> None:
        p = gui_theme.palette(state["theme"])
        try:
            cfg = _config.load_config(config_path, profile)
            atlas_state["key"] = atlas_window.key_for(cfg)
            mode_lbl = tr("mode_cloud" if storage_mode(cfg.cloud_root) == "cloud" else "mode_local")
            lbl_profile.configure(
                text=tr("status_profile", mode=mode_lbl, profile=cfg.profile_name or cfg.source, cloud=str(cfg.cloud_root))
            )
            lbl_dot.configure(fg=p["ok"])
            var_kdir.set(str(cfg.kb_root))
            # 전환은 로컬 profiles.json 프로필로 연 경우에만(명시 설정 파일·마커 전용은 표시만)
            canon.update(known=True, value=cfg.writable_canonical is True,
                         profile=cfg.profile_name if config_path is None else None,
                         locked=cfg.read_only_reason is not None)
        except _config.ConfigError:
            lbl_profile.configure(text=tr("status_no_brain"))
            lbl_dot.configure(fg=p["warn"])
            canon.update(known=False, value=False, profile=None, locked=True)
        render_role()

    def on_canon_toggle() -> None:
        want = bool(var_canon.get())
        prof = canon["profile"]
        if not prof or canon["locked"] or busy["on"] or want == bool(canon["value"]):
            render_role()
            return
        try:
            res = apply_canonical_toggle(
                prof, want, lambda: bool(messagebox.askyesno(tr("canon_confirm_title"), tr("canon_confirm"))))
        except Exception as exc:  # noqa: BLE001 — 저장 실패는 로그에 남기고 화면은 원래 값으로
            log_append(f"[ERROR] {exc}")
            set_log_open(True)
            res = None
        if res is not None:
            canon["value"] = res
            log_append(tr("log_canon_on" if res else "log_canon_off", profile=prof))
            lbl_status.configure(text=tr("log_canon_on" if res else "log_canon_off", profile=prof))
        render_role()

    def relabel_roots(payload: Dict[str, Any]) -> None:
        nonlocal root_items
        lst_roots.delete(0, "end")
        root_items = format_root_entries(payload, state["lang"])
        for display, _arg in root_items:
            lst_roots.insert("end", display)

    def refresh_roots_sync() -> None:
        nonlocal root_items
        cmd = build_cli_cmd(["list-roots"], profile=profile, config_path=config_path)
        cp = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            env=_cli_env(), creationflags=_creation_flags())
        lst_roots.delete(0, "end")
        root_items = []
        last_roots_payload["p"] = None
        if cp.returncode == 0:
            try:
                payload = json.loads(cp.stdout)
                last_roots_payload["p"] = payload
                relabel_roots(payload)
            except ValueError:
                pass

    def atlas_on() -> bool:
        """성도 창이 떠 있는지. 시작 메뉴로 열었거나 런처를 다시 켠 경우도 잠금으로 알아본다."""
        p = atlas_proc["p"]
        atlas_state["on"] = (p is not None and p.poll() is None) or (
            bool(atlas_state["key"]) and atlas_window.is_running(atlas_state["key"]))
        atlas_state["checked"] = time.monotonic()
        return bool(atlas_state["on"])

    def apply_lang() -> None:
        root.title(tr("title"))
        for w, key in texts:
            try:
                w.configure(text=tr(key))
            except Exception:  # noqa: BLE001
                pass
        btn_lang.configure(text=tr("lang_btn"))
        btn_theme.configure(text=tr("theme"))
        for cid_l, cb_l in chk_ai.items():
            cb_l.configure(text=ai_label(cid_l))
        btn_atlas.configure(text=tr("btn_atlas_stop") if atlas_on() else tr("btn_atlas"))
        btn_log.configure(text=tr("log_hide") if state["log_open"] else tr("log_show"))
        lbl_run_tip.configure(text=f"{tr('btn_convert_reindex')}: {tr('tip_convert')} · {tr('btn_prune')}: {tr('tip_prune')}")
        if not busy["on"]:
            lbl_status.configure(text=tr("ready"))
        refresh_brain_status()
        if last_roots_payload["p"] is not None:
            relabel_roots(last_roots_payload["p"])

    def set_theme(name: str) -> None:
        nonlocal pal
        if name not in gui_theme.PALETTES:
            return
        state["theme"] = name
        pal = gui_theme.palette(name)
        gui_theme.apply_style(style, pal, font_fam)
        gui_theme.install_checkbox_indicator(root, style, tk, pal, scale)  # 요소는 그대로, 그림 데이터만 교체
        gui_theme.apply_palette(root, pal, roles, [cmb_cloud])
        dwm_ok = gui_theme.apply_dwm_dark_titlebar(root, name == "dark")
        # Windows 10은 보이는 창의 제목표시줄을 바로 다시 그리지 않으므로 숨겼다 다시 띄운다
        if dwm_ok and os.name == "nt" and root.state() == "normal":
            try:
                root.withdraw()
                root.deiconify()
            except Exception:  # noqa: BLE001
                pass
        gui_theme.save_gui_prefs({**gui_theme.load_gui_prefs(), "theme": name})
        apply_lang()

    def run_cli_sequence(steps: List[List[str]], *, refresh_after: bool = False) -> None:
        if busy["on"]:
            return
        label_text = " && ".join("arodam " + " ".join(s[:2]) for s in steps)
        set_busy(True, tr("running", cmd=label_text))
        set_log_open(True)  # 실행 결과는 로그에 나오므로 펼친다

        def worker() -> None:
            last_rc = 0
            had_warn = False
            for step in steps:
                if closing["on"]:
                    break
                cmd = build_cli_cmd(step, profile=profile, config_path=config_path)
                q_events.put(("log", f"$ arodam {' '.join(step)}"))
                try:
                    proc = subprocess.Popen(
                        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True, encoding="utf-8", errors="replace",
                        env=_cli_env(), creationflags=_creation_flags(),
                    )
                    active_proc["p"] = proc
                    assert proc.stdout is not None
                    for line in proc.stdout:
                        if closing["on"]:
                            break
                        prog = parse_progress_line(line)
                        if prog is not None:
                            q_events.put(("progress", prog))
                        q_events.put(("log", line))
                    rc = proc.wait()
                except OSError as exc:
                    q_events.put(("log", f"[ERROR] {exc}"))
                    rc = 1
                finally:
                    active_proc["p"] = None
                if closing["on"]:
                    break
                if rc != 0:
                    if should_continue_after_error(step, rc):
                        had_warn = True
                        q_events.put(("log", tr("warn_conv_continue")))
                        continue
                    last_rc = rc
                    break
            if not closing["on"]:
                q_events.put(("done", (last_rc, had_warn, refresh_after)))

        threading.Thread(target=worker, daemon=True).start()

    # 버튼 핸들러
    def on_browse() -> None:
        chosen = filedialog.askdirectory(title=tr("pick_kdir"))
        if not chosen:
            return
        p = Path(chosen)
        var_kdir.set(str(p if p.name.lower() == "knowledge" else (p / "KNOWLEDGE")))

    def on_init() -> None:
        kd = var_kdir.get().strip()
        if not kd:
            messagebox.showwarning("Arodam", tr("warn_no_kdir"))
            return
        args = ["init", "--knowledge-dir", kd, "--non-interactive"]
        if var_coexist.get():
            args.append("--force-coexist")
        run_cli_sequence([args], refresh_after=True)

    def on_add_root() -> None:
        chosen = filedialog.askdirectory(title=tr("pick_doc"))
        if not chosen:
            return
        run_cli_sequence([["add-root", chosen]], refresh_after=True)

    def on_rm_root() -> None:
        sel = lst_roots.curselection()
        if not sel or sel[0] >= len(root_items):
            messagebox.showwarning("Arodam", tr("warn_no_sel"))
            return
        if not messagebox.askyesno("Arodam", tr("confirm_rm")):
            return
        _disp, arg = root_items[sel[0]]
        run_cli_sequence([["remove-root", arg]], refresh_after=True)

    def _selected_clients() -> List[str]:
        return [cid for cid in AI_CLIENT_ORDER if var_ai[cid].get()]

    def on_connect() -> None:
        picked = _selected_clients()
        if not picked:
            messagebox.showwarning("Arodam", tr("warn_no_ai"))
            return
        extra = ["--force-coexist"] if var_coexist.get() else []
        steps = [["connect", "all", *extra]] if len(picked) == len(AI_CLIENT_ORDER) else [["connect", c, *extra] for c in picked]
        run_cli_sequence(steps)

    def on_disconnect() -> None:
        picked = _selected_clients()
        if not picked:
            messagebox.showwarning("Arodam", tr("warn_no_ai"))
            return
        steps = [["disconnect", "all"]] if len(picked) == len(AI_CLIENT_ORDER) else [["disconnect", c] for c in picked]
        run_cli_sequence(steps)

    def on_doctor() -> None:
        run_cli_sequence([["doctor"]])

    def on_convert_reindex() -> None:
        run_cli_sequence([["convert", "--progress"], ["reindex"]])

    def on_prune() -> None:
        run_cli_sequence([["convert", "--prune-local"]])

    def stop_atlas() -> None:
        """성도에 종료 신호를 보낸다. 성도가 창과 서버를 함께 닫으면 poll_atlas가 버튼을 되돌린다."""
        atlas_window.request_stop(atlas_state["key"])
        atlas_state["deadline"] = time.monotonic() + ATLAS_STOP_SECONDS
        btn_atlas.configure(state="disabled")
        lbl_status.configure(text=tr("atlas_stopping"))

    def finish_atlas_stop(ok: bool) -> None:
        atlas_state["deadline"] = None
        btn_atlas.configure(state="normal")
        msg = tr("atlas_stopped" if ok else "atlas_no_response")
        log_append(msg)
        lbl_status.configure(text=msg)
        btn_atlas.configure(text=tr("btn_atlas") if ok else tr("btn_atlas_stop"))

    def poll_atlas() -> None:
        """성도 창이 열리고 닫힌 것을 버튼에 반영한다(0.5초 간격)."""
        now = time.monotonic()
        if now - atlas_state["checked"] < 0.5:
            return
        was_on = atlas_state["on"]
        on = atlas_on()
        if atlas_state["deadline"] is not None:
            if on and now >= atlas_state["deadline"]:
                p = atlas_proc["p"]
                if p is not None and p.poll() is None:  # 런처가 직접 띄운 성도만 강제로 끝낸다
                    try:
                        p.kill()
                        p.wait(timeout=2)
                    except Exception:  # noqa: BLE001
                        pass
                    atlas_proc["p"] = None
                atlas_window.close_browser_window(atlas_state["key"])
                finish_atlas_stop(not atlas_on())
            elif not on:
                finish_atlas_stop(True)
        elif on != was_on:
            btn_atlas.configure(text=tr("btn_atlas_stop") if on else tr("btn_atlas"))
            if not on and not busy["on"]:
                lbl_status.configure(text=tr("ready"))

    def on_atlas() -> None:
        if atlas_state["deadline"] is not None:
            return
        if atlas_on():
            stop_atlas()
            return
        # 격리된 전용 앱 창: 런처를 닫아도 성도가 함께 죽지 않도록 독립 프로세스로 띄운다
        cmd = build_cli_cmd(["atlas", "--live", "--app"], profile=profile, config_path=config_path)
        log_append("$ arodam atlas --live --app")
        try:
            extra: Dict[str, Any] = {}
            if os.name == "nt":
                extra["creationflags"] = _creation_flags() | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            else:
                extra["start_new_session"] = True
            proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=_cli_env(), **extra,
            )
            atlas_proc["p"] = proc
            log_append(tr("atlas_running"))
            lbl_status.configure(text=tr("atlas_running"))
            apply_lang()
        except OSError as exc:
            log_append(f"[ERROR] {exc}")
            set_log_open(True)

    def on_toggle_lang() -> None:
        state["lang"] = "en" if state["lang"] == "ko" else "ko"
        apply_lang()

    btn_lang.configure(command=on_toggle_lang)
    btn_theme.configure(command=lambda: set_theme(gui_theme.other_theme(state["theme"])))
    btn_log.configure(command=lambda: set_log_open(not state["log_open"]))
    btn_browse.configure(command=on_browse)
    btn_init.configure(command=on_init)
    chk_canon.configure(command=on_canon_toggle)
    btn_add_root.configure(command=on_add_root)
    btn_rm_root.configure(command=on_rm_root)
    btn_refresh.configure(command=refresh_roots_sync)
    btn_connect.configure(command=on_connect)
    btn_disconnect.configure(command=on_disconnect)
    btn_doctor.configure(command=on_doctor)
    btn_conv.configure(command=on_convert_reindex)
    btn_prune.configure(command=on_prune)
    btn_atlas.configure(command=on_atlas)

    def poll_queue() -> None:
        try:
            while True:
                kind, payload = q_events.get_nowait()
                if kind == "log":
                    log_append(str(payload))
                elif kind == "progress":
                    cur, total, rel = payload
                    pbar.stop()
                    pbar.configure(mode="determinate", maximum=max(1, total), value=cur)
                    lbl_status.configure(text=f"[convert] {cur}/{total} {rel[:48]}")
                elif kind == "done":
                    rc, had_warn, do_ref = payload
                    if rc != 0:
                        set_busy(False, tr("done_err", rc=rc))
                        set_log_open(True)
                    elif had_warn:
                        set_busy(False, tr("done_warn"))
                        set_log_open(True)
                    else:
                        set_busy(False, tr("done_ok"))
                    if do_ref:
                        refresh_brain_status()
                        refresh_roots_sync()
        except queue.Empty:
            pass
        # 앱 창을 닫아 성도 프로세스가 스스로 끝났으면 버튼을 [아로담 성도 열기]로 되돌린다
        ap = atlas_proc["p"]
        if ap is not None:
            rc = ap.poll()
            if rc is not None:
                atlas_proc["p"] = None
                if rc != 0:
                    from . import cli as _cli  # noqa: PLC0415

                    log_append(f"[ERROR] atlas exited with code {rc} (log: {_cli.atlas_error_log_path()})")
                    set_log_open(True)
                apply_lang()
                atlas_state["checked"] = 0.0  # 닫힌 것을 바로 버튼에 반영한다
        poll_atlas()
        if state_dir is not None and consume_launcher_raise(state_dir):
            bring_window_to_front(root)
        root.after(100, poll_queue)

    def stop_active_worker() -> None:
        p_cur = active_proc["p"]
        if p_cur is not None and p_cur.poll() is None:
            try:
                p_cur.terminate()
                p_cur.wait(timeout=2)
            except Exception:  # noqa: BLE001
                try:
                    p_cur.kill()
                except Exception:  # noqa: BLE001
                    pass
        active_proc["p"] = None

    def on_close() -> None:
        if busy["on"]:
            try:
                if not messagebox.askyesno("Arodam", tr("confirm_close_busy")):
                    return
            except Exception:  # noqa: BLE001
                pass
            closing["on"] = True
            stop_active_worker()
        # 성도(Atlas)는 독립 창이므로 런처를 닫아도 강제 종료하지 않는다
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    gui_theme.apply_palette(root, pal, roles, [cmb_cloud])
    apply_lang()

    return {
        "state": state,
        "canon": canon,
        "fit": fit,
        "apply_lang": apply_lang,
        "set_theme": set_theme,
        "set_log_open": set_log_open,
        "refresh_roots": refresh_roots_sync,
        "relabel_roots": relabel_roots,
        "start_polling": lambda: root.after(100, poll_queue),
        "poll_once": poll_queue,
        "on_close": on_close,
        "busy": busy,
        "active_proc": active_proc,
        "atlas_proc": atlas_proc,
        "atlas_state": atlas_state,
        "on_atlas": on_atlas,
        "header_icon": icon_path,
        "widgets": {
            "btn_init": btn_init, "btn_connect": btn_connect, "btn_doctor": btn_doctor, "btn_conv": btn_conv,
            "btn_prune": btn_prune, "btn_atlas": btn_atlas, "btn_log": btn_log, "btn_theme": btn_theme,
            "btn_lang": btn_lang, "btn_rm_root": btn_rm_root, "chk_coexist": chk_coexist, "chk_ai": chk_ai,
            "f_log": f_log, "lst_roots": lst_roots, "cmb_cloud": cmb_cloud, "lbl_profile": lbl_profile,
            "lbl_dot": lbl_dot, "outer": outer, "canvas": canvas, "bar": bar, "lbl_role": lbl_role, "chk_canon": chk_canon,
        },
        "roles": roles,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="arodam-gui", description="Arodam GUI Launcher")
    p.add_argument("--profile", help="profiles.json의 프로필 이름")
    p.add_argument("--config", help="매니페스트 또는 profiles 형식 설정 파일 경로")
    p.add_argument("--lang", choices=["auto", "ko", "en"], default="auto")
    args = p.parse_args(list(sys.argv[1:] if argv is None else argv))
    return launch(profile=args.profile, config_path=args.config, lang=args.lang)


if __name__ == "__main__":
    raise SystemExit(main())
