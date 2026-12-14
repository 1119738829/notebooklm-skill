#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render local NotebookLM artifacts into offline interactive HTML notes."""

from __future__ import annotations

import argparse
import ast
import hashlib
import html
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


FILE_SPECS = {
    "report": "01_报告.md",
    "slides": "02_演示文稿.pdf",
    "mindmap": "03_思维导图.json",
    "flashcards": "04_闪卡.json",
    "quiz": "05_测验.json",
}
INFOGRAPHIC_DIR = "06_信息图"
FRONT_SCAFFOLD_HEADING_RE = re.compile(
    r"(?:前置防漏(?:控制|执行总账)|前置控制模块|写前盘点|前置盘点|全账编排规范|覆盖总账)"
)
TAIL_SCAFFOLD_HEADING_RE = re.compile(
    r"(?:报告末尾核查(?:与知识点索引)?|末尾机器核查(?:清单(?:与统计)?)?|终极核对与统计(?:模块)?|全文总结与对账系统|全文知识点索引清单|覆盖统计)"
)
TAB_ORDER = [
    ("report", "报告"),
    ("slides", "演示文稿"),
    ("mindmap", "思维导图"),
    ("quiz", "测试"),
    ("infographics", "信息图"),
]
MODULE_KEYS = {key for key, _ in TAB_ORDER}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
ESCAPE_TRANSLATION = str.maketrans(
    {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}
)

# LaTeX 归一化守卫: embeddable Python 以 safe_path=True 启动时脚本目录不进
# sys.path, 裸 import 会静默失败并让 HTML 保留字面 LaTeX(实测残留 1531 处)。
# 因此这里显式补路径, 且失败时一次性告警, 不再假装成功。
try:
    _GUARD_DIR = str(Path(__file__).resolve().parent)
    if _GUARD_DIR not in sys.path:
        sys.path.insert(0, _GUARD_DIR)
    import latex_guard as _latex_guard
except Exception as _guard_exc:  # noqa: BLE001
    _latex_guard = None
    print(f"WARN latex_guard 未生效, HTML 可能残留 LaTeX: {type(_guard_exc).__name__}: {_guard_exc}")


RESEARCH_CITATION_MARKER_RE = re.compile(
    r"\[\s*(?:cite\s*[:：]\s*|\^\s*)?\d+(?:\s*[,，\-–—]\s*\d+)*\s*\](?!\()",
    re.IGNORECASE,
)
_RESEARCH_CITATION_CLUSTER_RE = re.compile(
    rf"([ \t]*){RESEARCH_CITATION_MARKER_RE.pattern}(?:[ \t]*{RESEARCH_CITATION_MARKER_RE.pattern})*([ \t]*)",
    re.IGNORECASE,
)
_RESEARCH_REF_TAIL_LINE_RE = re.compile(
    r"^\s*(?:\d{1,3}[.、．\)]|[-*+]|\[\s*(?:\^\s*)?\d{1,3}\s*\]:?)\s+.*https?://\S+",
    re.IGNORECASE,
)
_RESEARCH_HR_LINE_RE = re.compile(r"^\s*(?:---+|\*\*\*+|___+)\s*$")
RESEARCH_REFERENCE_HEADING_RE = re.compile(
    r"(?:\d+|[一二三四五六七八九十]+)?[.、．]?"
    r"(?:引用来源|参考资料|参考文献|参考来源|资料来源|信息来源|来源清单|引用资料|引用文献|文献来源|Sources|References|WorksCited)",
    re.IGNORECASE,
)


def strip_citation_markers(text: str) -> str:
    """Strip inline citation markers such as [1], [^1], [cite: 1, 2] cleanly."""
    if not text:
        return ""

    def _replace_cluster(match: re.Match[str]) -> str:
        src = match.string
        start, end = match.span()
        lead = match.group(1)
        trail = match.group(2)
        prev_ch = src[start - 1] if start > 0 else ""
        next_ch = src[end] if end < len(src) else ""
        if next_ch in ("", "\n", "\r") or prev_ch in ("", "\n", "\r"):
            return ""
        if next_ch in "。，、；：！？）》」』】.,;:)":
            return ""
        if next_ch == "|" or prev_ch == "|":
            return " " if (lead or trail) else ""
        if (
            (lead or trail)
            and re.match(r"[A-Za-z0-9*_~)]", prev_ch)
            and re.match(r"[A-Za-z0-9*_~(]", next_ch)
        ):
            return " "
        return ""

    return _RESEARCH_CITATION_CLUSTER_RE.sub(_replace_cluster, text)


def strip_reference_matter(md_text: str) -> str:
    """Reading copy of a deep-research report: no citation marks, no source list.

    This is the ONLY place that strips citations, so the cloud writer, the HTML
    merge and the PDF merge can never disagree about what "clean" means.
    """
    if not md_text:
        return ""
    lines = md_text.splitlines()
    drop_from: int | None = None
    for index, line in enumerate(lines):
        match = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if not match:
            continue
        title = re.sub(r"[\s:：\-—_|*]+", "", match.group(2))
        if RESEARCH_REFERENCE_HEADING_RE.fullmatch(title):
            drop_from = index
            break
    if drop_from is not None:
        heading_level = len(re.match(r"^\s{0,3}(#{1,6})", lines[drop_from]).group(1))  # type: ignore[union-attr]
        kept: List[str] = lines[:drop_from]
        for line in lines[drop_from + 1 :]:
            match = re.match(r"^\s{0,3}(#{1,6})\s+", line)
            if match and len(match.group(1)) < heading_level:
                kept.append(line)
        lines = kept

    tail = len(lines) - 1
    while tail >= 0 and not lines[tail].strip():
        tail -= 1
    idx = tail
    ref_count = 0
    block_start: Optional[int] = None
    while idx >= 0:
        cur = lines[idx]
        if not cur.strip():
            idx -= 1
            continue
        if _RESEARCH_REF_TAIL_LINE_RE.match(cur):
            ref_count += 1
            block_start = idx
            idx -= 1
            continue
        break
    if block_start is not None and ref_count >= 1:
        probe = block_start - 1
        while probe >= 0 and not lines[probe].strip():
            probe -= 1
        if probe >= 0 and _RESEARCH_HR_LINE_RE.match(lines[probe]):
            lines = lines[:probe]
        elif ref_count >= 2:
            lines = lines[:block_start]
    while lines and (not lines[-1].strip() or _RESEARCH_HR_LINE_RE.match(lines[-1])):
        lines.pop()
    return strip_citation_markers("\n".join(lines)).rstrip() + "\n"


def read_text(path: Path) -> str:
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    # 云端报告原文自带 LaTeX, HTML 又没挂数学渲染器, 学生端会直接看到字面乱码。
    # 在唯一的读取咽喉点做等价归一化(内容指纹把关, 中文与数值必须逐字不变)。
    if _latex_guard is None:
        return raw
    return _latex_guard.normalize_text(raw)


def is_scaffold_heading(title: str) -> bool:
    text = str(title or "").strip()
    if not text:
        return False
    compact = re.sub(r"\s+", "", text)
    return bool(
        FRONT_SCAFFOLD_HEADING_RE.search(text)
        or FRONT_SCAFFOLD_HEADING_RE.search(compact)
        or TAIL_SCAFFOLD_HEADING_RE.search(text)
        or TAIL_SCAFFOLD_HEADING_RE.search(compact)
    )


