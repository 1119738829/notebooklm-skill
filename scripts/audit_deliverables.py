#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stage 6 automated QA gate for NotebookLM learning-note deliverables."""

from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import json
import re
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _runtime as rt

rt.configure_stdio()
rt.reexec_with_py314_if_needed(__file__, sys.argv[1:], ("fitz", "pptx"))

import fitz  # type: ignore
from pptx import Presentation  # type: ignore
import build_note_html as bnh
import font_coverage
import glyph_safety

MATH_DOLLAR = re.compile(r"\$(?!\{)[^$\n]{1,80}\$")
JS_HINT = re.compile(r"(`|=>|setAttribute|\.length|\.textContent|transform\(|translate\()")
MATH_CMD = re.compile(
    r"\\(?:alpha|beta|gamma|delta|lambda|mu|nu|sigma|Omega|rightarrow|leftarrow|times|"
    r"frac|sqrt|approx|neq|leq|geq|sim|cdot|circ|mathrm|text|;)"
)
STEM_NEGATIVE = re.compile(r"(不正确|错误|不属于|不符合|不恰当|除外|哪项是错|不包括|不是|不当的是|不成立)")
STEM_POSITIVE = re.compile(r"(正确的有|正确的是|匹配正确|符合的是|(?<!不)包括)")
ENDORSE = re.compile(r"((?<!不)符合[^。]*(特征|定义|概念)|(?<!不)属于[^。]{2,20}(基本结构|恒定|典型|范畴)|此描述正确|正是[^。]{2,18}(标志|部位|特征))")
CONTRAST = re.compile(r"(而非|而不是|但|然而|却|误|不能|不会|缺少|混淆|颠倒|题目要求|不符合|不属于|不正确|并非|违背|偏差|相反|矛盾)")
FORBIDDEN_INFO_RE = re.compile(r"06_信息图[/\\]第\d+组(?:[_\-.][^\"'<>)\s]*)?\.png", re.IGNORECASE)
FORBIDDEN_07_RE = re.compile(r"07_图解[/\\]fig_[^\"'<>)\s]+\.png", re.IGNORECASE)
FORBIDDEN_SCAFFOLD_RE = re.compile(
    r"(?:05\s*PPT\+信息图|06\s*演示文稿|全文知识点索引清单|覆盖统计|前置防漏控制|前置控制模块|覆盖总账|末尾机器核查|终极核对与统计|全文总结与对账|当前模块快捷切换)",
    re.IGNORECASE,
)
FORBIDDEN_HEADING_RE = re.compile(
    r"(?:05\s*PPT\+信息图|06\s*演示文稿|并入报告|"
    + bnh.FRONT_SCAFFOLD_HEADING_RE.pattern
    + "|"
    + bnh.TAIL_SCAFFOLD_HEADING_RE.pattern
    + ")",
    re.IGNORECASE,
)
EN_ONLY_RATIONALE = re.compile(r"^(correct|incorrect|rationale|true|false)[.!:\s]*$", re.IGNORECASE)
DOUBLE_ESCAPED_RE = re.compile(r"&amp;(?:amp|lt|gt|quot|#\d+);", re.IGNORECASE)
RESEARCH_CITE_LEAK_RE = re.compile(r"\[\s*cite\s*[:：]\s*\d+(?:\s*[,，\-–—]\s*\d+)*\s*\]", re.IGNORECASE)
THAI_RE = re.compile(r"[\u0E00-\u0E7F]")
NUM_DASH_RANGE_RE = re.compile(
    r"(?<=[\d%⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉])\s*--\s*(?=[\d⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉])"
)
SUB_DOUBLE_MINUS_RE = re.compile(r"(?<=[₀₁₂₃₄₅₆₇₈₉])₋₋(?=[₀₁₂₃₄₅₆₇₈₉])")
ENGLISH_PROSE_RE = re.compile(r"[A-Za-z]{2,}(?:\s+[A-Za-z]{2,}){2,}")

NOTES_A4_WIDTH = 595.28
NOTES_A4_HEIGHT = 841.89
SLIDE_MIN_ASPECT = 1.20
SLIDE_MAX_ASPECT = 2.10


def _strings(node: Any):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)


def _latex_hits(unit: str) -> list[str]:
    hits: list[str] = []
    for pat in (MATH_DOLLAR, MATH_CMD):
        for m in pat.finditer(unit):
            frag = unit[max(0, m.start() - 25):m.end() + 15]
            if pat is MATH_DOLLAR and JS_HINT.search(frag) and "\\" not in m.group(0):
                continue
            hits.append(re.sub(r"\s+", " ", frag)[:100])
    return hits


