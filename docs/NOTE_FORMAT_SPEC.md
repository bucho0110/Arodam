# Arodam note & manifest format — v1

[Back to README](../README.md)

This document specifies the on-disk formats that Arodam v0.9.x and 1.x read and write. Everything is plain
UTF-8 text (no BOM) so that any editor, any sync client and any future tool can work with it. Version 1
of these formats is frozen for the whole 1.x series; only **additive** changes are made (see §7).

## 1. Brain layout

```text
<brain root>/                    <- any folder inside your cloud drive
  arodam.manifest.json           <- §4
  KNOWLEDGE/                     <- knowledge_rel (default "KNOWLEDGE")
    README.md                    <- the only placeholder file; never indexed
    00_INDEX.md
    routing_rules.json           <- data-only routing rules (schema_version 2)
    01_memory/                   <- canonical notes (changed only through tidy)
    02_templates/
    _inbox/                      <- append-only cards written by agents (§5)
  <doc roots>/                   <- read-only reference folders (§6)
```

## 2. Note frontmatter v1

A note is a Markdown file that starts with a YAML-style frontmatter block between `---` lines. Values are
scalars, double-quoted strings or inline lists (`[a, b]`). The parser is intentionally small: no nested
mappings, anchors or multi-line scalars.

```markdown
---
name: pump-sizing-checklist
description: "Checklist used before sizing a pump station"
scope: work
type: procedure
status: active
tags: [pump, checklist]
provenance: user
updated: 2026-12-01
created_at: 2026-11-20T08:15:00Z
source_device: pc-a
source_agent: claude
---

Body in Markdown. Links: [[design-criteria]], [[manuals/pumps/selection|pump selection]].
```

### 2.1 Fields

| Logical field | Key | Required | Meaning |
|---|---|---|---|
| `id` | `name` | yes | Stable identifier. For inbox cards it equals the file stem; wikilinks may target it. |
| — | `description` | yes | One-line summary (max 200 characters for saved cards). |
| `scope` | `scope` | yes | One of the scope IDs declared in the manifest (`work`, `personal`, `common`, …). |
| `type` | `type` | yes | `feedback`, `case`, `procedure`, `reference`, `template`, `handoff`, `rule_proposal`. |
| `tags` | `tags` | yes | Inline list, at most 12 tags. |
| `updated` | `updated` | yes | Last meaningful change, `YYYY-MM-DD`. |
| `status` | `status` | no | `active` (default), `done`, `stale`. |
| `created` | `created_at` | no | Creation time, UTC ISO-8601 with `Z`. Display converts to the local time zone. |
| `source` | `source_device`, `source_agent` | no | Device name (`^[A-Za-z0-9가-힣.-]{1,32}$`, NFC, no underscore) and agent slug. Converted documents use `source_rel` and `source_sha256`. |
| `provenance` | `provenance` | no | `agent`, `user`, `external_doc` or `import`. Sessions that read external documents force `external_doc` (see SECURITY.md). |
| `suspicious_hidden_text` | `suspicious_hidden_text` | no | `true` when hidden text, zero-width, BiDi control or Unicode Tag characters were found; `hidden_reasons` lists why. |
| — | `canonical_ref` | no | For inbox cards: the canonical note the card wants to update. |
| — | `body_sha256` | no | Written by the inbox writer to detect duplicate saves. |

**Unknown fields are passed through.** Readers must keep and ignore keys they do not understand; tools
must never drop them when rewriting a note. This is how later versions add fields without a migration.

### 2.2 `[[wikilink]]` links

`[[target]]`, `[[target|label]]` and `[[target#heading]]` are recognized outside code fences. Resolution
follows the shortest-path rule used by common Markdown note apps:

1. The target is NFC-normalized, `\` becomes `/`, comparison is case-insensitive and a trailing `.md` is ignored.
2. If the target contains `/`, it matches the note whose relative path **ends with** that path.
3. Otherwise it matches a note whose **file name** (without `.md`) or `name` field equals the target.
4. If several notes match, the one with the **fewest folder levels** wins, then the alphabetically first path.

Unresolved links are kept as text; they simply produce no edge in Arodam Atlas.

## 3. Routing rules (`KNOWLEDGE/routing_rules.json`)

Data only, `schema_version: 2`. Each route has an `id`, a `title`, keyword lists and optional regex
patterns; the file also carries stop words, `regression_cases` (golden and negative prompts) and
`applied_proposals`. Hooks read only a validated local copy. Agents never edit this file: they write a
`type: rule_proposal` card and the user runs `arodam rules apply` (proposals carrying
`provenance: external_doc` / `import` or hidden characters are held until explicitly approved with
`--proposal <ID>`).

## 4. `arodam.manifest.json` v1

> **Legacy name (read compatibility).** Brains created before v0.9.3 may still hold a
> `saegim.manifest.json` (the product's former name). When `arodam.manifest.json` is absent, Arodam reads
> that file as a fallback with the same v1 format, and `arodam init` reuses it instead of creating a second
> manifest. New brains always get `arodam.manifest.json`; renaming the legacy file is optional.

```json
{
  "schema": 1,
  "app": "arodam",
  "name": "my-brain",
  "min_reader_version": "0.0.0",
  "min_writer_version": "0.0.0",
  "server_name": "arodam",
  "tool_prefix": "arodam_",
  "knowledge_rel": "KNOWLEDGE",
  "doc_roots": ["Docs"],
  "index_globs": [],
  "skip_dirs": [".git", ".trash", "node_modules", "__pycache__", ".venv"],
  "scopes": [
    {"id": "work", "label": "work", "color": "#38bdf8", "shared": false},
    {"id": "common", "label": "common", "color": "#34d399", "shared": true}
  ],
  "lang": "auto"
}
```

| Key | Meaning |
|---|---|
| `schema` | Manifest schema, integer ≥ 1 (currently 1). A value above the supported maximum is refused for reading and writing (§7). |
| `min_reader_version` | Arodam versions below this refuse to open the brain. |
| `min_writer_version` | Arodam versions below this open the brain **read-only**. Tools never raise this value on their own. |
| `server_name`, `tool_prefix` | MCP server name and tool name prefix used by `arodam connect`. |
| `knowledge_rel` | Relative path of the knowledge folder. |
| `doc_roots` | Relative paths of read-only reference folders inside the brain root. |
| `constitution_files` | Optional relative paths/globs of always-on AI rules (`AGENTS.md`, `RULES/*.md`) visualized read-only at the center of Arodam Atlas as **Lodestars** (길잡이별). |
| `index_globs`, `skip_dirs` | Extra files to index; folder names to skip everywhere. |
| `scopes` | Allowed scope IDs with display label, colour and whether the scope is shared. |
| `lang` | `auto`, `ko` or `en` for generated text and the atlas default. |
| `extra_secret_patterns` | Additional regexes for the secret scanner (data only). |
| `domain_plugin`, `secret_providers` | Recorded as *requests* only. Activation happens exclusively in the local profile. |

All paths are relative to the brain root; absolute paths are rejected, also inside unknown keys.
Unknown keys are passed through unchanged. Shared files like this one are rewritten **in place**
(same file identity), with a hash check before and after.

## 5. `_inbox/` contract (immutable cards)

- File name: `<ULID>_<device>_<agent>_<topic>.md` — ULID first, so name order is time order.
  `device` follows the device-name rule above, `agent` is `[0-9a-z-]{1,16}`, `topic` is `[0-9a-z가-힣-]{1,40}`.
- Created with exclusive create (`open(path, "xb")`), written once, flushed and synced. A card is **never
  edited, renamed or deleted** by an agent. Duplicate bodies (same `body_sha256`) are refused.
- Processing results are appended to a log by `arodam tidy record`; cards themselves stay as they are.
- **`type: handoff`** — work hand-over between sessions or devices. The topic starts with `handoff-`;
  session-start hooks list recent hand-offs and the atlas groups them in a hand-off bucket.
- **`type: rule_proposal`** — a proposed routing-rule change. The first ```` ```json ```` block of the body
  holds `{"changes": [...]}` with operations such as `add_keywords`, `add_route`, `update_route`,
  `remove_keywords`, `remove_route`, `add_stopwords` and `add_regression_case`. Only
  `arodam rules apply` applies it, once, after validation and regression tests (document-derived or
  hidden-character proposals require explicit `--proposal <ID>` approval).

## 6. Doc roots, local external roots and converted documents

Doc roots are read-only. External folders outside the cloud brain (for example a local clone of a team Git
repository) can be registered per PC in `~/.arodam/profiles.json` under `local_doc_roots` (`@local/<alias>`);
they remain strictly read-only and are never written to by `--publish`. Similarly, per-PC rule files can be
referenced read-only via `local_constitution_files`. Converted text from `.docx`, `.hwpx`, `.xlsx` and `.pdf`
is stored in the local cache by default, with frontmatter such as `title`, `source_rel`, `source_sha256`,
`format`, `status`, `converter_version`, `provenance: external_doc` and, when relevant,
`suspicious_hidden_text: true`. With `arodam convert --publish`, the canonical device writes cloud doc-root
conversions to `<doc root>/_converted/` using versioned file names instead of replacing files.

## 7. v1.0 Stability & Freeze Scope

The contracts below are frozen for the whole 1.x series. Within 1.x they only grow in backward-compatible
ways; renaming, removing or changing the meaning of anything listed here requires a new major version.

| Contract | Frozen in 1.x | Still allowed in 1.x |
|---|---|---|
| **Note frontmatter v1** (§2) | Field names and meanings; unknown fields are passed through | New optional fields |
| **`[[wikilink]]` resolution** (§2.2) | The shortest-path rule and its tie-breaking order | — |
| **`arodam.manifest.json` `schema: 1`** (§4) | Key names and meanings; relative paths only | New optional keys |
| **`KNOWLEDGE/_inbox/` contract** (§5) | ULID file name (`<ULID>_<device>_<agent>_<topic>.md`), exclusive create (`xb`), required frontmatter and append-only immutability | New optional frontmatter fields and card types |
| **MCP tools** | The six tools `*_search`, `*_read`, `*_manual`, `*_save`, `*_reindex`, `*_inbox` and their argument names | New **optional** arguments |
| **`DomainPlugin`** (`API_VERSION = 1`) | Existing attribute and method names, arguments and return shapes | New optional methods with a default implementation |
| **Public CLI subcommands** | The subcommand names listed below and their documented options | New subcommands and options |

- **Newer manifests are refused (fail-closed).** A reader that supports `schema: 1` must not open a manifest
  with `schema > 1`, neither for reading nor for writing. Arodam stops with an upgrade message, whatever
  `min_reader_version` and `min_writer_version` say; only `arodam doctor` still runs, read-only, and reports
  `config_version: fail`. This guard exists since v0.9.6; earlier releases do not check `schema`, so a
  future format must also raise `min_reader_version` and `min_writer_version`.
- **Legacy manifest name.** Reading `saegim.manifest.json` as a fallback (§4) stays supported throughout 1.x.
- **MCP arguments.** `*` stands for `tool_prefix` (default `arodam_`). Every input schema sets
  `additionalProperties: false`, so unknown arguments are rejected; within 1.x, arguments are never renamed
  or removed and no new argument becomes required.
- **Public CLI subcommands:** `init`, `quickstart`, `gui`, `add-root`, `list-roots`, `remove-root`, `convert`,
  `scan`, `rules apply`, `connect`, `disconnect`, `serve`, `atlas`, `doctor`, `reindex` and `tidy`
  (`preflight`, `record`, `health`, `review`).

**Not part of the contract:** human-readable messages, local cache and SQLite index layouts (rebuilt by
`arodam reindex`), the generated atlas HTML, and Python modules other than `arodam.plugins`.
