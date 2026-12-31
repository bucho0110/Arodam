# Changelog

All notable changes to Arodam (formerly Saegim) are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [1.0.0] — 2027-01-01 — First stable release

**Arodam (아로담) v1.0.0.** First stable public release. No DB schema,
`CONVERTER_VERSION`, or `INDEX_REV` changes since `0.11.0`.

### Changed

- **Repository URL capitalization:** updated project links in package metadata, README and issue templates to
  `https://github.com/bucho0110/Arodam` (the PyPI package name, Python module and CLI command remain `arodam`).
- **Release ZIP documentation completeness (`scripts/build_wheelhouse.py`):** bundled `SECURITY.md`,
  `CONTRIBUTING.md`, `CHANGELOG.md`, `docs/NOTE_FORMAT_SPEC.md`, `docs/benchmarks/cost-2026-12-30.json` and
  `docs/assets/` so relative links inside the extracted Windows ZIP resolve offline.

### Fixed

- **Launcher card wrap width at 150% DPI (`gui.py`):** tightened tip text wrap width (`600 -> 560 * scale`) so card
  helper text no longer clips beside the vertical scrollbar on 1080p screens at 150% scaling, and aligned the English
  reference-folder button label (`+ Add folder`) with the documentation.
- **Atlas timestamp locale (`atlas.js`):** formatted timestamps using the active Atlas UI language (`en-US` / `ko-KR`)
  instead of always inheriting the host OS locale.

## [0.11.0] — 2026-12-30 — Atlas in its own window, one window at a time

**Arodam Atlas (아로담 성도) v0.11.0.** No DB schema, `CONVERTER_VERSION`, or `INDEX_REV` changes.

### Added

- **Native Atlas window on Windows (`atlas_window.py`, `cli.py`):** when the optional `pywebview` package and the
  WebView2 runtime are available (`arodam[window]`), Atlas opens in its own Arodam window instead of an Edge/Chrome app
  window. Without them it keeps using the Edge/Chrome app window. Choose explicitly with
  `arodam atlas --live --app --window auto|native|browser` or the `ARODAM_ATLAS_WINDOW` environment variable.
- **One Atlas window per brain:** opening Atlas while it is already open brings the existing window to the front
  (restoring it if minimized) instead of adding a second one.

### Fixed

- **Launcher `[Stop Atlas]` left the window open (`gui.py`, `cli.py`):** stopping ended only the background server, so
  the already-drawn window stayed and the next open added another one. Atlas now closes its window and server together,
  and Launcher reports it as stopped only after the window is really gone.
- **Launcher did not recognize an Atlas opened from the Start Menu:** the button now follows the real state, including
  windows opened outside Launcher or before Launcher was restarted.
- Windows left behind without a server are closed before a new one opens.
- `uninstall.ps1` also stops the native window's WebView2 processes before removing `atlas_app`.

## [0.10.1] — 2026-12-30 — Folded-TOC search, clean uninstall & upgrade polish

**Arodam Atlas (아로담 성도) v0.10.1.** Closes five real-usage blind spots found right after `v0.10.0`
deployment (no DB schema, `CONVERTER_VERSION`, or `INDEX_REV` changes).

### Fixed

- **Atlas search inside auto-folded large TOCs (`atlas_assets/atlas.js`, `atlas.py`):** typing in the `#q` search box
  now reveals matching documents (and their parent TOC hub chain) even when large TOCs are folded, supports `Enter` /
  `Shift+Enter` cycling (`flyTo`) and `Escape` clear, and clarifies active-brain context when opening Launcher from
  an inactive brain view.
- **Clean Windows uninstallation (`installer/uninstall.ps1`):** removing Arodam without `-KeepConfig` now stops any
  isolated `--app` browser window holding `%LOCALAPPDATA%\arodam\atlas_app`, deletes `atlas_app`, `logs`, and
  transient lock/cache files (`launcher.lock`, `gui_prefs.json`, `connect_state.json`, `rules_cache*.json`), and
  cleanly removes the empty `%LOCALAPPDATA%\arodam` parent folder.
- **Seamless Windows upgrade & stale-connector detection (`installer/install.ps1`, `connect.py`, `doctor.py`):**
  - `install.ps1` now closes running `pythonw.exe` Launcher/Atlas windows before upgrading so old code does not stay
    resident in memory, and automatically refreshes previously connected AI clients (`connect_state.json`).
  - `connect.py` records `connected_version` in `connect_state.json`, and `arodam doctor` (`hooks_health`) warns when
    connected skills/hooks were installed by an older Arodam version.
- **Pending document-conversion warning in `arodam doctor` (`doctor.py`):** `converted_orphans` now checks
  `converter.pending_count(cfg)` read-only and warns when source documents need conversion or re-conversion after a
  `CONVERTER_VERSION` upgrade.
- **Launcher busy-close guard & release `START_HERE.txt` sync (`gui.py`, `scripts/build_wheelhouse.py`):** closing
  Launcher while a background CLI step (`convert` / `reindex`) is running asks for confirmation and terminates the
  active child subprocess cleanly instead of orphaning it; updated `START_HERE.txt` for cloud/local dual-mode,
  Microsoft Store Python guidance, Atlas↔Launcher buttons, and `--proposal` rule approval.

## [0.10.0] — 2026-12-30 — Atlas↔Launcher bridge, local/cloud dual-mode UX & pre-1.0 hardening

