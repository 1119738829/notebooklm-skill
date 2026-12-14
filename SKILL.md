---
name: notebooklm
description: Install, authenticate, troubleshoot, and operate Google NotebookLM (CLI, 38-tool notebooklm-mcp, and typed async Python API v0.8.6) and execute the end-to-end zero-omission learning-note pipeline (multi-source no-OCR ingestion, topic registry, local Q&A cache, 6-module batch generation, slide figure linking, offline D3 HTML, classic ReportLab single-column Notes PDF, official PPT PDF/PPTX, Anki .apkg, and Stage 6 QA). Use when the user mentions NotebookLM, Gemini Notebook, notebooklm-py, notebooklm-mcp, "六模块", "官方笔记流程", or provides study materials/URLs for structured notes, flashcards, quizzes, mind maps, slides, HTML/PDF/PPTX, or Anki decks. Do not use for generic Gemini API calls unrelated to NotebookLM.
---
<!-- notebooklm-py v0.8.6 | D:\ai\apps\tools\notebooklm.exe | D:\ai\apps\tools\notebooklm-mcp.exe -->
# NotebookLM Skill (v0.8.6 + Full Learning-Note Pipeline)

## Quick Routing (3 Modes)

Choose the lightest mode that satisfies the user's request:

1. **Mode A — Lightweight Q&A / Multi-Source Research / Topic Reuse**
   - Use for quick queries, uploading files/URLs into a persistent topic notebook, or checking quota/cache.
   - Scripts: `scripts/ingest_sources.py`, `scripts/topic_registry.py`, `scripts/qa_cache.py`.
   - Details: read `references/multi-source-and-cache.md`.
2. **Mode B — End-to-End 6-Module Batch & Multi-Format Delivery**
   - Use when the user requests full learning notes ("六模块", "官方笔记流程", HTML/PDF/PPTX/Anki deliverables) across one or more sources (`--domain medical | civil | general`).
   - For a single PDF that is very long (rough target: more than 20–30 dense pages or more than ~15–20 core knowledge points per chunk), split it by PDF bookmarks first; do not ask one NotebookLM source to emit 100 knowledge points in one pass.
   - Scripts: `batch_modules.py` -> `figure_and_infographic.py` -> `build_note_html.py` / `merge_html.py` -> `merge_pdf.py` -> `merge_slide_pdfs.py` / `merge_slide_pptx.py` -> `export_anki.py` -> `audit_deliverables.py`.
   - Details: read `references/six-module-prompts.md` and `references/packaging-and-qa.md`.
3. **Mode C — Auth, Account Pool, MCP & Runtime Diagnostics**
   - Use for expired sessions (`AUTH_ERROR` / `token_fetch != true`), multi-account failover, proxy issues, or `notebooklm-mcp` troubleshooting.
   - Details: read `references/auth-and-api-matrix.md`.

## Hard Invariants (Never Violate)

> **Delivery hard gate:** `forbidden_toc_labels == []`, `forbidden_html_labels == []`, `forbidden_dom_hits == 0`, `blank_slide_pages == []`, `empty_info_pages == []`, `duplicate_bookmark_pages == []`, `thai_char_hits == 0`, `double_dash_ranges == 0`, `double_subscript_minus == 0`, `unsafe_glyphs == 0`, and `nav_parity.identical == true` are mandatory. If any field is non-empty/non-zero/false, the deliverable is forbidden; do not hand off and do not weaken the audit.

