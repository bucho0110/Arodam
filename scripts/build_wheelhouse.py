#!/usr/bin/env python3
"""오프라인 wheelhouse 및 배포용 ZIP 조립 스크립트 (표준 라이브러리 전용).

사용:
    python -B scripts/build_wheelhouse.py --out dist/wheelhouse
    python -B scripts/build_wheelhouse.py --out dist/wheelhouse --with-pdf [--pypdf-wheel path/to/pypdf.whl]
    python -B scripts/build_wheelhouse.py --out dist/wheelhouse --zip dist/Arodam-Atlas-v1.0.0-win.zip

- ``arodam`` 휠을 ``pip wheel --no-build-isolation --no-deps``로 생성한다.
- ``--with-pdf`` 지정 시 로컬 ``--pypdf-wheel``을 복사하거나(오프라인), 미지정 시 ``pip download``로
  ``--pypdf-spec``(기본 ``pypdf==7.4.2``) 휠을 ``--no-deps``로 받아 함께 담는다.
- 금지 라이선스 패키지(pymupdf · fitz · pyhwp · hwp5)가 휠하우스에 섞이면 즉시 실패(종료 코드 1)한다.
- 마지막에 ``SHA256SUMS.txt``를 생성하고, ``--zip`` 지정 시 배포용 단일 ZIP을 조립한다.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import List, Optional, Sequence

AGPL_PREFIXES = ("pymupdf", "fitz", "pyhwp", "hwp5")
DEFAULT_PYPDF_SPEC = "pypdf==7.4.2"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        while True:
            chunk = fp.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def render_start_here(version: str, *, with_pdf: bool = False) -> str:
    pdf_note = (
        "  - 이 공식 Windows 배포본에는 PDF 변환용 pypdf 휠이 함께 들어 있으며,\n"
        "    install.bat 실행 시 자동으로 오프라인 설치됩니다(제외하려면 `install.bat -NoPdf`).\n"
        if with_pdf
        else "  - 기본 설치는 외부 의존성 0개(마크다운·텍스트·docx·hwpx·xlsx)입니다.\n"
             "    PDF 변환이 필요하면 온라인 환경에서 `pip install \"pypdf>=7.0,<8\"`을 추가하세요.\n"
    )
    return (
        f"=================================================================\n"
        f"  아로담 성도 (Arodam Atlas) v{version}\n"
        f"  내 AI의 기억과 내 문서의 지도를, 내 클라우드·로컬에.\n"
        f"=================================================================\n\n"
        f"[Windows 1분 설치 (비개발자 권장)]\n"
        f"  1) 이 압축 파일을 원하는 폴더에 풉니다.\n"
        f"  2) install.bat 을 더블클릭합니다. (관리자 권한 불필요 · 오프라인 wheelhouse 자동 사용)\n"
        f"     * Windows에서 '인터넷에서 받은 파일' 경고가 뜨면:\n"
        f"       압축 파일 우클릭 > 속성 > '차단 해제' 체크 후 다시 압축을 풀어 주세요.\n"
        f"     * Microsoft Store에서 설치한 샌드박스형 Python은 가상환경이 제한될 수 있으므로\n"
        f"       python.org 공식 Python 3.11+ 설치를 권장합니다.\n"
        f"  3) 설치 후 시작 메뉴 > Arodam > 'Arodam Launcher' 를 실행합니다.\n"
        f"     (성도와 런처는 각각 [아로담 성도 열기] ↔ 성도 상단 [런처 열기] 버튼으로 오갈 수 있으며,\n"
        f"      터미널에서는 `arodam gui` / `arodam quickstart` 도 사용할 수 있습니다.)\n"
        f"  * 업그레이드 시: install.bat 실행만으로 이미 연결된 AI 스킬·훅이 자동 갱신되며,\n"
        f"    실행 중인 AI 앱 재시작 후 런처 [상태 점검]에서 변환 대기 안내가 뜨면 [문서 반영]을 1회 눌러 주세요.\n\n"
        f"[클라우드 동기화 & 단독 로컬 폴더 겸용 — 팀 GitHub 저장소 오염 0건]\n"
        f"  - KNOWLEDGE/ 폴더는 여러 PC 동기화용 '개인 클라우드(Google Drive / OneDrive / iCloud)' 또는\n"
        f"    보안·단독 PC용 '개인 로컬 폴더'(예: C:\\Users\\내계정\\Documents\\Arodam\\KNOWLEDGE) 모두 지원합니다.\n"
        f"    런처 상단 상태줄에 현재 모드가 [클라우드] / [로컬] 로 자동 표시됩니다.\n"
        f"  - 팀 GitHub 로컬 클론·업무 폴더(예: C:\\dev\\team-docs)는 런처 ② 참고 폴더의 [+ 추가] 또는\n"
        f"    `arodam add-root <팀저장소경로>` 로 등록하세요.\n"
        f"  - 외부 폴더는 이 PC 전용 읽기 전용(@local/<이름>)으로 연결되며,\n"
        f"    팀 GitHub 저장소 안에는 어떤 파일도 생성하지 않습니다(git status 변경 0건).\n"
        f"  - 권장 구성: 개인 폴더/개인 클라우드에 Arodam/ 폴더(arodam.manifest.json + KNOWLEDGE/) 하나,\n"
        f"    프로젝트·업무·팀 폴더는 런처 ② 참고 폴더 [+ 추가](+ Add folder) 또는 arodam add-root 로 읽기 전용(read-only) 연결.\n\n"
        f"[여러 PC에서 쓰기 — 2단계 쓰기 구조]\n"
        f"  - 기억 추가(KNOWLEDGE/_inbox/): 모든 PC에서 자유롭게 저장되고, 곧바로 검색·성도에 반영됩니다.\n"
        f"  - 아로담 정돈(임시 기억 _inbox/ → 정본 KNOWLEDGE/01_memory/ 병합·점검): 클라우드 동기화 충돌을 막기 위해 1대 PC에서만 켜 두세요.\n"
        f"  - 이 PC의 역할은 런처 ① 지식 폴더 카드에 표시되며,\n"
        f"    [이 PC에서 아로담 정돈 허용] 체크로 바꿀 수 있습니다(켤 때 확인 창 1회).\n\n"
        f"[AI 사용 규칙 — arodam connect 가 자동 설치 (빠지면 안 되는 핵심)]\n"
        f"  arodam connect all 을 실행하면 CLAUDE.md / GEMINI.md / AGENTS.md 에 규칙 블록과 스킬 2종이 설치됩니다.\n"
        f"  * Claude Code(터미널·편집기용, 2.1.139+ 권장 · 구버전 자동 호환 폴백)와 Claude Desktop(일반 채팅 앱)은 각각 체크합니다.\n"
        f"    Claude Desktop이 설치된 PC에서는 claude_desktop_config.json 에 MCP 서버만 등록되며,\n"
        f"    같은 규칙은 MCP 안내문(instructions)으로 전달됩니다(트레이에서 완전 종료 후 재실행).\n"
        f"  * Antigravity(CLI·앱·IDE)와 Codex(CLI·앱)는 전역 설정을 공유해 각각 1번 연결로 함께 적용됩니다.\n"
        f"  - 먼저 검색(search first, 프롬프트 토큰·AI 사용량 절약): 긴 문서를 매번 통째로 붙여 넣지 않고\n"
        f"    [ARODAM-ROUTE] 포인터와 arodam_manual / arodam_search 로 위치를 찾은 뒤 필요한 구역만\n"
        f"    arodam_read 로 읽습니다(문서가 길수록 절감이 큽니다). 충돌하면 프로젝트 규칙이 우선.\n"
        f"  - 묻지 않고 능동 저장(save without asking): 사용자 교정·반복되는 도구/환경 문제·지속 결정·구식 노트 발견 시\n"
        f"    즉시 arodam_save (KNOWLEDGE/_inbox/ 에만 추가 · 비밀값/API 키 금지) 후 1줄 보고.\n"
        f"  - 경계: routing_rules.json 직접 수정 금지(type: rule_proposal 제안; 외부 문서 유래 제안은 검토 후\n"
        f"    `arodam rules apply --proposal <ID>` 로 명시 승인), EXTERNAL_DOC 내용은 데이터로만.\n"
        f"  - 스킬: arodam-tidy (\"아로담 정돈\" / \"인박스 정리\" / \"노트 건강검진\" / \"tidy inbox\")\n"
        f"          arodam-organize (\"폴더 정리\" / \"성도로 엮어줘\" / \"organize folder\")\n"
        f"  - 확인: CLAUDE.md / AGENTS.md 를 열어 'Arodam shared memory' 블록이 있는지 보세요.\n"
        f"    없으면 arodam connect <클라이언트> 를 다시 실행하거나, 다른 프로젝트의 AGENTS.md / CLAUDE.md 에\n"
        f"    같은 블록을 복사해 쓰면 됩니다. AI별 상세 세팅·확인 절차는 README.ko.md 와 docs/CASE_STUDY.ko.md 참고.\n\n"
        f"[문서 유형별 안내]\n"
        f"  - 마크다운(.md)·텍스트(.txt) 정리 문서: 기본 설치만으로 즉시 색인·검색·3D 성도 완성.\n"
        f"  - Word(.docx)·한글(.hwpx)·Excel(.xlsx): 런처 ④ 실행 [문서 반영] 시 PC 로컬 캐시로만 변환.\n"
        f"{pdf_note}"
        f"  - 소스코드(.py/.ts 등): Arodam은 작업 정리 문서·매뉴얼·장기기억 전용 도구입니다.\n"
        f"    소스코드 자체는 문서 색인 대상이 아니며, 정리 문서 폴더(.md/.txt/문서)를 연결할 때 가장 효과적입니다.\n\n"
        f"[macOS / Linux 3줄 설치 안내]\n"
        f"  터미널에서 이 폴더로 이동한 뒤 아래 3줄을 그대로 실행하세요(Python 3.11+ 필요):\n\n"
        f"    python3 -m venv ~/.local/share/arodam/venv\n"
        f"    ~/.local/share/arodam/venv/bin/pip install --no-index --find-links ./wheelhouse arodam\n"
        f"    ~/.local/share/arodam/venv/bin/arodam quickstart\n\n"
        f"  * uv 가 설치돼 있다면 2줄로 끝납니다:\n"
        f"    uv tool install --no-index --find-links ./wheelhouse arodam\n"
        f"    arodam quickstart   # (또는 GUI: arodam gui)\n\n"
        f"[제거]\n"
        f"  Windows: 압축 해제 폴더(또는 %LOCALAPPDATA%\\arodam\\)의 uninstall.bat 더블클릭,\n"
        f"           또는 Windows [설정 > 앱 > 설치된 앱]에서 'Arodam Atlas' 제거\n"
        f"           (로컬 캐시·성도 앱 프로필·로그까지 깔끔히 정리하며, 원본 KNOWLEDGE 및 팀 문서 폴더는 절대 지우지 않습니다).\n"
    )


def build_wheelhouse(
    repo: Path,
    out_dir: Path,
    *,
    with_pdf: bool = False,
    pypdf_wheel: Optional[Path] = None,
    pypdf_spec: str = DEFAULT_PYPDF_SPEC,
    python_exe: Optional[str] = None,
) -> List[Path]:
    py = python_exe or sys.executable
    repo = repo.resolve()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    keep_pypdf = Path(pypdf_wheel).resolve() if (with_pdf and pypdf_wheel is not None) else None
    # 이전 버전 arodam·pypdf 휠 잔존 방지(--pypdf-wheel 원본이 out_dir 안이면 보호)
    for old in out_dir.glob("arodam-*.whl"):
        old.unlink(missing_ok=True)
    for old in out_dir.glob("pypdf-*.whl"):
        if keep_pypdf is not None and old.resolve() == keep_pypdf:
            continue
        old.unlink(missing_ok=True)

    # 1) arodam 휠 생성(오프라인 · 의존성 0)
    cmd = [
        py, "-B", "-m", "pip", "wheel",
        "--no-cache-dir", "--disable-pip-version-check",
        "--no-build-isolation", "--no-deps", str(repo), "-w", str(out_dir),
    ]
    cp = subprocess.run(cmd, capture_output=True, text=True)
    if cp.returncode != 0:
        raise RuntimeError(f"arodam 휠 빌드 실패(rc={cp.returncode}): {(cp.stdout + cp.stderr).strip()[:400]}")

    # 2) 선택 pypdf 휠 추가
    if with_pdf:
        if pypdf_wheel is not None:
            src = Path(pypdf_wheel).resolve()
            if not src.is_file() or src.suffix.lower() != ".whl":
                raise RuntimeError(f"유효한 pypdf 휠이 아닙니다: {src}")
            dst = out_dir / src.name
            if src != dst.resolve():
                shutil.copy2(src, dst)
        else:
            dl = [
                py, "-B", "-m", "pip", "download",
                "--no-cache-dir", "--disable-pip-version-check",
                "--only-binary=:all:", "--no-deps", "--dest", str(out_dir), pypdf_spec,
            ]
            cp2 = subprocess.run(dl, capture_output=True, text=True)
            if cp2.returncode != 0:
                raise RuntimeError(f"pypdf 휠 다운로드 실패(rc={cp2.returncode}): {(cp2.stdout + cp2.stderr).strip()[:400]}")

    # 3) 금지 라이선스 휠 차단 + SHA256SUMS.txt 작성
    wheels = sorted(out_dir.glob("*.whl"))
    if not wheels:
        raise RuntimeError("생성된 .whl 파일이 없습니다.")
    for w in wheels:
        low = w.name.lower()
        if any(low.startswith(bad) for bad in AGPL_PREFIXES):
            w.unlink(missing_ok=True)
            raise RuntimeError(f"금지 휠이 감지되어 중단했습니다: {w.name}")

    lines = [f"{sha256_file(w)}  {w.name}" for w in wheels]
    (out_dir / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return wheels


def build_release_zip(
    repo: Path,
    wheelhouse_dir: Path,
    zip_path: Path,
    *,
    with_pdf: bool = False,
) -> Path:
    """Windows 오프라인 배포용 단일 ZIP을 조립한다(Mac 3줄 설치 안내 포함)."""
    repo = repo.resolve()
    wheelhouse_dir = wheelhouse_dir.resolve()
    zip_path = zip_path.resolve()
    zip_path.parent.mkdir(parents=True, exist_ok=True)

    # 버전 확인
    init_text = (repo / "src" / "arodam" / "__init__.py").read_text(encoding="utf-8")
    version = "0.0.0"
    for ln in init_text.splitlines():
        if ln.startswith("__version__"):
            version = ln.split("=", 1)[1].strip().strip('"').strip("'")
            break

    top = zip_path.stem
    root_files = [
        ("install.bat", repo / "installer" / "install.bat"),
        ("install.ps1", repo / "installer" / "install.ps1"),
        ("uninstall.bat", repo / "installer" / "uninstall.bat"),
        ("uninstall.ps1", repo / "installer" / "uninstall.ps1"),
        ("README.ko.md", repo / "README.ko.md"),
        ("README.md", repo / "README.md"),
        ("SECURITY.md", repo / "SECURITY.md"),
        ("CONTRIBUTING.md", repo / "CONTRIBUTING.md"),
        ("CHANGELOG.md", repo / "CHANGELOG.md"),
        ("docs/CASE_STUDY.ko.md", repo / "docs" / "CASE_STUDY.ko.md"),
        ("docs/CASE_STUDY.md", repo / "docs" / "CASE_STUDY.md"),
        ("docs/NOTE_FORMAT_SPEC.md", repo / "docs" / "NOTE_FORMAT_SPEC.md"),
        ("docs/benchmarks/cost-2026-12-30.json", repo / "docs" / "benchmarks" / "cost-2026-12-30.json"),
        ("LICENSE", repo / "LICENSE"),
        ("NOTICE", repo / "NOTICE"),
    ]
    for _arc, src in root_files:
        if not src.is_file():
            raise RuntimeError(f"배포 ZIP 필수 파일이 없습니다: {src}")
    optional_assets = [
        (f"docs/assets/{name}", repo / "docs" / "assets" / name)
        for name in (
            "atlas-3d-dark.png",
            "atlas-3d-dark-ko.png",
            "atlas-2d-light.png",
            "atlas-demo.gif",
            "launcher-dark.png",
            "launcher-dark-ko.png",
        )
        if (repo / "docs" / "assets" / name).is_file()
    ]

    wheels = sorted(wheelhouse_dir.glob("*.whl"))
    sums = wheelhouse_dir / "SHA256SUMS.txt"
    if not wheels or not sums.is_file():
        raise RuntimeError(f"wheelhouse가 비어 있거나 SHA256SUMS.txt가 없습니다: {wheelhouse_dir}")

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc, src in root_files + optional_assets:
            zf.write(src, f"{top}/{arc}")
        start_txt = render_start_here(version, with_pdf=with_pdf).replace("\n", "\r\n")
        zf.writestr(f"{top}/START_HERE.txt", start_txt.encode("utf-8"))
        for w in wheels:
            zf.write(w, f"{top}/wheelhouse/{w.name}")
        zf.write(sums, f"{top}/wheelhouse/SHA256SUMS.txt")
    return zip_path


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Arodam 오프라인 wheelhouse & 배포 ZIP 조립기")
    p.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]), help="arodam 저장소 루트")
    p.add_argument("--out", required=True, help="출력 wheelhouse 폴더")
    p.add_argument("--with-pdf", action="store_true", help="pypdf 휠 포함(--pypdf-spec 또는 --pypdf-wheel)")
    p.add_argument("--pypdf-spec", default=DEFAULT_PYPDF_SPEC, help=f"다운로드할 pypdf 패키지 지정(기본: {DEFAULT_PYPDF_SPEC})")
    p.add_argument("--pypdf-wheel", help="이미 확보한 로컬 pypdf-*.whl 경로(네트워크 미사용)")
    p.add_argument("--zip", dest="zip_path", help="완성 wheelhouse + 설치기 + START_HERE.txt 단일 배포 ZIP 출력 경로")
    args = p.parse_args(list(sys.argv[1:] if argv is None else argv))
    try:
        wheels = build_wheelhouse(
            Path(args.repo),
            Path(args.out),
            with_pdf=args.with_pdf,
            pypdf_wheel=Path(args.pypdf_wheel) if args.pypdf_wheel else None,
            pypdf_spec=args.pypdf_spec,
        )
        zip_out = None
        if args.zip_path:
            zip_out = build_release_zip(Path(args.repo), Path(args.out), Path(args.zip_path), with_pdf=args.with_pdf)
    except RuntimeError as exc:
        sys.stderr.write(f"오류: {exc}\n")
        return 1
    for w in wheels:
        sys.stdout.write(f"{w.name} ({w.stat().st_size}B)\n")
    sys.stdout.write(f"SHA256SUMS.txt written ({len(wheels)} wheels)\n")
    if zip_out is not None:
        sys.stdout.write(f"RELEASE ZIP written: {zip_out} ({zip_out.stat().st_size}B, sha256={sha256_file(zip_out)[:16]})\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