**Arodam Atlas (아로담 성도) v0.10.0.** Adds the Live Atlas `[Launcher]` bridge with single-instance focus
and independent window lifecycle, dual cloud/local UX and docs, and closes 18 security, conversion, connector,
and installer blind spots before 1.0.

> **Note (`CONVERTER_VERSION = "3"`):** the next `arodam convert` run automatically re-converts previously
> converted documents so shaded DOCX headers and XLSX formula/hidden-range notices take effect without `--force`.

### Added

- **Live Atlas ↔ Launcher bridge (`atlas.py`, `atlas_assets/atlas.js`, `atlas_assets/atlas.css`, `gui.py`, `SECURITY.md`):**
  - Added a `[런처 열기]` / `[Launcher]` header button in Live Atlas (hidden in static HTML) backed by a
    five-layer CSRF-defended `POST /open-launcher` endpoint (exact-port `Host`, exact `Origin`,
    `Sec-Fetch-Site: same-origin`, zero-length body, per-server 192-bit `X-Arodam-Token` embedded only in
    `/` HTML, 3-second cooldown, fixed zero-argument command) plus `frame-ancestors 'none'`, `X-Frame-Options: DENY`,
    and `Cross-Origin-Resource-Policy: same-origin`.
  - Added OS file-lock single-instance Launcher coordination (`LauncherInstanceLock` + `launcher.raise` focus
    restore, preserving maximized state and failing open if locking is unavailable) and detached Atlas lifecycle
    so closing Launcher leaves Atlas running independently.
- **Cloud + local dual-mode UX & docs (`gui.py`, `cli.py`, `README.ko.md`, `README.md`):**
  - Launcher status line now shows `[클라우드]` / `[로컬]` (`[Cloud]` / `[Local]`) automatically, and `init` prompts
    and docs present cloud multi-PC sync and standalone local folders side by side.
  - Added "What leaves your PC" transparency table (including `[ARODAM-ROUTE]` hook pointers), "First 5 minutes"
    Windows notes (SmartScreen, Microsoft Store Python, Claude Code 2.1.139+), and "Known limitations".

### Security & Fixed

- **Python `-P` CWD isolation (`connect.py`, `atlas.py`, `gui.py`, `installer/install.ps1`):** added `-P`
  (`safe_path`) to all `python -m` MCP, hook, GUI, and Start Menu invocations so files like `json.py` inside a
  user's open repository cannot shadow stdlib or Arodam modules.
- **Prompt-injection & secret hardening (`writer.py`, `secrets.py`, `server.py`, `rules.py`, `cli.py`):**
  - Rejected control characters (`\r`, `\n`, `< 32`, `127`) and YAML list delimiters in `tags`.
  - Removed stale `ProviderSet.values()` caching so secret providers re-evaluate on every save.
  - Masked descriptions of `external_doc`/`import` notes in `arodam_search`, wrapped them in nonce boundaries
    (tainting the session) on `arodam_read`, and surfaced hidden-content warnings in `arodam_manual` and `arodam_read`.
  - Held `external_doc`/`import`/hidden-character `rule_proposal` cards by default with change summaries and
    required explicit `arodam rules apply --proposal <ID>` approval; skipped retired (`_merged.log`) and
    conflict-copy cards; updated `arodam-organize` skill and docs accordingly.
- **Document conversion (`converter.py`, `CONVERTER_VERSION = "3"`):**
  - Preserved white text on non-white shaded DOCX cells/paragraphs/table headers while still blocking white or
    near-white (`FEFEFE`) fills and tables with `tblLook firstRow="0"`.
  - Rendered uncached XLSX formulas (e.g. `openpyxl` output without `<v>`) as `(계산값 없음: =...)` while skipping
    normal Excel empty-string formulas (`t="str"` + `<v/>`) so large sheets do not hit the 500-row cap, and added
    hidden row/column range notices (including zero height/width) without leaking hidden text or formulas.
- **Search, Atlas ETag & live reuse (`manual_search.py`, `manuals.py`, `store.py`, `atlas.py`, `cli.py`):**
  - Fixed `question_hits` joining `chunks_fts.chunk_id = chunks.chunk_id` instead of `rowid`, included
    `d.suspicious_hidden` in manual hits, added excluded `prior_ref` `include_prior=true` hints, deduplicated
    NFC/NFD siblings in `store.py`, tracked SQLite `-wal` files in `compute_graph_etag`, and matched `no_body` /
    `include_manuals` in `/healthz` and `probe_existing_live`.
- **Client connectors & Windows installer (`connect.py`, `hooks.py`, `installer/install.ps1`, `uninstall.ps1`, `uninstall.bat`, `scripts/release_audit.py`):**
  - Switched Claude Code hooks to official exec format (`command` with `/` + `args`) while auto-falling back to
    legacy single-line format when Claude Code `< 2.1.139` is detected plus stdin `hook_event_name` fallback.
  - Made `connect all` skip uninstalled clients, pre-validate UTF-8/JSON before mutating files, isolate per-client
    errors, and persist `hook_exe` in `connect_state.json`.
  - Hardened `install.ps1` to safely recreate broken Arodam-owned venvs (never touching non-Arodam `-InstallDir`
    venvs), detect Microsoft Store Python virtualization, improve `uninstall.ps1` broken-Python/partial-disconnect
    messages, add interactive pause guards to `uninstall.bat`, and cover `manual_search`/`secrets` in `release_audit.py`.

