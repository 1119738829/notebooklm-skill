#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Merge multi-source NotebookLM deliverables into one offline interactive SPA HTML."""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _runtime as rt

rt.configure_stdio()

try:
    import latex_guard as _latex_guard
except Exception as _exc:  # noqa: BLE001
    _latex_guard = None
    print(f"WARN latex_guard unavailable: {_exc}", flush=True)

import build_note_html as bnh
import nav_contract

D3_FILES = (
    "d3-dispatch.min.js",
    "d3-drag.min.js",
    "d3-array.min.js",
    "d3-path.min.js",
    "d3-selection.min.js",
    "d3-timer.min.js",
    "d3-ease.min.js",
    "d3-transition.min.js",
    "d3-shape.min.js",
    "d3-color.min.js",
    "d3-interpolate.min.js",
    "d3-hierarchy.min.js",
    "d3-zoom.min.js",
)

LOCAL_CARD_RE = re.compile(r"^第\d+组(?:[_\-.].*)?\.png$", re.IGNORECASE)
RESEARCH_REPORT = "07_深度调研.md"
RESEARCH_SOURCES = "07_引用来源.json"


def rel_url(target: Path, base_dir: Path) -> str:
    rel = os.path.relpath(str(target), str(base_dir)).replace("\\", "/")
    return "/".join(quote(seg, safe="-_.~") for seg in rel.split("/"))


def infer_group_name(folder: Path, state_item: dict[str, Any] | None) -> str:
    if state_item and str(state_item.get("group") or "").strip():
        return str(state_item["group"]).strip()
    stem = re.sub(r"^\d+[_\-\s]+", "", folder.name)
    stem = re.sub(r"\d+$", "", stem).strip(" _-")
    return stem or "学习专题"


def infer_short_title(folder: Path, state_item: dict[str, Any] | None) -> str:
    if state_item and str(state_item.get("short_title") or "").strip():
        return str(state_item["short_title"]).strip()
    m = re.match(r"^(\d+)[_\-\s]+(.+)$", folder.name)
    if m:
        return f"{int(m.group(1)):02d} {m.group(2)}"
    return folder.name


def infer_report_title(md_text: str, folder: Path, state_item: dict[str, Any] | None) -> str:
    for ln in md_text.splitlines():
        m = re.match(r"^#\s+(.+?)\s*$", ln)
        if m:
            return m.group(1).strip()
    if state_item and str(state_item.get("title") or "").strip():
        return str(state_item["title"]).strip()
    return infer_short_title(folder, state_item)


class MergedMarkdownRenderer(bnh.MarkdownRenderer):
    def __init__(self, source_dir: Path, out_dir: Path, doc_idx: int) -> None:
        super().__init__()
        self.source_dir = source_dir
        self.out_dir = out_dir
        self.doc_idx = doc_idx

    def link(self, match: re.Match) -> str:
        bang, label, target, title = match.groups()
        label_esc = bnh.htmlescape(label)
        title_attr = f' title="{bnh.htmlescape(title)}"' if title else ""
        if bang:
            if not re.match(r"^(https?:|data:|file:)", target, re.IGNORECASE):
                candidates = [
                    (self.source_dir / target).resolve(),
                    (self.source_dir / "06_信息图" / Path(target).name).resolve(),
                ]
                for cand in candidates:
                    if cand.exists():
                        target = rel_url(cand, self.out_dir)
                        break
            return f'<img src="{bnh.htmlescape(target)}" alt="{label_esc}"{title_attr}>'
        if target.startswith("#"):
            return f'<a href="{bnh.htmlescape(target)}"{title_attr}>{label_esc}</a>'
        return f'<a href="{bnh.htmlescape(target)}" target="_blank" rel="noopener"{title_attr}>{label_esc}</a>'

    def render_with_anchors(self, markdown: str) -> tuple[str, list[dict[str, Any]]]:
        body_html, _raw_headings = self.render(markdown)
        headings: list[dict[str, Any]] = []
        pos = 0

        def _replace_h(m: re.Match) -> str:
            nonlocal pos
            tag, _old_id, title_attr, inner = m.groups()
            anchor = f"doc{self.doc_idx}-h{pos}"
            pos += 1
            level = int(tag[1])
            txt = html_lib.unescape(re.sub(r"<[^>]+>", "", inner)).strip()
            headings.append({"level": level, "text": txt, "anchor": anchor})
            return f'<{tag} id="{anchor}" data-heading="{title_attr}">{inner}</{tag}>'

        rewritten = re.sub(
            r'<(h[1-6])\s+id="([^"]+)"\s+data-heading="([^"]*)">(.*?)</\1>',
            _replace_h,
            body_html,
            flags=re.S,
        )
        return rewritten, headings


def build_graph_from_mindmap(
    mm_norm: dict[str, Any],
    headings: list[dict[str, Any]],
    fallback_title: str,
) -> dict[str, Any]:
    counter = [0]

    def _best_target(label: str) -> str:
        best_score = 0.0
        best_anchor = headings[0]["anchor"] if headings else ""
        for h in headings:
            score = bnh.fuzzy_score(label, h["text"])
            if score > best_score:
                best_score = score
                best_anchor = h["anchor"]
        return best_anchor

    def _convert(node: dict[str, Any], level: int) -> dict[str, Any]:
        nid = f"n{counter[0]:03d}"
        counter[0] += 1
        name = str(node.get("name") or fallback_title).strip() or fallback_title
        children_raw = node.get("children") or []
        children = [_convert(c, level + 1) for c in children_raw if isinstance(c, dict)]
        return {
            "name": name,
            "level": level,
            "id": nid,
            "target": _best_target(name),
            "children": children,
        }

    if mm_norm and mm_norm.get("name"):
        return _convert(mm_norm, 1)

    root: dict[str, Any] = {
        "name": fallback_title,
        "level": 1,
        "id": "n000",
        "target": headings[0]["anchor"] if headings else "",
        "children": [],
    }
    stack: list[dict[str, Any]] = [root]
    idx = 1
    for h in headings:
        if h["level"] == 1 and idx == 1:
            root["name"] = h["text"]
            root["target"] = h["anchor"]
            continue
        lv = max(2, min(6, int(h["level"])))
        node = {"name": h["text"], "level": lv, "id": f"n{idx:03d}", "target": h["anchor"], "children": []}
        idx += 1
        while len(stack) > 1 and stack[-1]["level"] >= lv:
            stack.pop()
        stack[-1]["children"].append(node)
        stack.append(node)
    return root


def _is_forbidden_heading_text(text: str) -> bool:
    return bnh.is_scaffold_heading(text)


def _strip_graph_nodes(node: dict[str, Any], predicate) -> dict[str, Any]:
    node["children"] = [
        _strip_graph_nodes(child, predicate)
        for child in (node.get("children") or [])
        if isinstance(child, dict) and not predicate(str(child.get("name") or child.get("title") or ""))
    ]
    return node


def _filter_graph_targets(node: dict[str, Any], anchors: set[str]) -> dict[str, Any]:
    target = str(node.get("target") or "")
    if target and target not in anchors:
        node["target"] = next(iter(anchors), "")
    for child in node.get("children") or []:
        if isinstance(child, dict):
            _filter_graph_targets(child, anchors)
    return node