def check_latex_and_quiz(root: Path, merged_html: Path | None) -> dict[str, Any]:
    latex_issues: list[str] = []
    bare_headings: list[str] = []
    quiz_broken: list[str] = []
    quiz_contradictions: list[str] = []
    english_rationales: list[str] = []
    english_questions: list[str] = []
    english_options: list[str] = []
    thai_hits: list[str] = []
    num_dash_hits: list[str] = []
    sub_double_hits: list[str] = []
    glyph_chars: set[str] = set()
    dup_fig_hashes: list[str] = []
    research_cite_leaks: list[str] = []

    def _scan_text(text: str, label: str, *, collect_glyphs: bool = True) -> None:
        if collect_glyphs:
            glyph_chars.update(ch for ch in text if ord(ch) >= 0x80)
        if THAI_RE.search(text):
            thai_hits.append(label)
        for m in NUM_DASH_RANGE_RE.finditer(text):
            frag = text[max(0, m.start() - 18):m.end() + 18]
            num_dash_hits.append(f"{label}: {re.sub(r'\s+', ' ', frag)[:80]}")
        for m in SUB_DOUBLE_MINUS_RE.finditer(text):
            frag = text[max(0, m.start() - 18):m.end() + 18]
            sub_double_hits.append(f"{label}: {re.sub(r'\s+', ' ', frag)[:80]}")

    folders = sorted(
        [p for p in root.iterdir() if p.is_dir() and re.match(r"^\d+", p.name) and not p.name.startswith("_")]
    )
    for folder in folders:
        rep = folder / "01_报告.md"
        if rep.exists():
            txt = rep.read_text(encoding="utf-8-sig", errors="replace")
            _scan_text(txt, f"{folder.name}/01_报告.md")
            hits = _latex_hits(txt)
            if hits:
                latex_issues.append(f"{folder.name}/01_报告.md ({len(hits)}): {hits[0]}")
            for ln in txt.splitlines():
                hm = re.match(r"^#{1,4}\s+(.+?)\s*$", ln)
                if hm:
                    inner = hm.group(1).strip()
                    bare = inner.replace(".", "").replace("、", "").replace(" ", "")
                    if bare.isdigit():
                        bare_headings.append(f"{folder.name}/01_报告.md: [{inner}]")
        res_md = folder / "07_深度调研.md"
        if res_md.exists():
            rtxt = res_md.read_text(encoding="utf-8-sig", errors="replace")
            _scan_text(rtxt, f"{folder.name}/07_深度调研.md")
            rhits = _latex_hits(rtxt)
            if rhits:
                latex_issues.append(f"{folder.name}/07_深度调研.md ({len(rhits)}): {rhits[0]}")
            for m in RESEARCH_CITE_LEAK_RE.finditer(rtxt):
                research_cite_leaks.append(f"{folder.name}/07_深度调研.md: {m.group(0)}")
            for ln in rtxt.splitlines():
                hm = re.match(r"^#{1,4}\s+(.+?)\s*#*\s*$", ln)
                if hm:
                    inner = hm.group(1).strip()
                    bare = inner.replace(".", "").replace("、", "").replace(" ", "")
                    if bare.isdigit():
                        bare_headings.append(f"{folder.name}/07_深度调研.md: [{inner}]")

        for jf in ("03_思维导图.json", "04_闪卡.json", "05_测验.json"):
            jp = folder / jf
            if not jp.exists() or jp.stat().st_size == 0:
                continue
            try:
                data = json.loads(jp.read_text(encoding="utf-8-sig"))
            except Exception as exc:
                quiz_broken.append(f"{folder.name}/{jf}: invalid JSON ({exc})")
                continue
            for s in _strings(data):
                _scan_text(s, f"{folder.name}/{jf}")
                hits = _latex_hits(s)
                if hits:
                    latex_issues.append(f"{folder.name}/{jf}: {hits[0]}")
                    break
            if jf == "05_测验.json":
                items = data if isinstance(data, list) else (data.get("questions") or [])
                for qi, item in enumerate(items, 1):
                    if not isinstance(item, dict):
                        continue
                    qtype = str(item.get("type") or "")
                    opts = item.get("answerOptions") or item.get("options") or []
                    correct_cnt = sum(1 for o in opts if isinstance(o, dict) and (o.get("isCorrect") or o.get("correct")))
                    if qtype == "multiple_choice" and correct_cnt != 1:
                        quiz_broken.append(f"{folder.name} Q{qi}: multiple_choice correct={correct_cnt}")
                    elif qtype == "multiple_select" and correct_cnt < 2:
                        quiz_broken.append(f"{folder.name} Q{qi}: multiple_select correct={correct_cnt}")
                    elif qtype in ("fill_in_the_blank", "short_answer"):
                        has_ans = bool(
                            item.get("bestAnswer") or item.get("acceptableAnswers") or item.get("answer")
                            or (isinstance(item.get("grading"), dict) and (item["grading"].get("modelAnswer") or item["grading"].get("requiredAttributes")))
                        )
                        if not has_ans:
                            quiz_broken.append(f"{folder.name} Q{qi}: {qtype} missing reference answer")

                    stem = str(item.get("question") or "")
                    if stem and ENGLISH_PROSE_RE.search(stem) and not re.search(r"[\u4e00-\u9fff]", stem):
                        english_questions.append(f"{folder.name} Q{qi}: {stem[:60]}")
                    pos_stem = bool(STEM_POSITIVE.search(stem) and not STEM_NEGATIVE.search(stem))
                    for oi, opt in enumerate(opts, 1):
                        if not isinstance(opt, dict):
                            continue
                        opt_text = str(opt.get("text") or "").strip()
                        if opt_text and ENGLISH_PROSE_RE.search(opt_text) and not re.search(r"[\u4e00-\u9fff]", opt_text):
                            english_options.append(f"{folder.name} Q{qi} O{oi}: {opt_text[:50]}")
                        rat = str(opt.get("rationale") or "").strip()
                        if rat and (EN_ONLY_RATIONALE.match(rat) or (not re.search(r"[\u4e00-\u9fff]", rat) and len(rat) > 25)):
                            english_rationales.append(f"{folder.name} Q{qi} O{oi}: {rat[:50]}")
                        is_ok = bool(opt.get("isCorrect") or opt.get("correct"))
                        if pos_stem and not is_ok and rat and not CONTRAST.search(rat) and ENDORSE.search(rat):
                            quiz_contradictions.append(f"{folder.name} Q{qi} O{oi}: {rat[:50]}")

        fig_dir = folder / "07_图解"
        if fig_dir.exists():
            seen_h: dict[str, str] = {}
            for png in sorted(fig_dir.glob("fig_*.png")):
                dig = hashlib.sha256(png.read_bytes()).hexdigest()
                if dig in seen_h:
                    dup_fig_hashes.append(f"{folder.name}: {seen_h[dig]} == {png.name}")
                else:
                    seen_h[dig] = png.name

    broken_imgs: list[str] = []
    forbidden_cards: list[str] = []
    forbidden_07_refs: list[str] = []
    forbidden_html_labels: list[str] = []
    double_escaped: list[str] = []
    html_targets = list(root.glob("[0-9][0-9]*/00_交互式笔记.html"))
    if merged_html and merged_html.exists():
        html_targets.append(merged_html)

    for hp in html_targets:
        htxt = hp.read_text(encoding="utf-8-sig", errors="replace")
        # Check headings in HTML body (outside script)
        no_script = re.sub(r"<script\b[^>]*>.*?</script>", "", htxt, flags=re.S | re.I)
        _scan_text(re.sub(r"<[^>]+>", " ", no_script), hp.name, collect_glyphs=False)
        for m in re.finditer(r"<(h[1-4])\b[^>]*>(.*?)</\1>", no_script, flags=re.S | re.I):
            inner = re.sub(r"<[^>]+>", "", m.group(2)).strip()
            bare = inner.replace(".", "").replace("、", "").replace(" ", "")
            if bare.isdigit() or (len(inner) <= 1 and not re.search(r"[\u4e00-\u9fffA-Za-z]", inner)):
                bare_headings.append(f"{hp.name}: {m.group(1)}=[{inner}]")
        hits = _latex_hits(no_script)
        if hits:
            latex_issues.append(f"{hp.name}: {hits[0]}")
        if DOUBLE_ESCAPED_RE.search(no_script):
            double_escaped.append(hp.name)
        for m in RESEARCH_CITE_LEAK_RE.finditer(no_script):
            research_cite_leaks.append(f"{hp.name}: {m.group(0)}")
        if merged_html and hp.resolve() == merged_html.resolve():
            for m in FORBIDDEN_INFO_RE.finditer(htxt):
                forbidden_cards.append(m.group(0))
            for m in FORBIDDEN_07_RE.finditer(htxt):
                forbidden_07_refs.append(m.group(0))
            for m in FORBIDDEN_SCAFFOLD_RE.finditer(no_script):
                forbidden_html_labels.append(m.group(0))
            for m in re.finditer(
                r"<(?:h[1-6]|a\b[^>]*class=[\"'][^\"']*(?:knowledge-link|toc-h\d))[^>]*>(.*?)</(?:h[1-6]|a)>",
                no_script,
                flags=re.S | re.I,
            ):
                inner_txt = html_lib.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
                if inner_txt and FORBIDDEN_HEADING_RE.search(inner_txt):
                    forbidden_html_labels.append(inner_txt[:80])
            data_m = re.search(r'<script id="data"[^>]*>(.*?)</script>', htxt, flags=re.S | re.I)
            if data_m:
                try:
                    sources_json = json.loads(data_m.group(1))
                    def _walk_graph(node: Any) -> None:
                        if isinstance(node, dict):
                            nm = str(node.get("name") or node.get("title") or "").strip()
                            if nm and FORBIDDEN_HEADING_RE.search(nm):
                                forbidden_html_labels.append(f"graph:{nm[:60]}")
                            for ch in node.get("children") or []:
                                _walk_graph(ch)
                    for src_obj in (sources_json if isinstance(sources_json, list) else []):
                        if isinstance(src_obj, dict) and src_obj.get("graph"):
                            _walk_graph(src_obj["graph"])
                except Exception:
                    pass
            for js_const in ("REPORT_HEADINGS", "MINDMAP"):
                marker = f"const {js_const} ="
                m_idx = htxt.find(marker)
                if m_idx < 0:
                    continue
                j_start = m_idx + len(marker)
                while j_start < len(htxt) and htxt[j_start].isspace():
                    j_start += 1
                try:
                    js_val, _ = json.JSONDecoder().raw_decode(htxt, j_start)
                    def _walk_classic(node: Any) -> None:
                        if isinstance(node, dict):
                            nm = str(node.get("text") or node.get("name") or node.get("title") or "").strip()
                            if nm and FORBIDDEN_HEADING_RE.search(nm):
                                forbidden_html_labels.append(f"{js_const}:{nm[:60]}")
                            for ch in node.get("children") or []:
                                _walk_classic(ch)
                        elif isinstance(node, list):
                            for item in node:
                                _walk_classic(item)
                    _walk_classic(js_val)
                except Exception:
                    pass
            for m in re.finditer(r'<img\b[^>]*?\bsrc=["\']([^"\']+)["\']', no_script, flags=re.I):
                src = html_lib.unescape(m.group(1)).strip()
                if re.match(r"^(https?:|data:|file:)", src, re.I):
                    continue
                target = (hp.parent / unquote(src.split("#", 1)[0].split("?", 1)[0])).resolve()
                if not target.exists():
                    broken_imgs.append(f"{hp.name}: {src}")

    unsafe_glyphs: list[str] = []
    for ch in sorted(glyph_chars):
        cp = ord(ch)
        if 0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF:
            continue
        if 0x2070 <= cp <= 0x209F:  # PDF 渲染层转 <super>/<sub>
            continue
        if ch in glyph_safety.MISSING_MAP:  # 渲染层已归一化
            continue
        if font_coverage.is_missing(ch) or font_coverage.is_missing(ch, bold=True):
            unsafe_glyphs.append(f"U+{cp:04X} {ch}")

    return {
        "latex_residue_count": len(latex_issues),
        "latex_samples": latex_issues[:10],
        "bare_digit_headings": len(bare_headings),
        "bare_heading_samples": bare_headings[:10],
        "quiz_structure_errors": len(quiz_broken),
        "quiz_structure_samples": quiz_broken[:10],
        "quiz_contradictions": len(quiz_contradictions),
        "quiz_contradiction_samples": quiz_contradictions[:10],
        "english_only_rationales": len(english_rationales),
        "english_rationale_samples": english_rationales[:10],
        "english_only_questions": len(english_questions),
        "english_question_samples": english_questions[:10],
        "english_only_options": len(english_options),
        "english_option_samples": english_options[:10],
        "thai_char_hits": len(thai_hits),
        "thai_char_samples": thai_hits[:10],
        "double_dash_ranges": len(num_dash_hits),
        "double_dash_samples": num_dash_hits[:10],
        "double_subscript_minus": len(sub_double_hits),
        "double_subscript_samples": sub_double_hits[:10],
        "unsafe_glyphs": len(unsafe_glyphs),
        "unsafe_glyph_samples": unsafe_glyphs[:20],
        "duplicate_diagram_hashes": len(dup_fig_hashes),
        "duplicate_diagram_samples": dup_fig_hashes[:10],
        "forbidden_local_card_refs": len(forbidden_cards),
        "forbidden_07_diagram_refs": len(forbidden_07_refs),
        "forbidden_07_diagram_samples": forbidden_07_refs[:10],
        "forbidden_html_labels": len(forbidden_html_labels),
        "forbidden_html_label_samples": forbidden_html_labels[:10],
        "broken_images": len(broken_imgs),
        "broken_image_samples": broken_imgs[:10],
        "double_escaped_entities": len(double_escaped),
        "double_escaped_samples": double_escaped[:10],
        "research_citation_leaks": len(research_cite_leaks),
        "research_citation_leak_samples": research_cite_leaks[:10],
    }