## [0.9.9] — 2026-12-30 — Section-sized reads & question-aware pointers

**Arodam Atlas (아로담 성도) v0.9.9.** Cuts what an AI spends on reading long manuals. No new tools or arguments and no
DB schema / `CONVERTER_VERSION` / `INDEX_REV` changes, so nothing needs re-indexing.

### Changed

- **Section-sized reads (`manuals.py`, `server.py`):** `arodam_read` with `line=` returned about 6,000 characters whatever the
  section length. It now stops where the section ends, or after about 2,400 characters (enough for any search hit) when the
  section does not end within 6,000, and says which one happened next to `continue with line=N`. Page marks (`## p.12`),
  "(continued)" titles and `#` lines inside code fences do not end a section, headings without text read on until there is
  some, and a read that starts inside a table includes its header row. Notes (`name=`) are read as before.
- **Question-aware hook pointers (`router.py`, `manual_search.py`):** `[ARODAM-ROUTE]` pointers are ranked with the words of the
  question instead of the rule keywords alone, and give the line of the closest section in each document. In a long request
  the sentence that triggered the rule counts first, so greetings and side notes do not change the result. Weak matches are
  left out.
- **Shorter repeat hints (`router.py`):** a rule already announced in a session only adds new pointers and suggested notes.
  Another section of the same document counts as new; the same section is still not repeated.
- **Measured cost replaces the 98.6% claim (`README*.md`, `docs/CASE_STUDY*.md`, `START_HERE.txt`):** the old figure left out tool
  overhead, compared against pasting the manual into every question and assumed four characters per token. The new table uses
  real sessions with all overhead included, shows where Arodam does not save, and ships raw token counts in `docs/benchmarks/`.
  With the changes above, ten questions about a 38,000-character manual went from $0.514 to $0.193 (pasting it: $0.410).
- **README introduction** now starts with what changes when you move between PCs or AI tools.

### Fixed

- **Release candidates (`config.py`):** a version such as `1.0.0rc2` is accepted when checking `min_reader_version`, so a
  release candidate can open existing brains.
- **English keywords at the end of a sentence (`router.py`):** "… in the inspection manual." now triggers the `manual` keyword;
  the full stop used to hide it.
- **Korean docs rendering:** ranges no longer turn into strikethrough and bold labels no longer show raw `**` on GitHub.
- **Wheelhouse checksums on Linux (`scripts/build_wheelhouse.py`):** `SHA256SUMS.txt` is now always written with LF
  line endings, so `sha256sum -c SHA256SUMS.txt` works on Ubuntu even when the bundle was built on Windows.

## [0.9.8] — 2026-12-25 — Offline drive resilience, Windows packaging & final 0.9.x stabilization

**Arodam Atlas (아로담 성도) v0.9.8.** Final 0.9.x stabilization release before 1.0 (zero new features,
zero DB schema / `CONVERTER_VERSION` / `INDEX_REV` changes).

### Fixed

- **Offline cloud-drive protection (`config.py`, `store.py`, `manuals.py`, `converter.py`, `doctor.py`, `server.py`, `cli.py`):**
  - Cached the validated manifest in local `cache_dir` (`manifest.cache.json`, written by `serve`/`reindex`/`convert`/`init`,
    never by read-only `doctor`) so an unmounted streaming drive (`G:` delay) preserves custom `tool_prefix`,
    scopes and `doc_roots` from startup and auto-recovers on the next `ensure_fresh` once mounted without
    restarting the MCP server.
  - Guarded `store.reindex` / `ensure_fresh`, `manuals.reindex` / `ensure_fresh`, `converter.convert_roots` /
    `prune_local_cache` and `doctor.check_converted_orphans` against missing roots and `os.walk` I/O errors so
    existing KB notes, cloud manual rows and local converted caches are preserved while online `@local/` roots
    continue updating normally (existing empty folders and `remove-root` still clear rows as expected).
  - Kept manual scans running on Python 3.11–3.13 when a drive drops mid-scan (`Path.is_symlink()` raises there but
    not on 3.14+), so affected rows are preserved instead of the whole reindex aborting.
  - Refused destructive `--full` manual rebuilds when any registered root is unavailable, skipped Atlas rewrites
    on unavailable runs, and prefixed MCP search/manual replies with an offline-cache warning until mounted.
- **Document indexing & error isolation (`_paths.py`, `converter.py`, `manuals.py`, `store.py`, `doctor.py`, `gui.py`, `cli.py`):**
  - Narrowed numeric `(1)` conflict-copy detection so directories (`is_dir=True`) ignore numeric `(N)` suffixes,
    regular files require the matching base sibling in the same folder, and `_inbox/` only flags numeric `(N)`
    copies of ULID cards (allowing user notes like `memo.md` + `memo (1).md` to coexist).
  - Sanitized converted Markdown before UTF-8 encoding (`errors="replace"`), cleaned up temp files on write
    failure, isolated per-document conversion/write exceptions so one bad file never aborts remaining documents,
    and allowed Arodam Launcher to proceed from `convert` (rc=1) to `reindex` while keeping rc=2 fatal and
    showing a warning status.
  - Reported counts of skipped unsupported document formats (`.pptx`, `.ppt`, `.doc`, `.xls`, `.xlsm`, `.odt`,
    `.ods`, `.odp`, ignoring `~$` temp files) in `convert` summaries.