1. **Strict No-Local-OCR Rule**: Never invoke, install, or configure Tesseract, PaddleOCR, EasyOCR, RapidOCR, CNOCR, WinRT OCR, or any local OCR engine. Use `PyMuPDF` (`fitz`) ONLY to rasterize pages to PNG for native multimodal visual inspection via `view_image`.
2. **Authentic Cloud Sources Only (`ReportLab = 0` on Official Slide Outputs)**: `01_报告.md` and `02_演示文稿.pdf` must come from official NotebookLM Cloud generation, and `official_slide_pdf` (`merge_slide_pdfs.py`) / `official_slide_pptx` (`merge_slide_pptx.py`) must maintain `ReportLab = 0`. Never fabricate `02_演示文稿.pdf` locally; if quota blocks a slide deck, mark it honestly as `"未生成"` and backfill later using the preserved `artifact_id` in `_state.json`. (By contrast, the dedicated single-column reading-note PDF `merge_pdf.py` uses ReportLab matching the classic 34-report layout.)
3. **Zero LaTeX Residue & Pure Simplified Chinese**: Normalize `$...$`, `\alpha`, `\rightarrow`, `^{}` immediately on write via `scripts/latex_guard.py` / `scripts/fix_latex_residue.py`. All headings, mind-map nodes, flashcards, and quiz stems/options/rationales must be Simplified Chinese (standard acronyms and parenthetical foreign terms like `吉海反应（Jarisch-Herxheimer reaction）` are allowed; zero `Correct`/`Incorrect` placeholders or bare-digit headings).
4. **Sequential 6-Module Dependency Chain**: Generate `01 报告` (`report_format=ReportFormat.CUSTOM` explicitly!) -> extract `<完整章节与知识点清单>` -> write per-source `_coverage_ledger.json` -> inject the full numbered checklist into `02 演示文稿` (`detailed`), `03 思维导图` (`client.mind_maps.generate(..., kind=MindMapKind.INTERACTIVE)`), `04 闪卡`, `05 测验`, and `06 信息图`. Never apply the old `160`-heading / `1500`-char silent caps; oversized sources must be split instead of truncated.
5. **Merged Deliverable Purity**:
   - `05 PPT+信息图` is obsolete. Merged HTML must expose a single `信息图` module plus a single `演示文稿` module; never show both `05 PPT+信息图` and `06 演示文稿`. The `信息图` module includes ONLY `06_信息图/00_原版_*.png`; `07_图解/fig_*.png` are PPT-derived duplicate previews and must be excluded from both HTML and notes PDF. Strictly exclude `06_信息图/第NN组.png`. Never emit per-image caption blocks ("图上标了什么 / 考点落在哪个结构 / 易错点与混淆项").
   - Image flowables use `FitImage(min_ratio=1.0)` only as a page-width guard; do **not** shrink images to fill remaining page height (mixed large/small image sizing is forbidden). If a source has no `06_信息图/00_原版_*.png`, skip the entire `05 信息图` page and bookmark rather than emitting a 90%-blank `暂无原版信息图` placeholder page.
   - Both merged notes PDF (`merge_pdf.py`) and official slide PDF (`merge_slide_pdfs.py`) must call `set_toc(toc)` **once at the end** with **unique, monotonically non-decreasing** page numbers (`toc_unique_pages=true`, `non_monotonic_toc=[]`) using numbered short source names (`01 解剖学1`, `02 解剖学2`…), and set `/PageMode /UseNone` so bookmarks exist without auto-opening a viewer sidebar over content. Bookmark deduplication must use a document-level `global_seen_pages` set across all sources, never a per-source set.
   - Notes PDF (`merge_pdf.py`) follows the classic ReportLab single-column A4 portrait layout **without** a cover page, **without** a blank directory page, and **without** report-tail `全文知识点索引清单` / `覆盖统计` / `报告末尾核查与知识点索引` chapters. Body order: `01 报告` -> `02 知识点` (chapter/KP outline page) -> `03 思维导图` -> `04 测试+闪卡` -> optional `05 信息图` -> each source's `演示文稿` -> optional `深度调研` (always last). Official slides ship separately as both `NotebookLM_*_官方PPT合并.pdf` and `NotebookLM_*_官方演示文稿合并.pptx`; these are formal deliverables, not duplicates. The duplicate to remove is only the PPT-derived `07_图解/fig_*.png` preview stream, not the official presentation. The notes PDF embeds presentation pages by default (`include_slides=True`); `--no-slides` is debug-only and forbidden for final delivery (`slide_page_count > 0` hard-gated).
   - For **multi-source** notes PDFs, interleave per source: emit source N's A4 body range (`01 报告` -> `02 知识点` -> `03 思维导图` -> `04 测试+闪卡` -> optional `05 信息图`), then source N's `演示文稿` A4-width 16:9 full-bleed pages, then source N's optional `深度调研` A4 pages, before source N+1 starts. Never append all sources' slides or research pages together at the end.
   - Merged HTML (`merge_html.py`) for a single source must always use the locked `assets/classic_template.html` (never a per-source HTML copy): top title + 报告/演示文稿/思维导图/测试/信息图 tabs + collapsible left chapter TOC + search. The 隐藏目录 toggle expands the report to full width and remembers the choice across reloads. In multi-source HTML, do not emit per-source inline `module-tags` buttons at all; switch modules only from the left source navigation. The 演示文稿 pane uses a full-width `iframe.slide-frame` (740px high) so the browser's native wheel scrolling acts like the classic PDF viewer. Forbidden regressions: bottom floating module dock, duplicated chapter directory, "概览" block, module-count sidebar, per-source module button row, and any leftover `全文知识点索引清单` / `覆盖统计` headings or sentences.
   - **One directory only, identical in HTML and PDF (e-book layout):** the multi-source HTML left sidebar and the notes-PDF outline are generated from `scripts/nav_contract.py` and must match item-for-item (`nav_parity.identical=true`). Left sidebar = the only directory; the right side shows content only. There is no right-hand module list, no `#bookmarks` panel, and no second copy of the directory. Each source row (`01 解剖学1`) opens its report, so there is **no separate `01 报告` child** — a parent and child on the same page are exactly the duplicate bookmarks the user banned. Children start at `02 知识点`; `信息图`/`演示文稿`/`深度调研` appear only when that module actually has content, and `深度调研` is always last. Never hand-write either list: `merge_html.py` and `merge_pdf.py` both consume `nav_contract.directory_labels()`.