def check_pdf(pdf_path: Path, *, forbid_reportlab: bool = False) -> dict[str, Any]:
    with fitz.open(pdf_path) as doc:
        pages = len(doc)
        toc = doc.get_toc()
        levels = sorted({row[0] for row in toc})
        toc_pages = [row[2] for row in toc]
        toc_titles = [str(row[1]) for row in toc]
        flat_module_toc = bool(
            toc
            and all(row[0] == 1 for row in toc)
            and len(set(toc_pages)) == len(toc_pages)
            and all(
                any(marker in t for t in toc_titles)
                for marker in (
                    "01 报告",
                    "02 知识点",
                    "03 思维导图",
                    "04 测试+闪卡",
                    "05 信息图",
                )
            )
        )
        pagemode = doc.xref_get_key(doc.pdf_catalog(), "PageMode")
        page_widths = sorted({round(doc[i].rect.width, 1) for i in range(pages)})
        page_sizes: dict[str, int] = {}
        for i in range(pages):
            rect = doc[i].rect
            key = f"{round(rect.width, 1)}x{round(rect.height, 1)}"
            page_sizes[key] = page_sizes.get(key, 0) + 1
        rl_pages = 0
        blank_mindmap_pages: list[int] = []
        blank_slide_pages: list[int] = []
        empty_info_pages: list[int] = []
        forbidden_toc_labels: list[str] = []
        non_monotonic_toc: list[str] = []
        notes_layout: dict[str, Any] = {}

        prev_pg = 0
        prev_title = ""
        for lvl, ttl, pg in toc:
            if pg < prev_pg:
                non_monotonic_toc.append(f"{prev_title}(p.{prev_pg}) -> {ttl}(p.{pg})")
            if FORBIDDEN_HEADING_RE.search(ttl):
                forbidden_toc_labels.append(f"{ttl}(p.{pg})")
            prev_pg = pg
            prev_title = ttl

        if not forbid_reportlab:
            a4_page_count = 0
            slide_pages: list[int] = []
            unexpected_page_sizes: list[str] = []
            for i in range(pages):
                rect = doc[i].rect
                aspect = (rect.width / rect.height) if rect.height > 0 else 0.0
                is_a4 = (
                    abs(rect.width - NOTES_A4_WIDTH) <= 0.8
                    and abs(rect.height - NOTES_A4_HEIGHT) <= 0.8
                )
                is_slide = (
                    abs(rect.width - NOTES_A4_WIDTH) <= 0.8
                    and 120.0 <= rect.height < (NOTES_A4_HEIGHT - 10.0)
                    and SLIDE_MIN_ASPECT <= aspect <= SLIDE_MAX_ASPECT
                )
                if is_a4:
                    a4_page_count += 1
                    txt = doc[i].get_text("text")
                    if "暂无原版信息图" in txt and len(doc[i].get_images()) == 0:
                        empty_info_pages.append(i + 1)
                elif is_slide:
                    slide_pages.append(i + 1)
                    if (
                        len(doc[i].get_images()) == 0
                        and len(doc[i].get_drawings()) == 0
                        and not doc[i].get_text("text").strip()
                    ):
                        blank_slide_pages.append(i + 1)
                else:
                    unexpected_page_sizes.append(f"p{i + 1}:{rect.width:.1f}x{rect.height:.1f}")
            slide_aspect_ok = all(
                doc[p - 1].rect.height > 0
                and SLIDE_MIN_ASPECT <= (doc[p - 1].rect.width / doc[p - 1].rect.height) <= SLIDE_MAX_ASPECT
                for p in slide_pages
            )
            notes_layout = {
                "a4_page_count": a4_page_count,
                "slide_page_count": len(slide_pages),
                "slide_pages": slide_pages,
                "unexpected_page_sizes": unexpected_page_sizes,
                "slide_aspect_16_9": slide_aspect_ok,
                "layout_contract_ok": not unexpected_page_sizes and slide_aspect_ok,
            }
        if forbid_reportlab:
            prod = str((doc.metadata or {}).get("producer") or "").lower()
            if "reportlab" in prod:
                rl_pages = pages
            else:
                for i in range(pages):
                    if any("reportlab" in str(f).lower() for f in doc[i].get_fonts()):
                        rl_pages += 1
            for i in range(pages):
                if (
                    len(doc[i].get_images()) == 0
                    and len(doc[i].get_drawings()) == 0
                    and not doc[i].get_text("text").strip()
                ):
                    blank_slide_pages.append(i + 1)
        else:
            for i in range(pages):
                txt = doc[i].get_text("text")
                if "真实思维导图" in txt and "结构：" not in txt and "目录索引" not in txt:
                    if len(doc[i].get_drawings()) < 15:
                        blank_mindmap_pages.append(i + 1)
                elif "03 思维导图｜" in txt and "暂无思维导图数据" not in txt:
                    if len(doc[i].get_drawings()) < 5:
                        blank_mindmap_pages.append(i + 1)
        return {
            "path": str(pdf_path),
            "pages": pages,
            "toc_count": len(toc),
            "toc_levels": levels,
            "toc_unique_pages": len(set(toc_pages)) == len(toc_pages),
            "flat_module_toc": flat_module_toc,
            "page_widths": page_widths,
            "uniform_page_width": len(page_widths) <= 1,
            "page_sizes": page_sizes,
            **notes_layout,
            "pagemode": str(pagemode[1]) if pagemode else "",
            "sidebar_hidden_by_default": str(pagemode[1]) != "/UseOutlines",
            "use_outlines": str(pagemode[1]) == "/UseOutlines",
            "reportlab_pages": rl_pages,
            "blank_mindmap_pages": blank_mindmap_pages,
            "blank_slide_pages": blank_slide_pages,
            "empty_info_pages": empty_info_pages,
            "forbidden_toc_labels": forbidden_toc_labels,
            "non_monotonic_toc": non_monotonic_toc,
        }


