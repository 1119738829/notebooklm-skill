# Auth, Account Pool, Runtime & v0.8.6 API Matrix

## 1. D: Drive Installation & Dual-Python Runtime

- **CLI / MCP executables (`D:\ai\apps\tools\`)**: `notebooklm.exe`, `notebooklm-mcp.exe`, `notebooklm-server.exe` (`notebooklm-py[mcp,browser]` v0.8.6 in `D:\ai\apps\uv-tools\notebooklm-py`, Python 3.13).
- **Document / Media Python (`D:\ai\apps\Python314\python.exe`)**: holds `fitz` (PyMuPDF), `PIL`, `reportlab`, `markdown-it-py`, `playwright`, `python-pptx`, `yt_dlp`, `httpx`, `bs4`, `lxml`.
- **Unified bridge (`scripts/_runtime.py`)**:
  - `reexec_with_notebooklm_if_needed()` auto-switches cloud/API scripts (`batch_modules.py`, `qa_cache.py`) to `D:\ai\apps\uv-tools\notebooklm-py\Scripts\python.exe`.
  - `reexec_with_py314_if_needed()` auto-switches packaging/PDF/PPTX/audit scripts (`merge_pdf.py`, `merge_slide_pdfs.py`, `merge_slide_pptx.py`, `audit_deliverables.py`) to `D:\ai\apps\Python314\python.exe`.
  - Proxy auto-injection: reads Windows WinINet proxy or falls back to `http://127.0.0.1:7897` when active.
- **Credential storage**: `~/.notebooklm/profiles/<profile>/storage_state.json` and optional `master_token.json` (`0600`). Never print, log, or commit cookie/token contents.

## 2. Four-Profile Account Pool & Rotation Standard

| Profile | Google Account | Role |
|---|---|---|
| `default` | `jiangguochao666@gmail.com` | Primary default |
| `altaccount` | `a1119738829@gmail.com` | Primary backup |
| `second` | `jiangguochao666@gmail.com` | Secondary slot (account A) |
| `third` | `a1119738829@gmail.com` | Secondary slot (account B) |

### Preflight & Interactive Re-Login

```powershell
notebooklm profile list
notebooklm --profile default auth check --test --passive --json
notebooklm --profile altaccount auth check --test --passive --json
notebooklm --profile default usage --json
notebooklm --profile default language get --json   # require zh_Hans
```

- Keep profiles with `.status == "ok"` and `.checks.token_fetch == true`.
- When `token_fetch != true` (`AUTH_ERROR` / signed out), pause that profile and ask the user to log in interactively:
  ```powershell
  notebooklm --profile default login
  notebooklm --profile altaccount login
  ```
- Headless recovery: deploy `master_token.json` (`notebooklm login --master-token --account <email>`) and run `notebooklm auth refresh` (or `notebooklm login --browser-cookies chrome`).

### Failover Rules

- `batch_modules.py --profiles default,altaccount,second,third [--random-start] --rate-limit-wait 900`:
  - Random starting index (when `--random-start` is set) + deterministic round-robin across up to `len(profiles) * 2` attempts.
  - On rate limit / quota exhaustion, waits `max(5, rate_limit_wait // len(profiles))` seconds before switching.
  - Preserves completed modules and `artifact_id` (`pending_download: true`) across profile switches.
- **MCP note**: `D:\ai\apps\tools\notebooklm-mcp.exe --profiles default,altaccount` exposes 38 tools requiring an explicit `profile` parameter on each call. MCP does not auto-failover mid-call; use CLI or `batch_modules.py` for multi-profile failover.

## 3. Verified `notebooklm-py v0.8.6` Three-Surface Matrix

| Module | MCP (`studio_generate`) | CLI (`notebooklm generate ...`) | Python Async API |
|---|---|---|---|
| `01 报告` | `artifact_type="report"`, `report_format="custom"`, `language="zh_Hans"`, `instructions=...`, `source_ids=[sid]` | `notebooklm generate report --format custom --prompt-file <path> -n <nb> -s <sid> --language zh_Hans --json` | `await client.artifacts.generate_report(nb, report_format=ReportFormat.CUSTOM, source_ids=[sid], language="zh_Hans", custom_prompt=...)` |
| `02 演示文稿` | `artifact_type="slide-deck"`, `deck_format="detailed"`, `deck_length="default"`, `language="zh_Hans"`, `instructions=...`, `source_ids=[sid]` | `notebooklm generate slide-deck --format detailed --length default --language zh_Hans -n <nb> -s <sid> --json -- "<prompt>"` | `await client.artifacts.generate_slide_deck(nb, source_ids=[sid], language="zh_Hans", instructions=..., slide_format=SlideDeckFormat.DETAILED_DECK, slide_length=SlideDeckLength.DEFAULT)` |
| `03 思维导图` | `artifact_type="mind-map"`, `language="zh_Hans"`, `instructions=...`, `source_ids=[sid]` | `notebooklm generate mind-map -n <nb> -s <sid> --json -- "<prompt>"` | `await client.mind_maps.generate(nb, source_ids=[sid], language="zh_Hans", instructions=..., kind=MindMapKind.INTERACTIVE)` |
| `04 闪卡` | `artifact_type="flashcards"`, `quantity="more"`, `difficulty="hard"`, `instructions=...`, `source_ids=[sid]` | `notebooklm generate flashcards --quantity more --difficulty hard -n <nb> -s <sid> --json -- "<prompt>"` | `await client.artifacts.generate_flashcards(nb, source_ids=[sid], instructions=..., quantity=QuizQuantity.MORE, difficulty=QuizDifficulty.HARD)` |
| `05 测验` | `artifact_type="quiz"`, `quantity="more"`, `difficulty="hard"`, `instructions=...`, `source_ids=[sid]` | `notebooklm generate quiz --quantity more --difficulty hard -n <nb> -s <sid> --json -- "<prompt>"` | `await client.artifacts.generate_quiz(nb, source_ids=[sid], instructions=..., quantity=QuizQuantity.MORE, difficulty=QuizDifficulty.HARD)` |
| `06 信息图` | `artifact_type="infographic"`, `style="scientific"`, `orientation="landscape"`, `detail="detailed"`, `language="zh_Hans"`, `instructions=...` | `notebooklm generate infographic --style scientific --orientation landscape --detail detailed --language zh_Hans -n <nb> -s <sid> --json -- "<prompt>"` | `await client.artifacts.generate_infographic(nb, source_ids=[sid], language="zh_Hans", instructions=..., orientation=..., detail_level=..., style=...)` |

### Critical v0.8.6 Pitfalls

1. **`ReportFormat.CUSTOM` is mandatory** in Python `generate_report(...)`: omitting it defaults to `BRIEFING_DOC`, causing `custom_prompt` to be silently ignored.
2. **Interactive mind map uses `client.mind_maps.generate(..., kind=MindMapKind.INTERACTIVE)`**, NOT `client.artifacts.generate_mind_map(...)` (which is note-backed). Both return finished `mind_map` + `note_id` directly with no `task_id` or `artifact wait`.
3. **Portrait slides**: neither CLI nor Python API has an orientation flag for slides; include `9:16 竖屏排版` inside the prompt instructions when portrait is requested.
4. **Magpie / Agent isolation**: Keep `"notebooklm"` MCP and skill bound only to `agents: ["codex"]` in `C:\Users\aaa\.config\magpie\library.json`. Verify with `magpie library sync`.