6. **Runtime, Proxy & Credential Safety**:
   - CLI/MCP binaries live in `D:\ai\apps\tools\` (`notebooklm.exe`, `notebooklm-mcp.exe`); heavy document/browser Python packages live in `D:\ai\apps\Python314\python.exe`. All scripts in `scripts/` auto-bridge via `scripts/_runtime.py` and inject WinINet or `127.0.0.1:7897` proxy when unset.
   - Run all Windows subprocesses and Playwright browsers headlessly/silently. Never print or log `storage_state.json`, `master_token.json`, or cookies. Keep `"notebooklm"` restricted to `agents: ["codex"]` in Magpie.
7. **Locked Notes-PDF Layout Contract (v4-final, 2026-11-30 — regression-proof)**:
   - A4 reading pages: `595.28×841.89 pt`, `18 mm` side margins, single column, `MicrosoftYaHei 10.5pt / 19pt`.
   - **No cover page, no blank directory page**: page 1 is the report title + `前言与知识工程防漏销账规范`. The TOC lives only in the PDF outline, never as printed pages.
   - `演示文稿` must be embedded at exact A4 width (`595.28 pt`) with **per-page aspect-matched height** `target_h = round(a4_width * (src_rect.height / src_rect.width), 2)` (e.g., `332.26 pt` for `1376×768`, `334.84 pt` for `16:9`, `372.05 pt` for `16:10`, `446.46 pt` for `4:3`) via `new_page` + `show_pdf_page()`, one slide per page, full-bleed, no A4 wrapper, no white hairline/band, no 2-up. Final delivery must include these slide pages and `audit_deliverables.py` fails when `slide_page_count=0`.
   - **Skip empty `05 信息图` pages**: when a source has no `06_信息图/00_原版_*.png`, omit the `05 信息图` page and bookmark completely (`empty_info_pages=[]` hard-gated).
   - **Never `insert_pdf` native slide pages (`1376×768`)**: mixed page widths make WPS compute fit-width from the widest page, over-zoom A4 pages, and let the bookmark sidebar cover body text.
   - **Official slide PDF (`merge_slide_pdfs.py`)**: normalize cross-source page width/rotation via `show_pdf_page()` (`uniform_page_width=true`), emit unique level-1 short-name bookmarks (`解剖学1`, `解剖学2`…; `toc_unique_pages=true`), set `/PageMode /UseNone`, assert `ReportLab=0`, and run `icacls <pdf> /reset`.
   - PDF catalog: `/PageMode /UseNone`; leave `/PageLayout` and `/OpenAction` unset (same as reference `NotebookLM_34份报告合并.pdf`), never force `SinglePage`/`Fit`.
   - Single-source and multi-source outlines: level-1 entries must use deduplicated numbered short source names (`01 解剖学1`, `02 解剖学2`…) in source order, never long report titles. Level-2 entries are **exactly** the HTML left-directory module labels: `02 知识点`, `03 思维导图`, `04 测试+闪卡`, optional `信息图`, `演示文稿`, optional `深度调研` (last). Do not add report chapter headings to the outline; they are already listed inside the `02 知识点` page and would break HTML/PDF parity. **Every bookmark must point to a unique page** — when a module lands on the same page as the previous entry, drop it instead of duplicating.
   - **Deep research is the seventh, optional, last module.** `scripts/deep_research.py` writes `07_深度调研.md` (reading copy) and `07_引用来源.json` (citations ledger). Only the `.md` is rendered; `07_引用来源.json` is never read by `merge_html.py`/`merge_pdf.py`. Citation markers (`[1]`, `[2, 3]`) and any trailing `引用来源 / 参考资料 / 参考文献 / Sources / References` section are stripped by the single shared `build_note_html.strip_reference_matter()` at the read point, so hand-written or legacy research files cannot leak references into the final HTML/PDF. Deep mode must poll with `report_id` (not `task_id`).
   - Windows ACL & lock safety: `merge_pdf.py` and `merge_slide_pdfs.py` build in a `tempfile` dir and run `icacls <pdf> /reset` after `os.replace()`; `finalize_deliverables.py` pre-checks all five `_最终交付/` output targets for file locks (e.g., open WPS tabs) before rebuilding.
    - Single QA gate (`audit_deliverables.evaluate_report`): shared by both `audit_deliverables.py` and `finalize_deliverables.py`; must report `uniform_page_width=true`, `page_widths=[595.3]`, `a4_page_count + slide_page_count == pages`, `unexpected_page_sizes=[]`, `empty_info_pages=[]`, `blank_slide_pages=[]`, `forbidden_toc_labels=[]`, `toc_unique_pages=true`, `non_monotonic_toc=[]`, `thai_char_hits=0`, `double_dash_ranges=0`, `double_subscript_minus=0`, `unsafe_glyphs=0`, and `official_slide_pdf` `uniform_page_width=true` + `blank_slide_pages=[]` + `toc_unique_pages=true`. `english_only_questions` / `english_only_options` are reported as warnings, not silently dropped.
   - Approved visual baselines: `C:\Users\aaa\Desktop\codex\NotebookLM交互式笔记\12_全模块_v3_拉满\01_解剖学1\00_交互式笔记.html` (HTML) and `C:\Users\aaa\Desktop\codex\NotebookLM交互式笔记\NotebookLM_34份报告合并.pdf` (PDF rhythm). Open the PDF in WPS with the bookmark panel visible: no horizontal scrollbar, no body text covered.
8. **Regression Lessons & Pre-run Checklist (2026-12-01)**:
   - **Presentation interaction is a hard contract, not a preference.** “演示文稿” in final HTML uses only the classic PDF-viewer interaction: a full-width `iframe.slide-frame[title="演示文稿"]` (about 740px high) with native mouse-wheel PDF scrolling. Multi-source HTML must NOT emit any per-source inline `module-tag` / `module-tags` button row; switching modules happens only through the left navigation. “删除按钮” means remove the DOM nodes, not merely `display:none`. Audit must fail when `presentation_forbidden_tags>0`, `slide_frame_count=0`, or `slide_frame_ok=false`.
   - **Why this regressed repeatedly:** older rules used `05 PPT+信息图` / `06 演示文稿` double modules and the generic multi-source module dock; later fixes sometimes hid buttons with CSS or replaced the PDF viewer with `07_图解/fig_*.png` previews. All three look “present” on screenshots but violate the final interaction contract. The hard audit now checks real DOM nodes and frame size so a visual screenshot alone cannot pass.
   - Root cause of repeated regressions: obsolete contract bullets remained alongside the final v3/v4 contract, so an agent could obey the older rule. When changing any delivery contract, grep the whole `SKILL.md` and `references/*.md` for the same topic and delete every obsolete bullet before saving. The numbered locked contract is final unless the user explicitly changes it.
   - **PDF 演示文稿防错铁律 (Five Presentation-PDF Failure Shields):**
     1) **Never mix widths**: `1376×768` native slides + `595.28` A4 pages cause WPS to compute fit-width from `1376pt` and over-zoom A4 text behind the bookmark sidebar (`uniform_page_width=true` is mandatory).
     2) **Never hardcode `334.84pt` slide height**: real cloud slides are `1376×768` (`332.26pt` at A4 width); compute `target_h` dynamically from `src_rect.height / src_rect.width` so zero white bands or clipping occur across `1376×768`, `16:9`, `16:10`, or `4:3`.
     3) **Never emit empty `05 信息图` pages**: sources without `06_信息图/00_原版_*.png` must skip `05 信息图` completely rather than inserting a `暂无原版信息图` blank page.
     4) **Never restore adaptive image shrinking or card `KeepTogether`**: `FitImage(min_ratio=1.0)` prevents mismatched image heights; `question_card()` avoids whole-card `KeepTogether` so long explanations split naturally instead of leaving bottom whitespace.
     5) **Never let `07_图解` leak back into reports/mindmaps**: `figure_and_infographic.py` leaves `--attach-legacy` off by default, and `merge_html.py`/`build_note_html.py`/`merge_pdf.py` strip any legacy `07_图解` blocks before rendering.
   - **Never read a per-source HTML copy as the shell.** Single-source `merge_html.py` must always load `assets/classic_template.html`. Do not trust an old merged HTML in the batch directory; regenerate from source data with the locked template.
   - **Never omit official slides from the notes PDF by default.** The approved final set contains a notes PDF with embedded A4-width 16:9 full-bleed slide pages plus separate official slide PDF/PPTX. `merge_pdf.py` defaults to `include_slides=True`; `--no-slides` is debug-only.
   - **Never reintroduce forbidden scaffolding or duplicate content.** No cover page, no blank directory page, no front/tail machine scaffolding (`FRONT_SCAFFOLD_HEADING_RE`: `前置防漏控制` / `前置控制模块` / `写前盘点` / `前置盘点` / `全账编排规范` / `覆盖总账`; `TAIL_SCAFFOLD_HEADING_RE`: `报告末尾核查与知识点索引` / `末尾机器核查清单与统计` / `终极核对与统计模块` / `全文总结与对账系统` / `全文知识点索引清单` / `覆盖统计`), no per-image caption blocks, no duplicate `06 演示文稿` section, no `07_图解/fig_*.png` PPT-derived previews in HTML/PDF, no bottom floating HTML module dock, no duplicate HTML chapter directory, and no HTML “概览” block. Keep official PPT PDF/PPTX deliverables; “去重” means removing only duplicated PPT preview content.
   - **Never assume front/tail scaffolding is a fixed heading level or single title.** Cloud-generated reports vary across `#{1,6}` headings (`### 4.0 《全文知识点索引清单》`, `## 第五部分：末尾机器核查清单与统计`, `#### 4. 第四部分：终极核对与统计模块`, `## 前置防漏控制：全书知识点《覆盖总账》盘点`, etc.). Unify all stripping through `build_note_html.strip_report_scaffolding()` (heading-level state machine `drop_until_level` with fenced-code guard before rendering) and `build_note_html.is_scaffold_heading()` across `build_note_html.py`, `merge_html.py`, and `merge_pdf.py`, scrubbing report body, `REPORT_HEADINGS` / `02 知识点` tree, and mindmap `graph` / `MINDMAP` nodes plus their `target` anchors.
   - **Never delete the whole report to remove a tail index.** `merge_pdf.py::strip_reading_scaffolding()` must scan Markdown line by line and drop only from a real heading whose trimmed title starts with `报告末尾核查与知识点索引`, `全文知识点索引清单`, or `覆盖统计` until the next heading. A broad `(?ms)^#{1,6}\s+.*?(?:全文知识点索引清单|覆盖统计).*?\Z` regex matches from the report title when the body merely mentions the index, producing empty pages labelled `未生成 / 暂无报告正文`; this is a failed run.
   - **Never leave source-relative image URLs in merged HTML.** When reports contain `06_信息图/00_原版_*.png` (or inline report figures), `merge_html.py` must strip any `07_图解` blocks and rewrite every remaining `<img src>` with `_rewrite_source_image_refs()` against the source folder into a path relative to the merged HTML root before auditing. `audit_deliverables.py` must report `broken_images=0`, `forbidden_07_diagram_refs=0`, and `playwright.console_errors=0`.
   - **Never emit duplicate bookmark page numbers.** Build the outline once at the end and drop an entry whose target page equals the previous entry's page. Keep `/PageMode /UseNone`; never auto-open the bookmark sidebar.
   - **Never forget the Windows ACL reset.** After replacing the output PDF, run `icacls <pdf> /reset`; otherwise the temp-dir owner-only DACL makes WPS/Python unable to read the final file.
- Before packaging, verify via `finalize_deliverables.py` / `audit_deliverables.py` + `view_image` visual inspection (never local OCR): `uniform_page_width=true`, `unexpected_page_sizes=[]`, `empty_info_pages=[]`, `blank_slide_pages=[]`, `toc_unique_pages=true`, `non_monotonic_toc=[]`, `unsafe_glyphs=0`, slide pages `595.28 pt` wide with aspect-matched height (`332.26 pt` for `1376×768`), no forbidden headings/strings, and spot-check page 1, info-to-slide transitions, sources lacking original infographics, plus at least one superscript-heavy table, one code-block tree, and one vector mindmap page.

## Core Command Reference

### Mode A: Preflight, Topic Reuse, Multi-Source Ingest & Q&A Cache

```powershell
# 1. Read-only auth & quota check
notebooklm --profile default auth check --test --passive --json
D:\ai\apps\Python314\python.exe scripts/qa_cache.py quota --profiles default,altaccount --json

# 2. Register or inspect reusable topic notebook
D:\ai\apps\Python314\python.exe scripts/topic_registry.py resolve --topic "<专题名>" --json

# 3. Collect & deduplicate files / YouTube / Bilibili / Web / WeChat .md (no OCR)
D:\ai\apps\Python314\python.exe scripts/ingest_sources.py --input <file_or_dir> [--url <url>] [--wechat-md <file.md>] --out <batch_dir> [--notebook <nb_id> --topic "<专题名>"]

# 4. Local-first Q&A search, then live progressive 3-round deep dive with UTF-16 citations
D:\ai\apps\Python314\python.exe scripts/qa_cache.py search --cache-dir _qa_cache --query "<关键词>"
D:\ai\apps\Python314\python.exe scripts/qa_cache.py ask --notebook <nb_id> --source-ids <sid> --cache-dir _qa_cache --question "<问题>" --progressive
```

### Mode B: Full 6-Module Batch -> Packaging -> Stage 6 QA

```powershell
# Stage 0.5 (large PDFs only): split by bookmark/TOC, then ingest chunks as separate sources
D:\ai\apps\Python314\python.exe scripts/split_pdf_by_toc.py --pdf <large.pdf> --out <chunk_dir> --level 1 --max-pages 20
D:\ai\apps\Python314\python.exe scripts/ingest_sources.py --input <chunk_dir> --out <batch_dir> --group "<主题>" --notebook <nb_id> --topic "<专题名>" --profile default

# Stage 1-2: Multi-profile failover 6-module generation (--domain medical | civil | general)
D:\ai\apps\Python314\python.exe scripts/batch_modules.py --sources sources.json --out <batch_dir> --profiles default,altaccount,second,third --random-start --domain medical

# 六模块最高档设置已固化在 references/six-module-max-profile.json；每次运行显式注入，
# 重新登录/切换账号/新建会话后都不需要在网页里重设。自检：
D:\ai\apps\Python314\python.exe scripts/verify_six_module_profile.py

# Stage 3: Slide rasterization (fitz), deduplication, report/mindmap linking, local infographics
D:\ai\apps\Python314\python.exe scripts/figure_and_infographic.py --root <batch_dir> --dpi 160 --max-pages 6

# Stage 4: Standalone HTML + Offline D3 Merged HTML + Classic ReportLab Reading PDF
D:\ai\apps\Python314\python.exe scripts/build_note_html.py --root <batch_dir>
D:\ai\apps\Python314\python.exe scripts/merge_html.py --root <batch_dir> --out <merged.html> --inline-d3
D:\ai\apps\Python314\python.exe scripts/merge_pdf.py --root <batch_dir> --out <notes.pdf>
# 旧版 ReportLab A4 竖排单栏阅读版（无封面 + 无空白目录页 + 01 报告 + 03 矢量思维导图 + 04 问答卡片 + 信息图，图片之间不留说明块）；默认按来源插入演示文稿为 A4 宽 16:9 全幅页，官方演示文稿也单独输出 PDF/PPTX；书签页码唯一且 PageMode=UseNone（WPS 不自动挡正文、无横向滚动条）。
# 单源 HTML 自动套用 assets/classic_template.html（顶部五标签 + 左侧章节目录，无底部悬浮模块栏）。

# Stage 5: Official Slide PDF + 16:9 PPTX + Anki .apkg
D:\ai\apps\Python314\python.exe scripts/merge_slide_pdfs.py --root <batch_dir> --out <slides.pdf>
D:\ai\apps\Python314\python.exe scripts/merge_slide_pptx.py --root <batch_dir> --out <slides.pptx>
D:\ai\apps\Python314\python.exe scripts/export_anki.py --root <batch_dir> --out <deck.apkg>

# Stage 6: Automated content + structure + Playwright DOM QA gate
D:\ai\apps\Python314\python.exe scripts/audit_deliverables.py --root <batch_dir> --html <merged.html> --pdf <merged.pdf> --slide-pdf <slides.pdf> --slide-pptx <slides.pptx> --apkg <deck.apkg> --playwright --json-out _audit.json

# Stage 6b: Coverage audit from _coverage_ledger.json (no OCR, generated files only)
D:\ai\apps\Python314\python.exe scripts/merge_coverage_ledgers.py --root <batch_dir>
D:\ai\apps\Python314\python.exe scripts/coverage_audit.py --root <batch_dir> --strict --json-out _coverage_audit.json

# Locked one-command finalizer: HTML -> notes PDF -> official PPT PDF/PPTX -> Anki -> hard QA -> optionally open all five deliverables.
D:\ai\apps\Python314\python.exe scripts/finalize_deliverables.py --root <batch_dir> --out <batch_dir> --title "NotebookLM · 云端新版六模块" --open
```

## Skill Layout (`C:\Users\aaa\.config\magpie\library\skills\notebooklm`)

- `scripts/_runtime.py`, `ingest_sources.py`, `topic_registry.py`, `qa_cache.py`, `split_pdf_by_toc.py`, `batch_modules.py`, `figure_and_infographic.py`, `generate_clean_infographic.py`, `latex_guard.py`, `fix_latex_residue.py`, `font_coverage.py`, `glyph_safety.py`, `ledger_lock.py`, `build_note_html.py`, `merge_html.py`, `merge_pdf.py`, `merge_slide_pdfs.py`, `merge_slide_pptx.py`, `export_anki.py`, `audit_deliverables.py`, `finalize_deliverables.py`, `merge_coverage_ledgers.py`, `coverage_audit.py`
- `assets/d3/`: 13 bundled offline `d3-*.min.js` modules
- `assets/classic_template.html`: locked single-source HTML shell (top tabs + left chapter TOC); `merge_html.py` refuses to fall back to any other shell for 1-source batches
- `references/`: `auth-and-api-matrix.md`, `multi-source-and-cache.md`, `six-module-prompts.md`, `packaging-and-qa.md`, `six-module-max-profile.json`

- **多源 HTML 图片引用必须解析到来源目录并剔除 `07_图解`**：Markdown 中的 `06_信息图/*.png` 在合并 HTML 中必须重写成相对输出 HTML 的实际路径，且所有 `07_图解/fig_*.png` 引用必须在渲染前清除（`forbidden_07_diagram_refs=0`）。选项解析和填空/简答题顶层 `rationale` 都必须为中文；审计 `broken_images=0`、`english_only_rationales=0` 才算通过。若整份测验题干/选项为英文，审计输出 `english_only_questions` / `english_only_options` warning，交付说明必须如实披露，不得用未审校的机器翻译冒充终稿。