def _html_nav_tree(html_text: str) -> list[tuple[str, list[str]]]:
    """Extract the merged HTML left directory: source label -> module labels."""
    import html as _html
    import re as _re

    tree: list[tuple[str, list[str]]] = []
    pattern = _re.compile(
        r'<div class="nav-source"[^>]*>.*?<a class="nav-link"[^>]*>(.*?)</a>'
        r'<div class="nav-children">(.*?)</div></div>',
        _re.S,
    )
    for match in pattern.finditer(html_text):
        source = _html.unescape(_re.sub(r"<[^>]+>", "", match.group(1))).strip()
        children: list[str] = []
        for raw in _re.findall(r'<button class="nav-child"[^>]*>(.*?)</button>', match.group(2), _re.S):
            text = _re.sub(r'<span class="module-count">.*', "", raw)
            children.append(_html.unescape(_re.sub(r"<[^>]+>", "", text)).strip())
        tree.append((source, children))
    return tree


def check_nav_parity(merged_html: Path, pdf_path: Path) -> dict[str, Any]:
    """Hard gate: the HTML left directory and the PDF bookmarks must be identical."""
    import fitz

    html_text = merged_html.read_text(encoding="utf-8-sig", errors="replace")
    html_tree = _html_nav_tree(html_text)
    with fitz.open(pdf_path) as doc:
        toc = doc.get_toc()
    pdf_tree: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for level, title, _page in toc:
        if level == 1:
            current = (str(title), [])
            pdf_tree.append(current)
        elif level == 2 and current is not None:
            current[1].append(str(title))
    identical = bool(html_tree) and html_tree == pdf_tree
    return {
        "identical": identical,
        "html_sources": len(html_tree),
        "pdf_sources": len(pdf_tree),
        "html_tree": html_tree,
        "pdf_tree": pdf_tree,
    }