def strip_report_scaffolding(md_text: str) -> str:
    """Remove front coverage ledgers, tail machine audit tables, and 07_图解 previews."""
    text = str(md_text or "")
    text = re.sub(
        r"(?ms)\n?>\s*\*\*图解\s*\d+[^\n]*\n!\[[^\]]*\]\(07_图解/[^)]+\)\s*\n*",
        "\n",
        text,
    )
    text = re.sub(r"(?m)^\s*!\[[^\]]*\]\(07_图解/[^)]+\)\s*$\n?", "", text)
    lines = text.splitlines()
    keep: List[str] = []
    drop_until_level: Optional[int] = None
    in_fence = False
    for line in lines:
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            if drop_until_level is None:
                keep.append(line)
            continue
        if not in_fence:
            heading = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*$", line)
            if heading:
                lvl = len(heading.group(1))
                title = heading.group(2).strip()
                if drop_until_level is not None and lvl <= drop_until_level:
                    drop_until_level = None
                if drop_until_level is None and is_scaffold_heading(title):
                    drop_until_level = lvl
        if drop_until_level is None:
            keep.append(line)
    while keep and (not keep[-1].strip() or re.match(r"^\s*[-=_]{3,}\s*$", keep[-1])):
        keep.pop()
    out = "\n".join(keep)
    out = re.sub(r"[，,；;]?\s*(?:并)?在报告末尾的?《全文知识点索引清单》[^。]*。", "。", out)
    out = re.sub(r"[，,；;]?\s*(?:并)?在《全文知识点索引清单》[^。]*。", "。", out)
    out = re.sub(r"[，,；;]?\s*在正文与末尾《全文知识点索引清单》中[^，,。]*", "", out)
    out = re.sub(r"[，,；;]?\s*详见文末《[^》]*全文知识点索引清单》[^。]*。", "。", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.rstrip() + ("\n" if out.strip() else "")


def load_json(path: Path) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if _latex_guard is not None:
            data = _latex_guard.normalize_obj(data)
        return data
    except Exception:
        return None


def source_has_content(source_path: Path) -> bool:
    report_path = source_path / FILE_SPECS["report"]
    if report_path.exists() and report_path.stat().st_size > 0 and read_text(report_path).strip():
        return True
    for key in ("slides", "mindmap", "flashcards", "quiz"):
        artifact = source_path / FILE_SPECS[key]
        if artifact.exists() and artifact.stat().st_size > 0:
            return True
    info_folder = source_path / INFOGRAPHIC_DIR
    if info_folder.exists():
        for image_path in info_folder.iterdir():
            if image_path.is_file() and image_path.suffix.lower() in IMAGE_SUFFIXES and image_path.stat().st_size > 0:
                return True
    return False


def htmlescape(value: Any) -> str:
    return str(value if value is not None else "").translate(ESCAPE_TRANSLATION)


def write_if_changed(path: Path, content: str) -> bool:
    data = content.encode("utf-8")
    try:
        if path.exists() and path.read_bytes() == data:
            return False
    except OSError:
        pass
    path.write_bytes(data)
    return True


def safe_anchor(raw: str, fallback: str) -> str:
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    cleaned = re.sub(r"\s+", "-", raw.strip().lower())
    cleaned = re.sub(r"[^\w\u4e00-\u9fff\-]+", "", cleaned, flags=re.UNICODE)
    return f"{fallback}-{digest}-{cleaned[:48]}" if cleaned else f"{fallback}-{digest}"


def fuzzy_score(query: str, candidate: str) -> float:
    query = re.sub(r"[\s\u3000]+", "", query).lower()
    candidate = re.sub(r"[\s\u3000]+", "", candidate).lower()
    if not query:
        return 0.0
    if query == candidate:
        return 1000.0
    if query in candidate:
        return 700.0 + min(len(query), 80) - 0.001 * len(candidate)
    left = query.lstrip("一二三四五六七八九十0123456789.、．()（）:： ")
    right = candidate.lstrip("一二三四五六七八九十0123456789.、．()（）:： ")
    if left and right and (left in right or right in left):
        return 500.0 + min(len(left), 50)
    total = max(len(candidate), 1)
    hits = sum(1 for char in set(query) if char in candidate)
    return 80.0 * hits / len(set(query)) if query else 0.0


class MarkdownRenderer:
    def __init__(self) -> None:
        self.footnotes: List[str] = []

    def inline(self, text: str) -> str:
        placeholders: List[str] = []

        def stash(value: str) -> str:
            placeholders.append(value)
            return f"\x00INLINE{len(placeholders)-1}\x00"

        text = re.sub(r"(`+)([\s\S]*?)\1", lambda m: stash("<code>" + htmlescape(m.group(2)) + "</code>"), text)
        text = re.sub(r"(!?)\[([^\]]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)", lambda m: stash(self.link(m)), text)
        text = re.sub(r"<br\s*/?>", lambda _: stash("<br>"), text, flags=re.IGNORECASE)
        text = htmlescape(text)
        text = re.sub(r"\*\*\*([^*\n]+)\*\*\*", r"<strong><em>\1</em></strong>", text)
        text = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", text)
        text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", text)
        text = re.sub(r"~~([^~\n]+)~~", r"<del>\1</del>", text)
        text = re.sub(r"`([^`\n]+)`", lambda m: "<code>" + m.group(1).translate(ESCAPE_TRANSLATION) + "</code>", text)
        return re.sub(r"\x00INLINE(\d+)\x00", lambda m: placeholders[int(m.group(1))], text)

    def link(self, match: re.Match) -> str:
        bang, label, target, title = match.groups()
        label = htmlescape(label)
        title_attr = f' title="{htmlescape(title)}"' if title else ""
        if bang:
            return f'<img src="{htmlescape(target)}" alt="{label}"{title_attr}>'
        if target.startswith("#"):
            return f'<a href="{htmlescape(target)}"{title_attr}>{label}</a>'
        return f'<a href="{htmlescape(target)}" target="_blank" rel="noopener"{title_attr}>{label}</a>'

    def render(self, markdown: str) -> Tuple[str, List[Dict[str, Any]]]:
        self.footnotes = []
        lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        blocks: List[str] = []
        headings: List[Dict[str, Any]] = []
        index = 0
        while index < len(lines):
            line = lines[index]
            if not line.strip() or re.match(r"^\s*[-=_]{3,}\s*$", line):
                index += 1
                continue
            if line.lstrip().startswith("```"):
                marker = line.lstrip()
                code_lines: List[str] = []
                index += 1
                while index < len(lines) and not lines[index].lstrip().startswith("```"):
                    code_lines.append(lines[index])
                    index += 1
                index += 1
                blocks.append("<pre><code>" + htmlescape("\n".join(code_lines)) + "</code></pre>")
                continue
            match = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
            if match:
                level = len(match.group(1))
                title = match.group(2).strip()
                anchor = safe_anchor(title, f"h{level}")
                headings.append({"level": level, "text": title, "anchor": anchor})
                blocks.append(f'<h{level} id="{anchor}" data-heading="{htmlescape(title)}">{self.inline(title)}</h{level}>')
                index += 1
                continue
            fence = self.match_table(lines, index)
            if fence:
                blocks.append(fence[0])
                index = fence[1]
                continue
            if re.match(r"^\s*(?:[-*+]|\d+[.)])\s+", line):
                item, index = self.render_list(lines, index)
                blocks.append(item)
                continue
            if re.match(r"^\s*>\s?", line):
                quote_lines: List[str] = []
                while index < len(lines) and re.match(r"^\s*>\s?", lines[index]):
                    quote_lines.append(re.sub(r"^\s*>\s?", "", lines[index]))
                    index += 1
                blocks.append("<blockquote>" + self.paragraph(quote_lines) + "</blockquote>")
                continue
            footnote = re.match(r"^\s*\[\^([^\]]+)\]:\s*(.*)$", line)
            if footnote:
                self.footnotes.append(f"<li><b>{htmlescape(footnote.group(1))}</b> {self.inline(footnote.group(2))}</li>")
                index += 1
                continue
            if re.match(r"^\s*<(hr|hr/|hr\s*/|table|div|details)", line, re.I):
                blocks.append(line.strip())
                index += 1
                continue
            paragraph_lines: List[str] = []
            while index < len(lines):
                current = lines[index]
                if not current.strip():
                    break
                if re.match(r"^(#{1,6})\s+", current) or current.lstrip().startswith("```"):
                    break
                if re.match(r"^\s*(?:[-*+]|\d+[.)])\s+", current) or re.match(r"^\s*>\s?", current):
                    break
                if self.match_table(lines, index):
                    break
                paragraph_lines.append(current)
                index += 1
            blocks.append(self.paragraph(paragraph_lines))
        if self.footnotes:
            blocks.append('<section class="footnotes"><h2>脚注</h2><ol>' + "".join(self.footnotes) + "</ol></section>")
        return "\n".join(f'<section class="md-block">{block}</section>' for block in blocks), headings

    def paragraph(self, lines: Sequence[str]) -> str:
        rendered: List[str] = []
        for line in lines:
            if re.match(r"^\s*[-=_]{3,}\s*$", line):
                rendered.append("<hr>")
            else:
                rendered.append(self.inline(line))
        return "<p>" + "<br>".join(rendered) + "</p>"

    def match_table(self, lines: Sequence[str], index: int) -> Optional[Tuple[str, int]]:
        if index + 1 >= len(lines):
            return None
        header = lines[index].strip()
        divider = lines[index + 1].strip()
        if "|" not in header or not re.match(r"^\s*\|?[\s:\-\|]+\|?\s*$", divider) or "-" not in divider:
            return None
        cells = lambda row: [cell.strip() for cell in row.strip().strip("|").split("|")]
        headers = cells(header)
        alignment = ["left"] * len(headers)
        for position, item in enumerate(cells(divider)):
            if position < len(alignment):
                if item.startswith(":") and item.endswith(":"):
                    alignment[position] = "center"
                elif item.endswith(":"):
                    alignment[position] = "right"
        rows: List[List[str]] = []
        cursor = index + 2
        while cursor < len(lines):
            row = lines[cursor].strip()
            if not row or "|" not in row:
                break
            rows.append(cells(row))
            cursor += 1
        head = "".join(
            f'<th style="text-align:{alignment[pos] if pos < len(alignment) else "left"}">{self.inline(cell)}</th>'
            for pos, cell in enumerate(headers)
        )
        body = "".join(
            "<tr>"
            + "".join(
                f'<td style="text-align:{alignment[pos] if pos < len(alignment) else "left"}">{self.inline(cell)}</td>'
                for pos, cell in enumerate(row)
            )
            + "</tr>"
            for row in rows
        )
        return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>', cursor

    def render_list(self, lines: Sequence[str], index: int) -> Tuple[str, int]:
        first = lines[index]
        ordered = bool(re.match(r"^\s*\d+[.)]\s+", first))
        items: List[str] = []
        while index < len(lines):
            line = lines[index]
            pattern = r"^\s*\d+[.)]\s+" if ordered else r"^\s*[-*+]\s+"
            match = re.match(pattern, line)
            if not match:
                if not line.strip():
                    peek = index + 1
                    if peek < len(lines) and re.match(pattern, lines[peek]):
                        index += 1
                        continue
                break
            indent = len(line) - len(line.lstrip())
            content = line[match.end():].strip()
            index += 1
            while index < len(lines):
                nxt = lines[index]
                if not nxt.strip():
                    if index + 1 < len(lines) and re.match(r"^\s+", lines[index + 1]) and lines[index + 1].strip():
                        index += 1
                        continue
                    break
                if re.match(pattern, nxt) or re.match(r"^\s*(?:[-*+]|\d+[.)])\s+", nxt):
                    break
                if re.match(r"^\s+", nxt) or not re.match(r"^(#{1,6})\s+|^\s*>", nxt):
                    content += " " + nxt.strip()
                    index += 1
                else:
                    break
            nested_html, index = ("", index)
            if index < len(lines):
                nxt = lines[index]
                if re.match(pattern, nxt) and (len(nxt) - len(nxt.lstrip())) > indent:
                    nested_html, index = self.render_list(lines, index)
            items.append("<li>" + self.inline(content) + nested_html + "</li>")
        tag = "ol" if ordered else "ul"
        return f"<{tag}>" + "".join(items) + f"</{tag}>", index


def normalize_mindmap(data: Any) -> Dict[str, Any]:
    if isinstance(data, list):
        if len(data) == 1 and isinstance(data[0], dict):
            data = data[0]
        else:
            data = {"title": "思维导图", "children": data}
    if not isinstance(data, dict):
        data = {"title": "思维导图"}

    if isinstance(data.get("topic"), dict):
        data = data["topic"]

    def convert(node: Any) -> Dict[str, Any]:
        if isinstance(node, str):
            return {"title": node, "children": []}
        if isinstance(node, list):
            return {"title": "", "children": [convert(item) for item in node]}
        if not isinstance(node, dict):
            return {"title": str(node), "children": []}
        title = node.get("title") or node.get("name") or node.get("label") or node.get("text") or node.get("topic") or ""
        if isinstance(title, dict):
            title = title.get("title") or title.get("name") or ""
        raw_children = None
        for key in ("children", "topics", "nodes", "subnodes", "items"):
            if node.get(key) is not None:
                raw_children = node.get(key)
                break
        children = []
        if isinstance(raw_children, list):
            children = [convert(item) for item in raw_children]
        elif isinstance(raw_children, dict):
            children = [convert(raw_children)]
        description = node.get("description") or node.get("note") or node.get("summary") or ""
        image = node.get("image") or node.get("img") or ""
        return {"title": str(title), "children": children, "description": str(description), "image": str(image)}

    return convert(data)


def count_mindmap_nodes(node: Mapping[str, Any]) -> int:
    return 1 + sum(count_mindmap_nodes(child) for child in node.get("children", []))


def first_text(value: Any) -> str:
    if isinstance(value, Mapping):
        for key in ("content", "text", "title", "name", "label", "front", "back", "question", "answer", "explanation"):
            if value.get(key) is not None:
                nested = first_text(value[key])
                if nested:
                    return nested
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "；".join(filter(None, (first_text(item) for item in value)))
    return "" if value is None else str(value)


def rich_text(value: Any) -> str:
    if isinstance(value, str) and value.startswith("{") and value.endswith("}"):
        try:
            parsed = ast.literal_eval(value)
            if isinstance(parsed, (Mapping, list)):
                return rich_text(parsed)
        except Exception:
            pass
    if isinstance(value, Mapping):
        if "flashcardContentBlock" in value:
            return rich_text(value["flashcardContentBlock"])
        for key in ("content", "text", "title", "name", "label", "question", "answer", "explanation"):
            if value.get(key) is not None:
                nested = rich_text(value[key])
                if nested:
                    return nested
        return first_text(value)
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, (rich_text(item) for item in value)))
    return "" if value is None else str(value)


