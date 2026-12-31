# Contributing to Arodam

Thank you for helping. Arodam is a small personal project, so focused issues and small pull
requests work best.

## Ground rules

- **Zero runtime dependencies in the core.** `dependencies = []` stays empty. New behaviour must use the
  Python standard library (3.11+). Optional extras need a strong reason and a permissive licence
  (MIT, BSD, Apache-2.0); copyleft libraries are not accepted.
- **Respect the module tiers.** Lower tiers never import higher ones, and the hook path
  (`hooks.py`, `route_shim.py`) must not import `store`, `server` or other heavy modules. The tier tests
  in `tests/test_layers.py` enforce this.
- **Never write into user folders except `KNOWLEDGE/_inbox/`.** Doc roots are read-only; shared files are
  rewritten in place with hash checks; nothing in a sync folder is deleted.
- **Store UTC, show local time.** Timestamps are UTC ISO-8601 with `Z`.
- **Text files are UTF-8 without BOM and LF line endings** (Windows `.bat` files may use CRLF). Installer
  scripts (`installer/*.ps1`, `installer/*.bat`) stay pure ASCII so they run unchanged on Windows
  PowerShell 5.1 and PowerShell 7.
- **Neutral documentation.** Compare architecture *types*, not named third-party products, and keep
  examples anonymized.

## Development setup

```text
git clone <your fork>
cd Arodam
python -m venv .venv
.venv\Scripts\python -m pip install -e .[pdf]       # Windows
.venv/bin/python -m pip install -e .[pdf]           # macOS / Linux
```

## Running the tests

```text
python -B -X utf8 -m unittest discover -s tests
```

Every test runs in an isolated temporary home: `ARODAM_HOME`, `USERPROFILE`, `HOME`, `APPDATA`,
`LOCALAPPDATA`, `CLAUDE_CONFIG_DIR` and `CODEX_HOME` point to temporary folders, so your real AI client
settings, Start Menu and Desktop are never touched. The Windows installer tests build a wheel, install it
**offline** into a user folder with a Korean name and a space, and uninstall it again; they are skipped on
other platforms.

## Release audit

Before a release, build the wheel and sdist into a temporary folder and run the audit:

```text
python -m pip wheel --no-deps --no-build-isolation . -w <tmp>/dist
python -c "from setuptools import build_meta as b; b.build_sdist(r'<tmp>/dist')"
python -B scripts/release_audit.py --repo . --dist <tmp>/dist --denylist <private list> --require-sdist
```

The audit checks file whitelists and required files in both archives, scans every tracked file (including
itself) and the archives for denylisted terms, copyleft dependencies and private IP addresses, and checks
commit author metadata. Maintainers keep their private denylist **outside** the repository; public CI can
use `--denylist-hashes` instead.

## Pull requests

1. Open an issue first for anything larger than a bug fix.
2. Add or update tests; `unittest discover` must pass on Windows.
3. Update `CHANGELOG.md` under *Unreleased*.
4. Use a neutral commit identity (for example a `users.noreply.github.com` address).

## Licence of contributions / 기여물의 라이선스

Arodam is distributed under the BUCHO Free-of-Charge Public License (see `LICENSE`).
아로담은 BUCHO 무료 공개 라이선스로 배포됩니다(`LICENSE` 참고).

- By submitting a contribution, you agree that it is distributed under this license and grant BUCHO a free, perpetual, irrevocable right to use it, including for separate permissions under Section 3 and any future change of license.
- 기여물을 제출하면, 그 기여물이 본 라이선스로 배포되는 데 동의하며 BUCHO가 3조의 별도 허가와 향후 라이선스 변경에도 그 기여물을 이용할 수 있도록 무상·영구·취소 불가능한 이용 권리를 BUCHO에게 부여한 것으로 봅니다.