def check_pptx(pptx_path: Path) -> dict[str, Any]:
    prs = Presentation(str(pptx_path))
    total = len(prs.slides)
    missing_notes = 0
    for s in prs.slides:
        txt = (s.notes_slide.notes_text_frame.text if s.has_notes_slide else "").strip()
        if "来源" not in txt or "原页码" not in txt:
            missing_notes += 1
    return {
        "path": str(pptx_path),
        "slides": total,
        "width_in": round(prs.slide_width.inches, 3),
        "height_in": round(prs.slide_height.inches, 3),
        "missing_provenance_notes": missing_notes,
    }


def check_apkg(apkg_path: Path) -> dict[str, Any]:
    with zipfile.ZipFile(apkg_path, "r") as zf:
        names = set(zf.namelist())
        db_name = "collection.anki21" if "collection.anki21" in names else "collection.anki2"
        if db_name not in names or "media" not in names:
            return {"path": str(apkg_path), "valid": False, "error": "missing collection db or media"}
        with tempfile.TemporaryDirectory() as td:
            extracted = Path(zf.extract(db_name, td))
            conn = sqlite3.connect(str(extracted))
            cur = conn.cursor()
            notes = cur.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
            cards = cur.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
            col_row = cur.execute("SELECT decks, models FROM col").fetchone()
            raw_flds = [r[0] for r in cur.execute("SELECT flds FROM notes").fetchall()]
            conn.close()
            latex_notes = sum(1 for f in raw_flds if _latex_hits(f))
            return {
                "path": str(apkg_path),
                "valid": True,
                "notes": notes,
                "cards": cards,
                "decks": len(json.loads(col_row[0])),
                "models": len(json.loads(col_row[1])),
                "latex_notes": latex_notes,
            }


