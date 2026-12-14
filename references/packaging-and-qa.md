# Batch Execution, Packaging & Stage 6 Quality Gates

## 0. Large-PDF Preflight (100+ Knowledge Points)

If one PDF is likely to contain more than ~15–20 core knowledge points, do not send the whole file as one NotebookLM source. Split by bookmarks first:

```powershell
D:\ai\apps\Python314\python.exe scripts/split_pdf_by_toc.py `
  --pdf <large.pdf> --out <chunk_dir> --level 1 --max-pages 20

D:\ai\apps\Python314\python.exe scripts/ingest_sources.py `
  --input <chunk_dir> --out <batch_dir> --group "<主题>" `
  --notebook <nb_id> --topic "<专题名>" --profile default
```

- One chunk should be one chapter or roughly 10–20 dense pages.
- Each chunk is a separate `source_id`; `batch_modules.py` then produces six modules per chunk.
- After all chunks finish, `merge_coverage_ledgers.py` produces the lossless master index; `coverage_audit.py --strict` verifies coverage.
- If the PDF has no bookmarks, prefer manual chapter PDFs. `--fallback-pages` is available but can cut tables or definitions across chunks.

## 1. Stage 1–2: Batch Six-Module Generation (`scripts/batch_modules.py`)

```powershell
D:\ai\apps\Python314\python.exe C:\Users\aaa\.config\magpie\library\skills\notebooklm\scripts\batch_modules.py `
  --sources sources.json --out 11_全模块_v2 `
  --profiles default,altaccount,second,third --random-start --domain medical
```

- Supports `--topic <name>` (resolves via `topic_registry.py`), `--start N --end M`, `--skip-slides`, `--later` (submits report async and saves `pending_download=true`), and `--cloud-infographic`.
- Maintains `_state.json` per batch: preserves `artifact_id` + `pending_download=true` on download timeouts so retries download without wasting generation quota.
- Extracts all report headings plus `全文知识点索引清单` rows into per-source `_coverage_ledger.json`; the full numbered list is reused by modules 02–06. Oversized ledgers fail loudly instead of silently truncating at the old 160-heading / 1500-char limits.
- Runs `latex_guard` immediately on `.md`/`.json` writes and generates single-source `06_信息图/第NN组.png` via `Py314`.

## 2. Stage 3: Slide Rasterization, Figure Linking & Local Infographics (`scripts/figure_and_infographic.py`)

```powershell
D:\ai\apps\Python314\python.exe C:\Users\aaa\.config\magpie\library\skills\notebooklm\scripts\figure_and_infographic.py `
  --root 11_全模块_v2 --dpi 160 --max-pages 6
```

- Rasterizes `02_演示文稿.pdf` pages via `fitz` (no local OCR), skips cover (unless `--include-cover`), deduplicates by SHA-256, and exports `07_图解/fig_NN.png` + `图解清单.json` + `图解清单.md`.
- **Default non-attaching mode (`--attach-legacy` off by default)**: Does NOT write `07_图解/fig_NN.png` blocks into `01_报告.md` or bind `07_图解` images into `03_思维导图.json` (and cleans any legacy `07_图解` blocks on write), preventing PPT preview duplication against the dedicated `演示文稿` module.
- **Pure multimodal review**: Inspect exported `06_信息图/00_原版_*.png` and `02_演示文稿.pdf` rasterizations via `view_image` (strictly no local OCR).

## 3. Stage 4: Single HTML, Merged SPA HTML & Classic ReportLab Notes PDF

```powershell
# Per-source standalone HTML + index.html
D:\ai\apps\Python314\python.exe scripts/build_note_html.py --root 11_全模块_v2

# Merged offline SPA HTML (bundles assets/d3/ locally or pass --inline-d3)
D:\ai\apps\Python314\python.exe scripts/merge_html.py --root 11_全模块_v2 --out 合并交互式笔记.html --inline-d3

# Classic ReportLab A4 portrait book PDF (includes 03 vector mindmap + 06 A4-width 16:9 full-page slides by default; pass --no-slides to omit slides or --no-image-compress for raw PNG)
D:\ai\apps\Python314\python.exe scripts/merge_pdf.py --root 11_全模块_v2 --out 合并报告笔记.pdf
```