- **Korean Windows `cp949` pipe safety (`cli.py`):**
  - Prevented silent output loss in `_safe_write()` / `_out()` on `UnicodeEncodeError` (falling back to
    stream-encoding `errors="replace"` for plain text and lossless `ensure_ascii=True` for JSON) and unified
    direct `sys.stderr.write` calls through `_err()`.
- **Launcher scrolling on compact/HiDPI screens (`gui.py`):**
  - Wrapped the launcher card stack in a scrollable `tk.Canvas` while anchoring the status bar and log drawer
    at the bottom, capping `fit()` `minsize` to the screen work area, and preserving full `outer` widget and
    Dark/Light theme synchronization.
- **Windows installer upgrade & bundled PDF support (`installer/install.ps1`, `scripts/build_wheelhouse.py`, `pyproject.toml`, `converter.py`, `NOTICE`):**
  - Inherited and self-healed `path_added`, `path_entry` and `profiles_existed_before` across upgrades in
    `arodam-install.json`, added fallback process-stop retry only when `pip install` fails, warned on
    `InstallLocation` changes, and added upgrade restart/`arodam connect all` guidance.
  - Updated optional `[pdf]` requirement to `pypdf>=7.0`, updated `build_wheelhouse.py` to clean stale
    `pypdf-*.whl` files and default to `pypdf==7.4.2 --no-deps`, auto-enabled bundled `pypdf` in `install.ps1`
    unless `-NoPdf` is passed (rejecting `-WithPdf` + `-NoPdf` together), and updated missing-`pypdf` hints to
    suggest `"<python.exe>" -m pip install "pypdf>=7.0,<8"`.

### Changed

- **CI & documentation (`.github/workflows/ci.yml`, `docs/NOTE_FORMAT_SPEC.md`, `README.md`, `README.ko.md`, `SECURITY.md`):**
  - Expanded CI matrix to Python `3.11`, `3.13`, `3.15` on Windows and Ubuntu with `pypdf==7.4.2` installed,
    added `v*` tag triggers, upgraded to `actions/checkout@v5` and `actions/setup-python@v6`, and enforced
    non-empty `ARODAM_DENYLIST_HASHES` on public repository pushes.
  - Added `KNOWLEDGE/_inbox/` (§5) to the v1.0 freeze table, converted remaining relative README links to
    absolute GitHub URLs, clarified installer write locations in `SECURITY.md`, and refreshed the Launcher
    screenshot.

## [0.9.7] — 2026-12-25 — Document conversion fidelity, XML/memory hardening & index downgrade guard

**Arodam Atlas (아로담 성도) v0.9.7.** Final soak release before 1.0 fixing silent text truncation in
converted HWPX/DOCX/PDF manuals and hardening conversion and index safety while keeping zero core dependencies.

### Fixed

- **Silent truncation in HWPX / DOCX / PDF conversion (`converter.py`, `CONVERTER_VERSION = "2"`):**
  - Raised Word/HWPX table cell limit from 300 to 20,000 characters and table grid limits to 200 columns /
    20,000 rows, reporting exact cut or omitted cell counts (`truncated: true`) instead of silently dropping text.
  - Raised PDF limits from 300 pages / 30 s to 2,000 pages / 300 s, and surfaced a `[일부 누락]` / `[truncated]`
    badge in `arodam_manual` search results whenever a converted hit has `truncated: true`.
  - Restored HWPX automatic paragraph/outline numbering (`1.1`, `가.`, `(1)`, `•`), table captions (`TOP`/`BOTTOM`),
    equations (`` `수식: …` ``), superscripts/subscripts (`<sup>`/`<sub>` in HWPX and DOCX), footnotes (`[^1]`),
    header/footer separation, merged-cell markers (`↑`/`←`), space-aligned tables, nested table extraction
    (including lossless flattening inside footnotes/headers), single-cell text-box blockquotes, text-box/picture
    caption line breaks, and unextracted picture/decoration notices.
  - Preserved searchability for units and formulas across `<sup>`/`<sub>` tags (`m3/s`, `km2`, `CO2`, `m3`,
    as well as queries pasted with tags such as `m<sup>3</sup>/s`) by stripping `<sup>`/`<sub>` tags in FTS5
    indexing and short-term matching (`INDEX_REV = "5"`, so a normal `arodam reindex` refreshes existing
    indexes automatically) while keeping `<sup>`/`<sub>` intact in stored text and snippets (`10<sup>14</sup>`).
  - Excluded HWPX `hiddenComment` blocks as hidden content with `suspicious_hidden_text: true` flagging,
    consistent with Word `w:vanish` and Excel hidden sheets/rows/columns.
- **XML & memory DoS hardening (`converter.py`):**
  - Blocked `<!DOCTYPE` / `<!ENTITY` declarations in BOM-less UTF-16 XML in both `safe_xml` and streamed HWPX
    parsing (`iter_xml_children`).
  - Added XML nesting depth (`MAX_XML_DEPTH = 256`), per-paragraph live element (`MAX_HWPX_PARA_ELEMS = 500,000`),
    and document table-area / output-cell (`MAX_TABLE_AREA = 1,000,000`) caps while allowing streamed HWPX
    sections up to 160 MB (400 MB per document).
  - Caught `RecursionError` and `MemoryError` per file in `convert_file()` so one malformed file never aborts
    `convert_roots()`.