def check_playwright_html(merged_html: Path) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright  # type: ignore

    console_errors: list[str] = []
    page_errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 1366, "height": 900})
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.goto(merged_html.resolve().as_uri(), wait_until="load", timeout=60000)
            page.wait_for_timeout(600)

            body_text = page.inner_text("body")
            rendered_latex = len(_latex_hits(body_text))
            forbidden_dom_hits = page.locator(".bottom-dock, .module-dock").count()
            if FORBIDDEN_SCAFFOLD_RE.search(body_text):
                forbidden_dom_hits += 1
            forbidden_dom_hits += page.evaluate(
                """(patternSrc) => {
                    const re = new RegExp(patternSrc, 'i');
                    let hits = 0;
                    document.querySelectorAll('h1,h2,h3,h4,h5,h6,.knowledge-link,.toc a,.nav-child').forEach(el => {
                        if (re.test(el.textContent || '')) hits++;
                    });
                    return hits;
                }""",
                FORBIDDEN_HEADING_RE.pattern,
            )

            presentation_forbidden_tags = page.locator(
                '.page .module-tags, .module-tag, [data-module="slides"] .module-tag, [data-module="slides"] .module-tags, [data-pane="slides"] .module-tags'
            ).count()
            slide_frames = page.locator('iframe.slide-frame[title="演示文稿"]').count()
            if slide_frames == 0:
                slide_frames = page.locator('[data-pane="slides"] iframe[title="演示文稿"]').count()
            if slide_frames > 0:
                page.evaluate("() => { if(typeof setModule === 'function'){ setModule(1, 'slides'); } else if(typeof activateTab === 'function'){ activateTab('slides'); } }")
                page.wait_for_timeout(200)
                frame = page.locator('iframe.slide-frame[title="演示文稿"]').first
                if frame.count() == 0:
                    frame = page.locator('[data-pane="slides"] iframe[title="演示文稿"]').first
                box = frame.bounding_box() or {}
                slide_frame_ok = bool(box.get("width", 0) >= 900 and box.get("height", 0) >= 500)
            else:
                slide_frame_ok = False

            # Switch to mindmap and verify SVG nodes; supports both merged and classic shells.
            classic = page.locator('[data-pane="mindmap"]').count() > 0
            if classic:
                page.evaluate("() => activateTab('mindmap')")
                page.wait_for_timeout(800)
                svg_nodes = page.locator('[data-pane="mindmap"] svg .mm-node').count()
                tip_text = ""
                status = page.locator('[data-pane="mindmap"] .module-status')
                if status.count() > 0:
                    tip_text = status.first.inner_text()
            else:
                page.evaluate("() => setModule(1, 'diagrams')")
                page.wait_for_timeout(200)
                svg_nodes = page.locator("#graph1 svg g.node").count()
                tip_text = ""
                if svg_nodes > 0:
                    page.locator("#graph1 svg g.node").first.click(force=True)
                    page.wait_for_timeout(150)
                    tip_text = page.locator("#graph1 .focus-tip").inner_text()

            # Check popupDeck modal + Escape close if available
            modal_ok = True
            if not classic and page.locator("#p1 .btn-popup").count() > 0:
                page.evaluate("() => setModule(1, 'mixed')")
                page.wait_for_timeout(150)
                page.locator("#p1 .btn-popup").first.click()
                page.wait_for_timeout(150)
                opened = page.locator(".deck-modal").count() == 1
                page.keyboard.press("Escape")
                page.wait_for_timeout(150)
                closed = page.locator(".deck-modal").count() == 0
                modal_ok = opened and closed
        finally:
            browser.close()

    return {
        "html": str(merged_html),
        "console_errors": len(console_errors),
        "page_errors": len(page_errors),
        "svg_nodes_p1": svg_nodes,
        "mindmap_tip": tip_text,
        "modal_roundtrip_ok": modal_ok,
        "presentation_forbidden_tags": presentation_forbidden_tags,
        "slide_frame_count": slide_frames,
        "slide_frame_ok": slide_frame_ok,
        "forbidden_dom_hits": forbidden_dom_hits,
        "rendered_dom_latex": rendered_latex,
    }


