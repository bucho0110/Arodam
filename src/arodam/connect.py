"""AI 클라이언트 4종 연동 ``arodam connect`` · 정밀 원복 ``arodam disconnect`` (Tier 5 · 표준 라이브러리 전용).

- Claude Code(1등급): ``claude mcp add-json <name> <json> -s user``(``-s user`` 필수 · 설정 파일 직접 패치
  폴백 없음 — CLI가 없으면 안내 후 건너뜀) + ``settings.json`` 훅 4종(명령 시그니처로 우리 항목만 추가·제거)
  + ``CLAUDE.md`` 전용 마커 블록 + 스킬 2종.
- Antigravity CLI(1등급): MCP 설정 후보 3곳 전부 탐지 · ``hooks.json``(계약 불일치 시 기준선 강등 + 1줄 경고)
  + 대상 ``AGENTS.md``(전역 ``GEMINI.md`` 또는 ``--agents-md``) 전용 마커 + 스킬 2종.
- Claude Desktop(일반 채팅 앱): ``claude_desktop_config.json``의 ``mcpServers``에 우리 서버만 추가·제거
  (다른 키·다른 MCP 서버 보존). 훅·``CLAUDE.md``·스킬은 쓰지 않고 MCP ``instructions``로 동작한다.
  ``connect all``에서는 설치가 감지될 때만 연결한다(미설치 PC에 빈 설정 폴더를 만들지 않음).
- Codex CLI(실험 등급): ``CODEX_HOME`` 존중, ``codex mcp add`` 우선, 없으면 ``config.toml`` 마커 블록 패치 +
  ``tomllib`` 검증 + ``AGENTS.md`` 전용 마커.
- 운영 ``kb`` 충돌 가드: 기존 ``server_name="kb"`` 등록이나 구버전(v0.8) 프로필이 보이면 기본 거부
  (``--force-coexist``일 때만 공존).
- 훅 실행 경로: 콘솔 진입점 ``arodam-hook`` 1순위. 없으면 로컬 래퍼를 만들되, 경로가 ``%LOCALAPPDATA%``·
  ``%USERPROFILE%`` 아래면 환경변수 상대 표현(순수 ASCII), 아니면 시스템 ``mbcs`` 인코딩 + 큰따옴표.
- disconnect: 백업 전체 덮어쓰기 금지 → 우리 항목·마커만 제거 → 전후 파싱 구조 비교 → 불일치면 중단하고
  백업 경로를 안내한다. 사용자 설정 파일은 가능하면 in-place로 다시 써서 링크·파일 ID를 보존한다.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from . import __version__, _paths

CLIENTS = ("claude", "claude-desktop", "antigravity", "codex")
CLAUDE_DESKTOP_CONFIG = "claude_desktop_config.json"
SKILLS = ("arodam-organize", "arodam-tidy")
SKILL_MARK = "managed-by: arodam"
HOOK_SIG = re.compile(r"arodam[-_.]hooks?\b", re.I)
CLAUDE_HOOKS: Tuple[Tuple[str, Optional[str], str], ...] = (
    ("SessionStart", "startup", "session-start"),
    ("SessionStart", "resume", "session-start"),
    ("SessionStart", "compact", "session-start"),
    ("UserPromptSubmit", None, "route"),
)
AGY_HOOKS: Tuple[Tuple[str, str], ...] = (("SessionStart", "session-start"), ("PreInvocation", "route"))
CODEX_BEGIN = "# >>> arodam managed:codex >>>"
CODEX_END = "# <<< arodam managed:codex <<<"
STATE_FILE = "connect_state.json"
HOOK_TIMEOUT_SEC = 15

Runner = Callable[[Sequence[str]], Tuple[int, str]]


class ConnectError(RuntimeError):
    """연동 중단(충돌 · 계약 불일치 · 검증 실패)."""


def md_markers(client: str) -> Tuple[str, str]:
    return (f"<!-- >>> arodam managed:{client} >>> -->", f"<!-- <<< arodam managed:{client} <<< -->")


# ---------------------------------------------------------------------------
# 환경 경로
# ---------------------------------------------------------------------------

class ClientEnv:
    """클라이언트 설정 경로(환경변수 우선 · 테스트 격리 가능)."""

    def __init__(self, env: Optional[Mapping[str, str]] = None) -> None:
        self.env = dict(os.environ if env is None else env)
        self.home = _paths.user_home(self.env)
        self.arodam_home = _paths.arodam_home(self.env)
        self.os_name = os.name  # 테스트에서 다른 OS 경로 규칙을 검증할 수 있게 인스턴스 값으로 둔다
        self.platform = sys.platform

    def _get(self, key: str) -> str:
        return (self.env.get(key) or "").strip()

    @property
    def claude_dir(self) -> Path:
        v = self._get("CLAUDE_CONFIG_DIR")
        return Path(v) if v else self.home / ".claude"

    @property
    def claude_json_candidates(self) -> List[Path]:
        return [self.claude_dir / ".claude.json", self.home / ".claude.json"]

    @property
    def claude_desktop_dir(self) -> Path:
        """Claude Desktop 설정 폴더(CLAUDE_DESKTOP_CONFIG_DIR → OS별 기본 위치)."""
        v = self._get("CLAUDE_DESKTOP_CONFIG_DIR")
        if v:
            return Path(v)
        if self.os_name == "nt":
            appdata = self._get("APPDATA")
            return (Path(appdata) if appdata else self.home / "AppData" / "Roaming") / "Claude"
        if self.platform == "darwin":
            return self.home / "Library" / "Application Support" / "Claude"
        xdg = self._get("XDG_CONFIG_HOME")
        return (Path(xdg) if xdg else self.home / ".config") / "Claude"

    @property
    def claude_desktop_config_candidates(self) -> List[Path]:
        """주 설정 파일 + (Windows) Claude-Data(최신 앱 데이터 이주 경로) + 구 MSIX 가상화 경로(실존할 때만)."""
        out = [self.claude_desktop_dir / CLAUDE_DESKTOP_CONFIG]
        if self.os_name == "nt" and not self._get("CLAUDE_DESKTOP_CONFIG_DIR"):
            lad = self._get("LOCALAPPDATA")
            if lad:
                cd = Path(lad) / "Claude-Data"
                if cd.is_dir():
                    try:
                        if (cd / CLAUDE_DESKTOP_CONFIG).is_file():
                            out.append(cd / CLAUDE_DESKTOP_CONFIG)
                        for sub in sorted(cd.iterdir()):
                            if sub.is_dir() and sub.name.lower().startswith("claude"):
                                out.append(sub / CLAUDE_DESKTOP_CONFIG)
                    except OSError:
                        pass
                pkgs = Path(lad) / "Packages"
                if pkgs.is_dir():
                    try:
                        for pkg in sorted(pkgs.glob("Claude_*")):
                            d = pkg / "LocalCache" / "Roaming" / "Claude"
                            if d.is_dir():
                                out.append(d / CLAUDE_DESKTOP_CONFIG)
                    except OSError:
                        pass
        return out

    @property
    def claude_desktop_detected(self) -> bool:
        for p in self.claude_desktop_config_candidates:
            try:
                if p.is_file() or p.parent.is_dir():
                    return True
            except OSError:
                continue
        return False

    @property
    def gemini_dir(self) -> Path:
        return self.home / ".gemini"

    @property
    def agy_mcp_candidates(self) -> List[Path]:
        g = self.gemini_dir
        return [g / "config" / "mcp_config.json", g / "antigravity-ide" / "mcp_config.json", g / "antigravity" / "mcp_config.json"]

    @property
    def agy_hooks(self) -> Path:
        return self.gemini_dir / "config" / "hooks.json"

    @property
    def agy_agents_default(self) -> Path:
        return self.gemini_dir / "GEMINI.md"

    @property
    def agy_skills(self) -> Path:
        return self.gemini_dir / "config" / "skills"

    @property
    def antigravity_detected(self) -> bool:
        """Antigravity CLI · IDE · 데스크톱 앱 설치 여부(일반 Gemini CLI 단독 설치와 구분)."""
        if self.which("agy") or self.which("antigravity"):
            return True
        g = self.gemini_dir
        for p in (g / "antigravity", g / "antigravity-ide", g / "antigravity-cli",
                  g / "config" / "mcp_config.json", g / "config" / "hooks.json", g / "config" / "skills"):
            try:
                if p.exists():
                    return True
            except OSError:
                continue
        if self.os_name == "nt":
            for env_key, names in (("APPDATA", ("Antigravity", "Antigravity IDE")),
                                   ("LOCALAPPDATA", ("antigravity",))):
                base = self._get(env_key)
                if not base:
                    continue
                for n in names:
                    try:
                        if (Path(base) / n).is_dir():
                            return True
                    except OSError:
                        continue
        elif self.platform == "darwin":
            try:
                if (self.home / "Library" / "Application Support" / "Antigravity").is_dir():
                    return True
            except OSError:
                pass
        return False

    @property
    def codex_home(self) -> Path:
        v = self._get("CODEX_HOME")
        return Path(v) if v else self.home / ".codex"

    @property
    def codex_detected(self) -> bool:
        """Codex CLI · 데스크톱 앱 설치 여부."""
        if self.find_cli("codex"):
            return True
        try:
            if self.codex_home.is_dir():
                return True
        except OSError:
            pass
        if self.os_name == "nt":
            for env_key in ("APPDATA", "LOCALAPPDATA"):
                base = self._get(env_key)
                if base:
                    try:
                        if (Path(base) / "Codex").is_dir():
                            return True
                    except OSError:
                        continue
        elif self.platform == "darwin":
            for p in (self.home / "Library" / "Application Support" / "Codex", Path("/Applications/Codex.app")):
                try:
                    if p.exists():
                        return True
                except OSError:
                    continue
        return False

    @property
    def state_path(self) -> Path:
        return self.arodam_home / STATE_FILE

    def which(self, name: str) -> Optional[str]:
        p = self.env["PATH"] if "PATH" in self.env else self.env.get("Path")
        if p is not None and not str(p).strip():
            return None
        return shutil.which(name, path=p)

    def find_cli(self, name: str) -> Optional[str]:
        """PATH 우선 탐색 후, 탐색기·시작 메뉴 실행 시 PATH에 빠질 수 있는 표준 사용자 설치 경로를 확인한다."""
        found = self.which(name)
        if found:
            return found
        cands: List[Path] = []
        exts = (".exe", ".cmd", ".bat", "") if self.os_name == "nt" else ("",)
        for ext in exts:
            cands.append(self.home / ".local" / "bin" / f"{name}{ext}")
        if self.os_name == "nt":
            appdata = self._get("APPDATA")
            if appdata:
                for ext in (".cmd", ".exe", ".bat"):
                    cands.append(Path(appdata) / "npm" / f"{name}{ext}")
            lad = self._get("LOCALAPPDATA")
            if lad and name == "claude":
                cands.append(Path(lad) / "Programs" / "claude-code" / "claude.exe")
        for p in cands:
            try:
                if p.is_file():
                    return str(p)
            except OSError:
                continue
        return None


def default_runner(env: Mapping[str, str]) -> Runner:
    def run(cmd: Sequence[str]) -> Tuple[int, str]:
        try:
            cp = subprocess.run(list(cmd), capture_output=True, timeout=120, env=dict(env))
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 127, str(exc)
        return cp.returncode, (cp.stdout + cp.stderr).decode("utf-8", "replace")

    return run


# ---------------------------------------------------------------------------
# 실행 경로 (I9)
# ---------------------------------------------------------------------------

def find_console_script(name: str, ce: ClientEnv) -> Optional[str]:
    """현재 인터프리터와 같은 설치의 콘솔 진입점 → PATH 순으로 찾는다."""
    scripts = Path(sys.executable).parent
    for cand in (scripts / f"{name}.exe", scripts / name, scripts / "Scripts" / f"{name}.exe"):
        try:
            if cand.is_file():
                return str(cand)
        except OSError:
            continue
    return ce.which(name)


def env_relative(path: str, env: Mapping[str, str]) -> Optional[str]:
    """``%LOCALAPPDATA%`` · ``%USERPROFILE%`` 아래 경로를 순수 ASCII 환경변수 표현으로 바꾼다."""
    p = os.path.normcase(os.path.abspath(path))
    for key in ("LOCALAPPDATA", "USERPROFILE"):
        base = (env.get(key) or "").strip()
        if not base:
            continue
        b = os.path.normcase(os.path.abspath(base)).rstrip("\\/")
        if p == b or p.startswith(b + os.sep):
            rest = os.path.abspath(path)[len(b):].lstrip("\\/")
            expr = f"%{key}%\\" + rest.replace("/", "\\")
            try:
                expr.encode("ascii")
            except UnicodeEncodeError:
                continue
            return expr
    return None


def build_wrapper(target_python: str, env: Mapping[str, str]) -> Tuple[bytes, str]:
    """Windows ``.cmd`` 래퍼 본문(bytes)과 방식('env_relative' | 'mbcs' | 'ascii')."""
    expr = env_relative(target_python, env)
    if expr is not None:
        method, py = "env_relative", expr
    else:
        method, py = "ascii", target_python
    body = f'@echo off\r\n"{py}" -P -B -m arodam.hooks %*\r\n'
    try:
        return body.encode("ascii"), method
    except UnicodeEncodeError:
        pass
    try:
        return body.encode("mbcs"), "mbcs"  # 시스템 ANSI 코드 페이지(cmd.exe 기본 해석)
    except (LookupError, UnicodeEncodeError):
        raise ConnectError("훅 래퍼 경로를 시스템 코드 페이지로 표현할 수 없습니다. arodam-hook 콘솔 진입점을 설치하세요.") from None


def hook_executable(ce: ClientEnv, *, create: bool = True) -> Tuple[str, str]:
    """(훅 실행 파일 경로, 방식). ``arodam-hook`` 콘솔 진입점 1순위, 없으면 로컬 래퍼."""
    exe = find_console_script("arodam-hook", ce)
    if exe:
        return exe, "console_script"
    bindir = ce.arodam_home / "bin"
    if os.name == "nt":
        wrapper = bindir / "arodam-hook.cmd"
        data, method = build_wrapper(sys.executable, ce.env)
    else:
        wrapper = bindir / "arodam-hook"
        data, method = (f'#!/bin/sh\nexec "{sys.executable}" -P -B -m arodam.hooks "$@"\n'.encode("utf-8"), "sh")
    if create:
        _paths.assert_not_in_sync_dir(wrapper, what="훅 래퍼")
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        if not wrapper.exists() or wrapper.read_bytes() != data:
            wrapper.write_bytes(data)
        if os.name != "nt":
            wrapper.chmod(0o755)
    return str(wrapper), f"wrapper:{method}"


def _q(path: str) -> str:
    """훅 명령용 경로 인용(슬래시 통일 · Git Bash와 cmd 양쪽에서 동작)."""
    return '"' + path.replace("\\", "/") + '"'


def brain_args(cfg: Any) -> List[str]:
    if cfg is None:
        return []
    if getattr(cfg, "profile_name", None):
        return ["--profile", str(cfg.profile_name)]
    if getattr(cfg, "manifest_path", None):
        return ["--config", str(cfg.manifest_path)]
    return []


def server_launch(cfg: Any, ce: ClientEnv) -> Tuple[str, List[str]]:
    exe = find_console_script("arodam", ce)
    args = ["serve"] + brain_args(cfg)
    if exe:
        return exe, args
    return sys.executable, ["-P", "-B", "-m", "arodam.cli"] + args


def hook_command(hook_exe: str, event: str, agent: str, cfg: Any) -> str:
    extra = " ".join(_q(a) if (" " in a or "\\" in a) else a for a in brain_args(cfg))
    return f"{_q(hook_exe)} {event} --agent {agent}" + (f" {extra}" if extra else "")


# ---------------------------------------------------------------------------
# 파일 도우미
# ---------------------------------------------------------------------------

def _read_text(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise ConnectError(
            f"UTF-8로 읽을 수 없는 파일입니다(UTF-16/CP949 등): {path} — UTF-8로 저장한 뒤 다시 실행하세요."
        ) from None
    except OSError as exc:
        raise ConnectError(f"읽을 수 없습니다: {path} ({type(exc).__name__})") from None


def _load_json(path: Path) -> Optional[Any]:
    text = _read_text(path)
    if text is None:
        return None
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except ValueError:
        raise ConnectError(f"JSON 형식 오류라 건드리지 않았습니다: {path}") from None


class Backup:
    """변경 전 원본을 로컬 백업 폴더에 복사한다(덮어쓰기 복원에는 쓰지 않는다)."""

    def __init__(self, ce: ClientEnv, client: str, action: str) -> None:
        stamp = _paths.utc_now_iso().replace(":", "").replace("-", "")
        self.dir = ce.arodam_home / "backups" / "connect" / f"{stamp}-{action}" / client
        self.saved: List[str] = []

    def save(self, path: Path) -> None:
        if not path.is_file():
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", "_".join(path.parts[-3:]))
        dst = self.dir / name
        n = 1
        while dst.exists():
            dst = self.dir / f"{name}.{n}"
            n += 1
        shutil.copy2(path, dst)
        self.saved.append(str(dst))


def _write_text(path: Path, text: str, backup: Backup) -> None:
    data = text.encode("utf-8")
    if path.is_file():
        if path.read_bytes() == data:
            return
        backup.save(path)
        _paths.inplace_rewrite(path, data)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "xb") as fp:
            fp.write(data)


def _dump_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def _write_json_verified(path: Path, obj: Any, backup: Backup) -> None:
    _write_text(path, _dump_json(obj), backup)
    again = _load_json(path)
    if again != obj:
        raise ConnectError(f"쓰기 후 검증 실패: {path} (백업: {backup.dir})")


# ---------------------------------------------------------------------------
# 마커 블록 (CLAUDE.md · AGENTS.md)
# ---------------------------------------------------------------------------

def render_snippet(name: str, cfg: Any) -> str:
    from importlib import resources

    tmpl = resources.files("arodam").joinpath("starter_kit", "snippets", name).read_text(encoding="utf-8")
    server = getattr(cfg, "server_name", "arodam") if cfg is not None else "arodam"
    prefix = getattr(cfg, "tool_prefix", "arodam_") if cfg is not None else "arodam_"
    return tmpl.replace("{{server_name}}", server).replace("{{tool_prefix}}", prefix).strip()


def md_upsert(text: str, client: str, inner: str) -> str:
    begin, end = md_markers(client)
    block = f"{begin}\n{inner.strip()}\n{end}"
    rx = re.compile(re.escape(begin) + r".*?" + re.escape(end), re.S)
    if rx.search(text):
        return rx.sub(lambda _m: block, text, count=1)
    if not text:
        return block + "\n"
    sep = "" if text.endswith("\n") else "\n"
    return f"{text}{sep}\n{block}\n"


def md_remove(text: str, client: str) -> str:
    begin, end = md_markers(client)
    rx = re.compile(r"\n?" + re.escape(begin) + r".*?" + re.escape(end) + r"\n?", re.S)
    return rx.sub("", text, count=1)


def md_has(text: str, client: str) -> bool:
    return md_markers(client)[0] in text


def _md_user_view(text: str) -> str:
    out = text
    for c in CLIENTS:
        out = md_remove(out, c)
    return out.rstrip()


def apply_md(path: Path, client: str, inner: Optional[str], backup: Backup) -> str:
    """inner가 있으면 블록 추가·갱신, None이면 제거. 다른 클라이언트 블록과 사용자 내용은 그대로 둔다."""
    old = _read_text(path)
    cur = old or ""
    new = md_upsert(cur, client, inner) if inner is not None else md_remove(cur, client)
    if _md_user_view(new) != _md_user_view(cur) and inner is None:
        raise ConnectError(f"마커 제거 후 사용자 내용이 달라져 중단했습니다: {path} (백업: {backup.dir})")
    if new == cur:
        return "unchanged"
    if inner is None and old is not None and not new.strip():
        backup.save(path)
        path.unlink()
        return "removed_file"
    _write_text(path, new, backup)
    return "updated" if inner is not None else "removed"


# ---------------------------------------------------------------------------
# 스킬
# ---------------------------------------------------------------------------

def install_skills(skills_dir: Path, backup: Backup) -> Dict[str, str]:
    from importlib import resources

    out: Dict[str, str] = {}
    for name in SKILLS:
        src = resources.files("arodam").joinpath("starter_kit", "skills", name, "SKILL.md").read_text(encoding="utf-8")
        dst = skills_dir / name / "SKILL.md"
        cur = _read_text(dst)
        if cur is not None and SKILL_MARK not in cur:
            out[name] = "skipped_user_owned"
            continue
        if cur == src:
            out[name] = "unchanged"
            continue
        _write_text(dst, src, backup)
        out[name] = "installed"
    return out


def remove_skills(skills_dir: Path, backup: Backup) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for name in SKILLS:
        dst = skills_dir / name / "SKILL.md"
        cur = _read_text(dst)
        if cur is None:
            out[name] = "absent"
            continue
        if SKILL_MARK not in cur:
            out[name] = "kept_user_owned"
            continue
        backup.save(dst)
        dst.unlink()
        try:
            dst.parent.rmdir()
        except OSError:
            pass
        out[name] = "removed"
    return out


# ---------------------------------------------------------------------------
# 운영 kb 충돌 가드 (C1)
# ---------------------------------------------------------------------------

def _servers_in(obj: Any) -> List[str]:
    names: List[str] = []
    if isinstance(obj, dict):
        ms = obj.get("mcpServers")
        if isinstance(ms, dict):
            names.extend(str(k) for k in ms)
        projects = obj.get("projects")
        if isinstance(projects, dict):
            for p in projects.values():
                if isinstance(p, dict) and isinstance(p.get("mcpServers"), dict):
                    names.extend(str(k) for k in p["mcpServers"])
    return names


def detect_legacy_kb(ce: ClientEnv, legacy_name: str = "kb") -> List[str]:
    """기존 운영 MCP(``kb``) 등록 · 구버전 프로필을 읽기 전용으로 찾는다."""
    found: List[str] = []
    for p in ce.claude_json_candidates + ce.agy_mcp_candidates + ce.claude_desktop_config_candidates:
        try:
            obj = _load_json(p)
        except ConnectError:
            continue
        if legacy_name in _servers_in(obj):
            found.append(f"{p}: mcpServers.{legacy_name}")
    toml_p = ce.codex_home / "config.toml"
    text = None
    try:
        text = _read_text(toml_p)
    except ConnectError:
        pass
    if text:
        import tomllib

        try:
            data = tomllib.loads(text)
            if legacy_name in (data.get("mcp_servers") or {}):
                found.append(f"{toml_p}: mcp_servers.{legacy_name}")
        except tomllib.TOMLDecodeError:
            pass
    prof_p = ce.arodam_home / "profiles.json"
    try:
        prof = _load_json(prof_p)
    except ConnectError:
        prof = None
    if isinstance(prof, dict):
        ver = str(prof.get("version") or prof.get("app_version") or "")
        if ver.startswith("0.8"):
            found.append(f"{prof_p}: version {ver}")
        for name, p in (prof.get("profiles") or {}).items():
            if not isinstance(p, dict) or not isinstance(p.get("cloud_root"), str):
                continue
            for mf in ("arodam.manifest.json", "saegim.manifest.json", ".arodam.json"):
                try:
                    m = _load_json(Path(p["cloud_root"]) / mf)
                except (ConnectError, OSError):
                    continue
                if isinstance(m, dict) and (m.get("server_name") == legacy_name or m.get("tool_prefix") == f"{legacy_name}_"):
                    found.append(f"{prof_p}: profile '{name}' → server_name {legacy_name}")
                    break
    return found


def guard_coexist(ce: ClientEnv, force_coexist: bool) -> List[str]:
    found = detect_legacy_kb(ce)
    if found and not force_coexist:
        raise ConnectError(
            "기존 운영 메모리 서버(kb) 또는 구버전 프로필이 감지되어 중단했습니다: " + "; ".join(found[:5])
            + " — 함께 쓰려면 --force-coexist를 지정하세요."
        )
    return found


# ---------------------------------------------------------------------------
# Claude Code
# ---------------------------------------------------------------------------

def _is_our_hook(h: Any) -> bool:
    if not isinstance(h, dict) or not isinstance(h.get("command"), str):
        return False
    if HOOK_SIG.search(h["command"]):
        return True
    args = h.get("args")
    if isinstance(args, list):
        joined = " ".join(str(a) for a in args)
        return "arodam.hooks" in joined or bool(HOOK_SIG.search(joined))
    return False


def claude_hook_spec(hook_exe: str, event: str, cfg: Any, *, legacy: bool = False) -> Dict[str, Any]:
    """Claude Code 공식 exec 형식(command + args) 훅 항목. 2.1.139 미만은 구형 한 줄 형식으로 호환한다."""
    if legacy:
        return {"type": "command", "command": hook_command(hook_exe, event, "claude", cfg), "timeout": HOOK_TIMEOUT_SEC}
    extra = brain_args(cfg)
    if hook_exe.lower().endswith((".cmd", ".bat")):
        # .cmd/.bat 래퍼는 exec 형식에서 직접 실행할 수 없으므로 현재 Python 인터프리터(-P: cwd 격리)로 모듈을 부른다
        return {
            "type": "command",
            "command": sys.executable.replace("\\", "/"),
            "args": ["-P", "-B", "-m", "arodam.hooks", event, "--agent", "claude", *extra],
            "timeout": HOOK_TIMEOUT_SEC,
        }
    return {
        "type": "command",
        "command": hook_exe.replace("\\", "/"),
        "args": [event, "--agent", "claude", *extra],
        "timeout": HOOK_TIMEOUT_SEC,
    }


def _claude_version_lt(runner: Runner, claude_bin: str, want: Tuple[int, int, int]) -> Optional[str]:
    """claude --version이 want 미만이면 버전 문자열, 아니면 None(실패 시 무시)."""
    try:
        rc, out = runner([claude_bin, "--version"])
    except Exception:  # noqa: BLE001
        return None
    if rc != 0:
        return None
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", out or "")
    if not m:
        return None
    ver = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return m.group(0) if ver < want else None


def claude_strip_hooks(settings: Dict[str, Any]) -> Dict[str, Any]:
    """우리 훅 항목만 뺀 사본. 우리 때문에 비게 된 그룹·이벤트·hooks 키만 정리한다."""
    s = copy.deepcopy(settings)
    hooks = s.get("hooks")
    if not isinstance(hooks, dict):
        return s
    touched = False
    for ev in list(hooks):
        groups = hooks[ev]
        if not isinstance(groups, list):
            continue
        new_groups = []
        ev_touched = False
        for g in groups:
            if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                kept = [h for h in g["hooks"] if not _is_our_hook(h)]
                if len(kept) != len(g["hooks"]):
                    ev_touched = True
                    if not kept:
                        continue
                    g = dict(g, hooks=kept)
            new_groups.append(g)
        if ev_touched:
            touched = True
            if new_groups:
                hooks[ev] = new_groups
            else:
                del hooks[ev]
    if touched and not hooks:
        del s["hooks"]
    return s


def claude_add_hooks(settings: Dict[str, Any], hook_exe: str, cfg: Any, *, legacy: bool = False) -> Dict[str, Any]:
    s = claude_strip_hooks(settings)
    hooks = s.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ConnectError("settings.json의 hooks가 객체가 아니라 건드리지 않았습니다.")
    for ev, matcher, arg in CLAUDE_HOOKS:
        groups = hooks.setdefault(ev, [])
        if not isinstance(groups, list):
            raise ConnectError(f"settings.json hooks.{ev}가 목록이 아니라 건드리지 않았습니다.")
        entry: Dict[str, Any] = {"hooks": [claude_hook_spec(hook_exe, arg, cfg, legacy=legacy)]}
        if matcher is not None:
            entry = {"matcher": matcher, **entry}
        groups.append(entry)
    return s


def claude_count_ours(settings: Any) -> int:
    n = 0
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    for groups in (hooks or {}).values() if isinstance(hooks, dict) else []:
        for g in groups if isinstance(groups, list) else []:
            if isinstance(g, dict):
                n += sum(1 for h in g.get("hooks") or [] if _is_our_hook(h))
    return n


def connect_claude(cfg: Any, ce: ClientEnv, runner: Runner, backup: Backup, hook_exe: str,
                   *, skip_if_missing: bool = False) -> Dict[str, Any]:
    res: Dict[str, Any] = {"client": "claude", "warnings": []}
    claude_bin = ce.find_cli("claude")
    if skip_if_missing and not (claude_bin or ce.claude_dir.is_dir()):
        res.update(method="skipped", warnings=["Claude Code not detected — skipped"])
        return res
    sp = ce.claude_dir / "settings.json"
    md_path = ce.claude_dir / "CLAUDE.md"
    # 부분 변경을 막기 위해 대상 파일들을 먼저 모두 읽어 UTF-8·JSON 형식을 검증한다
    cur = _load_json(sp)
    if cur is not None and not isinstance(cur, dict):
        raise ConnectError(f"settings.json 최상위가 객체가 아닙니다: {sp}")
    _read_text(md_path)
    for sk in SKILLS:
        _read_text(ce.claude_dir / "skills" / sk / "SKILL.md")
    name = cfg.server_name
    exe, args = server_launch(cfg, ce)
    old_ver: Optional[str] = None
    if claude_bin:
        old_ver = _claude_version_lt(runner, claude_bin, (2, 1, 139))
        if old_ver:
            res["warnings"].append(
                f"Claude Code {old_ver}이 감지되어 호환용 훅 형식으로 등록했습니다. 2.1.139 이상으로 업데이트한 뒤 arodam connect claude를 다시 실행하세요."
            )
        payload = json.dumps({"type": "stdio", "command": exe, "args": args, "env": {"PYTHONUTF8": "1"}},
                             ensure_ascii=False, separators=(",", ":"))
        rc, out = runner([claude_bin, "mcp", "add-json", name, payload, "-s", "user"])
        if rc != 0 and "already exists" in out.lower():
            runner([claude_bin, "mcp", "remove", name, "-s", "user"])
            rc, out = runner([claude_bin, "mcp", "add-json", name, payload, "-s", "user"])
        res["mcp"] = "registered(claude mcp add-json -s user)" if rc == 0 else f"failed(rc={rc}): {out.strip()[:200]}"
        if rc != 0:
            res["warnings"].append("MCP 등록 실패 — 출력 내용을 확인하세요.")
    else:
        res["mcp"] = "skipped(claude CLI 없음)"
        res["warnings"].append("claude CLI를 찾지 못해 MCP 등록을 건너뛰었습니다. 설치 후 arodam connect claude를 다시 실행하세요.")
    new = claude_add_hooks(cur or {}, hook_exe, cfg, legacy=bool(old_ver))
    _write_json_verified(sp, new, backup)
    res["hooks"] = claude_count_ours(new)
    res["claude_md"] = apply_md(md_path, "claude", render_snippet("CLAUDE.md.tmpl", cfg), backup)
    res["skills"] = install_skills(ce.claude_dir / "skills", backup)
    return res


def disconnect_claude(name: str, ce: ClientEnv, runner: Runner, backup: Backup) -> Dict[str, Any]:
    res: Dict[str, Any] = {"client": "claude", "warnings": []}
    sp = ce.claude_dir / "settings.json"
    md_path = ce.claude_dir / "CLAUDE.md"
    # 변경 전 사전 읽기 검증(UTF-16/손상 파일이 있으면 훅을 지우기 전에 즉시 중단)
    cur = _load_json(sp)
    _read_text(md_path)
    for sk in SKILLS:
        _read_text(ce.claude_dir / "skills" / sk / "SKILL.md")
    claude_bin = ce.find_cli("claude")
    if claude_bin:
        rc, out = runner([claude_bin, "mcp", "remove", name, "-s", "user"])
        res["mcp"] = "removed" if rc == 0 else f"not_removed(rc={rc}): {out.strip()[:160]}"
    else:
        res["mcp"] = "skipped(claude CLI 없음)"
    if isinstance(cur, dict):
        new = claude_strip_hooks(cur)
        if claude_count_ours(new) or claude_strip_hooks(new) != new:
            raise ConnectError(f"훅 정밀 제거 검증 실패: {sp} (백업: {backup.dir})")
        if new != cur:
            _write_json_verified(sp, new, backup)
        res["hooks_removed"] = claude_count_ours(cur)
    res["claude_md"] = apply_md(md_path, "claude", None, backup)
    res["skills"] = remove_skills(ce.claude_dir / "skills", backup)
    return res


# ---------------------------------------------------------------------------
# Antigravity
# ---------------------------------------------------------------------------

def _is_our_server(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    blob = " ".join([str(entry.get("command") or "")] + [str(a) for a in entry.get("args") or []])
    return "arodam" in blob.lower() and "serve" in blob


def agy_hooks_contract_ok(obj: Any) -> bool:
    """Antigravity 공식 hooks.json 계약: 최상위 키는 훅 묶음 이름(dict), 내부는 enabled(bool) 또는 이벤트 배열(list[dict])."""
    if obj is None:
        return True
    if not isinstance(obj, dict):
        return False
    for group in obj.values():
        if not isinstance(group, dict):
            return False
        for k, v in group.items():
            if k == "enabled":
                if not isinstance(v, bool):
                    return False
            elif not (isinstance(v, list) and all(isinstance(x, dict) for x in v)):
                return False
    return True


def agy_strip_hooks(obj: Dict[str, Any]) -> Dict[str, Any]:
    """공식 이름별 훅 그룹('arodam' 등)과 구형 'hooks' 키 양쪽에서 우리 훅 항목만 정밀 제거한다."""
    s = copy.deepcopy(obj)
    for gname in list(s):
        group = s[gname]
        if not isinstance(group, dict):
            continue
        touched = False
        for ev in list(group):
            lst = group[ev]
            if not isinstance(lst, list):
                continue
            kept = [h for h in lst if not _is_our_hook(h)]
            if len(kept) != len(lst):
                touched = True
                if kept:
                    group[ev] = kept
                else:
                    del group[ev]
        if touched and not any(k != "enabled" for k in group):
            del s[gname]
    return s


def connect_antigravity(cfg: Any, ce: ClientEnv, backup: Backup, hook_exe: str, agents_md: Optional[Path],
                        *, skip_if_missing: bool = False) -> Dict[str, Any]:
    res: Dict[str, Any] = {"client": "antigravity", "warnings": [], "mcp_files": []}
    if skip_if_missing and not ce.antigravity_detected:
        res.update(method="skipped", warnings=["Antigravity not detected — skipped"])
        return res
    md = agents_md or ce.agy_agents_default
    # 변경 전 사전 읽기 검증
    _read_text(md)
    for sk in SKILLS:
        _read_text(ce.agy_skills / sk / "SKILL.md")
    name = cfg.server_name
    exe, args = server_launch(cfg, ce)
    targets = [p for p in ce.agy_mcp_candidates if p.is_file()] or [ce.agy_mcp_candidates[0]]
    loaded_targets = []
    for p in targets:
        obj = _load_json(p)
        obj = {} if obj is None else obj
        if not isinstance(obj, dict):
            raise ConnectError(f"MCP 설정 최상위가 객체가 아닙니다: {p}")
        if "mcpServers" in obj and not isinstance(obj["mcpServers"], dict):
            raise ConnectError(f"mcpServers가 객체가 아닙니다: {p}")
        ms_cur = obj.get("mcpServers") or {}
        if name in ms_cur and not _is_our_server(ms_cur[name]):
            raise ConnectError(f"{p}에 같은 이름({name})의 다른 MCP 서버가 이미 있습니다.")
        loaded_targets.append((p, obj))
    for p, obj in loaded_targets:
        new = copy.deepcopy(obj)
        new.setdefault("mcpServers", {})[name] = {"command": exe, "args": args, "env": {"PYTHONUTF8": "1"}}
        _write_json_verified(p, new, backup)
        res["mcp_files"].append(str(p))
    hp = ce.agy_hooks
    cur = _load_json(hp)
    if not agy_hooks_contract_ok(cur):
        res["hooks"] = "downgraded(baseline)"
        res["warnings"].append(f"hooks.json 형식이 예상과 달라 훅 없이 기준선(MCP+AGENTS.md)으로 연동했습니다: {hp}")
    else:
        new = agy_strip_hooks(cur or {})
        group_name = name or "arodam"
        group = new.setdefault(group_name, {})
        for ev, arg in AGY_HOOKS:
            group.setdefault(ev, []).append({"type": "command", "command": hook_command(hook_exe, arg, "antigravity", cfg),
                                             "timeout": HOOK_TIMEOUT_SEC})
        _write_json_verified(hp, new, backup)
        res["hooks"] = len(AGY_HOOKS)
    res["agents_md"] = str(md)
    res["agents_md_result"] = apply_md(md, "antigravity", render_snippet("AGENTS.md.tmpl", cfg), backup)
    res["skills"] = install_skills(ce.agy_skills, backup)
    return res


def disconnect_antigravity(name: str, ce: ClientEnv, backup: Backup, agents_md: Optional[Path]) -> Dict[str, Any]:
    res: Dict[str, Any] = {"client": "antigravity", "warnings": [], "mcp_files": []}
    md = agents_md or ce.agy_agents_default
    # 변경 전 사전 읽기 검증
    _read_text(md)
    for sk in SKILLS:
        _read_text(ce.agy_skills / sk / "SKILL.md")
    loaded = [(p, _load_json(p)) for p in ce.agy_mcp_candidates]
    hp = ce.agy_hooks
    cur = _load_json(hp)
    for p, obj in loaded:
        if not isinstance(obj, dict) or not isinstance(obj.get("mcpServers"), dict):
            continue
        if name in obj["mcpServers"] and _is_our_server(obj["mcpServers"][name]):
            new = copy.deepcopy(obj)
            del new["mcpServers"][name]
            expect = {k: v for k, v in obj["mcpServers"].items() if k != name}
            if new["mcpServers"] != expect:
                raise ConnectError(f"MCP 정밀 제거 검증 실패: {p} (백업: {backup.dir})")
            _write_json_verified(p, new, backup)
            res["mcp_files"].append(str(p))
    if isinstance(cur, dict) and agy_hooks_contract_ok(cur):
        new = agy_strip_hooks(cur)
        if new != cur:
            _write_json_verified(hp, new, backup)
            res["hooks"] = "removed"
    res["agents_md_result"] = apply_md(md, "antigravity", None, backup)
    res["skills"] = remove_skills(ce.agy_skills, backup)
    return res


# ---------------------------------------------------------------------------
# Claude Desktop (일반 채팅 앱 · MCP만)
# ---------------------------------------------------------------------------

def connect_claude_desktop(cfg: Any, ce: ClientEnv, backup: Backup, *, skip_if_missing: bool = False) -> Dict[str, Any]:
    """``claude_desktop_config.json``의 ``mcpServers``에 우리 서버만 추가한다(다른 키·서버 보존)."""
    res: Dict[str, Any] = {"client": "claude-desktop", "warnings": [], "mcp_files": [], "created_mcp_servers": []}
    if skip_if_missing and not ce.claude_desktop_detected:
        res.update(method="skipped", warnings=["Claude Desktop not detected — skipped"])
        return res
    name = cfg.server_name
    exe, args = server_launch(cfg, ce)
    cands = ce.claude_desktop_config_candidates
    targets = [p for p in cands if p.is_file() or p.parent.is_dir()] or [ce.claude_desktop_dir / CLAUDE_DESKTOP_CONFIG]
    for p in targets:
        obj = _load_json(p)
        obj = {} if obj is None else obj
        if not isinstance(obj, dict):
            raise ConnectError(f"Claude Desktop 설정 최상위가 객체가 아닙니다: {p}")
        had_ms = "mcpServers" in obj
        ms = obj.get("mcpServers", {})
        if not isinstance(ms, dict):
            raise ConnectError(f"mcpServers가 객체가 아닙니다: {p}")
        if name in ms and not _is_our_server(ms[name]):
            raise ConnectError(f"{p}에 같은 이름({name})의 다른 MCP 서버가 이미 있습니다.")
        new = copy.deepcopy(obj)
        new.setdefault("mcpServers", {})[name] = {"command": exe, "args": args, "env": {"PYTHONUTF8": "1"}}
        _write_json_verified(p, new, backup)
        res["mcp_files"].append(str(p))
        if not had_ms:
            res["created_mcp_servers"].append(str(p))
    res["method"] = "config"
    res["note"] = "Claude Desktop을 완전히 종료했다가 다시 실행하면 아로담 도구가 보입니다."
    return res


def disconnect_claude_desktop(name: str, ce: ClientEnv, backup: Backup,
                              created_mcp_servers: Sequence[str] = ()) -> Dict[str, Any]:
    """우리 ``mcpServers[name]``만 정밀 제거. 연결 때 새로 만든 빈 ``mcpServers``만 정리한다."""
    res: Dict[str, Any] = {"client": "claude-desktop", "warnings": [], "mcp_files": []}
    created = {str(x) for x in created_mcp_servers}
    for p in ce.claude_desktop_config_candidates:
        obj = _load_json(p)
        if not isinstance(obj, dict) or not isinstance(obj.get("mcpServers"), dict):
            continue
        if name not in obj["mcpServers"] or not _is_our_server(obj["mcpServers"][name]):
            continue
        new = copy.deepcopy(obj)
        del new["mcpServers"][name]
        expect_ms = {k: v for k, v in obj["mcpServers"].items() if k != name}
        if new["mcpServers"] != expect_ms or {k: v for k, v in new.items() if k != "mcpServers"} != \
                {k: v for k, v in obj.items() if k != "mcpServers"}:
            raise ConnectError(f"MCP 정밀 제거 검증 실패: {p} (백업: {backup.dir})")
        if not new["mcpServers"] and str(p) in created:
            del new["mcpServers"]
        _write_json_verified(p, new, backup)
        res["mcp_files"].append(str(p))
    return res


# ---------------------------------------------------------------------------
# Codex (실험 등급)
# ---------------------------------------------------------------------------

def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def codex_block(name: str, exe: str, args: Sequence[str]) -> str:
    return "\n".join([
        CODEX_BEGIN,
        f"[mcp_servers.{name}]",
        f"command = {_toml_str(exe)}",
        "args = [" + ", ".join(_toml_str(a) for a in args) + "]",
        'env = { PYTHONUTF8 = "1" }',
        CODEX_END,
    ])


def codex_strip_block(text: str) -> str:
    rx = re.compile(r"\n?" + re.escape(CODEX_BEGIN) + r".*?" + re.escape(CODEX_END) + r"\n?", re.S)
    return rx.sub("\n", text, count=1) if rx.search(text) else text


def _toml_without(data: Dict[str, Any], name: str) -> Dict[str, Any]:
    d = copy.deepcopy(data)
    ms = d.get("mcp_servers")
    if isinstance(ms, dict) and name in ms:
        del ms[name]
        if not ms:
            del d["mcp_servers"]
    return d


def codex_patch(text: str, name: str, exe: str, args: Sequence[str]) -> str:
    import tomllib

    try:
        before = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConnectError(f"config.toml 형식 오류라 건드리지 않았습니다: {exc}") from None
    base = codex_strip_block(text) if CODEX_BEGIN in text else text
    base_data = tomllib.loads(base)
    if name in (base_data.get("mcp_servers") or {}):
        raise ConnectError(f"config.toml에 사용자가 만든 [mcp_servers.{name}]가 이미 있어 중단했습니다.")
    base = base.rstrip("\n")
    new = (base + "\n\n" if base else "") + codex_block(name, exe, args) + "\n"
    try:
        after = tomllib.loads(new)
    except tomllib.TOMLDecodeError as exc:
        raise ConnectError(f"패치 결과 TOML 검증 실패: {exc}") from None
    if _toml_without(after, name) != _toml_without(before, name):
        raise ConnectError("패치 전후 사용자 키가 달라져 중단했습니다.")
    return new


def codex_unpatch(text: str, name: str) -> str:
    import tomllib

    if CODEX_BEGIN not in text:
        return text
    before = tomllib.loads(text)
    new = codex_strip_block(text)
    new = re.sub(r"\n{3,}", "\n\n", new).strip("\n")
    new = new + "\n" if new else ""
    after = tomllib.loads(new)
    if after != _toml_without(before, name):
        raise ConnectError("config.toml 정밀 원복 검증 실패(우리 테이블 외 키 불일치).")
    return new


def connect_codex(cfg: Any, ce: ClientEnv, runner: Runner, backup: Backup,
                  *, skip_if_missing: bool = False) -> Dict[str, Any]:
    res: Dict[str, Any] = {"client": "codex", "tier": "experimental", "warnings": []}
    if skip_if_missing and not ce.codex_detected:
        res.update(method="skipped", warnings=["Codex not detected — skipped"])
        return res
    toml_p = ce.codex_home / "config.toml"
    agents_p = ce.codex_home / "AGENTS.md"
    # 변경 전 사전 읽기 검증
    _read_text(toml_p)
    _read_text(agents_p)
    name = cfg.server_name
    exe, args = server_launch(cfg, ce)
    codex_bin = ce.find_cli("codex")
    if codex_bin:
        rc, out = runner([codex_bin, "mcp", "add", name, "--", exe, *args])
        res["mcp"] = "registered(codex mcp add)" if rc == 0 else f"failed(rc={rc}): {out.strip()[:200]}"
        res["method"] = "cli"
    if not codex_bin or not str(res.get("mcp", "")).startswith("registered"):
        text = _read_text(toml_p) or ""
        new = codex_patch(text, name, exe, args)
        if new != text:
            _write_text(toml_p, new, backup)
        res["mcp"] = "registered(config.toml marker block)"
        res["method"] = "file"
    res["config"] = str(toml_p)
    res["agents_md_result"] = apply_md(agents_p, "codex", render_snippet("AGENTS.md.tmpl", cfg), backup)
    return res


def disconnect_codex(name: str, ce: ClientEnv, runner: Runner, backup: Backup, method: Optional[str]) -> Dict[str, Any]:
    res: Dict[str, Any] = {"client": "codex", "warnings": []}
    toml_p = ce.codex_home / "config.toml"
    agents_p = ce.codex_home / "AGENTS.md"
    text = _read_text(toml_p)
    _read_text(agents_p)
    if text and CODEX_BEGIN in text:
        new = codex_unpatch(text, name)
        _write_text(toml_p, new, backup)
        res["mcp"] = "removed(marker block)"
    elif method == "cli" and ce.find_cli("codex"):
        rc, out = runner([ce.find_cli("codex") or "codex", "mcp", "remove", name])
        res["mcp"] = "removed(codex mcp remove)" if rc == 0 else f"not_removed(rc={rc})"
    else:
        res["mcp"] = "absent"
    res["agents_md_result"] = apply_md(agents_p, "codex", None, backup)
    return res


# ---------------------------------------------------------------------------
# 상태 · 진입점
# ---------------------------------------------------------------------------

def _load_state(ce: ClientEnv) -> Dict[str, Any]:
    try:
        data = json.loads(ce.state_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(ce: ClientEnv, state: Dict[str, Any]) -> None:
    _paths.assert_not_in_sync_dir(ce.state_path, what="연동 상태 파일")
    _paths.atomic_write_text(ce.state_path, json.dumps(state, ensure_ascii=False, indent=2))


def expand_clients(client: str) -> List[str]:
    if client == "all":
        return list(CLIENTS)
    if client not in CLIENTS:
        raise ValueError(f"client는 {'|'.join(CLIENTS)}|all 중 하나여야 합니다.")
    return [client]


def connect(
    cfg: Any,
    client: str,
    *,
    agents_md: Optional[str] = None,
    force_coexist: bool = False,
    env: Optional[Mapping[str, str]] = None,
    runner: Optional[Runner] = None,
) -> Dict[str, Any]:
    ce = ClientEnv(env)
    run = runner or default_runner(ce.env)
    coexist = guard_coexist(ce, force_coexist)
    hook_exe, hook_method = hook_executable(ce)
    state = _load_state(ce)
    results = []
    errors: List[str] = []
    succeeded: List[str] = []
    skip_missing = (client == "all")
    for c in expand_clients(client):
        backup = Backup(ce, c, "connect")
        md = Path(agents_md).expanduser() if agents_md and c == "antigravity" else None
        try:
            if c == "claude":
                r = connect_claude(cfg, ce, run, backup, hook_exe, skip_if_missing=skip_missing)
            elif c == "claude-desktop":
                r = connect_claude_desktop(cfg, ce, backup, skip_if_missing=skip_missing)
            elif c == "antigravity":
                r = connect_antigravity(cfg, ce, backup, hook_exe, md, skip_if_missing=skip_missing)
            else:
                r = connect_codex(cfg, ce, run, backup, skip_if_missing=skip_missing)
        except ConnectError as exc:
            if client != "all":
                raise
            errors.append(f"{c}: {exc}")
            results.append({"client": c, "error": str(exc), "backup_dir": str(backup.dir) if backup.saved else None})
            continue
        r["backup_dir"] = str(backup.dir) if backup.saved else None
        results.append(r)
        if r.get("method") == "skipped":
            continue  # 미설치 클라이언트는 연결 상태에 기록하지 않는다
        succeeded.append(c)
        state[c] = {
            "server_name": cfg.server_name, "connected_at": _paths.utc_now_iso(),
            "connected_version": __version__,
            "agents_md": str(md) if md else None, "method": r.get("method"),
        }
        if c == "claude-desktop":
            state[c]["created_mcp_servers"] = r.get("created_mcp_servers") or []
        state["hook_exe"] = hook_exe
        state["connected_version"] = __version__
        _save_state(ce, state)
    if not succeeded and not errors:
        _save_state(ce, state)
    if errors:
        done_note = f" (정상 완료: {', '.join(succeeded)})" if succeeded else ""
        raise ConnectError("; ".join(errors) + done_note)
    return {"hook": {"path": hook_exe, "method": hook_method}, "coexist_with": coexist, "results": results}


def disconnect(
    client: str,
    *,
    cfg: Any = None,
    agents_md: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    runner: Optional[Runner] = None,
) -> Dict[str, Any]:
    ce = ClientEnv(env)
    run = runner or default_runner(ce.env)
    state = _load_state(ce)
    results = []
    errors: List[str] = []
    succeeded: List[str] = []
    for c in expand_clients(client):
        st = state.get(c) or {}
        name = str(st.get("server_name") or getattr(cfg, "server_name", None) or "arodam")
        backup = Backup(ce, c, "disconnect")
        md_s = agents_md or st.get("agents_md")
        md = Path(md_s).expanduser() if md_s and c == "antigravity" else None
        try:
            if c == "claude":
                r = disconnect_claude(name, ce, run, backup)
            elif c == "claude-desktop":
                r = disconnect_claude_desktop(name, ce, backup, st.get("created_mcp_servers") or ())
            elif c == "antigravity":
                r = disconnect_antigravity(name, ce, backup, md)
            else:
                r = disconnect_codex(name, ce, run, backup, st.get("method"))
        except ConnectError as exc:
            if client != "all":
                raise
            errors.append(f"{c}: {exc}")
            results.append({"client": c, "error": str(exc), "backup_dir": str(backup.dir) if backup.saved else None})
            continue
        r["backup_dir"] = str(backup.dir) if backup.saved else None
        results.append(r)
        succeeded.append(c)
        state.pop(c, None)
        _save_state(ce, state)
    if not succeeded and not errors:
        _save_state(ce, state)
    if errors:
        done_note = f" (이미 해제됨: {', '.join(succeeded)})" if succeeded else ""
        raise ConnectError("; ".join(errors) + done_note)
    return {"results": results}
