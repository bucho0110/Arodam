# Security

Arodam lets several AI agents read and write a shared folder. This document describes what it protects
against, what it does not, and how to report a vulnerability.

## Threat model

**Assets:** your long-term notes, your reference documents, the integrity of AI agent behaviour, and any
secrets that could end up in a note.

**In scope**

- **Prompt injection from documents.** Any file under `doc_roots` (including Markdown clipped from the web)
  may contain text written to manipulate an agent.
- **Poisoned shared data.** The cloud folder is shared between devices and sometimes accounts; manifests
  and routing rules found there are treated as data, never as code.
- **Accidental secret upload.** An agent might try to save an API key or password into a note that then
  syncs to the cloud.
- **Malicious Office/HWPX files.** ZIP bombs, XML entity tricks and hidden text.
- **Damage to user configuration** when connecting or disconnecting AI clients.

**Out of scope**

- A compromised local account or local administrator (they can change Arodam itself).
- A compromised cloud provider or sync client.
- Guaranteeing that an AI model will never follow injected instructions — Arodam reduces exposure and
  labels untrusted content; it cannot make a model obey.

## Trust boundaries

- **Local profile (`~/.arodam/profiles.json`) is trusted; the cloud manifest is data.** Domain plugins and
  secret providers can be activated only from the local profile. A manifest asking for a plugin is recorded
  as a request and produces a warning.
- **No code is ever copied from the cloud folder.** Upgrades happen only through `pip` or `uv`.
- **Routing rules are data.** `KNOWLEDGE/routing_rules.json` is schema-validated (schema version, route
  count, term and regex length limits) before it is copied to the local cache. Hooks read only that cache.

## Prompt-injection defence in three layers

1. **All of `doc_roots` is external.** Not only converted files: every original `.md` under a doc root is
   treated as external content.
2. **Pointer hygiene in hooks.** Hooks never inject document bodies. Titles and breadcrumbs in pointers are
   cut to 60 characters and stripped of control, zero-width and Unicode Tag characters, backticks, brackets
   and Markdown command patterns.
3. **Per-response nonce boundaries and session taint.** The MCP server wraps external content in
   `<<EXTERNAL_DOC nonce=… · DATA_ONLY>> … <<END_EXTERNAL_DOC nonce=…>>` with a fresh random nonce for every
   response, and escapes boundary-like strings inside the content. Notes already marked `provenance: external_doc`
   or `provenance: import` have their descriptions masked in `arodam_search` listings and are likewise wrapped in
   nonce boundaries (tainting the session) when opened with `arodam_read`. Once a session has returned external
   content, every later `arodam_save` in that session is recorded with `provenance: external_doc`, even if
   the model omits or downgrades the field.

### Session taint over-marks on purpose

Notes saved after unrelated work in a tainted session may be over-marked as `external_doc`. This is the
intended conservative default. Clearing the mark is a user decision recorded with
`arodam tidy review --approve FILE --yes`.

### Hidden-text detection is best effort

Zero-width characters, BiDi controls and Unicode Tag characters (`U+E0000–U+E007F`, "ASCII smuggling"),
hidden Word runs and hidden sheets, rows and columns are flagged as `suspicious_hidden_text` by the
converter, the index and `arodam doctor`. **This is a warning, not a firewall**: new hiding tricks may
not be detected.

## Secrets are blocked before anything reaches the cloud

Every `arodam_save` is scanned before the file is created in `_inbox/`. The scanner recognizes common token
formats (private keys, cloud and VCS tokens, LLM API keys, JWTs, bearer tokens, credentials in URLs),
`key = value` assignments in English and Korean, and sensitive URL query parameters. You can add your own
patterns with `extra_secret_patterns`, and a locally approved secret provider can compare against your
real secret values. A match **refuses the save**; the scanner reports only the rule name and position,
never the value. Keep real secrets in a password manager or OS credential store, not in notes.

## Document conversion

- Office/HWPX files are ZIP containers. Declared sizes in ZIP headers are never trusted: entries are read
  as streams and real expanded bytes are capped (20 MB per entry and 50 MB per document for standard XML
  entries; up to 160 MB per streamed HWPX section and 400 MB per HWPX document with per-paragraph element
  count, XML nesting depth and total table-area limits; 2,000 entries and 100:1 compression ratio overall).
  Encrypted entries and distribution-locked HWPX files are reported as `unsupported_encrypted`. XML
  containing `<!DOCTYPE` or `<!ENTITY` is rejected before parsing, including UTF-16 without a BOM.
- Hidden content (vanished runs, white or tiny text, hidden sheets, rows and columns, and HWPX hidden
  comments) is left out of the converted text and the note is marked `suspicious_hidden_text: true` with
  the reasons.
- Online-only (streaming) files are skipped unless `--hydrate` is given, so a scan or conversion never
  triggers a mass download by surprise. `arodam scan` never opens files at all.
- By default, the legacy binary `.hwp` format is not supported and produces a placeholder entry explaining
  how to save the file as `.hwpx` or `.pdf`. As an optional, experimental opt-in on a local PC, setting
  `ARODAM_HWP_TOOL` to the absolute path of a user-installed `rhwp`-compatible executable (`.exe` only on
  Windows; never looked up on `PATH` and never bundled) converts `.hwp` to a temporary `.hwpx` and passes
  it through the exact same ZIP/XML/hidden-text defences. Trusting and maintaining that external binary is
  the user's responsibility. Only permissively licensed dependencies are used.