def evaluate_report(report: dict[str, Any]) -> tuple[bool, list[str]]:
    passed = True
    failures: list[str] = []
    content_res = report.get("content") or {}
    for key in (
        "latex_residue_count",
        "bare_digit_headings",
        "quiz_structure_errors",
        "quiz_contradictions",
        "english_only_rationales",
        "thai_char_hits",
        "double_dash_ranges",
        "double_subscript_minus",
        "unsafe_glyphs",
        "duplicate_diagram_hashes",
        "forbidden_local_card_refs",
        "forbidden_07_diagram_refs",
        "forbidden_html_labels",
        "broken_images",
        "double_escaped_entities",
        "research_citation_leaks",
    ):
        if content_res.get(key, 0) > 0:
            passed = False
            failures.append(f"content.{key}={content_res[key]}")

    pdf_res = report.get("merged_pdf")
    if pdf_res is not None:
        if (
            pdf_res.get("pages", 0) == 0
            or not pdf_res.get("sidebar_hidden_by_default")
            or not pdf_res.get("toc_unique_pages")
            or pdf_res.get("toc_count", 0) < 3
            or not pdf_res.get("uniform_page_width")
            or not pdf_res.get("layout_contract_ok")
            or pdf_res.get("blank_mindmap_pages")
            or pdf_res.get("blank_slide_pages")
            or pdf_res.get("empty_info_pages")
            or pdf_res.get("forbidden_toc_labels")
            or pdf_res.get("non_monotonic_toc")
        ):
            passed = False
            failures.append("merged_pdf locked layout/outline/whitespace/forbidden-label check failed")
        if pdf_res.get("slide_page_count", 0) == 0:
            passed = False
            failures.append("merged_pdf.slide_page_count=0 (notes PDF must embed presentation pages)")

    parity = report.get("nav_parity")
    if parity is not None and not parity.get("identical"):
        passed = False
        failures.append("nav_parity: HTML left directory != PDF bookmarks")

    spdf_res = report.get("official_slide_pdf")
    if spdf_res is not None:
        if (
            spdf_res.get("pages", 0) == 0
            or spdf_res.get("reportlab_pages", 0) > 0
            or not spdf_res.get("sidebar_hidden_by_default")
            or not spdf_res.get("uniform_page_width")
            or not spdf_res.get("toc_unique_pages")
            or spdf_res.get("toc_count", 0) == 0
            or spdf_res.get("blank_slide_pages")
            or spdf_res.get("forbidden_toc_labels")
            or spdf_res.get("non_monotonic_toc")
        ):
            passed = False
            failures.append("official_slide_pdf ReportLab/uniform-width/outline check failed")

    spptx_res = report.get("official_slide_pptx")
    if spptx_res is not None:
        if spptx_res.get("slides", 0) == 0 or spptx_res.get("missing_provenance_notes", 0) > 0:
            passed = False
            failures.append("official_slide_pptx notes/slides check failed")

    apkg_res = report.get("apkg")
    if apkg_res is not None:
        if not apkg_res.get("valid") or apkg_res.get("notes", 0) == 0 or apkg_res.get("latex_notes", 0) > 0:
            passed = False
            failures.append("apkg integrity/latex check failed")

    pw_res = report.get("playwright")
    if pw_res is not None:
        if (
            pw_res.get("console_errors", 0) > 0
            or pw_res.get("page_errors", 0) > 0
            or pw_res.get("svg_nodes_p1", 0) == 0
            or not pw_res.get("modal_roundtrip_ok")
            or pw_res.get("presentation_forbidden_tags", 0) > 0
            or pw_res.get("slide_frame_count", 0) == 0
            or not pw_res.get("slide_frame_ok", False)
            or pw_res.get("forbidden_dom_hits", 0) > 0
            or pw_res.get("rendered_dom_latex", 0) > 0
        ):
            passed = False
            failures.append("playwright live DOM / presentation layout check failed")

    return passed, failures


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True, help="批产根目录")
    ap.add_argument("--html", type=Path, default=None, help="合并 HTML 路径")
    ap.add_argument("--pdf", type=Path, default=None, help="合并 PDF 阅读版路径")
    ap.add_argument("--slide-pdf", type=Path, default=None, help="官方 PPT 合并 PDF 路径")
    ap.add_argument("--slide-pptx", type=Path, default=None, help="官方演示文稿合并 PPTX 路径")
    ap.add_argument("--apkg", type=Path, default=None, help="Anki .apkg 路径")
    ap.add_argument("--playwright", action="store_true", help="启动无头 Chromium 做真实 DOM/D3/弹窗实测")
    ap.add_argument("--json-out", type=Path, default=None, help="输出审计 JSON 报告")
    args = ap.parse_args()

    root = args.root.resolve()
    report: dict[str, Any] = {"root": str(root), "passed": True, "failures": []}

    content_res = check_latex_and_quiz(root, args.html)
    report["content"] = content_res
    if args.pdf and args.pdf.exists():
        report["merged_pdf"] = check_pdf(args.pdf)
    if args.html and args.html.exists() and args.pdf and args.pdf.exists():
        report["nav_parity"] = check_nav_parity(args.html, args.pdf)
    if args.slide_pdf and args.slide_pdf.exists():
        report["official_slide_pdf"] = check_pdf(args.slide_pdf, forbid_reportlab=True)
    if args.slide_pptx and args.slide_pptx.exists():
        report["official_slide_pptx"] = check_pptx(args.slide_pptx)
    if args.apkg and args.apkg.exists():
        report["apkg"] = check_apkg(args.apkg)
    if args.playwright and args.html and args.html.exists():
        report["playwright"] = check_playwright_html(args.html)

    passed, failures = evaluate_report(report)
    report["passed"] = passed
    report["failures"] = failures
    content = report.get("content") or {}
    report["warnings"] = []
    if content.get("english_only_questions", 0):
        report["warnings"].append(
            f"content.english_only_questions={content['english_only_questions']} (题干为英文，未计入硬失败)"
        )
    if content.get("english_only_options", 0):
        report["warnings"].append(
            f"content.english_only_options={content['english_only_options']} (选项为英文，未计入硬失败)"
        )

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