def pick_fields(item: Mapping[str, Any], candidates: Sequence[str], default: str = "") -> str:
    for key in candidates:
        if key in item and item[key] not in (None, ""):
            return first_text(item[key])
    return default


def normalize_flashcards(data: Any) -> List[Dict[str, str]]:
    if isinstance(data, Mapping):
        for key in ("cards", "flashcards", "items", "data"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        return []
    cards: List[Dict[str, str]] = []
    for item in data:
        if not isinstance(item, Mapping):
            front, back = str(item), ""
        else:
            front = rich_text(item.get("front")) or pick_fields(item, ("question", "term", "title", "prompt", "concept", "name", "text"))
            back = rich_text(item.get("back")) or pick_fields(item, ("answer", "definition", "description", "explanation", "content", "detail"))
            hint = rich_text(item.get("hint")) or ""
            explanation = rich_text(item.get("explanation")) or rich_text(item.get("rationale")) or ""
            if not front and not back:
                front, back = first_text(item), ""
        if front or back:
            cards.append({"front": front or "正面", "back": back or "（无内容）", "hint": hint, "explanation": explanation})
    return cards


def normalize_options(value: Any) -> List[Dict[str, str]]:
    options: List[Dict[str, str]] = []
    if isinstance(value, Mapping):
        pairs = list(value.items())
    elif isinstance(value, list):
        pairs = [(None, item) for item in value]
    else:
        return options
    for key, item in pairs:
        if isinstance(item, Mapping):
            text = pick_fields(item, ("text", "content", "label", "value", "option", "description"))
            correct = bool(item.get("correct") or item.get("is_correct") or item.get("isCorrect"))
            rationale = rich_text(item.get("rationale")) or rich_text(item.get("explanation")) or ""
        else:
            text, correct, rationale = first_text(item), False, ""
        letter = str(key) if key is not None else ""
        if not re.fullmatch(r"[A-Za-z]", letter or ""):
            letter = chr(ord("A") + len(options))
        if text or correct:
            options.append({"letter": letter.upper(), "text": text, "correct": correct, "rationale": rationale})
    return options


def normalize_quiz(data: Any) -> List[Dict[str, Any]]:
    if isinstance(data, Mapping):
        for key in ("questions", "quiz", "items", "data"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        return []
    questions: List[Dict[str, Any]] = []
    for raw in data:
        if not isinstance(raw, Mapping):
            questions.append({"question": str(raw), "options": [], "answer": "", "explanation": "", "hint": ""})
            continue
        question = pick_fields(raw, ("question", "stem", "title", "prompt", "text", "content"))
        question_type = str(raw.get("type") or "").strip()
        options = normalize_options(
            raw.get("options") or raw.get("choices") or raw.get("answers") or raw.get("answerOptions")
        )
        answer = pick_fields(raw, ("answer", "correct_answer", "correctAnswer", "correct", "correct_option", "solution"))
        explanation = rich_text(raw.get("explanation")) or rich_text(raw.get("rationale")) or rich_text(raw.get("feedback")) or rich_text(raw.get("reason")) or rich_text(raw.get("analysis"))
        if isinstance(raw.get("grading"), Mapping):
            grading = raw["grading"]
            explanation = explanation or rich_text(grading.get("rationale"))
            answer = answer or rich_text(grading.get("modelAnswer")) or pick_fields(grading, ("modelAnswer", "model_answer", "answer"))
        if not answer and isinstance(raw.get("bestAnswer"), (str, Mapping)):
            answer = rich_text(raw.get("bestAnswer"))
        if not answer and isinstance(raw.get("acceptableAnswers"), list):
            answer = "；".join(filter(None, (rich_text(item) for item in raw["acceptableAnswers"])))
        if options and not answer:
            correct = [option["letter"] for option in options if option["correct"]]
            answer = ", ".join(correct)
        if not question_type:
            if options:
                question_type = "multiple_select" if sum(1 for option in options if option["correct"]) > 1 else "multiple_choice"
            else:
                question_type = "short_answer" if answer else "fill_in_the_blank"
        questions.append({
            "question": question,
            "type": question_type,
            "options": options,
            "answer": answer,
            "explanation": explanation,
            "hint": rich_text(raw.get("hint")) or "",
        })
    return questions


def normalize_infographics(folder: Path, state: Any) -> List[Dict[str, Any]]:
    images: List[Dict[str, Any]] = []
    seen = set()
    entries = []
    if isinstance(state, list):
        entries = state
    elif isinstance(state, Mapping):
        entries = state.get("infographics") or []
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        raw_name = str(entry.get("file") or entry.get("filename") or "").replace("\\", "/")
        if not raw_name:
            continue
        if not Path(raw_name).name.startswith("00_原版"):
            continue
        relative_name = raw_name if raw_name.lower().startswith(INFOGRAPHIC_DIR.lower() + "/") else f"{INFOGRAPHIC_DIR}/{raw_name}"
        path = folder / relative_name
        if path.exists() and path.suffix.lower() in IMAGE_SUFFIXES:
            seen.add(path.resolve())
            images.append({"file": relative_name, "scope": entry.get("scope") or entry.get("chapters") or []})
    try:
        directory_entries = sorted((folder / INFOGRAPHIC_DIR).iterdir(), key=lambda item: item.name)
    except OSError:
        directory_entries = []
    for path in directory_entries:
        if (
            path.is_file()
            and path.suffix.lower() in IMAGE_SUFFIXES
            and path.name.startswith("00_原版")
            and path.resolve() not in seen
        ):
            images.append({"file": f"{INFOGRAPHIC_DIR}/{path.name}", "scope": []})
    return images


def build_knowledge_figure_index(
    report_text: str, infographics: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    if not infographics:
        return []
    numbered = sorted(
        enumerate(infographics, start=1),
        key=lambda pair: int(re.search(r"(\d+)", pair[1]["file"]).group(1))
        if re.search(r"(\d+)", pair[1]["file"])
        else pair[0],
    )
    order = [item for _, item in numbered]
    headings: List[str] = []
    for line in report_text.splitlines():
        match = re.match(r"^#{2,6}\s+(.+?)\s*$", line)
        if match:
            headings.append(re.sub(r"^[一二三四五六七八九十\d]+[、.．)\s]+", "", match.group(1)).strip())
    entries: List[Dict[str, Any]] = []
    for index, figure in enumerate(order):
        lower = max(0, index * max(1, len(headings) - 1) // max(1, len(order)))
        upper = max(lower + 1, (index + 1) * max(1, len(headings)) // max(1, len(order)))
        entries.append(
            {
                "file": figure["file"],
                "knowledge": headings[lower:upper] or [f"信息图第{index + 1}组"],
            }
        )
    return entries


def word_count(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def find_source_folders(root: Path) -> List[Tuple[Path, Optional[Mapping[str, Any]]]]:
    state = load_json(root / "_state.json")
    entries: List[Tuple[Path, Optional[Mapping[str, Any]]]] = []
    used_folders = set()
    if isinstance(state, Mapping):
        for item in state.values():
            if not isinstance(item, Mapping):
                continue
            folder_name = item.get("folder")
            if folder_name:
                path = root / str(folder_name)
                if path.is_dir():
                    entries.append((path, item))
                    used_folders.add(path.resolve())
    for path in sorted((item for item in root.iterdir() if item.is_dir()), key=lambda item: item.name):
        if path.name.startswith("_"):
            continue
        if not re.match(r"^\d", path.name):
            continue
        if path.resolve() not in used_folders:
            entries.append((path, None))
    return entries


def chapter_scope_list(scope: Any) -> str:
    if isinstance(scope, str):
        return htmlescape(scope)
    if isinstance(scope, Sequence):
        return htmlescape("；".join(str(item) for item in scope))
    return ""


CSS_TEMPLATE = r"""
:root{--bg:#f5f8fc;--card:#fff;--line:#dce6f1;--ink:#172c42;--muted:#5d7186;--brand:#0f5d8c;--brand2:#1279ad;--ok:#17845c;--bad:#bb4132;--soft:#e8f2f9}
*{box-sizing:border-box}html,body{margin:0;padding:0;background:var(--bg);color:var(--ink);font-family:"Microsoft YaHei","PingFang SC","Segoe UI",sans-serif;line-height:1.65}
button,input{font:inherit}.topbar{position:sticky;top:0;z-index:20;display:flex;justify-content:space-between;gap:20px;align-items:center;padding:18px 30px;background:rgba(255,255,255,.96);backdrop-filter:blur(8px);border-bottom:1px solid var(--line);box-shadow:0 2px 12px rgba(20,40,70,.06)}
.topbar h1{margin:0;font-size:22px;color:var(--brand)}.meta-bar{margin-top:5px;font-size:13px;color:var(--muted)}
.btn{display:inline-flex;align-items:center;gap:6px;padding:9px 16px;border:1px solid #c8d9e7;border-radius:8px;background:#fff;color:var(--brand);text-decoration:none;white-space:nowrap}
.btn:hover{border-color:var(--brand2);background:var(--soft)}.tabs{position:sticky;top:76px;z-index:15;display:flex;gap:8px;padding:12px 30px;background:rgba(245,248,252,.96);border-bottom:1px solid var(--line);overflow:auto}
.tab{flex:0 0 auto;min-width:96px;padding:10px 20px;border:1px solid var(--line);border-radius:9px;background:#fff;color:var(--muted);cursor:pointer}
.tab.ready{color:var(--brand);font-weight:700}.tab.active,.tab:hover{background:var(--brand);border-color:var(--brand);color:#fff}
.tab.active small,.tab:hover small{color:#fff}.tab small.pending{display:block;font-size:11px;color:var(--bad);font-weight:400}
main{padding:22px 30px 60px;max-width:1500px;margin:0 auto}.pane{display:none}.pane.active{display:block;animation:fade .18s ease}
@keyframes fade{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
.toolbar{display:flex;align-items:center;gap:12px;margin-bottom:14px}.toolbar input{flex:0 0 min(420px,90vw);padding:9px 12px;border:1px solid var(--line);border-radius:8px;background:#fff}
.toolbar .count{font-size:13px;color:var(--muted)}.report-layout{display:grid;grid-template-columns:270px minmax(0,1fr);gap:22px}
.toc{position:sticky;top:148px;align-self:start;max-height:calc(100vh - 180px);overflow:auto;padding:16px;background:var(--card);border:1px solid var(--line);border-radius:12px}
.toc-title{font-size:15px;font-weight:700;color:var(--brand);margin-bottom:10px}.toc nav{display:flex;flex-direction:column}
.toc a{padding:5px 0;color:var(--ink);text-decoration:none;font-size:13px;border-left:2px solid transparent}.toc a:hover{color:var(--brand2);border-left-color:var(--brand2)}
.toc-h1{font-weight:700}.toc-h2{padding-left:9px}.toc-h3,.toc-h4{padding-left:19px;color:var(--muted)}
.report-body{min-width:0;padding:26px 34px;background:var(--card);border:1px solid var(--line);border-radius:12px;box-shadow:0 2px 14px rgba(24,52,89,.05)}
.md-block{margin:0 0 18px}.report-body h1,.report-body h2,.report-body h3,.report-body h4,.report-body h5,.report-body h6{color:var(--brand);margin:24px 0 12px;line-height:1.35}
.report-body h1{font-size:25px;border-bottom:2px solid var(--soft);padding-bottom:9px}.report-body h2{font-size:21px}
.report-body h3{font-size:18px}.report-body h4{font-size:16px}.report-body h5,.report-body h6{font-size:15px;color:var(--brand2)}
.report-body p{margin:0 0 13px}.report-body ul,.report-body ol{margin:0 0 14px;padding-left:25px}.report-body li{margin:5px 0}
.report-body a{color:var(--brand2)}.report-body code{padding:2px 5px;border-radius:4px;background:#f0f5f8;font-family:Consolas,Menlo,monospace;font-size:.93em}
.report-body pre{overflow:auto;padding:15px;border-radius:9px;background:#f5f8fa;font-size:13px}.report-body pre code{background:transparent;padding:0}
.table-wrap{overflow:auto;margin:0 0 18px;border:1px solid var(--line);border-radius:10px}.report-body table{border-collapse:collapse;width:100%;font-size:14px}
th,td{border-bottom:1px solid var(--line);padding:10px 12px;vertical-align:top}th{background:var(--soft);color:var(--brand);font-weight:700}tr:last-child td{border-bottom:0}
blockquote{margin:0 0 18px;padding:12px 16px;background:#f8fbfd;border-left:4px solid var(--brand2);color:#38536a}.report-body hr{margin:22px 0;border:0;border-top:1px solid var(--line)}
mark{background:#fff08a;padding:1px 2px;border-radius:3px}.flash-target{outline:3px solid #f9c366;outline-offset:4px;transition:outline-color .8s}
.iframe-wrap,.pdf-actions{margin:0 0 14px}.pane iframe{display:block;width:100%;min-height:calc(100vh - 220px);height:1000px;border:1px solid var(--line);border-radius:12px;background:#fff}
.mindmap,.flashcards,.quiz-list,.infographics{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px}
.module-status{margin:0 0 14px;color:var(--muted);font-size:13px}.mindmap ul{list-style:none;margin:0;padding-left:0}
.mindmap ul ul{padding-left:26px;border-left:1px solid #c8d9e7}.mindmap li{margin:6px 0}.mindmap .node{max-width:900px;text-align:left;padding:7px 12px;border:1px solid var(--line);border-radius:8px;background:#f9fbfd;cursor:pointer}
.mindmap .node:hover{background:var(--soft);border-color:var(--brand2);color:var(--brand)}.flash-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(310px,1fr));gap:18px;margin-top:16px}
.mindmap-toolbar{display:flex;gap:10px;align-items:center;margin-bottom:12px}.mindmap-toolbar .btn{padding:8px 14px}.mindmap-canvas-wrap{height:640px;border:1px solid var(--line);border-radius:12px;background:#f7fbff;overflow:hidden}.mindmap-canvas-wrap svg{width:100%;height:100%;cursor:grab}.mindmap-canvas-wrap svg.dragging{cursor:grabbing}.mm-link{fill:none;stroke:#9dbdd3;stroke-width:1.6px}.mm-node rect{fill:#fff;stroke:#5e7f97}.mm-node text{fill:#12324a;font-size:12.5px;font-weight:600}.mm-node.branch rect{fill:#fff;stroke:var(--brand)}.mm-node.leaf rect{fill:#fff;stroke:#a9c6da}.mm-node.selected rect{stroke:var(--brand2);stroke-width:2}.mm-node.has-image rect{stroke:var(--brand2);stroke-dasharray:5 3}.mm-image-preview{margin-top:12px;padding:14px;border:1px solid var(--line);border-radius:12px;background:#fff}.mm-image-preview img{display:block;width:100%;max-height:560px;object-fit:contain;border-radius:8px}.mm-image-title{margin-bottom:8px;color:var(--brand);font-weight:700}
.flashcard{position:relative;min-height:220px}.card-face{position:relative;width:100%;min-height:220px;height:auto;max-height:none;padding:18px 18px 84px;display:flex;flex-direction:column;justify-content:flex-start;gap:12px;border:1px solid var(--line);border-radius:12px;background:#fff;cursor:pointer;text-align:left;overflow:visible}
.card-face.back{display:none;transform:rotateY(180deg);background:#f7fbff}.flashcard.flipped .front{display:none}.flashcard.flipped .back{display:flex}
.fc-text{flex:1 1 auto;white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;max-height:none;overflow:visible}.card-face small{color:var(--muted);position:absolute;left:18px;right:18px;bottom:54px}.badge{align-self:flex-start;padding:3px 9px;border-radius:999px;background:var(--soft);color:var(--brand);font-size:12px;font-weight:700}
.fc-actions{position:absolute;left:0;right:0;bottom:14px;display:flex;gap:10px;flex-wrap:wrap}.fc-btn{flex:1 1 92px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:#fff;cursor:pointer;line-height:1.3}
.fc-btn:hover{border-color:var(--brand2);background:var(--soft)}.flash-grid{padding-bottom:44px}.flashcard.known .fc-btn.know{background:#e6f7ef;border-color:var(--ok);color:var(--ok);font-weight:700}
.flashcard.unknown .fc-btn.unknown{background:#fdeeed;border-color:var(--bad);color:var(--bad);font-weight:700}
.figure-link{flex:0 0 auto;background:#fff7e8;border-color:#f3c986;color:#9a5b00}.knowledge-list{margin-top:10px;font-size:12.5px;color:var(--muted);line-height:1.7}.knowledge-list span{display:inline-block;margin:3px 6px 0 0;padding:2px 8px;border-radius:999px;background:var(--soft);color:var(--brand)}
.quiz-item{margin:0 0 20px;padding:18px;border:1px solid var(--line);border-radius:11px;background:#fff}.quiz-item .num{color:var(--brand);font-weight:700}.quiz-type{margin-left:8px;padding:2px 8px;border-radius:999px;background:var(--soft);color:var(--brand);font-size:12px}.quiz-hint{margin-top:8px;color:var(--muted);font-size:13px}.quiz-textarea{width:100%;min-height:96px;margin-top:10px;padding:10px;border:1px solid var(--line);border-radius:9px;font:inherit;resize:vertical}.quiz-model{margin-top:10px;padding:12px;border-radius:9px;background:#f7fbff;white-space:pre-wrap}.blank-input{width:100%;padding:10px;border:1px solid var(--line);border-radius:9px;font:inherit;margin-top:8px}
.quiz-item[data-flashcard]:focus{outline:2px solid var(--brand);outline-offset:2px}
.stem{margin:10px 0 14px;white-space:pre-wrap}.options{display:flex;flex-direction:column;gap:9px}.option{padding:10px 13px;text-align:left;border:1px solid var(--line);border-radius:9px;background:#fbfdfe;cursor:pointer}
.option:hover{border-color:var(--brand2)}.option.correct{border-color:var(--ok);background:#eaf7f0}.option.wrong{border-color:var(--bad);background:#fdf0ef}
.feedback{margin-top:12px;padding:12px;border-radius:9px;background:#f8fbfd}.feedback.good{border-left:4px solid var(--ok)}.feedback.bad{border-left:4px solid var(--bad)}
.answer,.explanation{margin-top:10px}.explanation{white-space:pre-wrap;color:#38536a}.fig{margin:0 0 24px;padding:16px;border:1px solid var(--line);border-radius:12px;background:#fff}
.fig img{display:block;width:100%;height:auto;border-radius:8px}.scope{margin-top:12px;display:flex;flex-wrap:wrap;gap:8px;align-items:center}.scope-label{font-size:13px;color:var(--muted)}
.scope button{padding:6px 11px;border:1px solid var(--line);border-radius:7px;background:#f8fbfd;cursor:pointer;color:var(--brand)}.scope button:hover{background:var(--soft)}
.scope-notice{margin:0 0 16px;padding:14px 18px;border:1px solid #f0c9a8;border-left:5px solid #d97706;border-radius:10px;background:#fff8ed;color:#7c4a12}
.scope-notice b{color:#8a4b06}.scope-notice ul{margin:8px 0 0;padding-left:22px}.scope-notice li{margin:3px 0}
.empty-state{padding:40px;text-align:center;background:var(--card);border:1px dashed #c4d5e5;border-radius:12px;color:var(--muted)}.empty-state b{display:block;margin-bottom:8px;color:var(--brand)}
.index-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:20px;padding:25px 30px 60px;max-width:1500px;margin:0 auto}
.card{display:block;padding:20px;background:var(--card);border:1px solid var(--line);border-radius:12px;color:var(--ink);text-decoration:none;box-shadow:0 2px 12px rgba(30,60,90,.05)}
.card:hover{border-color:var(--brand2);transform:translateY(-1px)}.card-head{display:flex;justify-content:space-between;gap:12px;align-items:flex-start}.card-head b{font-size:16px;color:var(--brand)}
.badge.ok,.pill.ok{background:#e6f7ef;color:var(--ok)}.badge.partial,.pill.bad{background:#fdeeed;color:var(--bad)}.stat,.chapters{margin-top:10px;font-size:13px;color:var(--muted)}
.modules{display:flex;flex-wrap:wrap;gap:7px;margin-top:13px}.pill{padding:3px 9px;border-radius:999px;background:var(--soft);font-size:12px}
@media(max-width:900px){.topbar,.tabs,main{padding-left:16px;padding-right:16px}.topbar{align-items:flex-start}.report-layout{grid-template-columns:1fr}.toc{position:static;max-height:300px}.tabs{top:105px}}
@media print{.topbar,.tabs,.toc,.toolbar,.fc-actions,.pdf-actions{display:none!important}body{background:#fff}main{padding:0;max-width:none}.pane{display:none!important}.pane.active{display:block!important}.report-body,.mindmap,.flashcards,.quiz-list,.infographics,.fig{border:0;box-shadow:none}.flashcard{page-break-inside:avoid}}
"""

JS_TEMPLATE = r"""
const tabState={mindmap:false,flashcards:false,quiz:false,infographics:false};
let originalReportHTML='',knownCount=0,unknownCount=0;
function qa(sel,root=document){return Array.from(root.querySelectorAll(sel))}
function q(sel,root=document){return root.querySelector(sel)}
function normText(text){return String(text||'').replace(/[\s\u3000]+/g,'').toLowerCase()}
function activateTab(key){
  qa('.tab').forEach(btn=>btn.classList.toggle('active',btn.dataset.tab===key));
  qa('.pane').forEach(pane=>pane.classList.toggle('active',pane.dataset.pane===key));
  if(key==='mindmap'&&!tabState.mindmap)renderMindmap();
  if(key==='flashcards'&&!tabState.flashcards)renderFlashcards();
  if(key==='quiz'&&!tabState.quiz)renderQuiz();
  if(key==='infographics'&&!tabState.infographics)renderInfographics();
}
function flashNode(node){node.classList.add('flash-target');setTimeout(()=>node.classList.remove('flash-target'),1600)}
function scoreMatch(needle,hay){
  needle=normText(needle);hay=normText(hay);if(!needle||!hay)return 0;
  if(needle===hay)return 1000;if(hay.includes(needle))return 700+Math.min(needle.length,80);
  let clean=t=>t.replace(/^[一二三四五六七八九十0-9.、．()（）:：\s]+/,'');
  let a=clean(needle),b=clean(hay);if(a&&b&&(b.includes(a)||a.includes(b)))return 500+Math.min(a.length,50);
  let uniq=[...new Set(needle)];let hits=uniq.filter(ch=>hay.includes(ch)).length;return 80*hits/uniq.length;
}
function findReportHeading(title){
  let best=null,bestScore=0;
  REPORT_HEADINGS.forEach(item=>{let score=scoreMatch(title,item.text);if(score>bestScore){bestScore=score;best=item}});
  if(best&&bestScore>=20){let node=document.getElementById(best.anchor);if(node)return node}
  let wanted=normText(title),fallback=null;
  qa('#report-body h1,#report-body h2,#report-body h3,#report-body h4').forEach(node=>{let score=scoreMatch(wanted,node.textContent);if(score>=100&&(!fallback||score>fallback.score))fallback={node,score}});
  return fallback&&fallback.node;
}
function gotoReport(title,where){
  activateTab('report');let target=title?findReportHeading(title):null;
  if(target){target.scrollIntoView({behavior:'smooth',block:'start'});flashNode(target)}else{window.scrollTo({top:0,behavior:'smooth'})}
  return !!target;
}
function renderMindmap(){
  let pane=q('[data-pane="mindmap"]');if(!pane)return;let root=document.createElement('div');root.className='mindmap';
  let count=0;
  function walk(node,parent,depth){
    count++;node.__depth=depth;node.__parent=parent;
    (node.children||[]).forEach(child=>walk(child,node,depth+1));
  }
  walk(MINDMAP,null,0);
  let toolbar=document.createElement('div');toolbar.className='mindmap-toolbar';
  let status=document.createElement('div');status.className='module-status';status.textContent='共 '+count+' 个节点，支持缩放 / 拖拽；点击节点跳转报告。';
  let resetBtn=document.createElement('button');resetBtn.type='button';resetBtn.className='btn';resetBtn.textContent='重置视图';
  toolbar.append(status,resetBtn);pane.prepend(toolbar);
  let canvasWrap=document.createElement('div');canvasWrap.className='mindmap-canvas-wrap';
  let svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('role','img');svg.setAttribute('aria-label','思维导图');canvasWrap.appendChild(svg);
  let imagePreview=document.createElement('div');imagePreview.className='mm-image-preview';imagePreview.hidden=true;
  root.append(canvasWrap,imagePreview);pane.appendChild(root);
  let transform={x:0,y:0,k:1};
  let linksLayer=document.createElementNS('http://www.w3.org/2000/svg','g');
  let nodesLayer=document.createElementNS('http://www.w3.org/2000/svg','g');
  svg.append(linksLayer,nodesLayer);
  let nodes=[];
  function nodeWidth(node){return Math.min(340,Math.max(130,node.title.length*13+28))}
  function nodeHeight(node){return 34}
  function build(){
    nodesLayer.textContent='';linksLayer.textContent='';nodes=[];
    let depths={};
    (function collect(node){depths[node.__depth]=(depths[node.__depth]||0)+1;if(node.children)node.children.forEach(collect)})(MINDMAP);
    let levelOffsets={},levelCounts={};
    (function assign(node){
      let depth=node.__depth;levelCounts[depth]=(levelCounts[depth]||0);
      if(node.children&&node.children.length){node.children.forEach(assign)}
      else{node.__y=levelCounts[depth]*52;levelCounts[depth]++}
      node.__x=depth*410;
    })(MINDMAP);
    (function adjust(node){
      if(node.children&&node.children.length){node.children.forEach(adjust);node.__y=(node.children[0].__y+node.children[node.children.length-1].__y)/2}
    })(MINDMAP);
    (function spread(){
      let groups={};
      nodes2Flat(MINDMAP).forEach(node=>{(groups[node.__depth]=groups[node.__depth]||[]).push(node)});
      Object.keys(groups).forEach(k=>{let arr=groups[k].sort((a,b)=>a.__y-b.__y);for(let i=1;i<arr.length;i++){let minY=arr[i-1].__y+44;if(arr[i].__y<minY)arr[i].__y=minY}});
    })();
    let minY=Math.min(...nodes2Flat(MINDMAP).map(node=>node.__y)),offsetY=-minY;
    function nodes2Flat(node){let arr=[node];(node.children||[]).forEach(child=>arr.push(...nodes2Flat(child)));return arr}
    nodes2Flat(MINDMAP).forEach(node=>{node.__y+=offsetY});
    nodes2Flat(MINDMAP).forEach(node=>{
      let width=nodeWidth(node),height=nodeHeight(node),x=node.__x,y=node.__y;
      let g=document.createElementNS('http://www.w3.org/2000/svg','g');
      g.setAttribute('class','mm-node '+(node.children&&node.children.length?'branch':'leaf')+(node.image?' has-image':''));
      g.setAttribute('transform','translate('+x+','+y+')');
      let rect=document.createElementNS('http://www.w3.org/2000/svg','rect');
      rect.setAttribute('width',width);rect.setAttribute('height',height);rect.setAttribute('rx',8);
      let text=document.createElementNS('http://www.w3.org/2000/svg','text');
      text.setAttribute('x',12);text.setAttribute('y',21);text.textContent=node.title.length>24?node.title.slice(0,23)+'…':node.title;
      g.append(rect,text);nodesLayer.appendChild(g);nodes.push({node,g,rect,width});
      if(node.__parent){
        let path=document.createElementNS('http://www.w3.org/2000/svg','path');
        path.setAttribute('class','mm-link');
        path.setAttribute('d','M'+(node.__parent.__x+nodeWidth(node.__parent))+','+(node.__parent.__y+17)+' C'+(node.__x-40)+','+(node.__parent.__y+17)+' '+(node.__x-40)+','+(y+17)+' '+node.__x+','+(y+17));
        linksLayer.appendChild(path);
      }
      const showNode=()=>{
        qa('.mm-node.selected',svg).forEach(el=>el.classList.remove('selected'));g.classList.add('selected');
        let previewShown=false;
        if(node.image){
          imagePreview.hidden=false;imagePreview.innerHTML='';
          let title=document.createElement('div');title.className='mm-image-title';title.textContent='关联图解：'+(node.title||'知识点');
          let image=document.createElement('img');image.loading='lazy';image.src=node.image;image.alt=node.title||'关联图解';
          imagePreview.append(title,image);
          previewShown=true;
        }else{
          imagePreview.hidden=true;imagePreview.innerHTML='';
        }
        let target=findReportHeading(node.title);
        if(target){target.scrollIntoView({behavior:'smooth',block:'start'});flashNode(target)}
        return previewShown
      };
      g.addEventListener('click',showNode);
      g.addEventListener('pointerup',showNode);
    });
    applyTransform();
  }
  function applyTransform(){
    linksLayer.setAttribute('transform','translate('+transform.x+','+transform.y+') scale('+transform.k+')');
    nodesLayer.setAttribute('transform','translate('+transform.x+','+transform.y+') scale('+transform.k+')');
  }
  function resetView(){transform={x:0,y:0,k:1};applyTransform()}
  resetBtn.addEventListener('click',resetView);
  svg.addEventListener('wheel',event=>{event.preventDefault();let factor=event.deltaY<0?1.15:1/1.15;transform.k=Math.min(3,Math.max(.25,transform.k*factor));applyTransform()},{passive:false});
  let drag=null;
  svg.addEventListener('pointerdown',event=>{drag={x:event.clientX,y:event.clientY,tx:transform.x,ty:transform.y};svg.classList.add('dragging');svg.setPointerCapture(event.pointerId)});
  svg.addEventListener('pointermove',event=>{if(!drag)return;transform.x=drag.tx+event.clientX-drag.x;transform.y=drag.ty+event.clientY-drag.y;applyTransform()});
  svg.addEventListener('pointerup',()=>{drag=null;svg.classList.remove('dragging')});
  build();
  tabState.mindmap=true;
}
function renderFlashcards(){
  let pane=q('[data-pane="flashcards"]');if(!pane)return;let wrap=document.createElement('div');wrap.className='flashcards';
  let progress=document.createElement('div');progress.className='module-status';let reset=document.createElement('button');reset.type='button';reset.className='btn';reset.textContent='重置标记';
  let controls=document.createElement('div');controls.style.cssText='display:flex;gap:12px;align-items:center;margin-bottom:6px';controls.append(progress,reset);wrap.appendChild(controls);
  let grid=document.createElement('div');grid.className='flash-grid';wrap.appendChild(grid);
  function update(){progress.textContent='共 '+FLASHCARDS.length+' 张 · 已标记 '+(knownCount+unknownCount)+'/'+FLASHCARDS.length+' · 认识 '+knownCount+' · 不认识 '+unknownCount}
  FLASHCARDS.forEach((card,index)=>{
    let item=document.createElement('article');item.className='flashcard';
    let front=document.createElement('button');front.type='button';front.className='card-face front';front.innerHTML='<span class="badge">正面</span>';
    let frontText=document.createElement('div');frontText.className='fc-text';frontText.textContent=card.front||'正面';front.appendChild(frontText);front.insertAdjacentHTML('beforeend','<small>点击查看背面</small>');
    let back=document.createElement('button');back.type='button';back.className='card-face back';back.innerHTML='<span class="badge">背面</span>';
    let backText=document.createElement('div');backText.className='fc-text';backText.textContent=card.back||'（无内容）';back.appendChild(backText);back.insertAdjacentHTML('beforeend','<small>点击返回正面</small>');
    let actions=document.createElement('div');actions.className='fc-actions';
    let know=document.createElement('button');know.type='button';know.className='fc-btn know';know.textContent='认识';
    let unknown=document.createElement('button');unknown.type='button';unknown.className='fc-btn unknown';unknown.textContent='不认识';
    let figure=(KNOWLEDGE_FIGURES[index%Math.max(1,KNOWLEDGE_FIGURES.length)]||{}).file;
    if(figure){let link=document.createElement('button');link.type='button';link.className='fc-btn figure-link';link.textContent='对应信息图';link.addEventListener('click',event=>{event.stopPropagation();activateTab('infographics');let target=q('[data-pane="infographics"] figure img[src="'+figure+'"]');if(target)target.scrollIntoView({behavior:'smooth',block:'center'})});actions.appendChild(link)}
    front.addEventListener('click',()=>item.classList.add('flipped'));back.addEventListener('click',()=>item.classList.remove('flipped'));
    know.addEventListener('click',()=>{if(!item.classList.contains('known')){knownCount++;if(item.classList.contains('unknown'))unknownCount--}item.classList.remove('unknown');item.classList.add('known');update()});
    unknown.addEventListener('click',()=>{if(!item.classList.contains('unknown')){unknownCount++;if(item.classList.contains('known'))knownCount--}item.classList.remove('known');item.classList.add('unknown');update()});
    actions.append(know,unknown);item.append(front,back,actions);grid.appendChild(item);
  });
  reset.addEventListener('click',()=>{knownCount=unknownCount=0;qa('.flashcard',grid).forEach(item=>item.classList.remove('known','unknown'));update()});
  update();pane.appendChild(wrap);tabState.flashcards=true;
}
function renderQuiz(){
  let pane=q('[data-pane="quiz"]');if(!pane)return;let wrap=document.createElement('div');wrap.className='quiz-list';
  let typeNames={multiple_choice:'单选',multiple_select:'多选',fill_in_the_blank:'填空',short_answer:'简答'};
  let status=document.createElement('div');status.className='module-status';status.textContent='共 '+FLASHCARDS.length+' 张闪卡 + '+QUIZ.length+' 道题；闪卡按简答题排版，连续按空格依次显示下一张答案。';wrap.appendChild(status);
  let revealers=[];
  if(!Number.isInteger(window.__activeFlashIndex))window.__activeFlashIndex=-1;
  FLASHCARDS.forEach((card,index)=>{
    let item=document.createElement('article');item.className='quiz-item';item.tabIndex=0;item.dataset.flashcard='1';
    let heading=document.createElement('div');
    let num=document.createElement('span');num.className='num';num.textContent='闪卡 '+(index+1);
    let type=document.createElement('span');type.className='quiz-type';type.textContent='简答';
    heading.append(num,type);
    let stem=document.createElement('div');stem.className='stem';stem.textContent=card.front||'（无题干）';
    item.append(heading,stem);
    let reveal=document.createElement('button');reveal.type='button';reveal.className='btn';reveal.textContent='显示答案';
    let answer=document.createElement('div');answer.className='quiz-model';answer.style.display='none';
    answer.textContent='参考答案：'+(card.back||'（未提供）');
    if(card.explanation){let exp=document.createElement('div');exp.className='explanation';exp.textContent='解析：'+card.explanation;answer.appendChild(exp)}
    let answerShown=false;
    let revealAnswer=()=>{if(answerShown)return;answerShown=true;item.dataset.revealed='1';answer.style.display='block';reveal.disabled=true;reveal.textContent='已显示答案';item.scrollIntoView({behavior:'smooth',block:'center'})};
    reveal.addEventListener('click',revealAnswer);
    item.addEventListener('click',()=>{window.__activeFlashIndex=index});
    item.addEventListener('focusin',()=>{window.__activeFlashIndex=index});
    revealers.push({item:item,reveal:revealAnswer});
    item.append(reveal,answer);
    wrap.appendChild(item);
  });
  window.__flashRevealers=revealers;
  if(!window.__quizSpaceHandler){
    window.__quizSpaceHandler=event=>{
      if(event.code!=='Space'&&event.key!==' ')return;
      let active=document.querySelector('.pane.active[data-pane="quiz"]');if(!active)return;
      let tag=(document.activeElement&&document.activeElement.tagName||'').toLowerCase();
      if(tag==='input'||tag==='textarea')return;
      let list=window.__flashRevealers||[];
      let current=Number.isInteger(window.__activeFlashIndex)?window.__activeFlashIndex:-1;
      let next=null;
      if(current>=0&&list[current]&&list[current].item.dataset.revealed!=='1')next=list[current];
      else next=list.slice(current+1).find(entry=>entry.item.dataset.revealed!=='1');
      if(next){event.preventDefault();next.reveal()}
    };
    document.addEventListener('keydown',window.__quizSpaceHandler);
  }
  QUIZ.forEach((quiz,index)=>{
    let item=document.createElement('article');item.className='quiz-item';let heading=document.createElement('div');
    let num=document.createElement('span');num.className='num';num.textContent='第 '+(index+1)+' 题';heading.appendChild(num);
    let type=document.createElement('span');type.className='quiz-type';type.textContent=typeNames[quiz.type]||quiz.type||'题目';heading.appendChild(type);
    if(quiz.answer){let ans=document.createElement('span');ans.style.cssText='margin-left:10px;color:#5d7186;font-size:12px';ans.textContent='参考答案：'+quiz.answer;heading.appendChild(ans)}
    let stem=document.createElement('div');stem.className='stem';stem.textContent=quiz.question||'（无题干）';
    item.append(heading,stem);
    if(quiz.options&&quiz.options.length){
      let options=document.createElement('div');options.className='options';let correctLetters=[];
      let letters=(String(quiz.answer||'').toUpperCase().match(/[A-Z]/g)||[]);
      (quiz.options||[]).forEach(option=>{if(option.correct||letters.includes(option.letter.toUpperCase())&&!correctLetters.includes(option.letter))correctLetters.push(option.letter)});
      (quiz.options||[]).forEach(option=>{
      let btn=document.createElement('button');btn.type='button';btn.className='option';btn.textContent=option.letter+'. '+(option.text||'');
      btn.addEventListener('click',()=>{
        if(item.dataset.answered)return;item.dataset.answered='1';btn.classList.add('selected');
        let correct=correctLetters.includes(option.letter);let feedback=document.createElement('div');feedback.className='feedback '+(correct?'good':'bad');
        feedback.textContent=correct?'回答正确':'回答错误';
        if(correctLetters.length){qa('.option',item).forEach(node=>{let letter=node.textContent.slice(0,1);if(correctLetters.includes(letter))node.classList.add('correct')})}
        if(!correct)btn.classList.add('wrong');
        if(quiz.explanation){let exp=document.createElement('div');exp.className='explanation';exp.textContent='解析：'+quiz.explanation;feedback.appendChild(exp)}
        item.appendChild(feedback);
      });
      options.appendChild(btn);
      });
      item.appendChild(options);wrap.appendChild(item);
    }else{
      let inputArea=document.createElement('div');
      if(quiz.type==='fill_in_the_blank'){
        let input=document.createElement('input');input.type='text';input.className='blank-input';input.placeholder='请输入答案后提交';
        let submit=document.createElement('button');submit.type='button';submit.className='btn';submit.textContent='提交答案';submit.style.marginTop='10px';
        submit.addEventListener('click',()=>{
          if(item.dataset.answered)return;item.dataset.answered='1';
          let value=input.value.trim();let expected=String(quiz.answer||'').trim();
          let correct=expected&&(value===expected||expected.includes(value)&&value.length>=2);
          let feedback=document.createElement('div');feedback.className='feedback '+(correct?'good':'bad');feedback.textContent=correct?'回答正确':'回答错误';
          let answer=document.createElement('div');answer.className='answer';answer.textContent='参考答案：'+(expected||'（未提供）');feedback.appendChild(answer);
          if(quiz.explanation){let exp=document.createElement('div');exp.className='explanation';exp.textContent='解析：'+quiz.explanation;feedback.appendChild(exp)}
          item.appendChild(feedback);input.disabled=true;submit.disabled=true;
        });
        inputArea.append(input,submit);
      }else{
        let textarea=document.createElement('textarea');textarea.className='quiz-textarea';textarea.placeholder='请输入答案后提交';
        let submit=document.createElement('button');submit.type='button';submit.className='btn';submit.textContent='提交答案';submit.style.marginTop='10px';
        submit.addEventListener('click',()=>{
          if(item.dataset.answered)return;item.dataset.answered='1';
          let feedback=document.createElement('div');feedback.className='feedback good';feedback.textContent='已提交，请对照参考答案自评。';
          let answer=document.createElement('div');answer.className='quiz-model';answer.textContent='参考答案：'+(quiz.answer||'（未提供）');
          if(quiz.explanation){let exp=document.createElement('div');exp.className='explanation';exp.textContent='解析：'+quiz.explanation;answer.appendChild(exp)}
          feedback.appendChild(answer);item.appendChild(feedback);textarea.disabled=true;submit.disabled=true;
        });
        inputArea.append(textarea,submit);
      }
      item.appendChild(inputArea);wrap.appendChild(item);
    }
  });
  pane.appendChild(wrap);tabState.quiz=true;
}
function renderInfographics(){
  let pane=q('[data-pane="infographics"]');if(!pane)return;let wrap=document.createElement('div');wrap.className='infographics';
  if(!INFOGRAPHICS.length){wrap.innerHTML='<div class="empty-state"><b>信息图生成中 / 未完成</b><span>将图片放入 06_信息图 后重新运行脚本即可显示。</span></div>';pane.appendChild(wrap);tabState.infographics=true;return}
  INFOGRAPHICS.forEach((figure,index)=>{
    let fig=document.createElement('figure');fig.className='fig';fig.id='infographic-'+index;
    let img=document.createElement('img');img.loading='lazy';img.src=figure.file;img.alt=figure.file;fig.appendChild(img);
    wrap.appendChild(fig);
  });
  pane.appendChild(wrap);tabState.infographics=true;
}
function clearReportMarks(){qa('#report-body mark').forEach(mark=>{let parent=mark.parentNode;parent.replaceChild(document.createTextNode(mark.textContent),mark);parent.normalize()})}
function reportSearch(term){
  let body=q('#report-body'),counter=q('#report-search-count');if(!body)return;
  if(originalReportHTML)body.innerHTML=originalReportHTML;originalReportHTML=body.innerHTML;
  clearReportMarks();term=String(term||'').trim();
  if(!term){counter.textContent='';return}
  let wanted=term.toLowerCase(),nodes=[],walker=document.createTreeWalker(body,NodeFilter.SHOW_TEXT,{acceptNode(node){
    if(!node.nodeValue.trim())return NodeFilter.FILTER_REJECT;let parent=node.parentElement;
    if(!parent||['SCRIPT','STYLE','MARK','TEXTAREA'].includes(parent.tagName))return NodeFilter.FILTER_REJECT;return NodeFilter.FILTER_ACCEPT;
  }});
  while(walker.nextNode())nodes.push(walker.currentNode);
  nodes.forEach(node=>{let text=node.nodeValue,lower=text.toLowerCase(),cursor=0,index=lower.indexOf(wanted),parts=[];
    while(index>=0){if(index>cursor)parts.push(document.createTextNode(text.slice(cursor,index)));parts.push(document.createElement('mark'));parts[parts.length-1].textContent=text.slice(index,index+wanted.length);cursor=index+wanted.length;index=lower.indexOf(wanted,cursor)}
    if(!parts.length)return;if(cursor<text.length)parts.push(document.createTextNode(text.slice(cursor)));let parent=node.parentNode;parent.replaceChild(parts[0],node);let prev=parts[0];parts.slice(1).forEach(part=>{prev.after(part);prev=part});
  });
  let marks=qa('#report-body mark');counter.textContent=marks.length?(marks.length+' 处匹配'):'无匹配';
}
qa('.tab').forEach(btn=>btn.addEventListener('click',()=>activateTab(btn.dataset.tab)));
let searchInput=q('#report-search'),searchTimer=null;
if(searchInput)searchInput.addEventListener('input',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>reportSearch(searchInput.value),180)});
window.addEventListener('hashchange',()=>{let heading=REPORT_HEADINGS.find(item=>item.anchor===location.hash.slice(1));if(heading)gotoReport(heading.text,'hash')});
"""


def build_source_html(
    source_path: Path,
    state_item: Optional[Mapping[str, Any]],
    generated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    renderer = MarkdownRenderer()
    report_text = ""
    headings: List[Dict[str, Any]] = []
    report_html = ""
    report_path = source_path / FILE_SPECS["report"]
    if report_path.exists():
        report_text = strip_report_scaffolding(read_text(report_path))
        report_html, headings = renderer.render(report_text)
        report_html = re.sub(
            rf'<section class="md-block">\s*<h2[^>]*>.*?{FRONT_SCAFFOLD_HEADING_RE.pattern}.*?</h2>.*?(?=<section class="md-block">\s*<h[12])',
            "",
            report_html,
            count=1,
            flags=re.S,
        )
        tail_match = re.search(
            rf"<h[1-6][^>]*>[^<]*{TAIL_SCAFFOLD_HEADING_RE.pattern}",
            report_html,
            flags=re.I,
        )
        if tail_match:
            tail_section = report_html.rfind('<section class="md-block">', 0, tail_match.start())
            if tail_section >= 0:
                report_html = report_html[:tail_section]
        headings = [
            item
            for item in headings
            if not is_scaffold_heading(str(item.get("text") or ""))
        ]

    slide_path = source_path / FILE_SPECS["slides"]
    slide_ready = slide_path.exists() and slide_path.stat().st_size > 0
    slides_html = (
        f'<iframe src="{htmlescape(slide_path.name)}" title="演示文稿"></iframe>'
        f'<div class="pdf-actions"><a class="btn" href="{htmlescape(slide_path.name)}" target="_blank">新窗口打开 PDF</a></div>'
        if slide_ready
        else '<div class="empty-state"><b>演示文稿生成中 / 未完成</b><span>检测到 PDF 后重新运行脚本即可自动嵌入。</span></div>'
    )

    mind_raw = load_json(source_path / FILE_SPECS["mindmap"]) if (source_path / FILE_SPECS["mindmap"]).exists() else None
    mind_node = normalize_mindmap(mind_raw) if mind_raw is not None else {"title": "", "children": []}

    def _scrub_mind_node(node: Dict[str, Any]) -> Dict[str, Any]:
        clean_children = []
        for child in node.get("children") or []:
            ctitle = str(child.get("title") or child.get("name") or "")
            if is_scaffold_heading(ctitle):
                continue
            clean_children.append(_scrub_mind_node(child))
        img_val = str(node.get("image") or "")
        if "07_图解" in img_val:
            img_val = ""
        return {
            "title": node.get("title") or "",
            "children": clean_children,
            "description": node.get("description") or "",
            "image": img_val,
        }

    if mind_node.get("title") or mind_node.get("children"):
        mind_node = _scrub_mind_node(mind_node)
    mind_count = count_mindmap_nodes(mind_node) if mind_node.get("title") or mind_node.get("children") else 0

    flash_raw = load_json(source_path / FILE_SPECS["flashcards"]) if (source_path / FILE_SPECS["flashcards"]).exists() else None
    flashcards = normalize_flashcards(flash_raw) if flash_raw is not None else []

    quiz_raw = load_json(source_path / FILE_SPECS["quiz"]) if (source_path / FILE_SPECS["quiz"]).exists() else None
    questions = normalize_quiz(quiz_raw) if quiz_raw is not None else []

    info_folder = source_path / INFOGRAPHIC_DIR
    info_state = None
    if isinstance(state_item, Mapping):
        modules = state_item.get("modules")
        if not isinstance(modules, Mapping):
            modules = state_item
        if isinstance(modules, Mapping):
            info_state = modules.get("infographics")
    infographics = normalize_infographics(source_path, info_state) if info_folder.exists() else []

    headings_json = json.dumps(headings, ensure_ascii=False).replace("</", "<\\/")
    mind_json = json.dumps(mind_node, ensure_ascii=False).replace("</", "<\\/")
    flash_json = json.dumps(flashcards, ensure_ascii=False).replace("</", "<\\/")
    quiz_json = json.dumps(questions, ensure_ascii=False).replace("</", "<\\/")
    info_json = json.dumps(infographics, ensure_ascii=False).replace("</", "<\\/")
    knowledge_json = json.dumps(
        build_knowledge_figure_index(report_text, infographics), ensure_ascii=False
    ).replace("</", "<\\/")

    title = str((state_item or {}).get("title") or source_path.name)
    modules_ready = {
        "report": bool(report_text),
        "slides": slide_ready,
        "mindmap": mind_count > 0,
        "flashcards": bool(flashcards),
        "quiz": bool(questions or flashcards),
        "infographics": bool(infographics),
    }
    stats = {
        "report_chars": word_count(report_text),
        "flashcards": len(flashcards),
        "quiz_questions": len(questions),
        "mindmap_nodes": mind_count,
        "infographics": len(infographics),
    }

    toc_parts: List[str] = []
    seen_toc: set[str] = set()
    for item in headings:
        level = int(item.get("level") or 0)
        if level > 3:
            continue
        text = str(item.get("text") or "").strip()
        if not text or text in seen_toc:
            continue
        seen_toc.add(text)
        toc_parts.append(
            f'<a href="#{item["anchor"]}" class="toc-h{min(level, 3)}">{htmlescape(text)}</a>'
        )
    toc_items = "".join(toc_parts)
    pane_contents = {
        "report": f'<div class="toolbar"><input id="report-search" type="search" placeholder="搜索报告内容并高亮" aria-label="搜索报告"><span class="count" id="report-search-count"></span></div><div class="report-layout"><aside class="toc"><div class="toc-title">章节目录</div><nav>{toc_items or "<span class=muted>暂无标题</span>"}</nav></aside><article class="report-body" id="report-body">{report_html}</article></div>',
        "slides": slides_html,
    }
    pending_labels = [label for key, label in TAB_ORDER if not modules_ready[key]]
    ready_labels = [label for key, label in TAB_ORDER if modules_ready[key]]
    if pending_labels:
        scope_notice = (
            '<div class="scope-notice"><b>交付范围说明：当前仅含 '
            f'{htmlescape("、".join(ready_labels) or "无")}；未生成：{htmlescape("、".join(pending_labels))}。</b>'
            '<ul><li>标注“未生成”的模块尚无可交付内容，点击后只显示本说明，不会出现空白内容。</li>'
            '<li>请勿将 07_图解 视为六模块完成；图解仅辅助报告与导图定位。</li></ul></div>'
        )
        pending_state = (
            '<div class="empty-state"><b>未生成 / 当前交付范围不包含此模块</b>'
            '<span>该模块尚无本地产物。上方“交付范围说明”列出当前实际包含的模块。</span></div>'
        )
    else:
        scope_notice = ""
        pending_state = '<div class="empty-state"><b>内容为空 / 生成中</b><span>模块文件存在但无有效内容。</span></div>'

    tabs = []
    panes = []
    for order, (key, label) in enumerate(TAB_ORDER):
        status = "ready" if modules_ready[key] else "pending"
        status_text = "" if modules_ready[key] else '<small class="pending">未生成</small>'
        tabs.append(f'<button class="tab {status}" data-tab="{key}" type="button">{label}{status_text}</button>')
        pane_html = pane_contents.get(key, pending_state if not modules_ready[key] else "")
        active_class = " active" if order == 0 else ""
        panes.append(f'<section class="pane{active_class}" data-pane="{key}">{pane_html}</section>')

    style = CSS_TEMPLATE
    script = JS_TEMPLATE
    data_script = (
        "<script>\n"
        f"const REPORT_HEADINGS = {headings_json};\n"
        f"const MINDMAP = {mind_json};\n"
        f"const FLASHCARDS = {flash_json};\n"
        f"const QUIZ = {quiz_json};\n"
        f"const INFOGRAPHICS = {info_json};\n"
        f"const KNOWLEDGE_FIGURES = {knowledge_json};\n"
        "</script>"
    )
    meta = f'<div class="meta-bar">报告 {stats["report_chars"]} 字 · 测试 {len(flashcards)} 闪卡 + {len(questions)} 题 · 导图 {mind_count} 节点 · 信息图 {len(infographics)} 张 · 生成时间 {htmlescape(generated_at)}</div>'
    return (
        f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{htmlescape(title)} · 交互式笔记</title><style>{style}</style></head><body><header class="topbar"><div><h1>{htmlescape(title)}</h1>{meta}</div><a class="btn index-link" href="index.html">汇总入口</a></header><nav class="tabs">{"".join(tabs)}</nav><main>{scope_notice}{"".join(panes)}</main>{data_script}<script>{script}</script></body></html>''',
        {"stats": stats, "ready": modules_ready},
    )


def build_index_html(root: Path, cards: Sequence[Mapping[str, Any]], generated_at: str) -> str:
    rows = []
    for card in cards:
        ready = card["ready"]
        complete = sum(1 for value in ready.values() if value)
        badge = "齐全" if complete == len(MODULE_KEYS) else "未齐全"
        chapters = card.get("chapters", [])
        stat_line = (
            f'{card["stats"]["report_chars"]} 字 · 闪卡 {card["stats"]["flashcards"]} · 测验 {card["stats"]["quiz_questions"]} · '
            f'导图 {card["stats"]["mindmap_nodes"]} · 信息图 {card["stats"]["infographics"]}'
        )
        module_icons = "".join(
            f'<span class="pill {"ok" if ready[key] else "bad"}">{label}</span>' for key, label in TAB_ORDER
        )
        rows.append(
            f'<a class="card" href="{htmlescape(card["href"])}"><div class="card-head"><b>{htmlescape(card["title"])}</b>'
            f'<span class="badge {complete == len(MODULE_KEYS) and "ok" or "partial"}">{badge} {complete}/{len(MODULE_KEYS)}</span></div>'
            f'<div class="stat">{stat_line}</div><div class="modules">{module_icons}</div>'
            f'<div class="chapters">章节 {len(chapters)} 个</div></a>'
        )
    total_chars = sum(card["stats"]["report_chars"] for card in cards)
    total_flash = sum(card["stats"]["flashcards"] for card in cards)
    total_quiz = sum(card["stats"]["quiz_questions"] for card in cards)
    total_mind = sum(card["stats"]["mindmap_nodes"] for card in cards)
    total_info = sum(card["stats"]["infographics"] for card in cards)
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>交互式笔记汇总入口</title><style>{CSS_TEMPLATE}</style></head><body><header class="topbar"><div><h1>交互式笔记汇总入口</h1><div class="meta-bar">{len(cards)} 个源 · 报告 {total_chars} 字 · 闪卡 {total_flash} 张 · 测验 {total_quiz} 题 · 导图 {total_mind} 节点 · 信息图 {total_info} 张 · {htmlescape(generated_at)}</div></div></header><main class="index-grid">{"".join(rows) or '<div class="empty-state"><b>暂无源文件夹</b></div>'}</main></body></html>'''


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="11_全模块_v2 directory")
    parser.add_argument("--source", help="only rebuild a single source folder name")
    args = parser.parse_args()
    root = args.root.resolve()
    if not root.exists():
        print(f"ERROR root not found: {root}")
        return 1
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    cards: List[Dict[str, Any]] = []
    audit: List[Dict[str, Any]] = []
    for source_path, state_item in find_source_folders(root):
        if source_path.name.startswith("_"):
            continue
        if args.source and source_path.name != args.source:
            continue
        html_path = source_path / "00_交互式笔记.html"
        if not source_has_content(source_path):
            if html_path.exists():
                html_path.unlink()
                print(f"SKIP {source_path.name}: no deliverable content; removed placeholder HTML")
            else:
                print(f"SKIP {source_path.name}: no deliverable content")
            continue
        source_html, info = build_source_html(source_path, state_item, generated_at)
        write_if_changed(html_path, source_html)
        card = {
            "title": str((state_item or {}).get("title") or source_path.name),
            "href": f"{source_path.name}/00_交互式笔记.html",
            "chapters": (state_item or {}).get("chapters") or [],
            "ready": info["ready"],
            "stats": info["stats"],
        }
        cards.append(card)
        audit.append({
            "folder": source_path.name,
            "title": card["title"],
            "html": str(html_path),
            "chapters": card["chapters"],
            "ready": info["ready"],
            **info["stats"],
        })
        ready_count = sum(1 for key, _ in TAB_ORDER if info["ready"].get(key))
        print(f"OK {html_path} report_chars={info['stats']['report_chars']} flashcards={info['stats']['flashcards']} quiz={info['stats']['quiz_questions']} ready={ready_count}/{len(TAB_ORDER)}")
    index_path = root / "index.html"
    write_if_changed(index_path, build_index_html(root, cards, generated_at))
    audit_path = root / "_audit.json"
    audit_data = {"generated_at": generated_at, "sources": audit}
    write_if_changed(audit_path, json.dumps(audit_data, ensure_ascii=False, indent=2) + "\n")
    print(f"OK {index_path}")
    print(f"OK {audit_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