- **Stale MCP server index-downgrade protection (`manuals.py`, `server.py`, `cli.py`, `doctor.py`):**
  - Refuses to overwrite a manual index built by a newer `INDEX_REV` / `classify_version` during automatic or
    MCP-triggered reindexing (`skipped_newer_index: true`) and instructs the user to restart their AI app
    instead of suggesting a destructive reindex. Explicit rollback remains available via CLI `arodam reindex --full`.
  - *(Upgrade note: restart any already-running AI apps after upgrading to 0.9.7 so MCP servers load the new
    index revision and downgrade guard.)*
- **Oversized (>4 MiB) file index cleanup & cache version checks (`manuals.py`, `converter.py`):**
  - Evicts stale index rows when a file grows past `MAX_FILE_BYTES` (4 MiB) instead of looping `ensure_fresh`,
    and reports oversized converted Markdown files in `convert_roots()` summary.
  - Fixed `pending_count()` and versioned `--publish` copies (`publish_write`) to respect `CONVERTER_VERSION`.

### Added

- **Optional legacy `.hwp` conversion hook (`ARODAM_HWP_TOOL`, default OFF):** when explicitly configured to
  the absolute path of a user-installed `rhwp`-compatible executable (`.exe` only on Windows to prevent batch
  command injection; never searched on `PATH`), converts `.hwp` to a temporary `.hwpx` and runs the full
  defence pipeline. Toggling the tool on auto-retries prior stubs, while turning it off preserves existing
  valid conversions instead of overwriting them with stubs.

## [0.9.6] — 2026-12-24 — Final soak release before 1.0

**Arodam Atlas (아로담 성도) v0.9.6.** Same code and contracts as the planned 1.0.0, released first for a
few days of real-world use.

### Added

- **Future manifest guard (`config.py`):** a brain whose `arodam.manifest.json` declares `schema` above 1 is
  refused for both reading and writing with an upgrade message (`ConfigVersionError`). `arodam init` checks
  this before creating any folder or profile, manifest edits re-check it right before writing, and
  `arodam doctor` reports `config_version: fail` instead of stopping. Behaviour for `schema: 1`,
  `min_reader_version` and `min_writer_version` is unchanged.
- **v1.0 freeze scope (`docs/NOTE_FORMAT_SPEC.md` §7):** the note, manifest, MCP tool, `DomainPlugin` and CLI
  contracts that stay backward compatible throughout 1.x.

### Changed

- **Installer window stays open:** double-clicking `install.bat` now waits for a key after success, failure or
  a missing PowerShell, so the message can be read. `-DryRun`, `-NoPause`, `ARODAM_NO_PAUSE=1` and redirected
  input never wait. `install.ps1` gains matching `-PauseOnExit` and `-NoPause` switches.
- **Project links** in the package metadata, README and issue templates point to `https://github.com/bucho0110/arodam`,
  and README screenshots/docs use absolute URLs so they also render cleanly on PyPI.
- **Clearer tidy naming (`아로담 정돈` / `Arodam Tidy`):** replaced the internal "sleep tidy" label across the
  launcher, READMEs and starter kit with **아로담 정돈 (Arodam Tidy)** plus a one-line explanation of inbox-to-canonical
  consolidation in the launcher UI (`"수면 정리"` kept as a legacy skill trigger alias).
- **Batch unblock hint fix (`install.bat`, `uninstall.bat`):** fixed quoted `^|` printing in the `Unblock-File` hint.
- **Supported versions (`SECURITY.md`):** latest 0.9.x until 1.0 is published, then the latest 1.x.

## [0.9.5] — 2026-12-24 — CI audit gate, community templates & clean demo visuals

**Arodam Atlas (아로담 성도) v0.9.5.**

### Added

- **GitHub Actions CI (`.github/workflows/ci.yml`):** cross-platform `windows-latest` and `ubuntu-latest`
  matrix (Python 3.11 & 3.13) running the full test suite, wheel + sdist build,
  `scripts/release_audit.py --require-sdist` (with optional `ARODAM_DENYLIST_HASHES` secret support), and
  an offline wheel install smoke check.
- **Community templates:** bilingual EN/KO bug report and feature request forms
  (`.github/ISSUE_TEMPLATE/`) with explicit private-data redaction warnings, plus a PR checklist
  (`.github/pull_request_template.md`).
- **Clean synthetic demo visuals (`docs/assets/`):** 3D Dark, 2D Light, Korean UI, animated 3D/2D tour GIF,
  and Arodam Launcher screenshots generated from a 100% synthetic workspace and embedded in `README.md` and
  `README.ko.md`.

### Changed

- **Audit binary detection (`scripts/release_audit.py`):** recognizes `.gif` (`GIF87a` / `GIF89a`) assets as
  binary alongside `.ico` and `.png`.
- **Documentation latency accuracy:** clarifies typical 1–5 ms local FTS5 lookups vs. about 20–200 ms on large
  multi-hundred-document Korean archives with compound/partial matching.

## [0.9.4] — 2026-12-24 — Search precision, version-role classification & index safety

**Arodam Atlas (아로담 성도) v0.9.4.**

### Added

- **Version-aware converted document indexing (`INDEX_REV = 4`):** converted documents (`@converted/`) are
  now classified using their original `source_rel` frontmatter instead of flattened cache filenames, keeping
  prior editions out of current-edition search hits unless comparison mode (`include_prior=True`) is requested.
  Stub conversion files (`unsupported`, `rejected`, `scan_only`, `too_large`) are excluded from search chunks.