- **Strict `05 信息图` / `演示文稿` purity rule**: `05 PPT+信息图` and `06 演示文稿` are deprecated labels. Merged HTML and Notes PDF expose a single `信息图` (`05 信息图`) module containing **ONLY** `06_信息图/00_原版_*.png` (strictly excluding `07_图解/fig_*.png`, `06_信息图/第NN组.png`, and per-image 3-line caption blocks), plus a separate `演示文稿` module/section.
- **`04 测试+闪卡` static + interactive layout**: Merged HTML renders all cards statically expanded (`问题 → 选项（正确项绿色高亮+（正确答案）标识+逐项解析） → 绿底参考答案 → 蓝底解析`) AND provides the `⛶ 交互式弹窗刷题` (`popupDeck`) modal.
- **Single-source vs multi-source HTML shell**: Single-source `merge_html.py` uses `assets/classic_template.html` (top title + 5 tabs + collapsible left chapter TOC + search). Multi-source HTML omits per-source inline `module-tags` buttons and renders `演示文稿` via a full-width `iframe.slide-frame[title="演示文稿"]` (`740px` height) with native mouse-wheel scrolling.
- **Locked Notes-PDF Layout Contract (v4-final)**: `merge_pdf.py` uses ReportLab (`MicrosoftYaHei` for body, tables, code blocks and inline code; `18mm` side margins, `174mm` frame) **without** a cover page, **without** a blank directory page, and **without** front/tail machine scaffolding (`FRONT_SCAFFOLD_HEADING_RE` / `TAIL_SCAFFOLD_HEADING_RE` stripped via `build_note_html.strip_report_scaffolding()` heading-level state machine across `build_note_html.py`, `merge_html.py`, and `merge_pdf.py`). Consolas must not be used for code containing Chinese: it has no CJK glyphs and silently drops the text. Per-source interleaved body order: `01 报告` (Markdown/Tables with `CondPageBreak` preventing tall-table start gaps) -> `02 知识点` (chapter/KP outline page) -> `03 思维导图` (native vector overview + per-branch cards) -> `04 测试+闪卡` (natural page splitting without whole-card `KeepTogether` whitespace) -> optional `05 信息图` (`FitImage(min_ratio=1.0)`, skipped completely when no `00_原版_*.png` exists) -> that source's `演示文稿` full-bleed pages -> optional `深度调研` A4 pages (always last). Unicode superscript/subscript runs are converted to `<super>/<sub>` markup before Paragraph rendering; vector `String` nodes and `Preformatted` code use `glyph_safety.normalize()` because they cannot parse markup.
  - A4 reading pages are exactly `595.28×841.89 pt`.
  - `演示文稿` pages are `595.28 pt` wide with **per-page aspect-matched height** `round(595.28 * (src_rect.height / src_rect.width), 2)` (e.g. `332.26 pt` for `1376×768`, `334.84 pt` for `16:9`, `372.05 pt` for `16:10`, `446.46 pt` for `4:3`), one slide per page, full-bleed, no A4 wrapper, no white hairline/band, no 2-up.
  - **`include_slides=True` by default**: `--no-slides` is debug-only and forbidden for final delivery (`slide_page_count > 0` hard-gated). In multi-source builds, slides immediately follow each source's A4 pages so bookmarks never jump backwards.
  - **Never `insert_pdf` native `1376×768` slide pages.** Mixed page widths make WPS compute fit-width from the widest page, over-zoom A4 pages, and let the bookmark sidebar cover body text. Always scale each slide to A4 width with `show_pdf_page`.
  - The outline is written once at the end with **unique, strictly monotonic** pages (`toc_unique_pages=true`, `non_monotonic_toc=[]`): level-1 entries use deduplicated numbered short source names (`01 解剖学1`, `02 解剖学2`…); level-2 entries are exactly the HTML left-directory module labels (`02 知识点`, `03 思维导图`, `04 测试+闪卡`, optional `信息图`, `演示文稿`, optional `深度调研` last), dropping any collision on the same page. Report chapter headings are not bookmarks; they live in the `02 知识点` page.
  - Set `/PageMode /UseNone`; leave `/PageLayout` and `/OpenAction` unset (same as the reference `NotebookLM_34份报告合并.pdf`). Never force `SinglePage`/`Fit`. Run `icacls <pdf> /reset` after `os.replace()`.
  - Release gate: `audit_deliverables.py` must report `uniform_page_width=true`, `page_widths=[595.3]`, `a4_page_count + slide_page_count == pages`, `unexpected_page_sizes=[]`, `empty_info_pages=[]`, `blank_slide_pages=[]`, `forbidden_toc_labels=[]`, `toc_unique_pages=true`, `slide_aspect_16_9=true`, `thai_char_hits=0`, `double_dash_ranges=0`, `double_subscript_minus=0`, `unsafe_glyphs=0`, and `nav_parity.identical=true`.
  - Approved visual baseline: `C:\Users\aaa\Desktop\codex\NotebookLM交互式笔记\12_全模块_v3_拉满\NotebookLM_解剖学1_笔记.pdf` (A4 + equal-width full-bleed slides) and `NotebookLM_34份报告合并.pdf`. WPS check with bookmarks visible: no horizontal scrollbar and no body text covered.