def collect_visuals(source_dir: Path, out_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    originals: list[dict[str, Any]] = []
    info_dir = source_dir / "06_信息图"
    if info_dir.exists():
        for img in sorted(info_dir.iterdir()):
            if not img.is_file() or img.suffix.lower() not in bnh.IMAGE_SUFFIXES:
                continue
            if LOCAL_CARD_RE.match(img.name):
                continue
            if not img.name.startswith("00_原版"):
                continue
            originals.append({
                "file": img.name,
                "src": rel_url(img, out_dir),
                "title": "原版云端信息图" if img.name.startswith("00_原版") else img.stem,
            })

    return originals, []


def count_pdf_pages(pdf_path: Path) -> int:
    if not pdf_path.exists() or pdf_path.stat().st_size == 0:
        return 0
    try:
        import fitz  # type: ignore
        with fitz.open(pdf_path) as doc:
            return len(doc)
    except Exception:
        return 1


def load_research_report(source_dir: Path) -> str:
    """Return the deep-research reading copy; never loads 07_引用来源.json."""
    path = source_dir / RESEARCH_REPORT
    if not path.exists() or path.stat().st_size == 0:
        return ""
    return bnh.strip_reference_matter(bnh.read_text(path))


def render_knowledge_tree(headings: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for h in headings:
        indent = "  " * max(0, int(h["level"]) - 1)
        lines.append(f'{indent}<a class="knowledge-link" href="#{h["anchor"]}">{bnh.htmlescape(h["text"])}</a>')
    return "\n".join(lines) or "<span>（暂无章节索引）</span>"


def render_static_mixed(flashcards: list[dict[str, str]], quiz: list[dict[str, Any]]) -> str:
    total = len(flashcards) + len(quiz)
    if total == 0:
        return '<div class="empty-state"><b>未生成 / 暂无闪卡与测验数据</b></div>'
    parts = [
        f'<div class="static-study-intro">静态问答版：全部 {total} 题已直接展开；每题按“问题 → 选项（正确项绿色高亮并附逐项解析） → 独立答案框 → 独立解析框”排列。</div>'
    ]
    seq = 0
    for card in flashcards:
        seq += 1
        q = bnh.htmlescape(card.get("front") or "")
        a = bnh.htmlescape(card.get("back") or "")
        exp = bnh.htmlescape(card.get("explanation") or "")
        hint = bnh.htmlescape(card.get("hint") or "")
        parts.append(
            f'<article class="static-study-card flash">'
            f'<header><span class="study-type flash">闪卡</span><b>{seq:03d}</b></header>'
            f'<div class="study-question">{q}</div>'
            f'<div class="study-answer"><b>参考答案</b><p>{a}</p></div>'
            + (f'<div class="study-explain"><b>解析</b><p>{exp}</p></div>' if exp else "")
            + (f'<div class="study-hint"><b>提示</b><p>{hint}</p></div>' if hint else "")
            + "</article>"
        )
    type_map = {
        "multiple_choice": "单选题",
        "multiple_select": "多选题",
        "fill_in_the_blank": "填空题",
        "short_answer": "简答题",
    }
    for q in quiz:
        seq += 1
        qtype_cn = type_map.get(q.get("type") or "", str(q.get("type") or "测验题"))
        stem = bnh.htmlescape(q.get("question") or "")
        opts = q.get("options") or []
        opt_blocks: list[str] = []
        if opts:
            for opt in opts:
                is_ok = bool(opt.get("correct"))
                cls = "correct" if is_ok else "wrong"
                badge = '<span class="correct-badge">（正确答案）</span>' if is_ok else ""
                rat = bnh.htmlescape(opt.get("rationale") or "")
                rat_label = "正确项" if is_ok else "干扰项"
                rat_html = f'<div class="study-option-analysis"><i>{rat_label}</i>{rat}</div>' if rat else ""
                opt_blocks.append(
                    f'<div class="study-option {cls}">'
                    f'<div class="study-option-main"><b>{bnh.htmlescape(opt.get("letter") or "")}</b>'
                    f'<span>{bnh.htmlescape(opt.get("text") or "")}{badge}</span></div>'
                    f'{rat_html}</div>'
                )
        else:
            opt_blocks.append(
                '<div class="study-option short-answer"><div class="study-option-main"><b>主观题</b><span>请依据参考答案与解析作答。</span></div></div>'
            )
        ans = bnh.htmlescape(q.get("answer") or "见解析")
        exp = bnh.htmlescape(q.get("explanation") or "")
        hint = bnh.htmlescape(q.get("hint") or "")
        parts.append(
            f'<article class="static-study-card quiz">'
            f'<header><span class="study-type quiz">{bnh.htmlescape(qtype_cn)}</span><b>{seq:03d}</b></header>'
            f'<div class="study-question">{stem}</div>'
            + "".join(opt_blocks)
            + f'<div class="study-answer"><b>参考答案</b><p>{ans}</p></div>'
            + (f'<div class="study-explain"><b>解析</b><p>{exp}</p></div>' if exp else "")
            + (f'<div class="study-hint"><b>提示</b><p>{hint}</p></div>' if hint else "")
            + "</article>"
        )
    return '<div class="static-study-list">' + "".join(parts) + "</div>"


def render_infographics_pane(
    originals: list[dict[str, Any]],
    diagrams: list[dict[str, Any]],
    slide_rel: str,
    slide_pages: int,
) -> str:
    cards: list[str] = []
    for og in originals:
        cards.append(
            f'<article class="figure-card original-infographic">'
            f'<img loading="lazy" src="{bnh.htmlescape(og["src"])}" alt="{bnh.htmlescape(og["title"])}" onclick="enlargeImage(this)">'
            f'<div class="figure-body"><h4 class="figure-title">{bnh.htmlescape(og["title"])}</h4>'
            f'<p class="figure-meta">源文件：{bnh.htmlescape(og["file"])}</p></div></article>'
        )
    for dg in diagrams:
        title_part = f'{dg["id"]}｜{dg["title"]}'
        chap_html = f'<p class="figure-meta">对应章节：{bnh.htmlescape(dg["report_heading"])}</p>' if dg["report_heading"] else ""
        kw_html = f'<p class="figure-meta">导图关键词：{bnh.htmlescape(dg["keywords"])}</p>' if dg["keywords"] else ""
        guide_parts = []
        if dg["what"]:
            guide_parts.append(f'<b>图上标了什么</b>{bnh.htmlescape(dg["what"])}')
        if dg["focus"]:
            guide_parts.append(f'<b>考点落在哪个结构</b>{bnh.htmlescape(dg["focus"])}')
        if dg["trap"]:
            guide_parts.append(f'<b>易错在哪</b>{bnh.htmlescape(dg["trap"])}')
        guide_html = f'<div class="guide-box">{" ".join(guide_parts)}</div>' if guide_parts else ""
        cards.append(
            f'<article class="figure-card">'
            f'<img loading="lazy" src="{bnh.htmlescape(dg["src"])}" alt="{bnh.htmlescape(dg["title"])}" onclick="enlargeImage(this)">'
            f'<div class="figure-body"><h4 class="figure-title">{bnh.htmlescape(title_part)}</h4>'
            f'{chap_html}{kw_html}{guide_html}</div></article>'
        )
    if slide_rel:
        actions = (
            f'<div class="visual-actions"><span class="figure-meta">演示文稿：{len(diagrams)} 页图解预览（原稿共 {slide_pages} 页）</span>'
            f'<a class="visual-open" href="{bnh.htmlescape(slide_rel)}" target="_blank">打开完整 PDF</a></div>'
        )
    else:
        actions = f'<div class="visual-actions"><span class="figure-meta">原版信息图 {len(originals)} 张 · 图解 {len(diagrams)} 张</span></div>'
    stream = "".join(cards) or '<div class="empty-state"><b>暂无原版信息图或演示文稿图解</b></div>'
    return f'{actions}<div class="visual-stream">{stream}</div>'


def render_clean_infographics_pane(
    originals: list[dict[str, Any]],
    diagrams: list[dict[str, Any]],
    slide_rel: str,
    slide_pages: int,
) -> str:
    cards: list[str] = []
    for og in originals:
        cards.append(
            f'<article class="figure-card original-infographic">'
            f'<img loading="lazy" src="{bnh.htmlescape(og["src"])}" alt="{bnh.htmlescape(og["title"])}" onclick="enlargeImage(this)">'
            f'</article>'
        )
    for dg in diagrams:
        cards.append(
            f'<article class="figure-card">'
            f'<img loading="lazy" src="{bnh.htmlescape(dg["src"])}" alt="{bnh.htmlescape(dg["title"])}" onclick="enlargeImage(this)">'
            f'</article>'
        )
    actions = f'<div class="visual-actions"><span class="figure-meta">原版云端信息图 {len(originals)} 张</span></div>'
    stream = "".join(cards) or '<div class="empty-state"><b>暂无信息图</b></div>'
    return f'{actions}<div class="visual-stream">{stream}</div>'


CSS_STYLE = r"""
:root{--primary:#4259ff;--ink:#1a1c1d;--muted:#5d6470;--line:#e0e3e8;--panel:#fff}
*{box-sizing:border-box}html,body{min-height:100%}
body{margin:0;font-family:"Microsoft YaHei",sans-serif;color:var(--ink);background:#f5f7fb}
button,a{font:inherit}button{cursor:pointer}
#topbar{height:52px;position:sticky;top:0;z-index:30;background:var(--panel);border-bottom:1px solid var(--line);display:flex;align-items:center;gap:8px;padding:0 16px}
#topbar h1{margin:0;font-size:16px;color:#243447;flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#topbar button{padding:6px 11px;border-radius:7px;border:1px solid var(--primary);background:#fff;color:var(--primary)}
#topbar button.primary{background:var(--primary);color:#fff}
#side-toggle-btn{flex:0 0 auto}
#layout{display:flex;min-height:calc(100vh - 52px)}
#side{width:310px;min-width:310px;background:var(--panel);border-right:1px solid var(--line);padding:14px;position:sticky;top:52px;height:calc(100vh - 52px);overflow:auto}
.side-head{display:flex;gap:6px;align-items:center;margin-bottom:8px}
#search{flex:1;min-width:0;padding:7px 9px;border:1px solid #cbd0d8;border-radius:7px}
.count{font-size:12px;color:var(--muted);white-space:nowrap}
#nav{display:grid;gap:4px;margin-top:8px}
.nav-link{padding:7px 9px;border-radius:7px;text-decoration:none;color:#333;font-size:12.5px;border:1px solid transparent;line-height:1.35;word-break:break-word}
.nav-link:hover{background:#f0f3ff}.nav-link.active{border-color:var(--primary);color:var(--primary);background:#eef1ff;font-weight:700}
.nav-source{display:grid;gap:3px}
.nav-children{display:none;margin:2px 0 5px 14px;padding-left:8px;border-left:1px solid #d7dee8}
.nav-source.expanded .nav-children{display:grid;gap:3px}
.nav-child{padding:6px 8px;border-radius:6px;border:1px solid #dfe5ee;background:#fff;color:#41516a;text-align:left;font-size:12px;cursor:pointer}
.nav-child:hover{background:#f0f4ff;border-color:#9db5ff;color:#2747a3}
.nav-child.active{background:#e8f0ff;border-color:#4259ff;color:#1d48b8;font-weight:700}
.nav-child .module-count{margin-left:5px;color:#5f7188;font-size:10.5px}
.nav-group-title{margin:12px 0 6px;padding:6px 8px;border-radius:6px;background:#eef2f8;color:#38506d;font-size:12.5px;font-weight:700}
/* Directory lives in the left sidebar only. Never add a right-hand module or
   bookmark list: the approved layout is top tabs + left chapter directory. */
.bookmark{padding:5px 7px;border:1px solid transparent;border-radius:6px;background:#fff;color:#3b4a5d;font-size:12px;line-height:1.45;text-align:left;word-break:break-word;cursor:pointer}
.bookmark:hover{background:#f0f3ff;border-color:#dbe4ff}
.bookmark.active{border-color:var(--primary);color:var(--primary);background:#eef1ff;font-weight:700}
.bookmark.level1{font-weight:700;color:#26364b}
.bookmark.level2{margin-left:8px;font-weight:650}
.bookmark.level3{margin-left:18px}
.bookmark.level4,.bookmark.level5,.bookmark.level6{margin-left:28px;color:#59677b}
#content{flex:1;min-width:0;padding:14px 16px 24px}
.page{background:var(--panel);border-radius:12px;box-shadow:0 2px 12px #0f172a0d;max-width:1560px;margin:0 auto;padding:16px 18px}
.page.hidden{display:none}
.page-head{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-start;margin-bottom:12px}
.page-title{font-size:18px;line-height:1.4;color:#212a37;margin:0;flex:1;min-width:280px}
.page-meta{font-size:12px;color:var(--muted);margin:2px 0 0;flex-basis:100%}
.card{border:1px solid var(--line);border-radius:10px;background:#fff;min-width:0}
.card-head{display:flex;align-items:center;gap:8px;padding:9px 12px;border-bottom:1px solid var(--line);background:#fafbff;border-radius:10px 10px 0 0;font-weight:700;color:#2a3550}
.card-head .hint{margin-left:auto;font-size:11px;color:var(--muted);font-weight:500}
.report-pane{height:calc(100vh - 240px);min-height:460px;overflow:auto;padding:18px}
.graph-pane{position:relative;height:calc(100vh - 276px);min-height:460px;overflow:hidden;border-radius:0 0 10px 10px;background:#fff}
.graph-pane.mindmap{contain:strict}
.report-pane h1,.report-pane h2,.report-pane h3,.report-pane h4,.report-pane h5,.report-pane h6,
.research-pane h1,.research-pane h2,.research-pane h3,.research-pane h4,.research-pane h5,.research-pane h6{scroll-margin-top:12px}
.report-pane h1,.research-pane h1{font-size:21px;margin:0 0 12px;color:#223}
.report-pane h2,.research-pane h2{font-size:17px;margin:24px 0 8px;color:var(--primary);border-bottom:1px solid #e7ebf5;padding-bottom:6px}
.report-pane h3,.research-pane h3{font-size:15px;margin:20px 0 7px;color:#303b54}
.report-pane h4,.research-pane h4{font-size:14px;margin:16px 0 6px;color:#40506d}
.report-pane h5,.report-pane h6,.research-pane h5,.research-pane h6{font-size:13px;margin:12px 0 5px;color:#4c586f}
.report-pane p,.research-pane p{font-size:13.5px;line-height:1.82;margin:8px 0}
.report-pane ul,.report-pane ol,.research-pane ul,.research-pane ol{font-size:13.5px;line-height:1.75;padding-left:22px}
.report-pane table,.research-pane table{width:100%;border-collapse:collapse;font-size:12.5px;margin:10px 0}
.report-pane th,.report-pane td,.research-pane th,.research-pane td{border:1px solid #dde2ea;padding:6px 8px;text-align:left;vertical-align:top}
.report-pane th,.research-pane th{background:#f5f7fb}
.report-pane pre,.research-pane pre{background:#f7f8fc;border:1px solid #e3e8f0;padding:10px;border-radius:8px;overflow:auto;font-size:12px}
.report-pane code,.research-pane code{background:#f0f2f7;padding:1px 4px;border-radius:4px}
.report-pane img,.research-pane img{display:block;max-width:100%;height:auto;border-radius:8px}
.report-pane hr,.research-pane hr{border:0;border-top:1px solid #e5e9f2;margin:18px 0}
.research-pane{height:calc(100vh - 240px);min-height:460px;overflow:auto;padding:18px}
.module-panel{border:0;border-radius:0;background:transparent;margin-top:14px;padding:0}
.module-tags{display:flex;flex-wrap:wrap;gap:6px;align-items:center;width:100%}
.module-tag{padding:6px 11px;border-radius:999px;border:1px solid #d4dcf0;background:#f7f9ff;color:#334663;font-size:12.5px}
.module-tag.active{background:var(--primary);color:#fff;border-color:var(--primary);font-weight:700}
.module-tag .module-count{margin-left:4px;opacity:.85;font-size:11px}
.collapse-tag{margin-left:auto;background:#fff;color:#5d6470;border-color:#d8dde6}
.module-pane{display:none;margin-top:0}
.module-pane.active{display:block}
.module-pane[data-module="slides"] iframe.slide-frame{display:block;width:100%;height:740px;border:1px solid #dbe2ee;border-radius:8px;background:#f7f9fc}
.figure-title{margin:0 0 10px;font-size:15px;color:#243447;display:flex;align-items:center;gap:10px}
.knowledge-note{font-size:12.5px;color:var(--muted);margin:0 0 10px}
.knowledge-index{background:#f8faff;border:1px solid #dce4f5;border-radius:10px;padding:12px 14px;overflow:auto}
.knowledge-tree{margin:0;font-family:"Microsoft YaHei",sans-serif;font-size:13px;line-height:1.7;white-space:pre-wrap}
.knowledge-link{color:#26458f;text-decoration:none}
.knowledge-link:hover{text-decoration:underline;color:var(--primary)}
.visual-actions{display:flex;align-items:center;gap:10px;margin-bottom:10px;flex-wrap:wrap}
.visual-open{padding:5px 11px;border-radius:7px;border:1px solid var(--primary);color:var(--primary);text-decoration:none;font-size:12.5px}
.visual-stream{display:grid;gap:14px}
.figure-card{border:1px solid #dce2ee;border-radius:10px;overflow:hidden;background:#fff}
.figure-card img{display:block;width:100%;max-height:760px;object-fit:contain;background:#f7f9fc;cursor:zoom-in}
.figure-body{padding:12px 14px}
.figure-meta{font-size:12.5px;color:#5a697f;margin:4px 0}
.guide-box{margin-top:8px;padding:10px 12px;border-radius:8px;background:#f7f9ff;border:1px solid #dce5fb;font-size:13px;line-height:1.7}
.guide-box b{color:#274487;margin-right:5px}
.slide-frame{width:100%;height:740px;border:1px solid #dbe2ee;border-radius:8px;background:#f7f9fc}
.empty-state{padding:24px;text-align:center;border:1px dashed #ccd4e2;border-radius:10px;color:#627084;background:#fafbfe}
.static-study-list{display:grid;gap:14px}
.static-study-intro{padding:10px 14px;border-radius:8px;background:#f3f6ff;border:1px solid #d5e0fc;font-size:13px;color:#2f4574}
.static-study-card{border:1px solid #dbe2ee;border-radius:10px;background:#fff;overflow:hidden}
.static-study-card header{display:flex;align-items:center;gap:8px;padding:10px 14px;background:#f7f9fd;border-bottom:1px solid #e3e9f3}
.static-study-card header b{margin-left:auto;color:#8194ad;font-family:ui-monospace,Consolas,monospace}
.study-type{display:inline-flex;align-items:center;padding:3px 9px;border-radius:999px;font-size:11.5px;font-weight:750}
.study-type.flash{background:#e8f0ff;color:#254a92}
.study-type.quiz{background:#fff1de;color:#87500a}
.study-question{padding:16px 18px 12px;font-size:15.5px;font-weight:700;color:#17253a;line-height:1.8;white-space:pre-wrap;word-break:break-word}
.study-option{border:1px solid #e5eaf3;border-left-width:4px;margin:0 18px 8px;border-radius:8px;background:#fafbfe}
.study-option.correct{border-left-color:#2f9e62;background:#eefaf2}
.study-option.wrong{border-left-color:#d8a1a1;background:#fffafa}
.study-option.short-answer{border-left-color:#7894b6}
.study-option-main{display:flex;gap:8px;padding:10px 12px;font-size:14px;line-height:1.7;color:#26374d}
.study-option-main b{flex:0 0 auto;color:#264a38}
.study-option.correct .study-option-main b{color:#1d6b42}
.study-option-main span{white-space:pre-wrap;word-break:break-word}
.correct-badge{color:#1d6b42;font-weight:700;margin-left:4px}
.study-option-analysis{padding:0 12px 10px 32px;font-size:13px;line-height:1.75;color:#4b5f75;white-space:pre-wrap}
.study-option-analysis i{display:block;margin-bottom:3px;font-style:normal;font-weight:700;color:#23724b}
.study-option.wrong .study-option-analysis i{color:#9a3232}
.study-answer{margin:0 18px 8px;padding:11px 13px;border-radius:8px;background:#eefaf2;border:1px solid #b8e3c7}
.study-answer b{display:block;margin-bottom:4px;color:#1d6b42;font-size:12.5px}
.study-explain{margin:0 18px 8px;padding:11px 13px;border-radius:8px;background:#eef4ff;border:1px solid #c5d8ff}
.study-explain b{display:block;margin-bottom:4px;color:#254988;font-size:12.5px}
.study-hint{margin:0 18px 14px;padding:10px 13px;border-radius:8px;background:#fffaf0;border:1px solid #eedd9f}
.study-hint b{display:block;margin-bottom:4px;color:#7d6100;font-size:12.5px}
.study-answer p,.study-explain p,.study-hint p{margin:0;font-size:14px;color:#2b3a4e;line-height:1.8;white-space:pre-wrap;word-break:break-word}
.graph-pane svg{display:block;width:100%;height:100%;cursor:grab}
.graph-pane svg.dragging{cursor:grabbing}
.node circle{fill:#fff;stroke:#4259ff;stroke-width:1.6;cursor:pointer}
.node circle.active{fill:#4259ff;stroke:#4259ff}
.node text{font-size:12.5px;fill:#333;paint-order:stroke;stroke:#fff;stroke-width:3px;cursor:pointer}
.node.root text{font-size:13.5px;font-weight:700;fill:#223}
.link{fill:none;stroke:#b7c0d4;stroke-opacity:.72;stroke-width:1.4}
.focus-tip{position:absolute;inset:auto 14px 14px auto;max-width:min(520px,80%);background:#4259ff;color:#fff;padding:5px 9px;border-radius:6px;font-size:11.5px;opacity:0;pointer-events:none;transition:opacity .18s}
.focus-tip.show{opacity:1}
.deck-header{display:flex;align-items:center;gap:10px;margin-bottom:12px}
.deck-progress-bar{flex:1;height:7px;background:#e8edf5;border-radius:999px;overflow:hidden}
.deck-progress-fill{height:100%;background:var(--primary);border-radius:999px;transition:width .3s}
.deck-counter{font-size:12.5px;color:#586a85;white-space:nowrap}
.anki-card,.quiz-anki-card{border:1.5px solid #d4daf0;border-radius:14px;background:#fff;padding:18px;margin-bottom:12px}
.anki-side.back{display:none}.anki-card.flipped .anki-side.front{display:none}.anki-card.flipped .anki-side.back{display:block}
.card-body{font-size:15px;color:#1e2a3b;line-height:1.8;white-space:pre-wrap;word-break:break-word}
.flash-actions{display:flex;gap:8px;margin-top:14px}
.flash-actions button{flex:1;padding:8px;border-radius:8px;border:1px solid #d0d7e2;background:#f8f9fd}
.quiz-anki-opts{display:grid;gap:8px;margin:10px 0}
.quiz-anki-opts .option{width:100%;padding:10px 12px;border:1.5px solid #dfe5ee;border-radius:8px;background:#f9fbfe;text-align:left}
.quiz-anki-opts .option.selected{border-color:#4259ff;background:#eef1ff}
.quiz-anki-opts .option.correct{border-color:#2f9e62!important;background:#eefaf2!important}
.quiz-anki-opts .option.wrong{border-color:#d64545!important;background:#fdf0f0!important}
.opt-rationale{padding:6px 10px;font-size:12.5px;color:#1f5e37;background:#f2faf5;border-radius:6px;margin-top:4px}
.opt-rationale-wrong{padding:6px 10px;font-size:12.5px;color:#8f2626;background:#fff7f7;border-radius:6px;margin-top:4px}
.quiz-submit-btn{padding:8px 18px;border-radius:8px;background:var(--primary);color:#fff;border:0;font-size:13px}
.deck-nav{display:flex;align-items:center;justify-content:space-between;padding:8px 0;gap:8px}
.deck-nav .dn-btn{padding:7px 14px;border-radius:8px;border:1px solid #cdd5e8;background:#fff}
.deck-modal-backdrop{position:fixed;inset:0;z-index:200;background:#0d1a2ecc;display:flex;align-items:center;justify-content:center;padding:16px}
.deck-modal{background:#fff;border-radius:16px;box-shadow:0 8px 48px #0d1a2e40;max-width:860px;width:100%;max-height:92vh;display:flex;flex-direction:column;overflow:hidden}
.deck-modal-topbar{display:flex;align-items:center;gap:10px;padding:10px 16px;border-bottom:1px solid #dbe2ee;background:#fafbff}
.deck-modal-title{flex:1;font-size:14px;font-weight:700;color:#243447;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.deck-modal-close{padding:4px 10px;border-radius:7px;border:1px solid #cdd5e8;background:#fff}
.deck-modal-body{flex:1;overflow-y:auto;padding:14px 18px 20px}
.btn-popup{padding:5px 12px;border-radius:7px;border:1px solid #cdd5e8;background:#fff;color:#4259ff;font-size:12px;margin-left:auto}
.btn-popup:hover{background:#eef1ff;border-color:#4259ff}
@media(max-width:760px){#side{display:none}#topbar h1{font-size:14px}.page{padding:12px}}
"""

APP_JS = r"""
const SOURCES = JSON.parse(document.getElementById('data').textContent);
const engine = new Map();
const state = {active:1};

function escHtml(s){
  return String(s == null ? '' : s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function selectSource(index, scroll=true){
  state.active = index;
  document.querySelectorAll('.nav-link').forEach(link => link.classList.toggle('active', +link.dataset.i === index));
  document.querySelectorAll('.nav-source').forEach(source => source.classList.toggle('expanded', +source.dataset.i === index));
  document.querySelectorAll('.page').forEach(page => page.classList.toggle('hidden', +page.dataset.i !== index));
  if(scroll) document.getElementById('p' + index)?.scrollIntoView({behavior:'smooth', block:'start'});
  setModule(index, 'report');
}

function setModule(sourceIndex, key){
  const page = document.getElementById('p' + sourceIndex);
  if(!page) return;
  const report = page.querySelector('.report-card');
  if(report) report.style.display = key === 'report' ? '' : 'none';
  page.querySelectorAll('.module-tag[data-module]').forEach(btn => btn.classList.toggle('active', btn.dataset.module === key));
  page.querySelectorAll('.module-pane').forEach(pane => pane.classList.toggle('active', pane.dataset.module === key));
  document.querySelectorAll(`.nav-source[data-i="${sourceIndex}"] .nav-child`).forEach(btn => btn.classList.toggle('active', btn.dataset.module === key));
  if(key === 'diagrams'){
    const current = engine.get(sourceIndex);
    if(current) setTimeout(() => { current.resize(); current.center(); }, 30);
  }
}

function collapseModule(sourceIndex){ setModule(sourceIndex, 'report'); }

function toggleSide(){
  const side = document.getElementById('side');
  const btn = document.getElementById('side-toggle-btn');
  if(!side) return;
  const hidden = side.style.display === 'none';
  side.style.display = hidden ? '' : 'none';
  if(btn) btn.textContent = hidden ? '☰ 隐藏目录' : '☰ 显示目录';
  setTimeout(() => engine.get(state.active)?.resize(), 80);
}

function navFilter(){
  const q = (document.getElementById('search')?.value || '').toLowerCase();
  let shown = 0;
  document.querySelectorAll('.nav-source').forEach(src => {
    const link = src.querySelector('.nav-link');
    const ok = !q || (link && link.textContent.toLowerCase().includes(q));
    src.style.display = ok ? '' : 'none';
    if(ok) shown++;
  });
  const countEl = document.getElementById('count');
  if(countEl) countEl.textContent = String(shown);
}

class GraphEngine {
  constructor(item){
    this.item = item;
    this.collapsed = false;
    this.container = document.getElementById('graph' + item.index);
    if(!this.container) return;
    this.tip = this.container.querySelector('.focus-tip');
    this.svg = d3.select(this.container).append('svg');
    this.g = this.svg.append('g');
    this.linkG = this.g.append('g');
    this.nodeG = this.g.append('g');
    this.zoom = d3.zoom().scaleExtent([.18, 3]).on('zoom', e => this.g.attr('transform', e.transform));
    this.svg.call(this.zoom).on('mousedown', () => this.svg.classed('dragging', true));
    d3.select(window).on('mouseup.merger' + item.index, () => this.svg.classed('dragging', false));
    this.rebuild(false);
  }
  rebuild(collapsed){
    this.collapsed = collapsed;
    this.root = d3.hierarchy(this.item.graph, node => collapsed && node.level >= 3 ? null : node.children);
    this.update();
    this.center();
  }
  update(){
    if(!this.root) return;
    const tree = d3.tree().nodeSize([34, 230]).separation((a, b) => a.parent === b.parent ? 1.15 : 1.45);
    tree(this.root);
    const linkPath = d3.linkHorizontal().x(d => d.y).y(d => d.x);
    this.linkG.selectAll('path').data(this.root.links(), d => d.target.data.id)
      .join('path').attr('class', 'link').attr('d', linkPath);
    const wrapLabel = (raw, maxChars) => {
      const txt = String(raw || '').trim();
      if(txt.length <= maxChars) return [txt];
      const lines = [];
      let rest = txt;
      while(rest.length > maxChars && lines.length < 2){
        let cut = maxChars;
        for(let k = maxChars; k >= Math.max(6, maxChars - 5); k--){
          if(/[\s（(【、，,：:·\-/]/.test(rest[k - 1])){ cut = k; break; }
        }
        lines.push(rest.slice(0, cut).trim());
        rest = rest.slice(cut).trim();
      }
      if(rest){
        lines.push(rest.length > maxChars + 2 ? rest.slice(0, maxChars + 1) + '…' : rest);
      }
      return lines;
    };
    const nodes = this.nodeG.selectAll('g.node').data(this.root.descendants(), d => d.data.id);
    const entered = nodes.enter().append('g').attr('class', d => 'node' + (d.depth === 0 ? ' root' : ''));
    entered.append('circle').attr('r', 5);
    entered.append('text').each(function(d){
      const hasKids = !!(d.children || (d.data.children && d.data.children.length));
      const tx = hasKids ? -10 : 10;
      const anchor = hasKids ? 'end' : 'start';
      const lines = wrapLabel(d.data.name, d.depth === 0 ? 14 : (hasKids ? 13 : 18));
      const el = d3.select(this).attr('x', tx).attr('text-anchor', anchor);
      const firstDy = 0.32 - (lines.length - 1) * 0.55;
      lines.forEach((ln, idx) => {
        el.append('tspan')
          .attr('x', tx)
          .attr('dy', idx === 0 ? (firstDy + 'em') : '1.15em')
          .text(ln);
      });
    });
    entered.on('click', (event, d) => this.focus(d));
    nodes.merge(entered).attr('transform', d => 'translate('+d.y+','+d.x+')');
    nodes.exit().remove();
  }
  focus(d){
    this.nodeG.selectAll('g.node').classed('active', n => n.data.id === d.data.id);
    const target = document.getElementById(d.data.target || '');
    if(target){
      setModule(this.item.index, 'report');
      target.scrollIntoView({behavior:'smooth', block:'start'});
      target.style.background = '#eaf0ff';
      setTimeout(() => target.style.background = '', 1000);
    }
    if(this.tip){
      this.tip.textContent = (target ? '已定位：' : '未定位：') + d.data.name;
      this.tip.classList.add('show');
      clearTimeout(this.tipTimer);
      this.tipTimer = setTimeout(() => this.tip.classList.remove('show'), 1800);
    }
  }
  resize(){
    if(!this.container) return;
    const w = this.container.clientWidth || 900;
    const h = this.container.clientHeight || 520;
    this.svg.attr('width', w).attr('height', h).attr('viewBox', `0 0 ${w} ${h}`).attr('preserveAspectRatio', 'xMidYMid meet');
    this.update();
  }
  center(){
    if(!this.container || !this.root) return;
    const w = this.container.clientWidth || 900;
    const h = this.container.clientHeight || 520;
    this.svg.attr('width', w).attr('height', h).attr('viewBox', `0 0 ${w} ${h}`).attr('preserveAspectRatio', 'xMidYMid meet');
    let bb = null;
    try {
      this.g.attr('transform', null);
      bb = this.g.node().getBBox();
    } catch (_) { bb = null; }
    if(bb && bb.width > 0 && bb.height > 0){
      const padX = 24, padY = 20;
      const scale = Math.max(0.15, Math.min(1, (w - padX * 2) / bb.width, (h - padY * 2) / bb.height));
      const tx = (w - bb.width * scale) / 2 - bb.x * scale;
      const ty = (h - bb.height * scale) / 2 - bb.y * scale;
      this.svg.call(this.zoom.transform, d3.zoomIdentity.translate(tx, ty).scale(scale));
    } else {
      const nodes = this.root.descendants();
      const x0 = d3.min(nodes, d => d.x) || 0, x1 = d3.max(nodes, d => d.x) || 0;
      const y0 = d3.min(nodes, d => d.y) || 0, y1 = d3.max(nodes, d => d.y) || 0;
      const scale = Math.max(0.2, Math.min(1, (h - 60) / Math.max(1, x1 - x0), (w - 360) / Math.max(1, y1 - y0)));
      const tx = 200 - y0 * scale;
      const ty = h / 2 - ((x0 + x1) / 2) * scale;
      this.svg.call(this.zoom.transform, d3.zoomIdentity.translate(tx, ty).scale(scale));
    }
  }
}

class AnkiDeck{
  constructor(cid, items, si){
    this.cid = cid; this.allItems = items; this.items = [...items]; this.si = si;
    this.pos = 0; this.flipped = false; this.marks = {}; this.answered = {}; this.selected = {}; this.fontSize = 15;
    this.render();
  }
  get cur(){ return this.items[this.pos] || null; }
  render(){
    const el = document.getElementById(this.cid);
    if(!el) return;
    if(!this.cur){
      const oks = Object.values(this.marks).filter(v => v==='known'||v==='correct').length;
      const errs = Object.values(this.marks).filter(v => v==='unknown'||v==='wrong').length;
      el.innerHTML = `<div class="deck-summary"><h3>完成本轮训练</h3><p>掌握/正确：<b>${oks}</b> · 待巩固：<b>${errs}</b></p><button class="quiz-submit-btn" data-da="restart">全部重来</button></div>`;
      el.querySelector('[data-da="restart"]').onclick = () => { this.items=[...this.allItems]; this.pos=0; this.flipped=false; this.marks={}; this.answered={}; this.selected={}; this.render(); };
      return;
    }
    const c = this.cur;
    const pct = (this.pos / Math.max(1, this.items.length) * 100).toFixed(1);
    let body = '';
    if(c._kind === 'flash'){
      body = `<article class="anki-card${this.flipped?' flipped':''}"><div class="anki-side front"><div class="card-body" style="font-size:${this.fontSize}px">${escHtml(c.front)}</div></div><div class="anki-side back"><div class="card-body" style="font-size:${this.fontSize}px">${escHtml(c.back)}</div>${c.explanation?`<div class="study-explain" style="margin:10px 0 0"><b>解析</b><p>${escHtml(c.explanation)}</p></div>`:''}</div><div class="flash-actions"><button type="button" data-da="unknown">✗ 不认识</button><button type="button" data-da="flip">🔄 翻面</button><button type="button" data-da="known">✓ 认识</button></div></article>`;
    } else {
      const ans = !!this.answered[this.pos];
      const sel = this.selected[this.pos] || new Set();
      const opts = (c.options || []).map(o => {
        let cls = 'option';
        if(ans){ if(o.correct) cls += ' correct'; else if(sel.has(o.letter)) cls += ' wrong'; }
        else if(sel.has(o.letter)) cls += ' selected';
        const rat = ans && o.rationale ? `<div class="${o.correct?'opt-rationale':'opt-rationale-wrong'}">${escHtml(o.rationale)}</div>` : '';
        return `<div><button type="button" class="${cls}" data-letter="${escHtml(o.letter)}" ${ans?'disabled':''}>${escHtml(o.letter)}. ${escHtml(o.text)}</button>${rat}</div>`;
      }).join('');
      body = `<article class="quiz-anki-card"><div class="study-question" style="padding:0 0 10px">${escHtml(c.question)}</div><div class="quiz-anki-opts">${opts}</div>${!ans?`<button type="button" class="quiz-submit-btn" data-da="reveal">查看答案</button>`:`<div class="study-answer" style="margin:10px 0 6px"><b>参考答案</b><p>${escHtml(c.answer)}</p></div>${c.explanation?`<div class="study-explain" style="margin:0"><b>解析</b><p>${escHtml(c.explanation)}</p></div>`:''}`}</article>`;
    }
    el.innerHTML = `<div class="deck-header"><div class="deck-progress-bar"><div class="deck-progress-fill" style="width:${pct}%"></div></div><span class="deck-counter">${this.pos+1} / ${this.items.length}</span></div>${body}<div class="deck-nav"><button class="dn-btn" data-da="prev" ${this.pos===0?'disabled':''}>← 上一题</button><button class="dn-btn" data-da="next">下一题 →</button></div>`;
    el.querySelectorAll('[data-letter]').forEach(btn => btn.onclick = () => {
      if(this.answered[this.pos]) return;
      const letter = btn.dataset.letter;
      if(c.type === 'multiple_select'){
        const s = this.selected[this.pos] || new Set();
        if(s.has(letter)) s.delete(letter); else s.add(letter);
        this.selected[this.pos] = s;
      } else {
        this.selected[this.pos] = new Set([letter]);
        this.answered[this.pos] = true;
        const ok = (c.options||[]).some(o => o.letter === letter && o.correct);
        this.marks[this.pos] = ok ? 'correct' : 'wrong';
      }
      this.render();
    });
    el.querySelectorAll('[data-da]').forEach(btn => btn.onclick = () => {
      const da = btn.dataset.da;
      if(da === 'flip'){ this.flipped = !this.flipped; this.render(); }
      else if(da === 'known'){ this.marks[this.pos]='known'; this.pos++; this.flipped=false; this.render(); }
      else if(da === 'unknown'){ this.marks[this.pos]='unknown'; this.pos++; this.flipped=false; this.render(); }
      else if(da === 'reveal'){ this.answered[this.pos]=true; this.render(); }
      else if(da === 'prev' && this.pos>0){ this.pos--; this.flipped=false; this.render(); }
      else if(da === 'next'){ this.pos++; this.flipped=false; this.render(); }
    });
  }
}

function popupDeck(si, type, titleEncoded){
  const titleText = decodeURIComponent(titleEncoded || String(si));
  const item = SOURCES.find(s => s.index === si);
  if(!item) return;
  const fItems = (item.modules.flashcards || []).map(c => Object.assign({}, c, {_kind:'flash'}));
  const qItems = (item.modules.quiz || []).map(q => Object.assign({}, q, {_kind:'quiz'}));
  const items = fItems.concat(qItems);
  if(!items.length) return;
  const backdrop = document.createElement('div');
  backdrop.className = 'deck-modal-backdrop';
  const mid = 'modal-deck-' + si + '-' + Date.now();
  backdrop.innerHTML = `<div class="deck-modal"><div class="deck-modal-topbar"><div class="deck-modal-title">${escHtml(titleText)}（${items.length} 题）</div><button type="button" class="deck-modal-close">✕ 关闭</button></div><div class="deck-modal-body"><div id="${mid}"></div></div></div>`;
  const close = () => { document.removeEventListener('keydown', onEsc); backdrop.remove(); };
  const onEsc = e => { if(e.key === 'Escape') close(); };
  backdrop.querySelector('.deck-modal-close').onclick = close;
  backdrop.onclick = e => { if(e.target === backdrop) close(); };
  document.addEventListener('keydown', onEsc);
  document.body.appendChild(backdrop);
  new AnkiDeck(mid, items, si);
}

function enlargeImage(image){
  const overlay = document.createElement('div');
  overlay.style.cssText = 'position:fixed;inset:0;z-index:100;background:#101421d9;display:flex;align-items:center;justify-content:center;padding:24px';
  const clone = image.cloneNode();
  clone.style.cssText = 'max-width:96vw;max-height:92vh;width:auto;height:auto;border-radius:8px;background:#fff';
  overlay.addEventListener('click', () => overlay.remove());
  overlay.appendChild(clone);
  document.body.appendChild(overlay);
}

function initialize(){
  SOURCES.forEach(item => {
    if(document.getElementById('graph' + item.index)){
      engine.set(item.index, new GraphEngine(item));
    }
  });
  document.querySelectorAll('.nav-link').forEach(link => {
    link.addEventListener('click', e => { e.preventDefault(); selectSource(+link.dataset.i); });
  });
  if(SOURCES.length) selectSource(SOURCES[0].index, false);
}

initialize();
document.getElementById('search')?.addEventListener('input', navFilter);
window.addEventListener('resize', () => engine.get(state.active)?.resize());
"""


def _replace_js_const(js: str, name: str, value: Any) -> str:
    marker = f"const {name} ="
    idx = js.find(marker)
    if idx < 0:
        return js
    start = idx + len(marker)
    while start < len(js) and js[start].isspace():
        start += 1
    try:
        _, end = json.JSONDecoder().raw_decode(js, start)
    except json.JSONDecodeError:
        return js
    return js[:start] + json.dumps(value, ensure_ascii=False) + js[end:]


def _drop_overview_block(html: str) -> str:
    """Remove the leading coverage-ledger overview, keep the report title and chapters."""
    return re.sub(
        rf'<section class="md-block">\s*<h2[^>]*>.*?{bnh.FRONT_SCAFFOLD_HEADING_RE.pattern}.*?</h2>.*?(?=<section class="md-block">\s*<h[12])',
        "",
        html,
        count=1,
        flags=re.S,
    )


def _drop_tail_index_block(html: str) -> str:
    """Drop the trailing coverage-index/statistics chapter and everything after it."""
    heading_re = re.compile(
        rf"<h[1-6][^>]*>[^<]*{bnh.TAIL_SCAFFOLD_HEADING_RE.pattern}",
        re.I,
    )
    match = heading_re.search(html)
    if not match:
        return html
    pos = match.start()
    section_pos = html.rfind('<section class="md-block">', 0, pos)
    return html[:section_pos] if section_pos >= 0 else html


def _scrub_ledger_mentions(html: str) -> str:
    """Remove leftover sentences that point at the deleted coverage ledger."""
    html = re.sub(
        r"[，,；;]?\s*(?:并)?在报告末尾的?《全文知识点索引清单》[^。]*。",
        "。",
        html,
    )
    html = re.sub(
        r"[，,；;]?\s*(?:并)?在《全文知识点索引清单》[^。]*。",
        "。",
        html,
    )
    html = re.sub(
        r"[，,；;]?\s*在正文与末尾《全文知识点索引清单》中[^，,。]*",
        "",
        html,
    )
    html = re.sub(
        r"[，,；;]?\s*详见文末《[^》]*全文知识点索引清单》[^。]*。",
        "。",
        html,
    )
    return html


def _deduplicate_ppt_sources(sources_data: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize duplicate PPT labels without deleting the presentation module."""
    for source in sources_data or []:
        modules = source.get("modules")
        if not isinstance(modules, dict):
            continue
        infographics = modules.get("infographics")
        if isinstance(infographics, dict):
            for key in ("slides", "slide_pdf", "slide_pages", "presentations"):
                infographics.pop(key, None)
        titles = source.get("module_titles")
        if isinstance(titles, dict):
            for key, value in list(titles.items()):
                if isinstance(value, str) and "PPT+信息图" in value:
                    titles[key] = value.replace("PPT+信息图", "信息图")
    return sources_data


def _rewrite_source_image_refs(html: str, source_dir: Path, out_dir: Path) -> str:
    """Rewrite source-relative report image refs to merged-HTML root URLs."""
    def repl(match: re.Match) -> str:
        prefix = match.group(1)
        src = match.group(2)
        suffix = match.group(3)
        decoded = html_lib.unescape(src).strip()
        if re.match(r"^(https?:|data:|file:)", decoded, re.I):
            return match.group(0)
        base = decoded.split("#", 1)[0].split("?", 1)[0]
        if not base:
            return match.group(0)
        candidates = [
            (source_dir / base).resolve(),
            (source_dir / "06_信息图" / Path(base).name).resolve(),
        ]
        for cand in candidates:
            if cand.exists():
                return f'{prefix}{bnh.htmlescape(rel_url(cand, out_dir))}{suffix}'
        return match.group(0)

    return re.sub(
        r'(<img\b[^>]*?\bsrc=["\'])([^"\']+)(["\'][^>]*>)',
        repl,
        html,
        flags=re.I,
    )


def _scrub_source_payload(report_html: str, headings: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    report_html = _drop_overview_block(report_html or "")
    report_html = _drop_tail_index_block(report_html)
    report_html = re.sub(
        r'<blockquote[^>]*>\s*(?:<p>)?\s*(?:<strong>|<b>)?图解\s*\d+.*?07_图解/.*?</blockquote>',
        "",
        report_html,
        flags=re.S | re.I,
    )
    report_html = re.sub(
        r'<img\b[^>]*src=["\'][^"\']*07_图解/[^"\']*["\'][^>]*>',
        "",
        report_html,
        flags=re.I,
    )
    report_html = _scrub_ledger_mentions(report_html)
    drop_prefixes = (
        "前置防漏控制",
        "报告末尾核查",
        "全文知识点索引清单",
        "《全文知识点索引清单》",
        "覆盖统计",
    )
    headings = [
        item
        for item in (headings or [])
        if not str(item.get("text") or "").startswith(drop_prefixes)
        and not _is_forbidden_heading_text(str(item.get("text") or ""))
    ]
    return report_html, headings


def build_classic_html(
    template_path: Path,
    out_html: Path,
    payload: dict[str, Any],
    *,
    title: str = "",
) -> dict[str, Any]:
    """Keep the classic single-source shell (tabs + report TOC), refresh its data."""
    html = bnh.read_text(template_path)
    report_html, headings = _scrub_source_payload(
        payload.get("report_html") or "",
        payload.get("headings") or [],
    )
    report_re = re.compile(
        r'(<article class="report-body" id="report-body">)(.*?)(</article>)',
        re.S,
    )
    if not report_re.search(html):
        raise RuntimeError(f"classic template missing report-body: {template_path}")
    html = report_re.sub(lambda m: m.group(1) + report_html + m.group(3), html, count=1)

    mindmap = payload.get("mm_norm") or {
        "name": payload.get("report_title") or "",
        "children": [],
    }

    def _strip_overview(node: dict[str, Any]) -> dict[str, Any]:
        children = []
        for child in node.get("children") or []:
            if bnh.is_scaffold_heading(str(child.get("title") or child.get("name") or "")):
                continue
            children.append(_strip_overview(child))
        img_val = str(node.get("image") or "")
        if "07_图解" in img_val:
            img_val = ""
        return {
            "title": node.get("title") or "",
            "children": children,
            "description": node.get("description") or "",
            "image": img_val,
        }

    mindmap = _strip_overview(mindmap)
    mindmap = _strip_graph_nodes(mindmap, _is_forbidden_heading_text)
    mindmap = _filter_graph_targets(
        mindmap,
        {str(item.get("anchor")) for item in headings if item.get("anchor")},
    )
    flashcards = payload.get("flashcards") or []
    quiz = payload.get("quiz") or []

    figures: list[dict[str, Any]] = []
    for item in payload.get("originals") or []:
        file_value = item.get("src") or item.get("file") if isinstance(item, dict) else ""
        if file_value:
            figures.append({"file": file_value, "knowledge": []})

    html = _replace_js_const(html, "REPORT_HEADINGS", headings)
    html = _replace_js_const(html, "MINDMAP", mindmap)
    html = _replace_js_const(html, "FLASHCARDS", flashcards)
    html = _replace_js_const(html, "QUIZ", quiz)
    html = _replace_js_const(html, "INFOGRAPHICS", figures)
    html = _replace_js_const(html, "KNOWLEDGE_FIGURES", figures)

    toc_items: list[str] = []
    seen_titles: set[str] = set()
    for h in headings:
        if int(h.get("level") or 0) > 3:
            continue
        text = str(h.get("text") or "").strip()
        if not text or text in seen_titles:
            continue
        seen_titles.add(text)
        toc_items.append(
            f'<a href="#{bnh.htmlescape(h["anchor"])}" class="toc-h{int(h["level"])}">'
            f'{bnh.htmlescape(text)}</a>'
        )
    toc_html = (
        '<aside class="toc"><div class="toc-title">章节目录</div><nav>'
        + "".join(toc_items)
        + "</nav></aside>"
    )
    html = re.sub(r'<aside class="toc">.*?</aside>', toc_html, html, count=1, flags=re.S)

    slide_rel = payload.get("slide_rel") or ""
    if slide_rel:
        html = html.replace('src="02_演示文稿.pdf"', f'src="{slide_rel}"')
        html = html.replace('href="02_演示文稿.pdf"', f'href="{slide_rel}"')
    else:
        html = html.replace(
            '<iframe src="02_演示文稿.pdf" title="演示文稿"></iframe>',
            '<div class="empty-state"><b>未生成 / 暂无演示文稿 PDF</b></div>',
        )

    html = re.sub(
        r'\.mm-node\.branch rect\s*\{[^}]*\}',
        '.mm-node.branch rect{fill:#fff;stroke:var(--brand)}',
        html,
    )
    html = re.sub(r'<a class="btn index-link"[^>]*>.*?</a>', "", html, count=1, flags=re.S)

    folder_obj = payload.get("folder")
    fallback_title = payload.get("report_title") or (folder_obj.name if folder_obj else "") or "NotebookLM 学习笔记"
    page_title = title.strip() or str(fallback_title)
    escaped_title = bnh.htmlescape(page_title)
    html = re.sub(
        r"<title>.*?</title>",
        lambda _m: f"<title>{escaped_title}</title>",
        html,
        count=1,
        flags=re.S | re.I,
    )
    html = re.sub(
        r'(<header class="topbar">\s*<div>\s*<h1>)(.*?)(</h1>)',
        lambda m: m.group(1) + escaped_title + m.group(3),
        html,
        count=1,
        flags=re.S | re.I,
    )

    meta = (
        f"报告 {len(payload.get('md_text') or '')} 字 · "
        f"测试 {len(flashcards)} 闪卡 + {len(quiz)} 题 · "
        f"导图 {bnh.count_mindmap_nodes(mindmap)} 节点 · "
        f"信息图 {len(figures)} 张 · "
        f"生成时间 {datetime.now():%Y-%m-%d %H:%M}"
    )
    html = re.sub(
        r'<div class="meta-bar">.*?</div>',
        f'<div class="meta-bar">{bnh.htmlescape(meta)}</div>',
        html,
        count=1,
        flags=re.S,
    )

    research_html = str(payload.get("research_html") or "").strip()
    if research_html:
        # Deep research is the LAST tab and the LAST pane. Nothing is added
        # when a source has no research, so the approved shell stays untouched.
        html = html.replace(
            'data-tab="infographics" type="button">信息图</button></nav>',
            'data-tab="infographics" type="button">信息图</button>'
            f'<button class="tab ready" data-tab="{nav_contract.MODULE_KEYS[nav_contract.RESEARCH]}" '
            'type="button">深度调研</button></nav>',
            1,
        )
        html = html.replace(
            '<section class="pane" data-pane="infographics"></section></main>',
            '<section class="pane" data-pane="infographics"></section>'
            f'<section class="pane" data-pane="{nav_contract.MODULE_KEYS[nav_contract.RESEARCH]}">'
            f'<article class="report-body research-body">{research_html}</article></section></main>',
            1,
        )

    bnh.write_if_changed(out_html, html)
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "root": str(payload.get("root") or ""),
        "output_html": str(out_html),
        "sources": 1,
        "bytes": out_html.stat().st_size,
        "layout": "classic-single-source",
        "total_headings": len(headings),
        "total_flashcards": len(flashcards),
        "total_quiz": len(quiz),
    }


def build_merged_html(
    root: Path,
    out_html: Path,
    *,
    title: str = "",
    inline_d3: bool = False,
    start: int | None = None,
    end: int | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    out_html = out_html.resolve()
    out_html.parent.mkdir(parents=True, exist_ok=True)

    state_path = root / "_state.json"
    state_by_key: dict[str, dict[str, Any]] = {}
    if state_path.exists():
        try:
            raw_state = json.loads(state_path.read_text(encoding="utf-8-sig"))
            for item in (raw_state.get("sources") or []) if isinstance(raw_state, dict) else []:
                if isinstance(item, dict):
                    if item.get("folder"):
                        state_by_key[str(item["folder"])] = item
                    if item.get("index") is not None:
                        state_by_key[f"idx:{item['index']}"] = item
        except Exception:
            pass

    folders = sorted(
        [p for p in root.iterdir() if p.is_dir() and re.match(r"^\d+", p.name) and not p.name.startswith("_")],
        key=lambda p: (int(re.match(r"^(\d+)", p.name).group(1)), p.name),
    )

    sources_data: list[dict[str, Any]] = []
    classic_payload: dict[str, Any] | None = None
    nav_parts: list[str] = []
    page_parts: list[str] = []
    last_group = None
    seq = 0

    for folder in folders:
        m_num = re.match(r"^(\d+)", folder.name)
        src_num = int(m_num.group(1)) if m_num else 0
        if start is not None and src_num < start:
            continue
        if end is not None and src_num > end:
            continue
        if not bnh.source_has_content(folder):
            continue

        seq += 1
        s_item = state_by_key.get(folder.name) or state_by_key.get(f"idx:{src_num}")
        group = infer_group_name(folder, s_item)
        short_title = infer_short_title(folder, s_item)

        report_path = folder / "01_报告.md"
        md_text = bnh.read_text(report_path) if report_path.exists() else ""
        md_text = bnh.strip_report_scaffolding(md_text)
        report_title = infer_report_title(md_text, folder, s_item)

        renderer = MergedMarkdownRenderer(folder, out_html.parent, seq)
        raw_report_html, headings = renderer.render_with_anchors(md_text) if md_text.strip() else (
            '<div class="empty-state"><b>未生成 / 暂无报告正文</b></div>',
            [],
        )
        report_html = _rewrite_source_image_refs(raw_report_html, folder, out_html.parent)
        report_html, headings = _scrub_source_payload(report_html, headings)

        mm_raw = bnh.load_json(folder / "03_思维导图.json")
        mm_norm = bnh.normalize_mindmap(mm_raw) if mm_raw else {}
        graph = build_graph_from_mindmap(mm_norm, headings, report_title)
        graph = _strip_graph_nodes(graph, _is_forbidden_heading_text)
        graph = _filter_graph_targets(graph, {str(item["anchor"]) for item in headings})

        mm_nodes = bnh.count_mindmap_nodes(mm_norm) if mm_norm else len(headings)

        flash_raw = bnh.load_json(folder / "04_闪卡.json")
        flashcards = bnh.normalize_flashcards(flash_raw) if flash_raw else []

        quiz_raw = bnh.load_json(folder / "05_测验.json")
        quiz = bnh.normalize_quiz(quiz_raw) if quiz_raw else []

        originals, diagrams = collect_visuals(folder, out_html.parent)
        slide_pdf = folder / "02_演示文稿.pdf"
        slide_pages = count_pdf_pages(slide_pdf)
        slide_rel = rel_url(slide_pdf, out_html.parent) if slide_pages > 0 else ""
        research_md = load_research_report(folder)
        research_html = (
            _rewrite_source_image_refs(renderer.render(research_md)[0], folder, out_html.parent)
            if research_md.strip()
            else ""
        )
        research_count = len(research_html) if research_html else 0

        if group != last_group:
            nav_parts.append(f'<div class="nav-group-title">{bnh.htmlescape(group)}</div>')
            last_group = group

        mixed_count = len(flashcards) + len(quiz)
        visual_count = len(originals) + len(diagrams)
        nav_children: list[str] = []
        module_counts = {
            nav_contract.REPORT: "",
            nav_contract.KNOWLEDGE: len(headings),
            nav_contract.MINDMAP: mm_nodes,
            nav_contract.MIXED: mixed_count,
            nav_contract.INFOGRAPHICS: visual_count,
            nav_contract.SLIDES: slide_pages,
            nav_contract.RESEARCH: research_count,
        }
        for label in nav_contract.directory_labels(
            has_infographics=visual_count > 0,
            has_slides=slide_pages > 0,
            has_research=bool(research_html),
            has_knowledge=any(int(item.get("level") or 0) >= 2 for item in headings),
        ):
            module_key = nav_contract.MODULE_KEYS[label]
            nav_children.append(
                '<button class="nav-child" type="button" data-module="' + module_key + '" '
                'onclick="setModule(' + str(seq) + ',\'' + module_key + '\')">' + label
                + '<span class="module-count">' + str(module_counts[label]) + '</span></button>'
            )
        nav_parts.append(
            f'<div class="nav-source" data-i="{seq}" data-group="{bnh.htmlescape(group)}">'
            f'<a class="nav-link" data-i="{seq}" href="#p{seq}">{bnh.htmlescape(nav_contract.source_label(folder.name, seq))}</a>'
            f'<div class="nav-children">{"".join(nav_children)}</div></div>'
        )

        slides_pane_body = (
            f'<iframe class="slide-frame" src="{bnh.htmlescape(slide_rel)}" title="演示文稿"></iframe>'
            if slide_rel
            else '<div class="empty-state"><b>未生成 / 暂无演示文稿 PDF</b></div>'
        )
        research_pane = (
            f'<section class="module-pane" data-module="research">'
            f'<article class="card"><div class="card-head">🔍 深度调研 <span class="hint">联网检索整理，不属于教材原文；以来源资料与 01 报告为准</span></div>'
            f'<div class="research-pane">{research_html}</div></article></section>'
            if research_html
            else ""
        )

        popup_btn = (
            f'<button class="btn-popup" type="button" onclick="popupDeck({seq},\'mixed\',\'{quote(short_title)}\')">⛶ 交互式弹窗刷题</button>'
            if mixed_count > 0
            else ""
        )

        page_parts.append(
            f'<section class="page" id="p{seq}" data-i="{seq}" data-group="{bnh.htmlescape(group)}" data-title="{bnh.htmlescape(report_title)}">'
            f'<div class="page-head"><h2 class="page-title">{bnh.htmlescape(short_title)} · {bnh.htmlescape(report_title)}</h2>'
            f'<p class="page-meta">Source {seq} · {len(md_text)} 字符 · {len(headings)} 个标题 · 目录：{bnh.htmlescape(folder.name)}</p></div>'
            f'<article class="card report-card"><div class="card-head">📄 报告正文 <span class="hint">点击导图或书签可跳转对应章节</span></div>'
            f'<div class="report-pane" id="report{seq}">{report_html}</div></article>'
            f'<article class="module-panel">'
            f'<section class="module-pane" data-module="knowledge"><h4 class="figure-title">02 知识点（按书签层级分类）</h4>'
            f'<p class="knowledge-note">下列条目与 PDF 书签层级保持一致，点击可直达报告正文对应章节。</p>'
            f'<div class="knowledge-index"><pre class="knowledge-tree">{render_knowledge_tree(headings)}</pre></div></section>'
            f'<section class="module-pane" data-module="diagrams"><article class="card graph-card mindmap" role="region" aria-label="mindmap 真实思维导图">'
            f'<div class="card-head">🧠 真实思维导图 <span class="hint">滚轮缩放 · 拖拽平移 · 节点点击跳正文</span></div>'
            f'<div class="graph-pane mindmap" id="graph{seq}" role="tree" aria-label="d3 mindmap"><div class="focus-tip"></div></div></article></section>'
            f'<section class="module-pane" data-module="mixed"><h4 class="figure-title">04 测试+闪卡 {popup_btn}</h4>'
            f'{render_static_mixed(flashcards, quiz)}</section>'
            f'<section class="module-pane" data-module="infographics">{render_clean_infographics_pane(originals, diagrams, slide_rel, slide_pages)}</section>'
            f'<section class="module-pane" data-module="slides">'
            f'{slides_pane_body}'
            f'</section>'
            f'{research_pane}'
            f'</article></section>'
        )

        sources_data.append({
            "index": seq,
            "folder": folder.name,
            "group": group,
            "short_title": short_title,
            "title": report_title,
            "chars": len(md_text),
            "heading_count": len(headings),
            "mindmap_count": mm_nodes,
            "visual_count": visual_count,
            "slide_rel": slide_rel,
            "slide_pages": slide_pages,
            "research_chars": len(research_md),
            "graph": graph,
            "modules": {
                "flashcards": flashcards,
                "quiz": quiz,
            },
        })
        classic_payload = {
            "root": root,
            "folder": folder,
            "report_html": report_html,
            "headings": headings,
            "mm_norm": mm_norm,
            "flashcards": flashcards,
            "quiz": quiz,
            "originals": originals,
            "diagrams": diagrams,
            "slide_rel": slide_rel,
            "md_text": md_text,
            "report_title": report_title,
            "research_html": research_html,
        }

    if not sources_data:
        raise SystemExit(f"ERROR: no non-empty source folders found under {root}")

    if len(sources_data) == 1 and classic_payload is not None:
        template_path = rt.SKILL_DIR / "assets" / "classic_template.html"
        if not template_path.exists():
            raise FileNotFoundError(f"Missing locked classic template: {template_path}")
        return build_classic_html(template_path, out_html, classic_payload, title=title)

    if inline_d3:
        d3_tags = "\n".join(
            "<script>\n" + (rt.ASSETS_D3_DIR / name).read_text(encoding="utf-8") + "\n</script>"
            for name in D3_FILES
        )
    else:
        d3_out = out_html.parent / "d3"
        d3_out.mkdir(parents=True, exist_ok=True)
        for name in D3_FILES:
            src_js = rt.ASSETS_D3_DIR / name
            if src_js.exists():
                shutil.copy2(src_js, d3_out / name)
        d3_tags = "\n".join(f'<script src="d3/{name}"></script>' for name in D3_FILES)

    page_title = title.strip() or f"NotebookLM {len(sources_data)}份学习笔记合并版"
    sources_data = _deduplicate_ppt_sources(sources_data)
    json_blob = json.dumps(sources_data, ensure_ascii=False).replace("</script>", "<\\/script>")

    html_out = (
        f'<!doctype html>\n<html lang="zh-CN">\n<head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{bnh.htmlescape(page_title)}</title><style>{CSS_STYLE}</style></head>\n<body>'
        f'<div id="topbar"><button id="side-toggle-btn" type="button" onclick="toggleSide()">☰ 隐藏目录</button>'
        f'<h1>📚 {bnh.htmlescape(page_title)}</h1></div>\n'
        f'<div id="layout"><aside id="side"><div class="side-head">'
        f'<input id="search" placeholder="搜索 {len(sources_data)} 份笔记...">'
        f'<span class="count" id="count">{len(sources_data)}</span></div>\n'
        f'<div id="nav">{"".join(nav_parts)}</div>\n'
        f'</aside><main id="content">{"".join(page_parts)}</main></div>\n'
        f'<script id="data" type="application/json">{json_blob}</script>\n'
        f'{d3_tags}\n'
        f'<script>{APP_JS}</script>\n</body></html>'
    )
    bnh.write_if_changed(out_html, html_out)
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "root": str(root),
        "output_html": str(out_html),
        "sources": len(sources_data),
        "bytes": out_html.stat().st_size,
        "total_headings": sum(s["heading_count"] for s in sources_data),
        "total_flashcards": sum(len(s["modules"]["flashcards"]) for s in sources_data),
        "total_quiz": sum(len(s["modules"]["quiz"]) for s in sources_data),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True, help="批产根目录（包含 01_xxx 等子目录）")
    ap.add_argument("--out", type=Path, default=None, help="输出合并 HTML 路径")
    ap.add_argument("--title", default="", help="合并页面主标题")
    ap.add_argument("--inline-d3", action="store_true", help="内联 13 个 D3 JS 到单个 HTML 文件中")
    ap.add_argument("--start", type=int, default=None)
    ap.add_argument("--end", type=int, default=None)
    ap.add_argument("--audit-json", type=Path, default=None, help="写出合并元数据统计 JSON")
    args = ap.parse_args()
    out_html = args.out or (args.root.resolve().parent / f"{args.root.resolve().name}_合并交互式笔记.html")
    info = build_merged_html(
        args.root,
        out_html,
        title=args.title,
        inline_d3=args.inline_d3,
        start=args.start,
        end=args.end,
    )
    if args.audit_json:
        args.audit_json.parent.mkdir(parents=True, exist_ok=True)
        args.audit_json.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
