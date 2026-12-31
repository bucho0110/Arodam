# Case study & per-client AI setup guide

[한국어](CASE_STUDY.ko.md) · [Back to README](../README.md)

This is an anonymized description of a real setup that uses Arodam daily across two PCs and multiple AI
clients. Names, paths and exact figures are deliberately generalized; numbers are given as ranges. The
second half of this guide walks through the differences, setup steps and verification checks for
**Claude Code**, **Claude Desktop**, **Antigravity** and **Codex**.

## The setup

- **Two Windows PCs** — *PC-A* (home) and *PC-B* (office) — both syncing the same personal cloud folder.
- **Four AI clients** — Claude Code, Antigravity and Claude Desktop used side by side across both PCs, with
  Codex connected to the same brain when needed.
- **Two work domains**, kept as two separate brains so their rules and documents never mix:
  - **Domain A — technical standards.** Engineering design work that regularly references large technical
    manuals and past project notes.
  - **Domain B — automation & development.** Scripts, tool building, PC environment setup and web automation.

## Scale

- **100+ long-term notes** (feedback, procedures, cases, references) shared by every agent on both PCs.
- **200,000+ lines of reference manuals** across the two domains, indexed read-only.
- **Local FTS5 lookup**, usually under 20 ms, for a typical note or manual search on either PC.
- Long manuals are not pasted whole; the agent looks up only the parts it needs. The [measured cost](#measured-cost-arodam-vs-pasting-the-whole-manual)
  section below shows the difference and the conditions.

## Measured cost: Arodam vs pasting the whole manual

We generated three neutral synthetic manuals in Korean, asked ten questions in a row in one conversation, and applied list
prices to the token usage reported by real AI sessions (2026-12-30, Arodam 0.9.9, Claude Opus 5.6). No personal brain or real
work documents were used. Amounts are cumulative up to that question; brackets show the difference from pasting the manual
(negative is cheaper, positive is more expensive).

| Manual | Method | 1 question | 5 questions | 10 questions |
|---|---|---|---|---|
| Large, 152,819 chars (149,477 tokens) | Paste the whole manual | $1.220 | $1.349 | $1.511 |
|  | Agent searches the files itself | $0.165 (−86%) | $0.258 (−81%) | $0.365 (−76%) |
|  | **Arodam** (default setup) | $0.057 (−95%) | $0.114 (−92%) | $0.194 (−87%) |
|  | **Arodam** (opens the text for every question) | $0.057 (−95%) | $0.115 (−91%) | $0.198 (−87%) |
| Medium, 38,024 chars (37,235 tokens) | Paste the whole manual | $0.322 | $0.361 | $0.410 |
|  | Agent searches the files itself | $0.133 (−59%) | $0.214 (−41%) | $0.298 (−27%) |
|  | **Arodam** (default setup) | $0.056 (−83%) | $0.113 (−69%) | $0.193 (−53%) |
|  | **Arodam** (opens the text for every question) | $0.056 (−83%) | $0.114 (−68%) | $0.196 (−52%) |
| Small, 6,098 chars (5,967 tokens) | Paste the whole manual | $0.072 | $0.086 | $0.104 |
|  | Agent searches the files itself | $0.142 (+97%) | $0.193 (+124%) | $0.248 (+138%) |
|  | **Arodam** (default setup) | $0.055 (−24%) | $0.111 (+29%) | $0.190 (+83%) |
|  | **Arodam** (opens the text for every question) | $0.055 (−24%) | $0.113 (+31%) | $0.194 (+87%) |

- **Where it saves:** the longer the document and the fewer the questions, the more it saves. For ten questions, cost was 87%
  lower with the 150,000-character manual and 52–53% lower with the 38,000-character one.
- **Where it does not:** several questions in one conversation about a short document of around 6,000 characters. Prompt caching
  re-reads a pasted document at a low rate, so pasting was cheaper from the third question on.
- **Less favourable conditions:** these questions name the section, so the hook pointed straight at it. When it cannot, every
  question starts with a search. For ten questions about the medium manual, searching first every time (no hook) cost
  $0.338 (−18%), and also opening the text every time cost $0.468 (+14%). With page marks instead of section headings, as in
  a converted PDF, it cost $0.395 (−4%), about the same as pasting.
- **Compared with an agent that searches files itself:** Arodam was cheaper in this table, but when the hook cannot point at
  the section it can cost more ($0.338 against $0.298 for ten questions). Arodam differs in that it also finds `.docx`,
  `.hwpx`, `.xlsx` and `.pdf` content and searches several folders the same way on every PC.
- **What is included:** tool descriptions, the rules block, the `[ARODAM-ROUTE]` hook pointer, `arodam_manual` and
  `arodam_read` responses, extra round trips and output tokens. Prices per million tokens: 1-hour cache write $8, cache
  read $0.20, output $20. With 5-minute cache writes ($5), Arodam's differences against pasting shift by up to 5
  percentage points for the large and medium manuals and up to 15 for the small one (up to 6.3 and 16.3 percentage
  points for built-in file search).
- **Limits:** one to three runs per method; pasting and the agent's own search were measured on 2026-12-29. Results vary with
  the model, the documents and the questions. Raw per-question token counts are in
  [cost-2026-12-30.json](benchmarks/cost-2026-12-30.json).

Speed was measured separately on 2026-12-16.

- One local FTS5 search: **`4.41 ms`** (usually under 20 ms, depending on the documents and the question)
- Windows `arodam-hook.exe` cold start, 5 runs: median **`158.8 ms`** (max `160.5 ms`) — the hook that runs on
  every prompt finishes without a noticeable delay.

### Reproduce it yourself

You can check how many characters the tools return for your own documents, and how long a search takes. Cost depends on
the model, caching and the number of questions. All paths are placeholders.

1. Attach the folder that holds the manual as a reference folder and index it.

   ```bash
   arodam add-root <manual folder>
   arodam reindex
   ```

2. Save the script below as `measure_saving.py` and run it with the Python that has Arodam installed. It compares
   what `arodam_manual` and `arodam_read` return with the whole manual, and prints the median of five FTS5 searches.

   ```python
   """Usage: python measure_saving.py <manual.md inside a reference folder> "<question>"  (tool response size & search time)"""
   import pathlib, statistics, sys, time
   from arodam import config
   from arodam.manuals import ManualIndex, read_window
   from arodam.plugins import plugin_for_config

   manual, question = pathlib.Path(sys.argv[1]), sys.argv[2]
   cfg = config.load_config()  # active profile (override with ARODAM_PROFILE)
   mi = ManualIndex.from_config(cfg, plugin_for_config(cfg, []))
   mi.open()
   if mi.stats()["docs"] == 0:
       mi.reindex()
   times, hits = [], []
   for _ in range(5):
       t0 = time.perf_counter()
       hits = mi.search(question)
       times.append((time.perf_counter() - t0) * 1000)
   text = manual.read_text(encoding="utf-8")
   hit = next((h for h in hits if h["rel_path"].endswith(manual.name)), hits[0])
   found = sum(len(f"{h['rel_path']} L{h['line_start']} {h['title']} {h['breadcrumb']} {h['snippet']}") for h in hits)
   body = len(read_window(text, hit["line_start"], section=True)["text"])
   print(f"full={len(text):,} chars · arodam_manual={found:,} chars ({len(hits)} hits) · arodam_read={body:,} chars")
   print(f"FTS5 median={statistics.median(times):.2f} ms")
   ```

   ```bash
   python measure_saving.py <manual folder>/manual.md "<a question for the manual>"
   ```

3. Measure the hook cold start five times in Windows PowerShell and take the median.

   ```powershell
   1..5 | ForEach-Object { (Measure-Command { '{"prompt":"<question>"}' | arodam-hook route --agent claude | Out-Null }).TotalMilliseconds }
   ```

## Folder layout (one brain per domain)

```text
<cloud folder>/
  domain-a/
    arodam.manifest.json
    KNOWLEDGE/            <- notes, _inbox/, routing_rules.json
    Manuals/              <- doc_root (read-only): standards, guidelines
    Projects/             <- doc_root (read-only): past project reports
  domain-b/
    arodam.manifest.json
    KNOWLEDGE/
    Manuals/              <- doc_root (read-only): tool and platform manuals
    Notes/                <- doc_root (read-only): an existing Markdown vault
```

Each PC has a local profile (`~/.arodam/profiles.json`) with one profile per brain; PC-A is marked
`writable_canonical` for both brains, so only PC-A applies rule proposals or publishes shared conversions.

## Manifests

Domain A — technical standards:

```json
{
  "schema": 1,
  "app": "arodam",
  "name": "domain-a",
  "min_reader_version": "0.9.0",
  "min_writer_version": "0.9.0",
  "server_name": "arodam-a",
  "tool_prefix": "arodam_a_",
  "knowledge_rel": "KNOWLEDGE",
  "doc_roots": ["Manuals", "Projects"],
  "index_globs": [],
  "skip_dirs": [".git", ".trash", "node_modules", "__pycache__", ".venv", "_archive"],
  "scopes": [
    {"id": "design", "label": "design", "color": "#38bdf8", "shared": false},
    {"id": "field", "label": "field data", "color": "#f59e0b", "shared": false},
    {"id": "common", "label": "common", "color": "#34d399", "shared": true}
  ],
  "lang": "auto"
}
```

Domain B — automation & development:

```json
{
  "schema": 1,
  "app": "arodam",
  "name": "domain-b",
  "min_reader_version": "0.9.0",
  "min_writer_version": "0.9.0",
  "server_name": "arodam-b",
  "tool_prefix": "arodam_b_",
  "knowledge_rel": "KNOWLEDGE",
  "doc_roots": ["Manuals", "Notes"],
  "index_globs": [],
  "skip_dirs": [".git", ".trash", "node_modules", "__pycache__", ".venv"],
  "scopes": [
    {"id": "tools", "label": "tools", "color": "#a78bfa", "shared": false},
    {"id": "env", "label": "PC environment", "color": "#f472b6", "shared": false},
    {"id": "common", "label": "common", "color": "#34d399", "shared": true}
  ],
  "lang": "auto"
}
```

## A day in practice

1. **Morning, PC-A.** Claude Code starts; the session-start hook lists new hand-off cards left by the
   other PC. When a design question comes up, the route hook points at the right manual section,
   and the agent reads only that section with `arodam_manual`.
2. **Proactive learning.** A correction from the user becomes a `feedback` card in `_inbox/` via
   `arodam_save` without asking — a brand-new file every time, so nothing can conflict with PC-B.
3. **Afternoon, PC-B.** Antigravity or Claude Desktop picks up the same card through the synced folder.
   When work moves between PCs, the agent writes a `type: handoff` card so the next session knows where
   to resume.
4. **Weekly tidy.** The user asks for a tidy; the `arodam-tidy` skill summarizes the inbox, proposes
   merges into canonical notes, and records approved decisions with `arodam tidy record`. Rule changes stay
   proposals until `arodam rules apply` validates and applies them on PC-A; proposals created after reading
   documents (`external_doc`) are held until you inspect them and run `arodam rules apply --proposal <ID>`.
5. **Review.** Launching **Arodam Atlas** (`arodam atlas --live --app`) shows the central read-only
   Lodestar, both PCs' contributions, hand-off cards and links between notes and reference manuals in a
   **3D galaxy ↔ 2D TOC-tree** view.

## Per-client setup & verification

Arodam lets four distinct AI programs share the same `KNOWLEDGE/` folder.

| Client | What it is | What Arodam configures | Notes |
|---|---|---|---|
| **Claude Code** | Terminal / IDE **coding agent** that reads local files and runs commands | User-scope MCP server (`claude mcp add-json -s user`), 4 hooks (`~/.claude/settings.json`), `CLAUDE.md` marked block, 2 skills (`~/.claude/skills/`) | Tier 1 · session-start hand-off notices and `[ARODAM-ROUTE]` auto-routing |
| **Claude Desktop** | Official Windows / macOS **desktop chat app** | Registers the Arodam MCP server in `mcpServers` of `claude_desktop_config.json` (including Windows Microsoft Store installs) | Tier 1 (MCP) · no hooks, `CLAUDE.md` or skills; receives the same usage rules automatically via MCP `instructions` |
| **Antigravity** | **AI agent** used via CLI, IDE or desktop app | Up to 3 known MCP config locations, 2 hooks in `hooks.json`, `GEMINI.md` (or `--agents-md`) marked block, 2 skills | Tier 1 · updates every detected CLI / IDE / app config in one step |
| **Codex** | Terminal / app **coding agent** | `codex mcp add` or a marked block in `~/.codex/config.toml`, plus a marked block in `~/.codex/AGENTS.md` | Experimental · no hooks; operates through `AGENTS.md` and MCP tools |

> **Why are there two checkboxes for Claude? (Claude Code vs. Claude Desktop)**
> **Claude Code** is a developer coding agent that runs inside your terminal or editor to inspect files and
> run commands. **Claude Desktop** is the general-purpose desktop chat application. They are separate apps
> with completely separate configuration files; if you use both, check both when connecting so they share the
> same `KNOWLEDGE/` folder. By contrast, **Antigravity** (CLI, desktop app and IDE) and **Codex** (CLI,
> desktop app and IDE extension) each share one global config, so one checkbox covers all interfaces.

### Quick connect (recommended)

1. Open **Arodam Launcher** from the Start Menu (or run `arodam gui`).
2. In card **③ AI Clients**, check each detected client and click **Connect AI**.
   - From the terminal, run `arodam connect all` or target one client (`claude`, `claude-desktop`,
     `antigravity`, `codex`).
   - Running `arodam connect all` safely skips `claude-desktop` on machines where Claude Desktop is not
     installed (no empty config directory is created).
   - Every modified config file is automatically backed up to `%USERPROFILE%\.arodam\backups\connect\`
     before changes are written.

### Setup & verification by client

#### 1. Claude Code

```text
arodam connect claude
```

- **Prerequisite:** the `claude` CLI should be installed on `PATH` so Arodam can register the user-scope
  MCP server automatically (if missing, hooks, `CLAUDE.md` and skills are still prepared and a hint is shown).
- **Apply:** close any active Claude Code session and start a fresh one.
- **Verify:** check that `arodam` appears in `claude mcp list`, then ask in a new session *"Search my
  Arodam memory"* and confirm `arodam_search` is invoked.

#### 2. Claude Desktop

```text
arodam connect claude-desktop
```

- **Auto-detected config paths:**
  - Windows current app-data path: `%LOCALAPPDATA%\Claude-Data\claude_*\claude_desktop_config.json`
  - Windows standard installer: `%APPDATA%\Claude\claude_desktop_config.json`
  - Windows legacy Microsoft Store (MSIX): `%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude\claude_desktop_config.json`
  - macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
  - Override with `CLAUDE_DESKTOP_CONFIG_DIR` if you keep the config in a custom location.
- **Apply:** fully **Quit** Claude Desktop (including from the Windows system tray, not just closing the
  window) and launch it again.
- **Verify:** open a new chat and check the tools / connectors menu for the `arodam` server and its six
  tools (`arodam_search`, `arodam_read`, `arodam_manual`, `arodam_save`, `arodam_inbox`, `arodam_reindex`).
- **Note:** Claude Desktop does not use coding-agent hooks or local skill files, but the Arodam MCP server
  supplies the same *"search first → save proactively to `_inbox/` → never store secrets"* workflow through
  MCP `instructions` and tool descriptions.

#### 3. Antigravity (CLI / IDE / App)

```text
arodam connect antigravity
# Optional: write the rules block into a specific project's AGENTS.md
arodam connect antigravity --agents-md <project>/AGENTS.md
```

- **What gets registered:** updates every existing file among `~/.gemini/config/mcp_config.json`,
  `~/.gemini/antigravity-ide/mcp_config.json` and `~/.gemini/antigravity/mcp_config.json` (creating
  `config/mcp_config.json` if none exist yet), registers 2 hooks (`SessionStart`, `PreInvocation`) under the
  named `"arodam"` group in `~/.gemini/config/hooks.json`, and installs the 2 skills into `~/.gemini/config/skills/`.
- **Apply:** restart your Antigravity CLI, IDE or app so the updated MCP server and hooks load.
- **Verify:** ask *"Search my reference manuals in Arodam"* to confirm `arodam_search` / `arodam_manual`
  work, and check that `"tidy inbox"` invokes the `arodam-tidy` skill.

#### 4. Codex (CLI / App)

```text
arodam connect codex
```

- **What gets registered:** tries `codex mcp add` first; if the CLI is absent or declines, writes a marked
  block (`# >>> arodam managed:codex >>>`) into `~/.codex/config.toml` and validates the TOML syntax
  (`CODEX_HOME` is honored). Also adds the rules block to `~/.codex/AGENTS.md`.
- **Apply:** start a new Codex CLI or app session.
- **Verify:** run `arodam doctor` to confirm zero config issues, then test `arodam_search` in a new session.

### Health check & clean disconnect

- **Check health:** click **Check Status** in Arodam Launcher or run `arodam doctor` to verify index
  integrity, hooks and client config status.
- **Disconnect cleanly:** click **Disconnect** in Arodam Launcher or run `arodam disconnect <client|all>`.
  Arodam removes only its own entries and marked blocks, preserving all other MCP servers and user settings.

## Lessons learned

- **Keep each domain in its own brain.** Separate manifests mean separate routing rules, scopes and MCP
  tool prefixes, so a question in one domain never pulls in the other's manuals.
- **Never let agents edit shared files directly.** Append-only cards plus an approved tidy step removed
  every sync conflict that earlier in-place editing caused.
- **Convert locally.** Converting Office files into each PC's local cache avoided conflict copies and
  ownership surprises in a folder shared by two cloud accounts.
- **Pointers beat pastes.** Sending section pointers instead of whole chapters kept prompts small and
  made answers cite the exact section.
