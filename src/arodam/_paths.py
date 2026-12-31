"""경로·시간·잠금 유틸리티 (Tier 1 · 표준 라이브러리 전용).

- 로컬 캐시 경로: ``ARODAM_HOME`` 최우선 → Windows ``%LOCALAPPDATA%\\arodam\\cache\\<brain>`` →
  그 밖의 OS ``~/.arodam/cache/<brain>``
- 클라우드 동기화 루트 자동 탐지(Google Drive · OneDrive · Dropbox · iCloud · Syncthing)
- 동기화 폴더 안에 SQLite·잠금·캐시를 만들지 않도록 판정
- 색인 잠금(mtime heartbeat 기반 stale 회수 — PID 생존 확인은 쓰지 않는다)
- 시간은 UTC ISO-8601(``Z``)로 저장하고, 표시할 때만 OS 로컬 시간대를 쓴다
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Union

PathLike = Union[str, "os.PathLike[str]"]

ENV_HOME = "ARODAM_HOME"
APP_DIR = "arodam"
HOME_DIR_NAME = ".arodam"

# Google Drive Desktop이 '공유 문서함 바로가기'를 실체화하는 공식 폴더 이름
GDRIVE_SHORTCUT_DIR = ".shortcut-targets-by-id"
GDRIVE_ROOT_NAMES = ("My Drive", "내 드라이브")

# 경로 문자열(소문자 · 슬래시 정규화)에 들어 있으면 동기화 폴더로 보는 표식
SYNC_PATH_MARKERS = (
    "/google drive/",
    "/my drive/",
    "/내 드라이브/",
    "/" + GDRIVE_SHORTCUT_DIR + "/",
    "/dropbox/",
    "/icloud drive/",
    "/iclouddrive/",
    "/mobile documents/com~apple~clouddocs/",
    "/library/cloudstorage/",
)
ONEDRIVE_ENV_KEYS = ("OneDrive", "OneDriveCommercial", "OneDriveConsumer")

# Windows 온라인 전용(스트리밍) 파일 속성
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000

DEFAULT_LOCK_STALE_SEC = 120.0

# 동기화 클라이언트가 만드는 충돌 사본 이름 패턴
_RE_CONFLICT_EXPLICIT = (
    re.compile(r"\.sync-conflict-\d{8}-\d{6}", re.I),          # Syncthing
    re.compile(r"\(conflicted copy[^)]*\)", re.I),               # Dropbox
    re.compile(r"\(conflict[^)]*\)|\[conflict\]", re.I),         # 일반 충돌 표기
    re.compile(r"[ _-]conflict[ _-]?\d", re.I),
    re.compile(r"\(충돌[^)]*\)"),
)
_RE_CONFLICT_NUM = re.compile(r"^(.+) \(\d{1,2}\)(\.[A-Za-z0-9]{1,8})$")   # Google Drive 'name (1).md'
_RE_CONFLICT = _RE_CONFLICT_EXPLICIT + (_RE_CONFLICT_NUM,)


class SyncDirError(RuntimeError):
    """동기화 폴더 안에 로컬 전용 파일(SQLite 등)을 만들려 할 때 발생한다."""


# ---------------------------------------------------------------------------
# 홈 · 캐시 경로
# ---------------------------------------------------------------------------

def _env(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def user_home(env: Optional[Mapping[str, str]] = None) -> Path:
    """사용자 홈(Windows는 USERPROFILE, 그 밖은 HOME)을 환경변수 우선으로 해석한다."""
    e = _env(env)
    keys = ("USERPROFILE", "HOME") if os.name == "nt" else ("HOME", "USERPROFILE")
    for k in keys:
        v = (e.get(k) or "").strip()
        if v:
            return Path(v)
    return Path.home()


def arodam_home(env: Optional[Mapping[str, str]] = None) -> Path:
    """프로필·로컬 상태 루트. ``ARODAM_HOME``이 있으면 무조건 그 값을 쓴다."""
    v = (_env(env).get(ENV_HOME) or "").strip()
    if v:
        return Path(v).expanduser()
    return user_home(env) / HOME_DIR_NAME


def cache_root(env: Optional[Mapping[str, str]] = None) -> Path:
    """브레인별 캐시의 상위 폴더."""
    e = _env(env)
    if (e.get(ENV_HOME) or "").strip():
        return arodam_home(e) / "cache"
    if os.name == "nt":
        lad = (e.get("LOCALAPPDATA") or "").strip()
        if lad:
            return Path(lad) / APP_DIR / "cache"
    return arodam_home(e) / "cache"


def norm_path(path: PathLike) -> str:
    """비교용 정규화 경로(절대 · NFC · 슬래시 · Windows는 소문자)."""
    try:
        p = os.path.realpath(os.path.expanduser(os.fspath(path)))
    except (OSError, ValueError):
        p = os.path.abspath(os.fspath(path))
    p = unicodedata.normalize("NFC", p).replace("\\", "/")
    if os.name == "nt":
        p = p.lower()
    return p.rstrip("/") or "/"


def brain_id(cloud_root: PathLike) -> str:
    """클라우드 루트 경로로부터 결정적 12자리 브레인 식별자를 만든다."""
    return hashlib.sha256(norm_path(cloud_root).encode("utf-8")).hexdigest()[:12]


def cache_dir(brain: str, env: Optional[Mapping[str, str]] = None) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", brain or ""):
        raise ValueError("brain 식별자 형식이 올바르지 않습니다.")
    return cache_root(env) / brain


def is_under(child: PathLike, parent: PathLike) -> bool:
    c, p = norm_path(child), norm_path(parent)
    return c == p or c.startswith(p.rstrip("/") + "/")


def safe_join(root: PathLike, rel: str) -> Optional[Path]:
    """root 밖으로 나가는 상대경로(.. · 절대경로)를 거부하고 결합한다."""
    if not isinstance(rel, str) or not rel.strip():
        return None
    rel_n = rel.replace("\\", "/").strip()
    if rel_n.startswith("/") or re.match(r"^[A-Za-z]:", rel_n) or rel_n.startswith("~"):
        return None
    parts = [x for x in rel_n.split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts):
        return None
    cand = Path(root).joinpath(*parts)
    return cand if is_under(cand, root) else None


# ---------------------------------------------------------------------------
# 클라우드 루트 탐지 · 동기화 폴더 판정
# ---------------------------------------------------------------------------

def _is_dir(p: Path) -> bool:
    try:
        return p.is_dir()
    except OSError:
        return False


def is_symlink(p: Path) -> bool:
    """심볼릭 링크 여부. ``Path.is_symlink()``는 Python 3.13 이하에서 연결 끊김 OSError를 던지므로 쓰지 않는다."""
    return os.path.islink(p)


def walk_error_prefix(exc: OSError, base: Path, key: str) -> str:
    """os.walk 오류가 난 하위 폴더의 색인 키 접두어. 위치를 모르면 루트 전체(key)를 돌려준다."""
    fn = getattr(exc, "filename", None)
    if isinstance(fn, str) and fn:
        try:
            sub = unicodedata.normalize("NFC", Path(fn).relative_to(base).as_posix())
        except ValueError:
            sub = "."
        if sub != ".":
            return f"{key}/{sub}" if key else sub
    return key


def _dropbox_paths(env: Mapping[str, str], home: Path) -> List[Path]:
    """Dropbox info.json(공식 위치)에서 루트 경로를 읽는다."""
    out: List[Path] = []
    cands = []
    for k in ("APPDATA", "LOCALAPPDATA"):
        v = (env.get(k) or "").strip()
        if v:
            cands.append(Path(v) / "Dropbox" / "info.json")
    cands.append(home / ".dropbox" / "info.json")
    for c in cands:
        try:
            if not c.is_file() or c.stat().st_size > 65536:
                continue
            import json

            data = json.loads(c.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            for v in data.values():
                if isinstance(v, dict) and isinstance(v.get("path"), str):
                    out.append(Path(v["path"]))
    return out


DRIVEFS_ROOT_DB = ("Google", "DriveFS", "root_preference_sqlite.db")


def _gdrive_mirror_roots(e: Mapping[str, str]) -> List[Path]:
    """Google Drive for desktop '미러링' 루트 후보(Windows 전용 · 실패는 조용히 빈 목록).

    1순위: ``%LOCALAPPDATA%\\Google\\DriveFS\\root_preference_sqlite.db``의 ``roots`` 테이블
    (DriveFS가 열어 두고 있으므로 읽기 전용·immutable URI로만 연다).
    2순위: 실제 사용 환경(``ARODAM_HOME`` 미지정)에서만 고정 디스크의 ``<드라이브>:\\Google Drive``.
    """
    if os.name != "nt":
        return []
    out: List[Path] = []
    lad = (e.get("LOCALAPPDATA") or "").strip()
    db = Path(lad).joinpath(*DRIVEFS_ROOT_DB) if lad else None
    if db is not None and _is_dir(db.parent):
        try:
            import sqlite3  # noqa: PLC0415 — 필요할 때만
            from urllib.parse import quote  # noqa: PLC0415

            uri = "file:" + quote(db.as_posix(), safe="/:") + "?mode=ro&immutable=1"
            con = sqlite3.connect(uri, uri=True, timeout=1)
            try:
                cols = {r[1] for r in con.execute("PRAGMA table_info(roots)")}
                if "last_seen_absolute_path" in cols:
                    for (val,) in con.execute("SELECT last_seen_absolute_path FROM roots"):
                        if isinstance(val, str) and val.strip():
                            p = Path(val.strip())
                            if p.is_absolute() and _is_dir(p):
                                out.append(p)
            finally:
                con.close()
        except Exception:  # noqa: BLE001 — DriveFS 형식 변경·잠금 등은 탐지 실패로만 본다
            pass
    if not (e.get(ENV_HOME) or "").strip():
        try:
            import ctypes  # noqa: PLC0415
            import string  # noqa: PLC0415

            k32 = ctypes.windll.kernel32
            mask = int(k32.GetLogicalDrives())
            for i, letter in enumerate(string.ascii_uppercase):
                if not mask & (1 << i):
                    continue
                # DRIVE_FIXED(3)만: 네트워크·이동식 드라이브는 응답 지연 위험이 있어 건너뛴다
                if int(k32.GetDriveTypeW(f"{letter}:\\")) != 3:
                    continue
                p = Path(f"{letter}:/Google Drive")
                if _is_dir(p):
                    out.append(p)
        except Exception:  # noqa: BLE001
            pass
    return out


def discover_cloud_roots(
    env: Optional[Mapping[str, str]] = None,
    *,
    drive_letters: Sequence[str] = ("G",),
) -> List[Dict[str, str]]:
    """설치된 클라우드 동기화 루트 후보를 찾는다(디렉터리 존재 확인만 · 파일 본문 미열람).

    명시적으로 호출할 때만 쓴다(훅·서버 시작 경로에서는 호출하지 않는다).
    """
    e = _env(env)
    home = user_home(e)
    found: List[Dict[str, str]] = []
    seen: set = set()

    def add(kind: str, p: Path) -> None:
        if not _is_dir(p):
            return
        key = norm_path(p)
        if key in seen:
            return
        seen.add(key)
        found.append({"kind": kind, "path": str(p)})

    # Google Drive Desktop: 가상 드라이브 문자 · macOS CloudStorage · 레거시 홈 폴더
    gd_bases: List[Path] = []
    if os.name == "nt":
        for letter in drive_letters:
            if re.fullmatch(r"[A-Za-z]", letter or ""):
                gd_bases.append(Path(f"{letter.upper()}:/"))
    cs = home / "Library" / "CloudStorage"
    if _is_dir(cs):
        try:
            for ent in sorted(cs.iterdir()):
                if ent.name.lower().startswith("googledrive"):
                    gd_bases.append(ent)
        except OSError:
            pass
    gd_bases.append(home / "Google Drive")
    for base in gd_bases:
        for nm in GDRIVE_ROOT_NAMES:
            add("gdrive", base / nm)
        add("gdrive_shared", base / GDRIVE_SHORTCUT_DIR)
    # Google Drive '미러링' 모드: 내 드라이브가 일반 로컬 폴더(예: <드라이브>:\Google Drive)로 동기화된다
    for p in _gdrive_mirror_roots(e):
        add("gdrive_mirror", p)
    # OneDrive: 공식 환경변수 → 홈 폴더 관례
    for k in ONEDRIVE_ENV_KEYS:
        v = (e.get(k) or "").strip()
        if v:
            add("onedrive", Path(v))
    try:
        for ent in sorted(home.iterdir()) if _is_dir(home) else []:
            if ent.name.lower().startswith("onedrive"):
                add("onedrive", ent)
    except OSError:
        pass
    # Dropbox
    for p in _dropbox_paths(e, home):
        add("dropbox", p)
    add("dropbox", home / "Dropbox")
    # iCloud
    add("icloud", home / "iCloudDrive")
    add("icloud", home / "Library" / "Mobile Documents" / "com~apple~CloudDocs")
    # Syncthing 기본 폴더
    add("syncthing", home / "Sync")
    return found


def sync_roots_from_env(env: Optional[Mapping[str, str]] = None) -> List[str]:
    e = _env(env)
    out = []
    for k in ONEDRIVE_ENV_KEYS:
        v = (e.get(k) or "").strip()
        if v:
            out.append(norm_path(v))
    return out


def sync_dir_reason(
    path: PathLike,
    extra_roots: Iterable[PathLike] = (),
    env: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
    """path가 클라우드 동기화 폴더 안이면 그 이유를, 아니면 None을 반환한다."""
    np_ = norm_path(path) + "/"
    low = np_.lower()
    for mk in SYNC_PATH_MARKERS:
        if mk.lower() in low:
            return f"marker:{mk.strip('/')}"
    if "/.stfolder/" in low:
        return "marker:syncthing"
    for r in sync_roots_from_env(env):
        if np_.startswith(r.rstrip("/") + "/"):
            return "onedrive_env"
    for r in extra_roots:
        if r and is_under(path, r):
            return "cloud_root"
    # Syncthing: 상위 폴더 중 .stfolder 표식이 있는지 확인
    try:
        cur = Path(os.path.abspath(os.fspath(path)))
        for _ in range(32):
            if (cur / ".stfolder").exists():
                return "marker:syncthing"
            if cur.parent == cur:
                break
            cur = cur.parent
    except OSError:
        pass
    return None


def assert_not_in_sync_dir(path: PathLike, extra_roots: Iterable[PathLike] = (), what: str = "파일") -> None:
    reason = sync_dir_reason(path, extra_roots)
    if reason:
        raise SyncDirError(
            f"{what}을(를) 클라우드 동기화 폴더 안에 만들 수 없습니다({reason}). "
            "로컬 캐시 경로를 쓰세요."
        )


class _SiblingSet(frozenset):
    """NFC·소문자 정규화가 끝난 같은 폴더 내 파일명 집합."""


def normalize_sibling_names(names: Iterable[str]) -> frozenset:
    """폴더당 1회 호출해 충돌 사본 형제 판정에 쓸 정규화 이름 집합을 만든다."""
    return _SiblingSet(unicodedata.normalize("NFC", n).lower() for n in names if n)


def is_conflict_copy(
    name: str,
    *,
    siblings: Optional[Iterable[str]] = None,
    is_dir: bool = False,
    inbox_ulid_only: bool = False,
) -> bool:
    """동기화 충돌 사본 여부 판정.

    - 명시적 충돌 표기(Syncthing·Dropbox·(conflict)·(충돌))는 파일·폴더 모두 True.
    - 폴더(``is_dir=True``)에는 숫자 ``(N)`` 규칙을 적용하지 않는다(예: ``v1 (2).old``).
    - ``siblings``가 주어지면 숫자 ``(N)``을 뗀 원본이 같은 폴더에 있을 때만 충돌 사본으로 본다.
    - ``inbox_ulid_only=True``(_inbox)에서는 원본 이름이 ULID 카드 규약에 맞을 때만 숫자 ``(N)``을 충돌로 본다.
    """
    nm = unicodedata.normalize("NFC", name or "")
    if any(rx.search(nm) for rx in _RE_CONFLICT_EXPLICIT):
        return True
    if is_dir:
        return False
    m = _RE_CONFLICT_NUM.match(nm)
    if m is None:
        return False
    base = m.group(1) + m.group(2)
    if inbox_ulid_only and not RE_INBOX_NAME.match(base):
        return False
    if siblings is None:
        return True
    norm_sibs = siblings if isinstance(siblings, _SiblingSet) else normalize_sibling_names(siblings)
    return base.lower() in norm_sibs


def is_online_only(st: os.stat_result) -> bool:
    """Windows 스트리밍 placeholder(열면 다운로드가 일어나는 파일)인지 stat 속성만으로 판정한다."""
    attrs = getattr(st, "st_file_attributes", 0) or 0
    return bool(attrs & (FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS | FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN))


# ---------------------------------------------------------------------------
# 시간 (UTC 저장 · 로컬 표시)
# ---------------------------------------------------------------------------

def utc_now_iso(ts: Optional[float] = None) -> str:
    dt = datetime.fromtimestamp(time.time() if ts is None else ts, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def to_utc_iso(value: Any) -> Optional[str]:
    """ISO-8601 문자열(오프셋 포함 가능)을 UTC ``Z`` 표기로 바꾼다. 오프셋이 없으면 UTC로 본다."""
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip().strip('"')
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_iso_to_epoch(value: str) -> Optional[float]:
    iso = to_utc_iso(value)
    if not iso:
        return None
    return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def format_local(value: str) -> str:
    """표시 전용: UTC ISO 문자열을 OS 로컬 시간대로 바꿔 'YYYY-MM-DD HH:MM'으로 보여 준다."""
    ep = utc_iso_to_epoch(value)
    if ep is None:
        return str(value or "")
    return datetime.fromtimestamp(ep).astimezone().strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------------------
# 색인 잠금
# ---------------------------------------------------------------------------

class FileLock:
    """O_CREAT|O_EXCL 잠금 파일. 만료는 mtime 경과로만 판정하고, 보유자는 heartbeat()로 os.utime을 갱신한다."""

    def __init__(self, path: PathLike, stale_sec: float = DEFAULT_LOCK_STALE_SEC) -> None:
        self.path = Path(path)
        self.stale_sec = float(stale_sec)
        self.acquired = False

    def try_acquire(self, timeout_sec: float = 0.0) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout_sec))
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, f"pid={os.getpid()}\tat={utc_now_iso()}\n".encode("ascii"))
                finally:
                    os.close(fd)
                self.acquired = True
                return True
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                    if age > self.stale_sec:
                        os.unlink(self.path)
                        continue
                except FileNotFoundError:
                    continue
                except OSError:
                    pass
            except OSError:
                return False
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)

    def heartbeat(self) -> None:
        if self.acquired:
            try:
                os.utime(self.path, None)
            except OSError:
                pass

    def release(self) -> None:
        if not self.acquired:
            return
        self.acquired = False
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def __enter__(self) -> "FileLock":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.release()


def atomic_write_text(path: PathLike, text: str) -> None:
    """로컬 전용 파일을 임시 파일 + os.replace로 원자적으로 쓴다(동기화 폴더에는 쓰지 않는다)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(text)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class InPlaceWriteError(RuntimeError):
    """in-place 다시 쓰기 전후 검증 실패(동시 수정 감지 · 해시 불일치)."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inplace_rewrite(path: PathLike, data: bytes, expected_sha256: Optional[str] = None) -> Dict[str, Any]:
    """같은 파일을 다시 쓴다(``os.replace`` 미사용 → 파일 ID·소유자·공유 설정 유지).

    쓰기 직전에 현재 내용 해시가 ``expected_sha256``과 같은지 확인하고(동시 수정 감지),
    쓴 뒤 다시 읽어 새 내용 해시를 검증한다. 클라우드 동기화 폴더의 공유 파일 갱신용.
    """
    p = Path(path)
    st0 = os.stat(p)
    with open(p, "r+b") as fp:
        old = fp.read()
        before = sha256_bytes(old)
        if expected_sha256 is not None and before != expected_sha256:
            raise InPlaceWriteError("파일이 그사이 바뀌었습니다(해시 불일치) — 다시 실행하세요.")
        fp.seek(0)
        fp.write(data)
        fp.truncate()
        fp.flush()
        os.fsync(fp.fileno())
    after = sha256_bytes(p.read_bytes())
    if after != sha256_bytes(data):
        raise InPlaceWriteError("쓰기 후 해시 검증에 실패했습니다.")
    st1 = os.stat(p)
    same = (st0.st_dev, st0.st_ino) == (st1.st_dev, st1.st_ino)
    return {"before_sha256": before, "after_sha256": after, "same_file_id": same}


def is_windows() -> bool:
    return sys.platform.startswith("win")


# ---------------------------------------------------------------------------
# _inbox 파일명 규약: <ULID 26자>_<기기명>_<에이전트>_<토픽>.md
# ---------------------------------------------------------------------------

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_CROCKFORD_MAP = {c: i for i, c in enumerate(_CROCKFORD)}
RE_INBOX_NAME = re.compile(
    r"^(?P<ulid>[0-9A-HJKMNP-TV-Z]{26})_(?P<device>[A-Za-z0-9가-힣.-]{1,32})_"
    r"(?P<agent>[0-9a-z-]{1,16})_(?P<topic>[0-9a-z가-힣-]{1,40})\.md$"
)
HANDOFF_TOPIC_PREFIX = "handoff-"


def ulid_new(ts: Optional[float] = None) -> str:
    """시간순 정렬되는 ULID(48비트 ms 타임스탬프 + 80비트 난수, Crockford Base32)."""
    ms = int((time.time() if ts is None else ts) * 1000) & ((1 << 48) - 1)
    rnd = int.from_bytes(os.urandom(10), "big")
    val = (ms << 80) | rnd
    out = []
    for _ in range(26):
        out.append(_CROCKFORD[val & 31])
        val >>= 5
    return "".join(reversed(out))


def ulid_epoch(ulid: str) -> Optional[float]:
    if not isinstance(ulid, str) or len(ulid) != 26:
        return None
    val = 0
    for ch in ulid.upper():
        if ch not in _CROCKFORD_MAP:
            return None
        val = (val << 5) | _CROCKFORD_MAP[ch]
    return (val >> 80) / 1000.0


def parse_inbox_filename(fname: str) -> Optional[Dict[str, str]]:
    m = RE_INBOX_NAME.match(unicodedata.normalize("NFC", fname or ""))
    return m.groupdict() if m else None
