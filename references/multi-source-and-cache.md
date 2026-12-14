# Multi-Source Ingestion, Topic Registry & Local Q&A Cache

## 1. Stage 0: No-OCR Multi-Source Ingestion (`scripts/ingest_sources.py`)

Collects heterogeneous study inputs, computes SHA-256 deduplication, converts unsupported formats without local OCR, and outputs a unified `sources.json` manifest (optionally uploading directly to NotebookLM).

### Supported Input Types & Handling

- **Local files**:
  - `.pdf`, `.docx`, `.pptx`, `.md`, `.txt`, `.html`, `.htm`, `.csv`: passed directly to NotebookLM (`notebooklm source add` / `sources.add_file`). Scanned PDFs are NEVER passed through local OCR; use `--preview-pdf-pages N` to rasterize sample pages via `fitz` for LLM `view_image` inspection only.
  - `.epub`: unpacks XHTML chapters inside the zip cleanly into a structured Markdown source without OCR.
- **Public URLs**:
  - **YouTube** (`youtube.com` / `youtu.be`): passed directly as a native NotebookLM URL source.
  - **Bilibili** (`bilibili.com` / `b23.tv`): extracts subtitle text and video metadata via `yt-dlp` into local `.md` (falling back gracefully when captions are absent).
  - **General web pages**: fetched with `httpx` + cleaned via `bs4`/`lxml` into clean Markdown.
- **WeChat Official Account articles**: extract article Markdown first using `wechat-mcp` in the session, save as `.md`, then feed into `ingest_sources.py`.

### Example Commands

```powershell
D:\ai\apps\Python314\python.exe C:\Users\aaa\.config\magpie\library\skills\notebooklm\scripts\ingest_sources.py `
  --input "D:\study\chapter1.pdf" --url "https://www.bilibili.com/video/BV..." `
  --out "C:\path\to\batch" --group "解剖学" --dry-run

# Upload deduplicated manifest into a notebook and register in topic registry:
D:\ai\apps\Python314\python.exe C:\Users\aaa\.config\magpie\library\skills\notebooklm\scripts\ingest_sources.py `
  --input "D:\study" --out "C:\path\to\batch" --group "解剖学" `
  --notebook <nb_id> --topic "医学基础" --profile default
```

## 2. Persistent Topic Notebook Registry (`scripts/topic_registry.py`)

Maintains `~/.notebooklm/topic_registry.json` so long-running subjects (e.g., `医学基础`, `行测申论`, `系统架构`) reuse the same `notebook_id` across sessions while enforcing strict single-source isolation (`source_ids=[sid]`).

```powershell
python scripts/topic_registry.py register --topic "医学基础" --notebook <nb_id> --profile default --domain medical
python scripts/topic_registry.py add-source --topic "医学基础" --source-id <sid> --title "解剖学1" --group "解剖学"
python scripts/topic_registry.py resolve --topic "医学基础" --json
python scripts/topic_registry.py list
```

### Large-Corpus Split Rule

- Prefer **one source per file/chapter** rather than uploading dozens of unrelated files as one giant source. `ingest_sources.py` already emits one `sources.json` entry per input file.
- For a long single source, `batch_modules.py` now writes `_coverage_ledger.json` and uses its full checklist in modules 02–06. If extraction exceeds `2000` items or `120000` characters, the batch fails intentionally: split by part/topic and rerun; never accept a silently truncated checklist.
- Use `topic_registry.py` groups to keep one notebook per subject while still passing the correct single `source_ids=[sid]` into each report/module call.

### 100-KP Guarantee Pattern (Map → Per-Chunk Modules → Reduce)

No single NotebookLM call can guarantee that a 100-knowledge-point source will emit all 100 points; output length and summarization pressure are real constraints. The reliable pattern is:

1. **Split by TOC/bookmarks**: run `split_pdf_by_toc.py`; target one chapter or roughly 10–20 dense pages / 10–20 core knowledge points per chunk.
2. **One chunk = one `source_id`**: ingest all chunks as separate sources with `ingest_sources.py`.
3. **Every chunk gets all six modules**: `batch_modules.py` passes that chunk's full `_coverage_ledger.json` into 02–06.
4. **Merge without summarizing**: `merge_coverage_ledgers.py` concatenates all chunk ledgers into `_master_coverage_ledger.json`; no row is dropped.
5. **Audit**: `coverage_audit.py --strict` checks that report headings reach the mindmap and that card/question counts can support the ledger.

The six-module contract is: 01 is the exhaustive source of truth; 02/03/04/05 each cover every knowledge point in their own form; 06 is a chapter-navigation visual that must cover all top-level/second-level chapters and show per-chapter KP counts, not claim to list every micro-point in one image.

## 3. Quota Check, Local-First Search & Progressive 3-Round Deep Dive (`scripts/qa_cache.py`)

### Step 1: Check Remaining Quota & Local Cache First

```powershell
python scripts/qa_cache.py quota --profiles default,altaccount --json
python scripts/qa_cache.py search --cache-dir _qa_cache --query "翼点骨折 硬膜外血肿"
```

- Always search `_qa_cache/` before spending cloud chat quota.

### Step 2: Ask with Citation Resolution & Optional 3-Round Deep Dive

```powershell
python scripts/qa_cache.py ask `
  --notebook <nb_id> --source-ids <sid> --profile default `
  --cache-dir _qa_cache --question "梳理骨学总论与红黄骨髓转化考点" --progressive
```

- **Single-round mode** (default): asks once, resolves exact UTF-16 citation passages via `resolve_chat_reference_passage(client, nb_id, ref)`, and saves both `.md` and `.json` in `_qa_cache/` indexed by `index.json`.
- **`--progressive` 3-round deep dive**:
  1. **Round 1 (`framework`)**: Core conclusion, conceptual framework, and complete chapter coverage.
  2. **Round 2 (`details`)**: All numerical thresholds, boundary conditions, exceptions, and causal chains.
  3. **Round 3 (`traps`)**: High-frequency exam traps, pairwise confusion comparisons, and cross-source synthesis.
- Pass `--force` to bypass an existing cached answer when source materials have been updated.