- **Line-window document reading (`arodam_read` / `read_window(line=...)`):** hooks and manual hits now pass
  exact `line=` coordinates and quote `doc_path="..."` safely so filenames with parentheses or spaces open
  without path corruption or directive escaping.
- **Doctor check #10 (`manual_index_rev`):** read-only detection of outdated manual indexes and silent
  overwrites by older Arodam releases (`index_rev_at` vs. `last_indexed_at`).
- **Atomic full rebuild (`BEGIN IMMEDIATE`):** full reindex transactions keep existing readers serving the
  previous index until commit and roll back cleanly on unexpected interruption.

### Changed

- **Memory search (`store.py`):** document-level IDF-weighted partial matching (`match="all"` / `"partial"`),
  automatic inclusion of `shared_scopes` (`common`), default hiding of `stale` / `handoff` / `rule_proposal`
  notes unless explicitly requested, and improved Korean particle/compound normalization with noun guards.
- **Table chunking (`manuals.py`):** repeats Markdown table headers across split chunks and keeps trailing
  table footnotes (`주)`) attached to their table without leaking into the next section.
- **Routing rules (`router.py`, `rules.py`):** preserves weighted keyword dicts on `add_keywords` /
  `remove_keywords`, rejects non-finite (`NaN`/`Infinity`) weights, filters inactive `seed_memories`, and
  tightens space-tolerant Korean keyword matching to exact particle/verb tails to prevent false triggers on
  unrelated phrases.
- **Reindex lock exit code & semantic wheel selection:** `arodam reindex` now returns non-zero (`3`) when
  skipped due to an active lock; `installer/install.ps1` sorts bundled wheels by PEP 440 semantic version
  rather than lexicographical filename order.

## [0.9.3] — 2026-12-16 — Arodam rebrand, one official logo & canonical tidy toggle

**Arodam Atlas (아로담 성도) v0.9.3.** Repository: `bucho0110/arodam-atlas` (renamed from
`bucho0110/saegim-atlas`). Slogan: *"내 AI의 기억을, 내 클라우드에 아로새기다"* —
*"Engrave your AI memory into your own cloud."*

### Changed

- **Product renamed from Saegim (새김) to Arodam (아로담).** Package `arodam`, console scripts `arodam` /
  `arodam-gui` / `arodam-hook`, titles **아로담 성도 (Arodam Atlas)**, **Arodam Launcher** and **Arodam Doctor**.
  Internal identifiers follow: default MCP server `arodam` with tools `arodam_search`, `arodam_read`,
  `arodam_manual`, `arodam_save`, `arodam_reindex`, `arodam_inbox`; hook tag `[ARODAM-ROUTE]`; `ARODAM_HOME`;
  local settings `~/.arodam`; local app data `%LOCALAPPDATA%\arodam`; Start Menu folder `Arodam`; Windows
  Settings > Apps entry `Arodam Atlas` (`HKCU\...\Uninstall\Arodam`); starter skills `arodam-tidy` /
  `arodam-organize`; Atlas view preferences key `arodam_atlas_prefs_v1`; license identifier
  `LicenseRef-BUCHO-Free-Public-Arodam-1.0`; release ZIP `Arodam-Atlas-v0.9.3-win.zip`.
- **One official logo everywhere.** The Atlas header mark and favicon no longer use the simplified inline
  SVG star; they embed the official gold Lodestar PNGs (`arodam_64.png` header, `arodam_32.png` favicon) as
  `data:image/png` URIs (CSP `img-src data:` unchanged), and `--live` keeps serving `/favicon.ico`
  (`arodam.ico`). The launcher keeps its emerald star variant (`arodam_launcher.*`).

### Compatibility

- A brain that still has only the former `saegim.manifest.json` is read as a fallback (same v1 format), and
  `arodam init` reuses it instead of creating a second manifest. New brains get `arodam.manifest.json`.
  See `docs/NOTE_FORMAT_SPEC.md` §4. Other former names (MCP server/tool names, local folders, environment
  variables) are not migrated automatically: run `arodam connect all` once after upgrading.

### Added

- **Launcher ① Knowledge card — device role & canonical tidy toggle:** shows whether this PC is the
  *Primary PC* (canonical tidy enabled) or a *Secondary PC* (capture & search only), and adds an
  **Allow canonical tidy on this PC** checkbox. Turning it on asks for confirmation first (one PC at a time is
  recommended to avoid cloud sync conflicts); turning it off applies immediately. Changes are written atomically
  to the local `profiles.json` (`writable_canonical`), keeping all other keys and profiles.
- READMEs and `START_HERE.txt` explain the two-tier write model: `_inbox/` capture from every PC vs.
  `01_memory/` canonical tidy on one PC.
- `docs/CASE_STUDY*.md`: measured 98.6% token saving on a neutral 24-chapter demo manual (39,408 → 567 chars),
  4.41 ms local FTS5 search, 158.8 ms median hook cold start, and a short script to reproduce the comparison.

## [0.9.2] — 2026-12-16 — GUI launcher, 3D/2D Atlas, 4 AI clients & BUCHO license

**Saegim Atlas (새김 성도) v0.9.2.** Repository: `bucho0110/saegim-atlas`.