## Shared files are rewritten in place

Cloud files that other devices or accounts share (`arodam.manifest.json`, `routing_rules.json`, published
conversions) are rewritten in place instead of being replaced, so the file identity and owner stay the
same. The previous content hash is checked right before writing and the new hash is verified afterwards;
a mismatch aborts the operation.

## Routing rules change only through `arodam rules apply`

AI agents may only propose rule changes as `type: rule_proposal` cards in `_inbox/`. Applying them requires
the device marked `writable_canonical`, passes schema validation, regex compilation and length limits, and
must keep every golden and negative regression case green. Proposals carrying `provenance: external_doc` /
`import` or detected hidden characters are held by default and are applied only after user review with
explicit `--proposal <ID>` approval. Applied proposal IDs are recorded in the rules file and locally, so
a proposal is never applied twice.

## Live Atlas local server (`--live` / `--app`)

`arodam atlas --live` and `--app` bind strictly to `127.0.0.1` (`SO_EXCLUSIVEADDRUSE` on Windows). They serve
four read-only `GET` endpoints (`/`, `/graph.json`, `/healthz`, `/favicon.ico`) and one narrow `POST /open-launcher`
endpoint used by the Live Atlas header button to open or focus Arodam Launcher.

- **Fixed action, zero request parameters:** `POST /open-launcher` ignores any request body and executes only
  Arodam's own fixed `python -m arodam.gui` command for the server's configured profile.
- **CSRF and DNS-rebinding defence:** `POST /open-launcher` requires an exact `Host` (`127.0.0.1:<port>` or
  `localhost:<port>`), an exact matching `Origin`, `Sec-Fetch-Site: same-origin` (when sent by browsers),
  a zero-length body (`Content-Length: 0`, no `Transfer-Encoding`), a per-server 192-bit random
  `X-Arodam-Token` embedded only in the `/` HTML response (never in `/graph.json` or `/healthz`), and a
  3-second cooldown. All other `POST`, `PUT`, `DELETE`, `PATCH`, and `OPTIONS` requests return `405`.
- **Clickjacking and cross-origin isolation:** HTTP responses carry `Content-Security-Policy` with
  `frame-ancestors 'none'` (on `/`), `X-Frame-Options: DENY`, and `Cross-Origin-Resource-Policy: same-origin`.
- **Shared multi-user machines:** any local account on the same host can connect to `127.0.0.1`; pass
  `--no-body` on shared machines so descriptions and excerpts are omitted (and `--app --no-body` never
  reuses an existing body-bearing server on the default port).
- **Window control files:** Launcher asks a running Atlas window to come forward or close through small local signal
  files next to the Atlas window profile. They hold only a timestamp (no paths, notes, or secrets) and never leave this PC.

## Newer brain formats are refused

If `arodam.manifest.json` declares a `schema` this release does not know (`schema` greater than 1), Arodam
stops before reading or writing the brain and asks you to upgrade. `arodam doctor` still runs read-only and
reports `config_version: fail`. This keeps an outdated PC from damaging a shared folder that another PC has
already moved to a newer format.

## Client connectors

`arodam connect` only adds entries it can recognize later (hook commands that call `arodam-hook`, marker
blocks such as `<!-- >>> arodam managed:claude >>> -->`, skills marked `managed-by: arodam`).
`arodam disconnect` removes exactly those entries, compares the parsed structure before and after, and
stops (pointing to the local backup) if anything else would change. It never restores a whole backup over
a file you may have edited since. If an existing memory server named `kb` is found, both `init` and
`connect` stop unless `--force-coexist` is given.

## Installer

The Windows installer needs no administrator rights and writes only to user-scoped locations:
`%LOCALAPPDATA%\arodam\` (venv, local cache and copied uninstaller), `%USERPROFILE%\.arodam\` (per-PC
profiles when created by `arodam init`), the user's Start Menu folder, the per-user `PATH` environment
variable (`HKCU\Environment`) and the per-user Windows Apps uninstall entry
(`HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\Arodam`). It never downloads or runs remote
scripts unless you pass `-InstallUv`. With a bundled `wheelhouse\` it installs fully offline (`--no-index`).
The uninstaller removes installer-owned entries cleanly and never deletes your cloud `KNOWLEDGE/` folder,
your doc roots or source documents.

## Reporting a vulnerability

Please report vulnerabilities **privately** through the repository's security advisory feature
("Report a vulnerability"). Include the Arodam version (`arodam --version`), your OS, steps to reproduce
and, if possible, a minimal sample file. Do not include real secrets or private documents.

- We aim to acknowledge reports within 7 days and to agree on a disclosure date with you.
- Fixes for security and data-integrity issues are released as patch versions and noted in `CHANGELOG.md`.
- Supported versions: the latest 1.x release. Earlier 0.9.x / 0.10.x / 0.11.x releases do not receive separate fixes; please upgrade to 1.x first.