## 4. Stage 5: Official Slide PDF, Official Slide PPTX & Anki `.apkg`

```powershell
# Official slide PDF merger (asserts ReportLab pages == 0; cross-source width/rotation normalization; unique short-name TOC + UseNone + icacls /reset)
D:\ai\apps\Python314\python.exe scripts/merge_slide_pdfs.py --root 11_全模块_v2 --out 官方PPT合并.pdf

# 16:9 PPTX merger (1.5x JPEG q=88, provenance speaker notes, SHA-256 + 64-bit dHash dedup report)
D:\ai\apps\Python314\python.exe scripts/merge_slide_pptx.py --root 11_全模块_v2 --out 官方演示文稿合并.pptx

# Pure-stdlib Anki 2.1 .apkg deck (flashcards + quiz + optional _qa_cache/)
D:\ai\apps\Python314\python.exe scripts/export_anki.py --root 11_全模块_v2 --out 交互式牌组.apkg
```

- **Never auto-delete slides**: `merge_slide_pptx.py` writes candidate duplicates to `*.dedup_report.json`; visually inspect candidates via `view_image` before removing any page.
- **ReportLab=0**: `merge_slide_pdfs.py` and `merge_slide_pptx.py` hard-fail if any `02_演示文稿.pdf` was generated by ReportLab.
- **Formal Official Deliverables**: `NotebookLM_官方PPT合并.pdf` and `NotebookLM_官方演示文稿合并.pptx` are preserved alongside `NotebookLM_云端新版_笔记.pdf`; "PPT deduplication" removes only `07_图解/fig_*.png` preview streams and deprecated `05 PPT+信息图` / `06 演示文稿` duplicate labels.

## 5. Stage 6: Automated QA Gates & Clean Workspace Handoff

## PDF/PPT 排版强制检查清单（铁律五条）

1. **脚手架清理唯一化**。只允许通过 `build_note_html.FRONT_SCAFFOLD_HEADING_RE` / `TAIL_SCAFFOLD_HEADING_RE` / `is_scaffold_heading()` / `strip_report_scaffolding()` 统一剥离；`merge_html.py`、`merge_pdf.py` 只能 import 调用，禁止各自新增局部 `re.sub` 清理。历史出错案例：三个脚本各维护一套不完整正则，导致 `《全文知识点索引清单》`、`覆盖统计`、`末尾机器核查清单` 反复回流。检测字段：`forbidden_toc_labels == []`、`forbidden_html_labels == []`、`forbidden_dom_hits == 0`。
2. **图片紧凑排版**。禁止用 `KeepTogether` 包裹图片块或长题卡，禁止硬编码 `334.84pt` 等固定高度；幻灯片高度必须按 `target_h = round(595.28 * (src_rect.height / src_rect.width), 2)` 动态计算，图片按自然流排布。历史出错案例：演示文稿之间与图片下方多次出现大块空白。检测方式：`blank_slide_pages == []`、`empty_info_pages == []`，并用 `fitz` 栅格化后 `view_image` 目检过渡页。
3. **书签页码文档级去重**。必须使用文档级 `global_seen_pages` 跨来源判断；同一目标页只能保留一个书签，禁止只在单来源内部去重。历史出错案例：34 份合并后跨来源撞页，出现“书签页码一样”。检测字段：`toc_unique_pages == true`、`non_monotonic_toc == []`、`duplicate_bookmark_pages == []`。
4. **空模块生成期跳过**。缺少 `06_信息图/00_原版_*.png` 的来源必须在生成阶段跳过整页和书签，禁止先生成 `暂无原版信息图` 占位页再人工清理。历史出错案例：15 份无原版信息图的来源生成 90% 空白页。检测字段：`empty_info_pages == []`、`blank_slide_pages == []`。
5. **视觉验收闭环**。只能执行 `fitz` 栅格化 -> `view_image` 肉眼检查 -> 修复 -> 重渲染，禁止用本地 OCR、文本提取或纯文本审计替代视觉验收。必须留存关键页栅格图到 `_skill_audit_preview/`。历史出错案例：混宽页、遮挡正文、白带和空页多次返工。检测方式：Playwright 自动门禁全部通过后，仍需抽检首页、信息图到演示文稿过渡页、无信息图来源首尾页。