### Added

- **Claude Desktop support (`saegim connect|disconnect claude-desktop`):** auto-detects the desktop chat app
  (including current Windows `%LOCALAPPDATA%\Claude-Data\claude_*` installs and legacy Microsoft Store MSIX
  paths) and adds or removes only the Saegim entry in `claude_desktop_config.json` `mcpServers`, keeping
  every other key and server; `connect all` skips it when the app is not installed.
- **Thin-shell Tkinter GUI launcher (`saegim gui` / `saegim-gui`):** zero duplicated business logic; flat-card
  dark/light UI (dark by default, remembered in local `gui_prefs.json`, Windows dark title bar, DPI-scaled
  layout & header icon, collapsible log drawer) driving the 4 core actions in background threads (brain init
  with cloud detection, doc-root `+`/`-`, 2×2 AI client detection & connect/disconnect with Claude Code vs.
  Claude Desktop hint & doctor, convert+reindex with live `i/N` progress bar & live Atlas). Includes Korean/English
  toggle, automatic CLI fallback when `tkinter`/display is unavailable, and a Start Menu *Saegim Launcher* shortcut.
- **Interactive onboarding wizard (`saegim quickstart`) & orphan cache pruning (`saegim convert --prune-local`):**
  terminal wizard for Windows/macOS/Linux plus safe PC-local cache pruning and `--progress` output.
- **Per-PC external read-only doc roots (`local_doc_roots` in `profiles.json`):** register folders outside
  your cloud brain (such as a team GitHub local clone) as strictly read-only `@local/<alias>` roots without
  putting absolute paths in the cloud manifest or writing any files into the external repository.
- **Saegim Atlas (3D galaxy ↔ 2D flat TOC tree):**
  - Central read-only **Lodestar** (길잡이별, `constitution_files` / `local_constitution_files`) with radial
    links to `canonical_ref` memories and routing triggers.
  - Smooth morph between default **3D constellation galaxy** and **2D flat TOC tree** (`3` key), `0.12x–16x`
    zoom, uniform Dark/Light starry sky, and isolated app-window viewer (`--live --app`) with crisp taskbar icon.
  - Persistent view preferences in `localStorage` (`saegim_atlas_prefs_v1`) with a **Reset defaults** button.
  - **Two-section source legend** (Saegim Brain / Attached Local Folders) with constellation labels, filter
    chips (click toggle / double-click isolate), and `[Source folder] relative path` top badges.
  - **Routing trigger** nodes & edges from `routing_rules.json` (`primary_paths` / `seed_memories`).
  - **Multi-brain read-only dropdown** in `--live` mode enforcing `--no-body` isolation for inactive brains.
- **Release packager (`scripts/build_wheelhouse.py --zip`) & non-developer Windows uninstaller:** assembles a
  self-contained offline Windows ZIP (`Saegim-Atlas-v0.9.2-win.zip`) with `install.bat`, `uninstall.bat`, `wheelhouse/`,
  `docs/CASE_STUDY*.md`, and `START_HERE.txt` (team GitHub separation, token-saving workflow, and a 3-line
  macOS/Linux install guide). `install.ps1` also keeps a local uninstaller copy in `%LOCALAPPDATA%\saegim\` and
  registers a per-user **Windows Settings > Apps** (`HKCU`, no admin) uninstall entry; `uninstall.ps1` stops
  running Saegim processes inside the install folder, guides on locked files, and removes empty install folders
  while never touching `KNOWLEDGE/` or doc roots.
- **Per-client AI setup & verification guide:** expanded `docs/CASE_STUDY.ko.md` / `docs/CASE_STUDY.md` with
  side-by-side guidance for Claude Code, Claude Desktop, Antigravity and Codex, plus token/quota savings
  highlights across `README.ko.md`, `README.md` and `START_HERE.txt`.

### Changed

- **License:** Saegim is now distributed under the **BUCHO Free-of-Charge Public License (Saegim)** with an
  *Additional Permission for Saegim* (Korean text prevails; SPDX `LicenseRef-BUCHO-Free-Public-Saegim-1.0`).
  `NOTICE` is bilingual (Korean/English), credits `Copyright © 2026 BUCHO (부초)` and accurately notes `pypdf`
  packaging (not in the PyPI wheel; bundled only in offline `-WithPdf` wheelhouses). `CONTRIBUTING.md` adds
  a contributor grant.
- **Display name:** the central read-only rules node is now **Lodestar** (길잡이별) instead of
  "constitution core". Config keys `constitution_files` / `local_constitution_files` and graph JSON values
  (`kind`/`type`/`source_root` = `constitution`) are unchanged.
- **Icons:** optical-size Lodestar mark for 16–40 px, full constellation from 48 px, gold for brand/Atlas
  and emerald for Launcher; Saegim Atlas uses an inline SVG header icon and SVG + PNG favicons.
- **AI client connectors:** Antigravity `hooks.json` now uses the official named hook group (`"saegim"` with
  `"type": "command"`, migrating legacy `"hooks"` entries cleanly) and returns `injectSteps` on `SessionStart`;
  all four MCP server entries include `PYTHONUTF8=1`; `ClientEnv` detects Antigravity/Codex desktop installs
  and discovers user-installed `claude`/`codex` CLIs (`~/.local/bin`, `%APPDATA%\npm`) even when launched
  from the Windows Start Menu without a shell `PATH`.

### Fixed

- **Saegim Atlas:** several `local_constitution_files` with the same file name (for example three
  `AGENTS.md`) collapsed into one node, leaving the others without links. Each now gets a unique relative
  label, bare file-name references link to the first (primary) Lodestar, and `;`-separated `canonical_ref`
  values link to every listed file.
- **Client detection:** `ClientEnv.which()` no longer falls back to the host process `PATH` when an explicit
  empty `PATH` is provided.

## [0.9.1] — 2026-12-15 — real-time indexing, 360° Atlas & bilingual core

**Saegim v0.9.1.**

### Added

- **Real-time incremental indexing (`ensure_fresh`):** long-running MCP server sessions automatically
  detect new/changed notes, `_merged.log` updates and `doc_roots` changes via lightweight TTL stat checks;
  `saegim_save` indexes the new card immediately and schedules a non-blocking static Atlas rebuild.
- **Retired `_inbox` exclusion & `include_inbox` filter:** notes recorded as `merged`, `dup`, `rejected`,
  or `expired` in `KNOWLEDGE/_merged.log` are automatically excluded from search and Saegim Atlas.
- **Stage 1 immediate `init` index & resumable 25-doc batch commits:** `saegim init` indexes `KNOWLEDGE`
  and writes the initial Atlas immediately; bulk manual indexing commits every 25 documents for safe resume.
- **K1 Derived Handoff complete:** `SessionStart` now surfaces both explicit `handoff` cards and counts
  of regular new `_inbox` memories arrived from other devices.
- **Korean search & bilingual I18N (`src/saegim/i18n.py`):** trailing Korean particle stripping, 2-char
  Hangul pointer lookup in `router.py`, manifest `lang` (`ko`/`en`/`auto`) switching across MCP tool
  descriptions, server responses, hooks and `doctor`, plus bilingual triggers in `saegim-organize`/`saegim-tidy`.
- **Saegim Atlas 360° trackball & visuals:** replaced clamped Euler pitch with quaternion trackball 360°
  rotation, right-click/Shift pan, touch pinch zoom, background starfield & halos, safe DOM-API Markdown
  rendering (zero `innerHTML`, CSP intact), clickable connected-neighbor chips, and `--live` ETag `304`
  with Windows `SO_EXCLUSIVEADDRUSE`.
- **Offline wheelhouse builder & installer `PATH` management:** `scripts/build_wheelhouse.py` assembles
  offline `wheelhouse/` with `SHA256SUMS.txt` and permissive-license verification; `install.ps1` safely adds venv `Scripts` to
  User `PATH` and `uninstall.ps1` removes only its own entry.
- **`doctor` registered hook-path check & `hook.log` tail trim:** detects broken `connect_state.json`
  hook binaries and trims `hook.log` by preserving the recent half instead of clearing to empty.

## [0.9.0] — 2026-12-14 — first public release

**Saegim v0.9.0.** First public release: one long-term memory, document index and 3D atlas shared by
Claude Code, Antigravity CLI and Codex CLI, backed only by your own cloud folder.

### Added

- **Windows installer** (`installer/install.bat`, `install.ps1`, `uninstall.ps1`) for non-developers:
  no admin rights, Windows PowerShell 5.1 and PowerShell 7, offline install from a bundled `wheelhouse\`
  (`--no-index`), then `uv` if present, then Python 3.11+ venv + pip (honours `HTTPS_PROXY`). uv is only
  downloaded with the explicit `-InstallUv` option. Start Menu shortcuts *Saegim Atlas* and
  *Saegim Doctor* only — the Desktop is never touched. Mark-of-the-Web and Group Policy guidance included.
- **Uninstaller** that runs `saegim disconnect all`, removes shortcuts, the venv and the rebuildable local
  cache, and never deletes the cloud `KNOWLEDGE/` folder, doc roots or source documents (`-KeepConfig`, `-DryRun`).
- **Bilingual documentation:** `README.md` / `README.ko.md` with an architecture-type comparison,
  `docs/CASE_STUDY.md` / `docs/CASE_STUDY.ko.md`, `docs/NOTE_FORMAT_SPEC.md`, `CONTRIBUTING.md`, and an
  expanded `SECURITY.md` (threat model, three-layer prompt-injection defence, secret blocking, reporting).
- Offline installer end-to-end tests and documentation checks in `tests/test_installer_and_docs.py`.

### Changed

- Antigravity skills are installed to `~/.gemini/config/skills/`, next to the other Antigravity settings.
- Release audit whitelists and required files now cover the new documents and installer scripts.
- Package classifiers updated for the first public release.

### Included from the 0.9.0 alphas

- **alpha.2** — onboarding (`init`, `add-root`, `list-roots`, `remove-root`), local-first converter for
  `.docx`, `.hwpx`, `.xlsx` and optional `.pdf` with ZIP/XML hardening and hidden-text detection,
  non-hydrating budgeted `scan`, `rules apply` with regression tests and in-place rewrites, and
  `connect` / `disconnect` for Claude Code, Antigravity CLI and Codex CLI with precise rollback.
- **alpha.1** — zero-dependency core package: append-only inbox writer, local SQLite FTS5 index, MCP stdio
  server with nonce-wrapped external content and session taint, data-only routing-rule cache for hooks,
  Saegim Atlas (dark default, `[한/EN]`), `doctor`, `tidy`, and the release audit engine.