6. **目录唯一且 HTML/PDF 逐项一致**。多源 HTML 左侧目录与笔记 PDF 书签必须由 `scripts/nav_contract.py` 的同一份 `directory_labels()` 生成：来源行 `01 解剖学1` 本身就是报告入口，不再挂同页的 `01 报告` 子项；子项固定为 `02 知识点` / `03 思维导图` / `04 测试+闪卡` / 可选 `信息图` / `演示文稿` / 可选 `深度调研`（永远最后）。禁止右侧模块列表、第二份目录、章节标题书签和任何“概览”块。历史出错案例：HTML 有 `01 报告` 而 PDF 因同页去重没有，用户反复指出“两边不一样”。检测字段：`nav_parity.identical == true`。
7. **深度调研只渲染正文，不渲染引用**。`deep_research.py` 产出 `07_深度调研.md`（阅读稿）与 `07_引用来源.json`（只留盘）；合并 HTML/PDF 只读 `.md`。行内 `[1]`/`[2, 3]` 与尾部 `引用来源 / 参考资料 / 参考文献 / Sources / References` 章节统一由 `build_note_html.strip_reference_matter()` 在读取点清除。历史出错案例：手工放入的调研稿把“引用来源”整段带进 HTML。检测方式：成品 HTML/PDF 中 `引用来源`、`example.com`、`[1]` 计数必须为 0。

以上七条与 Stage 6 自动门禁同时生效；任何一条失败都禁止交付。

```powershell
D:\ai\apps\Python314\python.exe scripts/audit_deliverables.py `
  --root 11_全模块_v2 `
  --html 合并交互式笔记.html `
  --pdf 合并交互式笔记.pdf `
  --slide-pdf 官方PPT合并.pdf `
  --slide-pptx 官方演示文稿合并.pptx `
  --apkg 交互式牌组.apkg `
  --playwright --json-out _audit_report.json

# Or run locked one-command build + unified evaluate_report() gate into _最终交付/:
D:\ai\apps\Python314\python.exe scripts/finalize_deliverables.py `
  --root 11_全模块_v2 --out 11_全模块_v2 --title "NotebookLM · 云端新版六模块"
```

Required hard gates (enforced by single shared `audit_deliverables.evaluate_report(report)` with exit code `0`):
- `latex_residue_count == 0` across `.md`, `.json`, single HTML, merged HTML, and `.apkg`
- `bare_digit_headings == 0`
- `quiz_structure_errors == 0`, `quiz_contradictions == 0`, `english_only_rationales == 0`
- `thai_char_hits == 0`, `double_dash_ranges == 0`, `double_subscript_minus == 0`, `unsafe_glyphs == 0`
- `english_only_questions` / `english_only_options` are warnings: report them explicitly, never machine-translate medical stems without review.
- `broken_images == 0`, `duplicate_diagram_hashes == 0`, `forbidden_local_card_refs == 0`, `forbidden_07_diagram_refs == 0`, `forbidden_html_labels == 0`, `double_escaped_entities == 0`
- `merged_pdf.sidebar_hidden_by_default == true` (`/PageMode /UseNone`), `uniform_page_width == true`, `layout_contract_ok == true`, `slide_page_count > 0`, `toc_unique_pages == true`, `toc_count >= 3`, `non_monotonic_toc == []`, `empty_info_pages == []`, `blank_slide_pages == []`, `forbidden_toc_labels == []`, `blank_mindmap_pages == []`
- `official_slide_pdf.reportlab_pages == 0`, `sidebar_hidden_by_default == true`, `uniform_page_width == true`, `toc_unique_pages == true`, `toc_count > 0`, `non_monotonic_toc == []`, `blank_slide_pages == []`, `forbidden_toc_labels == []`
- `official_slide_pptx.missing_provenance_notes == 0`
- Playwright live DOM check: `console_errors == 0`, `page_errors == 0`, `svg_nodes_p1 > 0`, `modal_roundtrip_ok == true`, `presentation_forbidden_tags == 0`, `slide_frame_count > 0`, `slide_frame_ok == true`, `forbidden_dom_hits == 0`, `rendered_dom_latex == 0`

**Coverage gate (Stage 6b)**:
```powershell
D:\ai\apps\Python314\python.exe scripts/coverage_audit.py --root 11_全模块_v2 --strict --json-out _coverage_audit.json
```
- Checks `_coverage_ledger.json` presence, report-heading coverage in `03_思维导图.json`, and whether flashcard/quiz counts can support the ledger scale.
- `--strict` turns low coverage or missing ledger warnings into exit code `1`.
- This audit reads only generated Markdown/JSON; it never reads source PDFs and never invokes OCR.

After QA passes, archive temporary logs/JSON into `_历史中间文件_YYYYMMDD\`, write `_交付说明.md`, and spot-check PDF/HTML pages via `view_image`.
