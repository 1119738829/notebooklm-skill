#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ReportLab single-column book PDF builder matching the classic 34-report standard.

Locked layout contract:
- All A4 reading pages are 595.28 x 841.89 pt with 18 mm side margins.
- `演示文稿` pages are 595.28 pt wide with aspect-matched height (e.g. 332.26 pt for 1376x768, 334.84 pt for 16:9), one slide per page.
- Never insert native 1376x768 slide pages: mixed widths make WPS fit-width
  over-zoom the A4 pages and let the bookmark sidebar cover body text.
- `/PageMode /UseNone`; do not force `/PageLayout` or `/OpenAction`.
"""

from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _runtime as rt

rt.configure_stdio()
rt.reexec_with_py314_if_needed(__file__, sys.argv[1:], ("fitz", "PIL", "reportlab", "markdown_it"))

import fitz  # type: ignore
from markdown_it import MarkdownIt  # type: ignore
from PIL import Image as PILImage  # type: ignore
from reportlab.lib import colors  # type: ignore
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT  # type: ignore
from reportlab.lib.pagesizes import A4  # type: ignore
from reportlab.lib.styles import ParagraphStyle  # type: ignore
from reportlab.lib.units import mm  # type: ignore
from reportlab.graphics import renderPDF  # type: ignore
from reportlab.graphics.shapes import Drawing, Path as VectorPath, Rect, String  # type: ignore
from reportlab.pdfbase import pdfmetrics  # type: ignore
from reportlab.pdfbase.ttfonts import TTFont  # type: ignore
from reportlab.platypus import (  # type: ignore
    CondPageBreak,
    Flowable,
    HRFlowable,
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

import build_note_html as bnh
import glyph_safety
import nav_contract

try:
    import latex_guard as _latex_guard
except Exception:  # noqa: BLE001
    _latex_guard = None

LOCAL_CARD_RE = re.compile(r"^第\d+组(?:[_\-.].*)?\.png$", re.IGNORECASE)
CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

PRIMARY = colors.HexColor("#1d48b8")
TEXT = colors.HexColor("#1f2937")
MUTED = colors.HexColor("#64748b")
LINE = colors.HexColor("#d7dee8")
SOFT = colors.HexColor("#eef2ff")
DARK_SLATE = colors.HexColor("#303b54")
SLATE = colors.HexColor("#40506d")
SUB_SLATE = colors.HexColor("#4c586f")

CONTENT_W = A4[0] - 36 * mm  # 174 mm usable frame width
A4_WIDTH_PT = float(A4[0])
A4_HEIGHT_PT = float(A4[1])
SLIDE_16_9_HEIGHT_PT = A4_WIDTH_PT * 9 / 16

MARKDOWN = MarkdownIt("commonmark").enable(["table", "strikethrough"])

_SUP_TRANS = str.maketrans(
    {
        "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
        "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
        "⁺": "+", "⁻": "-", "ⁿ": "n",
    }
)
_SUB_TRANS = str.maketrans(
    {
        "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
        "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
        "₊": "+", "₋": "-",
    }
)
_SUP_RUN = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ]+")
_SUB_RUN = re.compile(r"[₀₁₂₃₄₅₆₇₈₉₊₋]+")


def _unicode_scripts_to_tags(markup: str) -> str:
    """把雅黑缺字形的 Unicode 上下标转成 ReportLab 标签，保留语义与位置。"""
    markup = _SUP_RUN.sub(lambda m: f"<super>{m.group(0).translate(_SUP_TRANS)}</super>", markup)
    markup = _SUB_RUN.sub(lambda m: f"<sub>{m.group(0).translate(_SUB_TRANS)}</sub>", markup)
    return markup


def _register_fonts() -> None:
    msyh = Path(r"C:\Windows\Fonts\msyh.ttc")
    msyhbd = Path(r"C:\Windows\Fonts\msyhbd.ttc")
    consola = Path(r"C:\Windows\Fonts\consola.ttf")
    if "MicrosoftYaHei" not in pdfmetrics.getRegisteredFontNames():
        if not msyh.exists():
            raise SystemExit(f"ERROR: Microsoft YaHei font not found at {msyh}")
        pdfmetrics.registerFont(TTFont("MicrosoftYaHei", str(msyh), subfontIndex=0))
    if "MicrosoftYaHeiBold" not in pdfmetrics.getRegisteredFontNames():
        bold_src = msyhbd if msyhbd.exists() else msyh
        pdfmetrics.registerFont(TTFont("MicrosoftYaHeiBold", str(bold_src), subfontIndex=0))
    pdfmetrics.registerFontFamily(
        "MicrosoftYaHei",
        normal="MicrosoftYaHei",
        bold="MicrosoftYaHeiBold",
        italic="MicrosoftYaHei",
        boldItalic="MicrosoftYaHeiBold",
    )
    if consola.exists() and "Consolas" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("Consolas", str(consola)))


_register_fonts()


def _style(name: str, **kwargs: Any) -> ParagraphStyle:
    base: dict[str, Any] = {
        "fontName": "MicrosoftYaHei",
        "textColor": TEXT,
        "leading": 17,
        "spaceBefore": 0,
        "spaceAfter": 0,
        "wordWrap": "CJK",
    }
    base.update(kwargs)
    return ParagraphStyle(name, **base)


STYLES: dict[str, ParagraphStyle] = {
    "cover_title": _style(
        "cover_title",
        fontSize=20,
        leading=32,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#8fb2dd"),
    ),
    "cover_sub": _style(
        "cover_sub",
        fontSize=11.5,
        leading=20,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#a8c2e2"),
    ),
    "cover_meta": _style(
        "cover_meta",
        fontSize=9.5,
        leading=15,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#a8c2e2"),
    ),
    "cover_group": _style("cover_group", fontName="MicrosoftYaHeiBold", fontSize=15, leading=22, textColor=PRIMARY),
    "cover_item": _style("cover_item", fontSize=11.5, leading=19, textColor=TEXT),
    "chapter": _style("chapter", fontName="MicrosoftYaHeiBold", fontSize=23, leading=34, textColor=PRIMARY),
    "meta": _style("meta", fontSize=9.5, leading=15, textColor=MUTED),
    "h2": _style(
        "h2",
        fontName="MicrosoftYaHei",
        fontSize=17.5,
        leading=26,
        textColor=PRIMARY,
        spaceBefore=16,
        spaceAfter=7,
        keepWithNext=True,
    ),
    "h3": _style(
        "h3",
        fontName="MicrosoftYaHei",
        fontSize=14.5,
        leading=22,
        textColor=DARK_SLATE,
        spaceBefore=12,
        spaceAfter=5,
        keepWithNext=True,
    ),
    "h4": _style(
        "h4",
        fontName="MicrosoftYaHei",
        fontSize=12.5,
        leading=19,
        textColor=SLATE,
        spaceBefore=9,
        spaceAfter=4,
        keepWithNext=True,
    ),
    "h5": _style(
        "h5",
        fontName="MicrosoftYaHei",
        fontSize=11.5,
        leading=18,
        textColor=SUB_SLATE,
        spaceBefore=7,
        spaceAfter=3,
        keepWithNext=True,
    ),
    "h6": _style(
        "h6",
        fontName="MicrosoftYaHei",
        fontSize=10.5,
        leading=16.5,
        textColor=SUB_SLATE,
        spaceBefore=6,
        spaceAfter=2,
        keepWithNext=True,
    ),
    "p": _style("p", fontSize=10.5, leading=19, spaceBefore=1, spaceAfter=3),
    "li_0": _style("li_0", fontSize=10.5, leading=19, leftIndent=14, spaceAfter=1),
    "li_1": _style("li_1", fontSize=10.5, leading=19, leftIndent=28, spaceAfter=1),
    "li_2": _style("li_2", fontSize=10.5, leading=19, leftIndent=42, spaceAfter=1),
    "li_3": _style("li_3", fontSize=10.5, leading=19, leftIndent=56, spaceAfter=1),
    "code": _style(
        "code",
        fontName="MicrosoftYaHei",
        fontSize=8,
        leading=11.5,
        leftIndent=6,
        textColor=colors.HexColor("#1e293b"),
    ),
    "quote": _style("quote", fontSize=10.5, leading=18.5, leftIndent=14, textColor=colors.HexColor("#475569")),
    "table_head": _style("table_head", fontName="MicrosoftYaHeiBold", fontSize=9, leading=14.5, textColor=colors.HexColor("#1e3a8a")),
    "table_cell": _style("table_cell", fontSize=9, leading=14.5, textColor=TEXT),
    "module": _style(
        "module",
        fontName="MicrosoftYaHeiBold",
        fontSize=17.5,
        leading=26,
        textColor=PRIMARY,
        spaceBefore=8,
        spaceAfter=5,
        keepWithNext=True,
    ),
    "module_sub": _style("module_sub", fontSize=11, leading=17, textColor=MUTED, spaceAfter=8, keepWithNext=True),
    "question_title": _style(
        "question_title",
        fontSize=11,
        leading=18.5,
        textColor=colors.HexColor("#111827"),
        spaceBefore=4,
        keepWithNext=True,
    ),
    "option": _style("option", fontSize=10.5, leading=18, leftIndent=10),
    "option_correct": _style("option_correct", fontSize=10.5, leading=18, leftIndent=10, textColor=colors.HexColor("#166534")),
    "badge_l": _style("badge_l", fontName="MicrosoftYaHeiBold", fontSize=9.5, leading=13, textColor=colors.white, alignment=TA_LEFT),
    "badge_r": _style("badge_r", fontName="MicrosoftYaHeiBold", fontSize=9.5, leading=13, textColor=colors.white, alignment=TA_RIGHT),
    "answer_label": _style("answer_label", fontName="MicrosoftYaHeiBold", fontSize=10, leading=14, textColor=colors.white, alignment=TA_CENTER),
    "answer_box": _style("answer_box", fontSize=10.5, leading=18, textColor=colors.HexColor("#166534")),
    "explanation_box": _style("explanation_box", fontSize=10.5, leading=18, textColor=colors.HexColor("#334155")),
}


def load_state_map(root: Path) -> dict[str, dict[str, Any]]:
    state_by_key: dict[str, dict[str, Any]] = {}
    state_path = root / "_state.json"
    if not state_path.exists():
        return state_by_key
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return state_by_key
    if not isinstance(raw, dict):
        return state_by_key
    candidates: list[Any] = []
    if isinstance(raw.get("sources"), list):
        candidates.extend(raw["sources"])
    for key, val in raw.items():
        if key in ("sources", "_meta"):
            continue
        if isinstance(val, dict):
            candidates.append(val)
    for item in candidates:
        if not isinstance(item, dict):
            continue
        if item.get("folder"):
            state_by_key[str(item["folder"])] = item
        if item.get("index") is not None:
            state_by_key[f"idx:{item['index']}"] = item
    return state_by_key


def infer_group_and_title(folder: Path, md_text: str, state_item: dict[str, Any] | None) -> tuple[str, str]:
    group = ""
    if state_item:
        group = str(state_item.get("group") or "").strip()
    if not group:
        stem = re.sub(r"^\d+[_\-\s]+", "", folder.name)
        group = re.sub(r"\d+$", "", stem).strip(" _-") or "学习专题"
    title = ""
    for ln in md_text.splitlines():
        m = re.match(r"^#\s+(.+?)\s*$", ln)
        if m:
            title = m.group(1).strip()
            break
    if not title and state_item:
        title = str(state_item.get("title") or "").strip()
    if not title:
        title = re.sub(r"^\d+[_\-\s]+", "", folder.name) or folder.name
    return group, title


def clean_inline_markdown(value: Any, *, keep_newlines: bool = True, strip_images: bool = True) -> str:
    text = str(value or "")
    text = CTRL_CHARS_RE.sub("", text)
    if _latex_guard is not None:
        text = _latex_guard.normalize_text(text)
    if strip_images:
        text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"（图源：[^）]*）", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    escaped = html_lib.escape(text, quote=False)
    escaped = _unicode_scripts_to_tags(escaped)
    escaped = glyph_safety.normalize(escaped)
    code_font = "MicrosoftYaHei"
    escaped = re.sub(
        r"`([^`\n]+)`",
        lambda m: f'<font name="{code_font}" size="8.5" color="#334155">{m.group(1)}</font>',
        escaped,
    )
    escaped = re.sub(r"\*\*([^\n]+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"~~([^\n~]+?)~~", r"<strike>\1</strike>", escaped)
    if keep_newlines:
        escaped = escaped.replace("\n", "<br/>")
    else:
        escaped = re.sub(r"\s*\n+\s*", " ", escaped)
    return escaped.strip()


def safe_paragraph(markup: str, p_style: ParagraphStyle, plain_fallback: str = "") -> Paragraph:
    text = markup if markup else "&nbsp;"
    try:
        return Paragraph(text, p_style)
    except Exception:  # noqa: BLE001
        raw = plain_fallback or re.sub(r"<[^>]+>", "", text)
        return Paragraph(html_lib.escape(CTRL_CHARS_RE.sub("", raw), quote=False) or "&nbsp;", p_style)


def _inline_token_to_raw(token: Any) -> str:
    if not token:
        return ""
    children = getattr(token, "children", None)
    if not children:
        return str(getattr(token, "content", "") or "")
    parts: list[str] = []
    for ch in children:
        ctype = getattr(ch, "type", "")
        if ctype == "code_inline":
            parts.append(f"`{ch.content}`")
        elif ctype == "softbreak":
            parts.append(" ")
        elif ctype == "hardbreak":
            parts.append("\n")
        elif ctype == "image":
            continue
        elif ctype in ("link_open", "link_close"):
            continue
        elif ctype in ("strong_open", "strong_close"):
            parts.append("**")
        elif ctype in ("s_open", "s_close"):
            parts.append("~~")
        elif ctype == "html_inline":
            if re.match(r"^<br\s*/?>$", str(ch.content or ""), re.IGNORECASE):
                parts.append("\n")
        else:
            parts.append(str(getattr(ch, "content", "") or ""))
    return "".join(parts)


def _plain_text_from_raw(raw: str) -> str:
    t = re.sub(r"`([^`]+)`", r"\1", raw)
    t = re.sub(r"\*\*([^*]+)\*\*", r"\1", t)
    t = re.sub(r"~~([^~]+)~~", r"\1", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    return glyph_safety.normalize(t.replace("\n", " ").strip())


def _visual_width(text: str) -> float:
    total = 0.0
    for ch in text:
        total += 1.75 if ord(ch) > 127 else 1.0
    return total


def _compute_col_widths(rows: list[list[str]], total_w: float) -> list[float]:
    ncols = max((len(r) for r in rows), default=1)
    if ncols <= 1:
        return [total_w]
    scores: list[float] = []
    for col in range(ncols):
        lens = sorted(_visual_width(r[col]) if col < len(r) else 2.0 for r in rows)
        header_w = _visual_width(rows[0][col]) if col < len(rows[0]) else 4.0
        p85 = lens[min(len(lens) - 1, int(len(lens) * 0.85))]
        eff = max(header_w, min(p85, 84.0))
        scores.append(max(4.0, eff) ** 0.72)
    base_min = min(18.0 * mm, total_w / (ncols * 1.45))
    total_score = sum(scores) or float(ncols)
    widths: list[float] = []
    col_mins: list[float] = []
    for col in range(ncols):
        h_plain = _plain_text_from_raw(rows[0][col]) if col < len(rows[0]) else ""
        col_min = base_min
        if 0 < len(h_plain) <= 10 and ncols >= 3:
            hdr_pt = pdfmetrics.stringWidth(h_plain, "MicrosoftYaHeiBold", 8.5) + 11.5
            col_min = max(col_min, min(hdr_pt, 36.0 * mm))
        col_mins.append(col_min)
        widths.append(max(col_min, total_w * (scores[col] / total_score)))
    sum_min = sum(col_mins)
    if sum_min >= total_w * 0.92:
        scale = total_w / sum(widths)
        return [w * scale for w in widths]
    excess_total = sum(max(0.0, w - m) for w, m in zip(widths, col_mins))
    avail_excess = total_w - sum_min
    if excess_total <= 1e-6:
        return col_mins
    ratio = avail_excess / excess_total
    return [m + max(0.0, w - m) * ratio for w, m in zip(widths, col_mins)]


def table_flowable(header_rows: list[list[str]], body_rows: list[list[str]], total_w: float = CONTENT_W) -> Table | None:
    all_rows = header_rows + body_rows
    if not all_rows:
        return None
    ncols = max(len(r) for r in all_rows)
    norm_header = [r + [""] * (ncols - len(r)) for r in header_rows]
    norm_body = [r + [""] * (ncols - len(r)) for r in body_rows]
    norm_all = norm_header + norm_body
    widths = _compute_col_widths(norm_all, total_w)

    data: list[list[Paragraph]] = []
    for r in norm_header:
        data.append([safe_paragraph(clean_inline_markdown(cell), STYLES["table_head"], cell) for cell in r])
    for r in norm_body:
        data.append([safe_paragraph(clean_inline_markdown(cell), STYLES["table_cell"], cell) for cell in r])

    repeat_rows = len(norm_header) if norm_header and len(norm_all) > len(norm_header) else 0
    tbl = Table(data, colWidths=widths, repeatRows=repeat_rows, splitByRow=1, hAlign="LEFT")
    style_cmds: list[tuple[Any, ...]] = [
        ("GRID", (0, 0), (-1, -1), 0.5, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4.5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4.5),
        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
    ]
    if norm_header:
        style_cmds.append(("BACKGROUND", (0, 0), (-1, len(norm_header) - 1), SOFT))
    tbl.setStyle(TableStyle(style_cmds))
    return tbl


def _parse_list(tokens: list[Any], start_idx: int, flowables: list[Any], depth: int = 0) -> int:
    open_tok = tokens[start_idx]
    ordered = open_tok.type == "ordered_list_open"
    close_type = "ordered_list_close" if ordered else "bullet_list_close"
    attrs = dict(open_tok.attrs or {}) if hasattr(open_tok, "attrs") and open_tok.attrs else {}
    try:
        counter = int(attrs.get("start") or 1)
    except Exception:  # noqa: BLE001
        counter = 1
    bullet_char = "• " if depth == 0 else ("◦ " if depth == 1 else "▪ ")
    li_style = STYLES[f"li_{min(3, depth)}"]

    i = start_idx + 1
    while i < len(tokens):
        tok = tokens[i]
        if tok.type == close_type:
            return i + 1
        if tok.type == "list_item_open":
            i += 1
            first_para_emitted = False
            prefix = f"{counter}. " if ordered else bullet_char
            counter += 1
            while i < len(tokens) and tokens[i].type != "list_item_close":
                sub = tokens[i]
                if sub.type == "paragraph_open":
                    raw = _inline_token_to_raw(tokens[i + 1]) if i + 1 < len(tokens) and tokens[i + 1].type == "inline" else ""
                    markup = clean_inline_markdown(raw)
                    if markup:
                        lead = prefix if not first_para_emitted else ""
                        flowables.append(safe_paragraph(lead + markup, li_style, lead + raw))
                        first_para_emitted = True
                    i += 3 if (i + 2 < len(tokens) and tokens[i + 2].type == "paragraph_close") else 1
                elif sub.type == "inline":
                    raw = _inline_token_to_raw(sub)
                    markup = clean_inline_markdown(raw)
                    if markup:
                        lead = prefix if not first_para_emitted else ""
                        flowables.append(safe_paragraph(lead + markup, li_style, lead + raw))
                        first_para_emitted = True
                    i += 1
                elif sub.type in ("bullet_list_open", "ordered_list_open"):
                    i = _parse_list(tokens, i, flowables, depth + 1)
                elif sub.type in ("fence", "code_block"):
                    flowables.append(_code_flowable(sub.content))
                    i += 1
                elif sub.type == "blockquote_open":
                    i = _parse_blockquote(tokens, i, flowables)
                else:
                    i += 1
            if i < len(tokens) and tokens[i].type == "list_item_close":
                i += 1
        else:
            i += 1
    return i


def _parse_blockquote(tokens: list[Any], start_idx: int, flowables: list[Any]) -> int:
    i = start_idx + 1
    while i < len(tokens):
        tok = tokens[i]
        if tok.type == "blockquote_close":
            return i + 1
        if tok.type == "paragraph_open":
            raw = _inline_token_to_raw(tokens[i + 1]) if i + 1 < len(tokens) and tokens[i + 1].type == "inline" else ""
            markup = clean_inline_markdown(raw)
            if markup:
                flowables.append(safe_paragraph("▎ " + markup, STYLES["quote"], raw))
                flowables.append(Spacer(1, 2.5))
            i += 3 if (i + 2 < len(tokens) and tokens[i + 2].type == "paragraph_close") else 1
        elif tok.type in ("bullet_list_open", "ordered_list_open"):
            i = _parse_list(tokens, i, flowables, depth=1)
        else:
            i += 1
    return i


def _parse_table(tokens: list[Any], start_idx: int) -> tuple[Table | None, int]:
    header_rows: list[list[str]] = []
    body_rows: list[list[str]] = []
    in_head = False
    cur_row: list[str] | None = None
    i = start_idx + 1
    while i < len(tokens):
        tok = tokens[i]
        if tok.type == "table_close":
            i += 1
            break
        if tok.type == "thead_open":
            in_head = True
        elif tok.type == "thead_close":
            in_head = False
        elif tok.type == "tr_open":
            cur_row = []
        elif tok.type == "tr_close":
            if cur_row is not None:
                if in_head:
                    header_rows.append(cur_row)
                else:
                    body_rows.append(cur_row)
            cur_row = None
        elif tok.type in ("th_open", "td_open"):
            cell_raw = _inline_token_to_raw(tokens[i + 1]) if i + 1 < len(tokens) and tokens[i + 1].type == "inline" else ""
            if cur_row is not None:
                cur_row.append(cell_raw)
            if i + 2 < len(tokens) and tokens[i + 2].type in ("th_close", "td_close"):
                i += 2
        i += 1
    if not header_rows and body_rows:
        header_rows = [body_rows[0]]
        body_rows = body_rows[1:]
    return table_flowable(header_rows, body_rows, CONTENT_W), i


def _code_flowable(content: str) -> Preformatted:
    content = glyph_safety.normalize(str(content or ""))
    wrapped_lines: list[str] = []
    for ln in str(content or "").rstrip().splitlines() or [""]:
        if pdfmetrics.stringWidth(ln, "MicrosoftYaHei", 8) <= CONTENT_W - 12:
            wrapped_lines.append(ln)
        else:
            wrapped_lines.extend(_wrap_code_line(ln, CONTENT_W - 12))
    return Preformatted("\n".join(wrapped_lines), STYLES["code"])


def _wrap_code_line(line: str, max_width: float) -> list[str]:
    """Wrap a code line by rendered width so CJK prose never overflows the frame."""
    out: list[str] = []
    rest = line
    indent = len(rest) - len(rest.lstrip(" "))
    hang = " " * min(indent + 2, 8)
    while rest:
        if pdfmetrics.stringWidth(rest, "MicrosoftYaHei", 8) <= max_width:
            out.append(rest)
            break
        cut = len(rest)
        while cut > 1 and pdfmetrics.stringWidth(rest[:cut], "MicrosoftYaHei", 8) > max_width:
            cut -= 1
        space = rest.rfind(" ", 1, cut + 1)
        if space >= max(1, cut // 2):
            out.append(rest[:space])
            rest = hang + rest[space + 1 :].lstrip()
        else:
            out.append(rest[:cut])
            rest = hang + rest[cut:]
    return out or [""]


def render_markdown_blocks(md_text: str, flowables: list[Any], seq: int) -> list[dict[str, Any]]:
    tokens = MARKDOWN.parse(md_text)
    has_full_kp_heading = "全文知识点索引清单" in md_text
    knowledge_marked = False
    headings: list[dict[str, Any]] = []
    heading_run_positions: list[int] = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        ttype = tok.type
        if ttype == "heading_open":
            level = int(tok.tag[1])
            raw = _inline_token_to_raw(tokens[i + 1]) if i + 1 < n and tokens[i + 1].type == "inline" else ""
            plain = _plain_text_from_raw(raw)
            if level >= 2 and plain:
                p = safe_paragraph(clean_inline_markdown(raw, keep_newlines=False), STYLES[f"h{min(6, level)}"], plain)
                is_know_heading = ("全文知识点索引清单" in plain) or (not has_full_kp_heading and "知识点索引" in plain)
                if not knowledge_marked and is_know_heading:
                    p._nb_marker = ("knowledge", seq)  # type: ignore[attr-defined]
                    knowledge_marked = True
                order = len(headings)
                p._nb_heading = ("heading", seq, order)  # type: ignore[attr-defined]
                headings.append({"level": level, "text": plain, "order": order})
                heading_run_positions.append(len(flowables))
                flowables.append(p)
            i += 3 if (i + 2 < n and tokens[i + 2].type == "heading_close") else 1
        elif ttype == "paragraph_open":
            raw = _inline_token_to_raw(tokens[i + 1]) if i + 1 < n and tokens[i + 1].type == "inline" else ""
            markup = clean_inline_markdown(raw)
            if markup:
                flowables.append(safe_paragraph(markup, STYLES["p"], raw))
                flowables.append(Spacer(1, 3))
                heading_run_positions.clear()
            i += 3 if (i + 2 < n and tokens[i + 2].type == "paragraph_close") else 1
        elif ttype in ("bullet_list_open", "ordered_list_open"):
            i = _parse_list(tokens, i, flowables, depth=0)
            flowables.append(Spacer(1, 4))
            heading_run_positions.clear()
        elif ttype == "blockquote_open":
            i = _parse_blockquote(tokens, i, flowables)
            heading_run_positions.clear()
        elif ttype == "table_open":
            tbl, i = _parse_table(tokens, i)
            if tbl is not None:
                is_tall_table = len(getattr(tbl, "_cellvalues", []) or []) > 6
                if is_tall_table and heading_run_positions:
                    last_pos = heading_run_positions[-1]
                    first_pos = heading_run_positions[0]
                    h_para = flowables[last_pos]
                    h_style = getattr(h_para, "style", None)
                    if getattr(h_style, "keepWithNext", False):
                        h_para.style = ParagraphStyle(f"{h_style.name}_flow", parent=h_style, keepWithNext=False)
                        flowables.insert(first_pos, CondPageBreak(56 * mm if len(heading_run_positions) > 1 else 48 * mm))
                prev_style = getattr(flowables[-1], "style", None) if flowables else None
                if not getattr(prev_style, "keepWithNext", False) and not is_tall_table:
                    flowables.append(Spacer(1, 3))
                flowables.append(tbl)
                flowables.append(Spacer(1, 6))
            heading_run_positions.clear()
        elif ttype in ("fence", "code_block"):
            flowables.append(_code_flowable(tok.content))
            flowables.append(Spacer(1, 4))
            heading_run_positions.clear()
            i += 1
        elif ttype == "hr":
            flowables.append(HRFlowable(width="100%", thickness=0.8, color=LINE, spaceBefore=5, spaceAfter=5))
            heading_run_positions.clear()
            i += 1
        else:
            i += 1
    return headings


def _norm_mm_node(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, str):
        label = raw.strip()
        return {"name": label, "children": []} if label else None
    if not isinstance(raw, dict):
        return None
    label = str(raw.get("name") or raw.get("title") or raw.get("label") or "").strip()
    if _latex_guard is not None and label:
        label = _latex_guard.normalize_text(label)
    if not label:
        return None
    if bnh.is_scaffold_heading(label):
        return None
    children: list[dict[str, Any]] = []
    for ch in raw.get("children") or []:
        norm_ch = _norm_mm_node(ch)
        if norm_ch is not None:
            children.append(norm_ch)
    return {"name": label, "children": children}


def _count_mm_nodes(node: dict[str, Any]) -> int:
    return 1 + sum(_count_mm_nodes(ch) for ch in node.get("children") or [])


def _count_mm_leaves(node: dict[str, Any]) -> int:
    ch = node.get("children") or []
    if not ch:
        return 1
    return sum(_count_mm_leaves(c) for c in ch)


def _prune_mm_depth(node: dict[str, Any], max_depth: int, depth: int = 0) -> dict[str, Any]:
    ch = node.get("children") or []
    total_sub = _count_mm_nodes(node) - 1
    name = node["name"]
    if depth >= max_depth:
        suffix = f" ({total_sub})" if total_sub > 0 else ""
        return {"name": f"{name}{suffix}", "children": []}
    return {"name": name, "children": [_prune_mm_depth(c, max_depth, depth + 1) for c in ch]}


def _wrap_pdf_lines(text: str, font_name: str, font_size: float, max_w: float) -> list[str]:
    clean = CTRL_CHARS_RE.sub("", re.sub(r"\s+", " ", str(text or "")).strip())
    if not clean:
        return [""]
    lines: list[str] = []
    cur = ""
    for ch in clean:
        cand = cur + ch
        if cur and pdfmetrics.stringWidth(cand, font_name, font_size) > max_w:
            if ch.isascii() and ch.isalnum() and " " in cur:
                sp = cur.rfind(" ")
                if sp > len(cur) // 2:
                    lines.append(cur[:sp].rstrip())
                    cur = cur[sp + 1 :] + ch
                    continue
            lines.append(cur.rstrip())
            cur = ch.lstrip() if ch == " " else ch
        else:
            cur = cand
    if cur.strip():
        lines.append(cur.strip())
    if len(lines) >= 2 and len(lines[-1]) <= 2 and any(c in "）)。，、；：！？" for c in lines[-1]) and len(lines[-2]) >= 4:
        lines[-1] = lines[-2][-1] + lines[-1]
        lines[-2] = lines[-2][:-1]
    return lines or [""]


def _clamp_tree_to_3_cols(node: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    ch = node.get("children") or []
    if not ch:
        return {"name": node["name"], "children": []}
    if depth >= 2:
        leaves: list[dict[str, Any]] = []
        for c in ch:
            sub = c.get("children") or []
            if not sub:
                leaves.append({"name": c["name"], "children": []})
            else:
                def _collect_deep(x: dict[str, Any], trail: str) -> None:
                    xc = x.get("children") or []
                    t = f"{trail} · {x['name']}" if trail else x["name"]
                    if not xc:
                        leaves.append({"name": t, "children": []})
                    else:
                        for y in xc:
                            _collect_deep(y, t)
                _collect_deep(c, "")
        return {"name": node["name"], "children": leaves}
    return {"name": node["name"], "children": [_clamp_tree_to_3_cols(c, depth + 1) for c in ch]}


def _collect_mm_chunks(root_node: dict[str, Any], max_leaves: int = 9) -> list[tuple[str, dict[str, Any]]]:
    chunks: list[tuple[str, dict[str, Any]]] = []

    def _walk(node: dict[str, Any], trail: str) -> None:
        ch = node.get("children") or []
        leaf_cnt = _count_mm_leaves(node)
        if leaf_cnt <= max_leaves or not ch:
            chunks.append((trail or node["name"], _clamp_tree_to_3_cols(node, 0)))
            return
        all_direct_leaves = all(not (c.get("children") or []) for c in ch)
        if all_direct_leaves:
            for start_i in range(0, len(ch), max_leaves):
                part = ch[start_i : start_i + max_leaves]
                suffix = f"（{start_i + 1}~{start_i + len(part)}）"
                chunks.append(((trail or node["name"]) + suffix, {"name": node["name"] + suffix, "children": part}))
            return
        for c in ch:
            sub_trail = f"{trail} › {c['name']}" if trail else c["name"]
            _walk(c, sub_trail)

    top_children = root_node.get("children") or []
    if not top_children:
        return [(root_node["name"], root_node)]
    for c in top_children:
        _walk(c, c["name"])
    return chunks


def _tree_max_depth(node: dict[str, Any]) -> int:
    ch = node.get("children") or []
    if not ch:
        return 0
    return 1 + max(_tree_max_depth(c) for c in ch)


def _render_vector_tree_drawing(subtree: dict[str, Any], total_w: float = CONTENT_W) -> Any:
    depth = min(2, _tree_max_depth(subtree))
    if depth == 0:
        col_widths = [total_w]
        col_xs = [0.0]
    elif depth == 1:
        c0 = 40.0 * mm
        gap = 9.0 * mm
        col_widths = [c0, total_w - c0 - gap]
        col_xs = [0.0, c0 + gap]
    else:
        c0 = 33.0 * mm
        g1 = 7.5 * mm
        c1 = 36.5 * mm
        g2 = 7.5 * mm
        c2 = total_w - c0 - g1 - c1 - g2
        col_widths = [c0, c1, c2]
        col_xs = [0.0, c0 + g1, c0 + g1 + c1 + g2]

    pad_x = 5.0
    pad_y = 3.8
    v_gap = 6.0

    def _node_style(col_idx: int) -> tuple[str, float, float, Any, Any, Any]:
        if col_idx == 0:
            return ("MicrosoftYaHeiBold", 8.8, 12.0, colors.HexColor("#dbeafe"), colors.HexColor("#2563eb"), colors.HexColor("#1e3a8a"))
        if col_idx == 1 and depth == 2:
            return ("MicrosoftYaHeiBold", 8.4, 11.5, colors.HexColor("#eef2ff"), colors.HexColor("#6366f1"), colors.HexColor("#312e81"))
        return ("MicrosoftYaHei", 8.2, 11.4, colors.HexColor("#f8fafc"), colors.HexColor("#94a3b8"), TEXT)

    placed_boxes: list[dict[str, Any]] = []
    edges: list[list[Any]] = []

    def _layout(node: dict[str, Any], col_idx: int, top_y: float) -> tuple[float, float]:
        font_name, font_size, line_h, fill_c, stroke_c, text_c = _node_style(col_idx)
        box_w = col_widths[col_idx]
        safe_name = glyph_safety.normalize(node["name"])
        lines = _wrap_pdf_lines(safe_name, font_name, font_size, max(20.0, box_w - 2 * pad_x))
        box_h = max(18.0, len(lines) * line_h + 2 * pad_y)
        ch = node.get("children") or []
        if not ch or col_idx >= depth:
            box_top = top_y
            mid_y = box_top + box_h / 2.0
            placed_boxes.append(
                {
                    "x": col_xs[col_idx],
                    "y_top": box_top,
                    "w": box_w,
                    "h": box_h,
                    "lines": lines,
                    "font_name": font_name,
                    "font_size": font_size,
                    "line_h": line_h,
                    "fill": fill_c,
                    "stroke": stroke_c,
                    "text_color": text_c,
                }
            )
            return box_top + box_h, mid_y

        pb_start = len(placed_boxes)
        edge_start = len(edges)
        cur_y = top_y
        child_mids: list[float] = []
        for idx, c in enumerate(ch):
            if idx > 0:
                cur_y += v_gap
            end_y, c_mid = _layout(c, col_idx + 1, cur_y)
            child_mids.append(c_mid)
            cur_y = end_y
        children_total_h = cur_y - top_y
        if children_total_h < box_h:
            shift = (box_h - children_total_h) / 2.0
            for pb in placed_boxes[pb_start:]:
                pb["y_top"] += shift
            for ed in edges[edge_start:]:
                ed[1] += shift
                ed[3] += shift
            child_mids = [m + shift for m in child_mids]
            box_top = top_y
            end_total = top_y + box_h
        else:
            span_mid = (child_mids[0] + child_mids[-1]) / 2.0
            box_top = max(top_y, min(cur_y - box_h, span_mid - box_h / 2.0))
            end_total = max(cur_y, box_top + box_h)

        parent_mid = box_top + box_h / 2.0
        placed_boxes.append(
            {
                "x": col_xs[col_idx],
                "y_top": box_top,
                "w": box_w,
                "h": box_h,
                "lines": lines,
                "font_name": font_name,
                "font_size": font_size,
                "line_h": line_h,
                "fill": fill_c,
                "stroke": stroke_c,
                "text_color": text_c,
            }
        )
        for c_mid in child_mids:
            edges.append([col_xs[col_idx] + box_w, parent_mid, col_xs[col_idx + 1], c_mid, col_idx])
        return end_total, parent_mid

    total_h, _ = _layout(subtree, 0, 4.0)
    total_h += 4.0
    drawing = Drawing(total_w, total_h)

    for x1, y1_top, x2, y2_top, c_idx in edges:
        y1 = total_h - y1_top
        y2 = total_h - y2_top
        cx = (x1 + x2) / 2.0
        edge_col = colors.HexColor("#3b82f6") if c_idx == 0 else colors.HexColor("#818cf8")
        p = VectorPath(fillColor=None, strokeColor=edge_col, strokeWidth=1.05)
        p.moveTo(x1, y1)
        p.curveTo(cx, y1, cx, y2, x2, y2)
        drawing.add(p)

    for pb in placed_boxes:
        y_bot = total_h - (pb["y_top"] + pb["h"])
        drawing.add(
            Rect(
                pb["x"],
                y_bot,
                pb["w"],
                pb["h"],
                rx=3.5,
                ry=3.5,
                fillColor=pb["fill"],
                strokeColor=pb["stroke"],
                strokeWidth=0.75,
            )
        )
        y_top_rl = total_h - pb["y_top"]
        for lidx, line in enumerate(pb["lines"]):
            baseline = y_top_rl - pad_y - (lidx + 0.82) * pb["line_h"]
            drawing.add(
                String(
                    pb["x"] + pad_x,
                    baseline,
                    line,
                    fontName=pb["font_name"],
                    fontSize=pb["font_size"],
                    fillColor=pb["text_color"],
                )
            )

    return renderPDF.GraphicsFlowable(drawing)


def build_mindmap_flowables(mm_raw: Any, seq: int) -> list[Any]:
    flowables: list[Any] = [PageBreak()]
    head = Paragraph(f"03 思维导图｜{seq:02d}", STYLES["module"])
    head._nb_marker = ("mindmap", seq)  # type: ignore[attr-defined]
    flowables.append(head)

    root_node = _norm_mm_node(mm_raw)
    if root_node is None:
        flowables.append(Paragraph("未生成 / 暂无思维导图数据", STYLES["p"]))
        return flowables

    total_nodes = _count_mm_nodes(root_node)
    flowables.append(
        Paragraph(
            f"结构化矢量思维导图（共 {total_nodes} 个节点）：全景主干图 + 各章节分支高清展开图",
            STYLES["module_sub"],
        )
    )
    flowables.append(HRFlowable(width="100%", thickness=0.8, color=LINE, spaceBefore=0, spaceAfter=8))

    l2_count = sum(len(c.get("children") or []) for c in (root_node.get("children") or []))
    overview_depth = 2 if l2_count <= 14 else 1
    overview_tree = _prune_mm_depth(root_node, overview_depth)
    ov_title = safe_paragraph(
        f"<b>全景总览导图：</b>{clean_inline_markdown(root_node['name'], keep_newlines=False)}",
        STYLES["h4"],
        root_node["name"],
    )
    flowables.append(KeepTogether([ov_title, _render_vector_tree_drawing(overview_tree), Spacer(1, 8)]))

    chunks = _collect_mm_chunks(root_node, max_leaves=9)
    for idx, (label, sub_node) in enumerate(chunks, 1):
        b_title = safe_paragraph(
            f"<b>分支展开图 {idx}/{len(chunks)}：</b>{clean_inline_markdown(label, keep_newlines=False)}",
            STYLES["h4"],
            label,
        )
        flowables.append(KeepTogether([b_title, _render_vector_tree_drawing(sub_node), Spacer(1, 7)]))
    return flowables


def build_knowledge_fallback_flowables(md_text: str, seq: int) -> list[Any]:
    flowables: list[Any] = [PageBreak()]
    head = Paragraph(f"02 知识点｜{seq:02d}", STYLES["module"])
    head._nb_marker = ("knowledge", seq)  # type: ignore[attr-defined]
    flowables.append(head)
    flowables.append(Paragraph("本篇核心章节与知识点大纲索引（按报告原文层级提取）", STYLES["module_sub"]))
    flowables.append(HRFlowable(width="100%", thickness=0.8, color=LINE, spaceBefore=0, spaceAfter=8))

    items: list[tuple[int, str]] = []
    for ln in md_text.splitlines():
        m = re.match(r"^(#{2,4})\s+(.+?)\s*$", ln)
        if m:
            items.append((len(m.group(1)), _plain_text_from_raw(m.group(2))))
    if not items:
        flowables.append(Paragraph("暂无章节知识点索引条目。", STYLES["p"]))
        return flowables
    for lvl, txt in items:
        depth = max(0, min(2, lvl - 2))
        prefix = "• " if depth == 0 else ("◦ " if depth == 1 else "▪ ")
        flowables.append(safe_paragraph(clean_inline_markdown(prefix + txt, keep_newlines=False), STYLES[f"li_{depth}"], txt))
    return flowables


def build_research_flowables(research_md: str, seq: int) -> list[Any]:
    """Return the deep-research reading pages of one source (A4, report styling)."""
    flowables: list[Any] = [
        Paragraph(f"{nav_contract.RESEARCH}｜{seq:02d}", STYLES["module"]),
        Paragraph("联网检索整理，不属于教材原文；请以来源资料与 01 报告为准", STYLES["module_sub"]),
        HRFlowable(width="100%", thickness=0.8, color=LINE, spaceBefore=0, spaceAfter=8),
    ]
    render_markdown_blocks(research_md, flowables, seq)
    return flowables


def quiz_label(kind: str) -> str:
    return {
        "multiple_choice": "单选题",
        "multiple_select": "多选题",
        "fill_in_the_blank": "填空题",
        "short_answer": "简答题",
    }.get(kind, "问答题")


def _translate_cn(value: Any) -> str:
    text = str(value or "").strip()
    if text and re.search(r"[\u4e00-\u9fff]", text):
        return text
    return ""


def question_card(number: int, item: dict[str, Any], kind: str) -> list[Any]:
    card: list[Any] = []
    if kind == "flash":
        kind_label = "闪卡"
        question = str(item.get("front") or "")
        answer = str(item.get("back") or "")
        hint = _translate_cn(item.get("hint"))
        exp_raw = _translate_cn(item.get("explanation"))
        if exp_raw:
            explanation = exp_raw
        elif hint:
            explanation = f"记忆提示：{hint}\n核心要点：{answer}"
        else:
            explanation = f"记忆要点：{answer}"
        options: list[dict[str, Any]] = []
    else:
        qtype = str(item.get("type") or "")
        kind_label = quiz_label(qtype)
        question = str(item.get("question") or "")
        options = list(item.get("options") or [])
        answer = str(item.get("answer") or "").strip()
        if options and (not answer or not re.match(r"^[A-J](?:[、,，\s]+[A-J]){0,9}$", answer)):
            letters = [str(o.get("letter") or "") for o in options if o.get("correct")]
            if letters:
                answer = "、".join(letters)
        elif re.match(r"^[A-J](?:\s*[,，]\s*[A-J])+$", answer):
            answer = "、".join(re.findall(r"[A-J]", answer))
        answer = answer or "见选项解析"
        top_exp = _translate_cn(item.get("explanation"))
        hint = _translate_cn(item.get("hint"))
        if top_exp:
            explanation = top_exp
        elif options:
            lines = [f"正确答案为 {answer}。逐项解析："]
            for o in options:
                flag = "正确" if o.get("correct") else "错误"
                rat = _translate_cn(o.get("rationale") or o.get("explanation")) or "该选项与题干关键条件或概念不符。"
                lines.append(f"{o.get('letter')}（{flag}）：{rat}")
            explanation = "\n".join(lines)
        elif hint:
            explanation = f"解题思路：{hint}\n参考依据：{answer}"
        else:
            explanation = f"核心依据：{answer}"

    header = Table(
        [[Paragraph(f"第 {number:03d} 题", STYLES["badge_l"]), Paragraph(kind_label, STYLES["badge_r"])]],
        colWidths=[CONTENT_W / 2.0, CONTENT_W / 2.0],
        rowHeights=[8 * mm],
        hAlign="LEFT",
    )
    header.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), PRIMARY),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    card.append(header)
    card.append(Spacer(1, 5))
    card.append(safe_paragraph(clean_inline_markdown(question), STYLES["question_title"], question))
    card.append(Spacer(1, 5))

    for o in options:
        letter = html_lib.escape(str(o.get("letter") or ""), quote=False)
        otext = clean_inline_markdown(o.get("text") or "", keep_newlines=False)
        is_ok = bool(o.get("correct"))
        marker = " <font color='#15803d'><b>（正确答案）</b></font>" if is_ok else ""
        ostyle = STYLES["option_correct"] if is_ok else STYLES["option"]
        card.append(safe_paragraph(f"<font color='#15803d'><b>{letter}.</b></font> {otext}{marker}", ostyle, f"{letter}. {o.get('text') or ''}"))
    if options:
        card.append(Spacer(1, 3))

    answer_table = Table(
        [
            [
                Paragraph("答案", STYLES["answer_label"]),
                safe_paragraph(f"<b>正确答案：</b>{clean_inline_markdown(answer)}", STYLES["answer_box"], answer),
            ]
        ],
        colWidths=[18 * mm, CONTENT_W - 18 * mm],
        hAlign="LEFT",
    )
    answer_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#dcfce7")),
                ("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#166534")),
                ("VALIGN", (0, 0), (0, 0), "MIDDLE"),
                ("VALIGN", (1, 0), (1, 0), "TOP"),
                ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#86efac")),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )

    explanation_table = Table(
        [[safe_paragraph(f"<b>解析：</b>{clean_inline_markdown(explanation)}", STYLES["explanation_box"], explanation)]],
        colWidths=[CONTENT_W],
        hAlign="LEFT",
    )
    explanation_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#eff6ff")),
                ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#bfdbfe")),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )

    card.append(Spacer(1, 5))
    card.append(answer_table)
    card.append(Spacer(1, 5))
    card.append(explanation_table)

    return card


class FitImage(Flowable):
    """Image that shrinks to fill the remaining page space instead of leaving a blank band."""

    def __init__(
        self,
        path: str,
        draw_width: float,
        draw_height: float,
        *,
        min_ratio: float = 1.0,
    ) -> None:
        super().__init__()
        self.path = path
        self.draw_width = draw_width
        self.draw_height = draw_height
        self.min_ratio = min_ratio
        self._w = draw_width
        self._h = draw_height
        self._avail_w = draw_width

    def wrap(self, availWidth: float, availHeight: float) -> tuple[float, float]:
        self._avail_w = availWidth
        width, height = self.draw_width, self.draw_height
        if width > availWidth > 0:
            height *= availWidth / width
            width = availWidth
        if height > availHeight > 0:
            ratio = availHeight / height
            if ratio >= self.min_ratio:
                width *= ratio
                height *= ratio
        self._w, self._h = width, height
        return width, height

    def draw(self) -> None:
        self.canv.drawImage(
            self.path,
            (self._avail_w - self._w) / 2.0,
            0,
            width=self._w,
            height=self._h,
            mask="auto",
        )


def safe_image(
    path: Path,
    cache_dir: Path,
    *,
    compress_images: bool = True,
    max_width: int = 2200,
    quality: int = 85,
    target_w: float = 172 * mm,
    target_h: float = 195 * mm,
) -> Flowable | None:
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return None
        img_path = path
        if compress_images:
            digest = hashlib.sha1(f"{path}:{path.stat().st_mtime_ns}:{max_width}:{quality}".encode("utf-8")).hexdigest()[:14]
            cached = cache_dir / f"{digest}.jpg"
            if not cached.exists():
                with PILImage.open(path) as src:
                    im = src.convert("RGB")
                    if im.width > max_width:
                        ratio = max_width / im.width
                        im = im.resize((max_width, max(1, int(im.height * ratio))), PILImage.Resampling.LANCZOS)
                    im.save(cached, format="JPEG", quality=quality, optimize=True)
            img_path = cached
        with PILImage.open(img_path) as src:
            iw, ih = src.size
        if iw <= 0 or ih <= 0:
            return None
        scale = min(target_w / iw, target_h / ih)
        return FitImage(str(img_path), iw * scale, ih * scale)
    except Exception:  # noqa: BLE001
        return None


def collect_visuals(source_dir: Path) -> tuple[list[Path], list[tuple[Path, dict[str, Any]]]]:
    originals: list[Path] = []
    info_dir = source_dir / "06_信息图"
    if info_dir.exists():
        for img in sorted(info_dir.iterdir()):
            if not img.is_file() or img.suffix.lower() not in bnh.IMAGE_SUFFIXES:
                continue
            if LOCAL_CARD_RE.match(img.name):
                continue
            if not img.name.startswith("00_原版"):
                continue
            originals.append(img)
        originals.sort(key=lambda p: (0 if p.name.startswith("00_原版") else 1, p.name))

    return originals, []


def count_pdf_pages(pdf_path: Path) -> int:
    if not pdf_path.exists() or pdf_path.stat().st_size == 0:
        return 0
    try:
        with fitz.open(pdf_path) as doc:
            return len(doc)
    except Exception:  # noqa: BLE001
        return 0


def strip_reading_scaffolding(md_text: str) -> str:
    """Remove front coverage ledgers, tail machine audit tables, and 07_图解 previews."""
    return bnh.strip_report_scaffolding(md_text)


def _restore_inherited_acl(path: Path) -> None:
    """Give the final PDF the folder's inherited ACL (Python temp dirs can be owner-only)."""
    if os.name != "nt":
        return
    try:
        subprocess.run(
            ["icacls", str(path), "/reset"],
            capture_output=True,
            check=False,
        )
    except Exception:  # noqa: BLE001
        pass


def build_notes_pdf(
    root: Path,
    out_pdf: Path,
    *,
    title: str = "",
    subtitle: str = "",
    compress_images: bool = True,
    max_width: int = 2200,
    quality: int = 85,
    toc_json: Path | None = None,
    include_slides: bool = True,
    start: int | None = None,
    end: int | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    out_pdf = out_pdf.resolve()
    out_pdf.parent.mkdir(parents=True, exist_ok=True)

    state_by_key = load_state_map(root)
    folders = sorted(
        [p for p in root.iterdir() if p.is_dir() and re.match(r"^\d+", p.name) and not p.name.startswith("_")],
        key=lambda p: (int(re.match(r"^(\d+)", p.name).group(1)), p.name),
    )

    sources_meta: list[dict[str, Any]] = []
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
        rep_path = folder / "01_报告.md"
        md_text = bnh.read_text(rep_path) if rep_path.exists() else ""
        md_text = strip_reading_scaffolding(md_text)
        group, rep_title = infer_group_and_title(folder, md_text, s_item)
        mindmap_raw = bnh.load_json(folder / "03_思维导图.json")
        flash_raw = bnh.load_json(folder / "04_闪卡.json")
        flashcards = bnh.normalize_flashcards(flash_raw) if flash_raw else []
        quiz_raw = bnh.load_json(folder / "05_测验.json")
        quiz = bnh.normalize_quiz(quiz_raw) if quiz_raw else []
        originals, diagrams = collect_visuals(folder)
        slide_pdf = folder / "02_演示文稿.pdf"
        slide_pages = count_pdf_pages(slide_pdf)
        research_path = folder / "07_深度调研.md"
        research_md = (
            bnh.strip_reference_matter(bnh.read_text(research_path))
            if research_path.exists() and research_path.stat().st_size > 0
            else ""
        )
        sources_meta.append(
            {
                "seq": seq,
                "folder": folder,
                "group": group,
                "title": rep_title,
                "md_text": md_text,
                "mindmap_raw": mindmap_raw,
                "flashcards": flashcards,
                "quiz": quiz,
                "originals": originals,
                "diagrams": diagrams,
                "slide_pdf": slide_pdf,
                "slide_pages": slide_pages,
                "research_md": research_md,
            }
        )

    if not sources_meta:
        raise SystemExit(f"ERROR: no non-empty source folders found under {root}")

    doc_title = title.strip() or (
        f"NotebookLM {sources_meta[0]['group']} · 学习笔记阅读版"
        if len(sources_meta) == 1
        else f"NotebookLM {len(sources_meta)}份报告"
    )
    doc_subtitle = subtitle.strip() or "报告 · 知识点 · 思维导图 · 测试+闪卡 · 信息图 · 演示文稿"

    total_chars = sum(len(s["md_text"]) for s in sources_meta)
    total_flash = sum(len(s["flashcards"]) for s in sources_meta)
    total_quiz = sum(len(s["quiz"]) for s in sources_meta)

    markers: dict[tuple[str, int], int] = {}

    class MarkerDocTemplate(SimpleDocTemplate):
        def afterFlowable(self, flowable: Any) -> None:
            mark = getattr(flowable, "_nb_marker", None)
            if mark and mark not in markers:
                markers[mark] = int(self.page)
            heading_mark = getattr(flowable, "_nb_heading", None)
            if heading_mark and heading_mark not in markers:
                markers[heading_mark] = int(self.page)

    def header_footer(canvas: Any, document: Any) -> None:
        canvas.saveState()
        canvas.setFillColor(colors.white)
        canvas.rect(0, A4[1] - 18 * mm, A4[0], 18 * mm, stroke=0, fill=1)
        canvas.setStrokeColor(LINE)
        canvas.line(18 * mm, A4[1] - 18 * mm, A4[0] - 18 * mm, A4[1] - 18 * mm)
        canvas.setFont("MicrosoftYaHei", 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(18 * mm, A4[1] - 13 * mm, f"{doc_title} · PDF 阅读版")
        canvas.drawRightString(A4[0] - 18 * mm, A4[1] - 13 * mm, doc_subtitle)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"{canvas.getPageNumber()}")
        canvas.restoreState()

    with tempfile.TemporaryDirectory(prefix="_nb_rlpdf_", dir=out_pdf.parent) as td:
        td_path = Path(td)
        img_cache = td_path / "img_cache"
        img_cache.mkdir(parents=True, exist_ok=True)

        story: list[Any] = []

        for idx_pos, sm in enumerate(sources_meta):
            s_seq = sm["seq"]
            if idx_pos > 0:
                story.append(PageBreak())
            ch_title = safe_paragraph(
                clean_inline_markdown(f"{s_seq:02d}｜{sm['title']}", keep_newlines=False),
                STYLES["chapter"],
                f"{s_seq:02d}｜{sm['title']}",
            )
            ch_title._nb_marker = ("report", s_seq)  # type: ignore[attr-defined]
            story.append(ch_title)
            story.append(Spacer(1, 4))
            story.append(
                Paragraph(
                    f"Source {s_seq}/{len(sources_meta)} · {len(sm['md_text']):,} 字符 · 数据来自 {sm['folder'].name}",
                    STYLES["meta"],
                )
            )
            story.append(HRFlowable(width="100%", thickness=1.2, color=PRIMARY, spaceBefore=5, spaceAfter=10))

            if sm["md_text"].strip():
                sm["headings"] = render_markdown_blocks(sm["md_text"], story, s_seq)
            else:
                story.append(Paragraph("未生成 / 暂无报告正文", STYLES["p"]))
                sm["headings"] = []

            story.extend(build_knowledge_fallback_flowables(sm["md_text"], s_seq))
            story.extend(build_mindmap_flowables(sm["mindmap_raw"], s_seq))

            story.append(PageBreak())
            test_head = Paragraph(f"04 测试+闪卡｜{s_seq:02d}", STYLES["module"])
            test_head._nb_marker = ("test", s_seq)  # type: ignore[attr-defined]
            story.append(test_head)
            story.append(
                Paragraph(
                    f"共 {len(sm['flashcards']) + len(sm['quiz'])} 题（闪卡 {len(sm['flashcards'])} 张 · 测验 {len(sm['quiz'])} 题）：问题 → 选项 → 参考答案 → 逐项解析",
                    STYLES["module_sub"],
                )
            )
            story.append(HRFlowable(width="100%", thickness=0.8, color=LINE, spaceBefore=0, spaceAfter=8))

            num = 0
            for fc in sm["flashcards"]:
                num += 1
                story.extend(question_card(num, fc, "flash"))
                story.append(Spacer(1, 10))
            for qz in sm["quiz"]:
                num += 1
                story.extend(question_card(num, qz, "quiz"))
                story.append(Spacer(1, 10))
            if num == 0:
                story.append(Paragraph("未生成 / 暂无闪卡与测验数据", STYLES["p"]))

            visual_flows: list[Any] = []
            for og in sm["originals"]:
                img_flow = safe_image(og, img_cache, compress_images=compress_images, max_width=max_width, quality=quality)
                if img_flow is not None:
                    visual_flows.append(img_flow)
            if visual_flows:
                story.append(PageBreak())
                info_head = Paragraph(f"05 信息图｜{s_seq:02d}", STYLES["module"])
                info_head._nb_marker = ("info", s_seq)  # type: ignore[attr-defined]
                story.append(info_head)
                story.append(Paragraph("原版云端信息图", STYLES["module_sub"]))
                story.append(HRFlowable(width="100%", thickness=0.8, color=LINE, spaceBefore=0, spaceAfter=8))
                for img_flow in visual_flows:
                    story.extend([img_flow, Spacer(1, 2)])

            research_md = sm.get("research_md") or ""
            if research_md.strip():
                sm["research_flows"] = build_research_flowables(research_md, s_seq)

        raw_pdf = td_path / "reportlab_raw.pdf"
        document = MarkerDocTemplate(
            str(raw_pdf),
            pagesize=A4,
            rightMargin=18 * mm,
            leftMargin=18 * mm,
            topMargin=22 * mm,
            bottomMargin=16 * mm,
            title=doc_title,
            author="Codex",
        )
        document.build(story, onFirstPage=header_footer, onLaterPages=header_footer)

        def _is_kp_scaffold(text: str) -> bool:
            compact = re.sub(r"\s+", "", text or "")
            return bnh.is_scaffold_heading(text) or compact == "章节目录"

        # Multi-source contract: each source's A4 reading pages are immediately
        # followed by that source's 16:9 slides. Appending every source's slides
        # only at the very end makes bookmarks jump backwards across sources.
        with fitz.open(raw_pdf) as fdoc:
            raw_pages = len(fdoc)
            a4_width = fdoc[0].rect.width
            if abs(a4_width - A4_WIDTH_PT) > 0.5:
                raise SystemExit(
                    f"ERROR: notes PDF first page width {a4_width:.2f}pt is not A4 "
                    f"({A4_WIDTH_PT:.2f}pt); refusing to mix page widths"
                )
            slide_height = SLIDE_16_9_HEIGHT_PT
            final_doc = fitz.open()
            toc: list[list[Any]] = []
            final_cursor = 0
            used_level1_labels: set[str] = set()
            global_seen_pages: set[int] = set()

            for sm in sources_meta:
                s_seq = sm["seq"]
                a4_start = markers.get(("report", s_seq), 1)
                next_marker = markers.get(("report", s_seq + 1))
                a4_end = (next_marker - 1) if next_marker and next_marker > a4_start else raw_pages
                a4_end = min(max(a4_end, a4_start), raw_pages)
                a4_offset = final_cursor - (a4_start - 1)

                final_doc.insert_pdf(fdoc, from_page=a4_start - 1, to_page=a4_end - 1)
                final_cursor = len(final_doc)

                rep_page_final = a4_start + a4_offset
                folder_label = sm["folder"].name
                short_label = nav_contract.source_label(folder_label, s_seq)
                if short_label in used_level1_labels:
                    short_label = f"{s_seq:02d} {short_label}"
                used_level1_labels.add(short_label)
                source_page = rep_page_final
                seen_pages = global_seen_pages
                level1_labels = {entry[1] for entry in toc if entry[0] == 1}

                def ensure_source_bookmark(page_number: int) -> None:
                    nonlocal source_page
                    if short_label and short_label not in level1_labels and page_number not in seen_pages:
                        toc.append([1, short_label, page_number])
                        level1_labels.add(short_label)
                        seen_pages.add(page_number)
                        source_page = 0

                ensure_source_bookmark(rep_page_final)
                has_research = bool(sm.get("research_md", "").strip())
                for label in nav_contract.directory_labels(
                    has_infographics=bool(sm["originals"]),
                    has_slides=bool(include_slides and sm["slide_pages"] > 0 and sm["slide_pdf"].exists()),
                    has_research=has_research,
                    has_knowledge=bool(sm.get("headings")),
                ):
                    page_final: int
                    if label in (nav_contract.SLIDES, nav_contract.RESEARCH):
                        # Both are appended at the current end of the final
                        # document, so their first page is always "length + 1".
                        page_final = len(final_doc) + 1
                    else:
                        page = markers.get((nav_contract.MODULE_MARKERS[label], s_seq))
                        if not page or not (a4_start <= page <= a4_end):
                            continue
                        page_final = page + a4_offset
                    if page_final in seen_pages:
                        continue
                    ensure_source_bookmark(source_page or page_final)
                    toc.append([2, label, page_final])
                    seen_pages.add(page_final)
                    source_page = 0
                    if label == nav_contract.SLIDES:
                        with fitz.open(sm["slide_pdf"]) as sdoc:
                            for slide_no in range(len(sdoc)):
                                src_rect = sdoc[slide_no].rect
                                if src_rect.width > 0 and src_rect.height > 0:
                                    target_h = round(a4_width * (src_rect.height / src_rect.width), 2)
                                    target_h = max(120.0, min(target_h, A4_HEIGHT_PT))
                                else:
                                    target_h = slide_height
                                page = final_doc.new_page(width=a4_width, height=target_h)
                                page.show_pdf_page(page.rect, sdoc, slide_no)
                        final_cursor = len(final_doc)
                    elif label == nav_contract.RESEARCH:
                        # Deep research is the LAST module of a source, so its A4
                        # reading pages are appended right after that source's slides.
                        research_pdf = td_path / f"research_{s_seq:02d}.pdf"
                        research_doc = MarkerDocTemplate(
                            str(research_pdf),
                            pagesize=A4,
                            rightMargin=18 * mm,
                            leftMargin=18 * mm,
                            topMargin=22 * mm,
                            bottomMargin=16 * mm,
                            title=doc_title,
                            author="Codex",
                        )
                        research_doc.build(
                            list(sm["research_flows"]),
                            onFirstPage=header_footer,
                            onLaterPages=header_footer,
                        )
                        with fitz.open(research_pdf) as rfit:
                            final_doc.insert_pdf(rfit)
                        final_cursor = len(final_doc)

                ensure_source_bookmark(source_page or rep_page_final)

            final_doc.set_toc(toc)
            final_doc.set_pagemode("UseNone")
            final_doc.set_metadata(
                {
                    "title": doc_title,
                    "subject": doc_subtitle,
                    "author": "Codex",
                    "creator": "NotebookLM Skill (ReportLab + PyMuPDF)",
                }
            )
            total_pages = len(final_doc)
            tmp_final = td_path / "final.pdf"
            final_doc.save(str(tmp_final), garbage=3, deflate=True)
            final_doc.close()
        try:
            os.replace(tmp_final, out_pdf)
        except PermissionError as exc:
            raise SystemExit(
                f"ERROR: 目标 PDF 正被其他程序（如 WPS Office）占用，无法覆盖：{out_pdf}\n请先关闭该文件后重试。"
            ) from exc
    _restore_inherited_acl(out_pdf)

    info = {
        "root": str(root),
        "output_pdf": str(out_pdf),
        "layout": "book-reportlab",
        "pagemode": "UseNone",
        "sources": len(sources_meta),
        "total_pages": total_pages,
        "toc_entries": len(toc),
        "image_compress": compress_images,
        "include_slides": include_slides,
        "bytes": out_pdf.stat().st_size,
    }
    if toc_json:
        toc_json.parent.mkdir(parents=True, exist_ok=True)
        toc_json.write_text(json.dumps({"info": info, "toc": toc}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return info


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=None, help="批产根目录（包含 01_xxx 等子目录）")
    ap.add_argument("--html", type=Path, default=None, help="兼容参数：未传 --root 时从 HTML 所在目录推断根目录")
    ap.add_argument("--out", type=Path, default=None, help="输出 PDF 路径")
    ap.add_argument("--title", default="", help="PDF 封面标题")
    ap.add_argument("--subtitle", default="", help="PDF 封面副标题")
    ap.add_argument("--no-image-compress", action="store_true", help="保留原始 PNG 不做 JPEG 压缩")
    ap.add_argument("--compact", action="store_true", help="启用 JPEG 图片压缩（默认已开启）")
    ap.add_argument("--max-width", type=int, default=2200)
    ap.add_argument("--quality", type=int, default=85)
    ap.add_argument("--toc-json", type=Path, default=None)
    ap.add_argument("--include-slides", action="store_true", help="显式确认默认行为：将 02_演示文稿.pdf 按来源交叉插入笔记 PDF（A4 宽 16:9 全幅）")
    ap.add_argument("--no-slides", action="store_true", help="显式关闭演示文稿插入；仅用于临时调试，最终交付禁止使用")
    ap.add_argument("--layout", choices=("book", "cards"), default="book", help="兼容参数：默认并统一按旧版 ReportLab 书稿单栏排版")
    ap.add_argument("--start", type=int, default=None)
    ap.add_argument("--end", type=int, default=None)
    args = ap.parse_args()

    if not args.root and not args.html:
        raise SystemExit("Pass --root <batch_dir> (or --html <merged.html>)")

    root = args.root.resolve() if args.root else args.html.resolve().parent
    if args.out:
        out_pdf = args.out.resolve()
    elif args.html:
        out_pdf = args.html.resolve().with_name(f"{args.html.resolve().stem}_笔记.pdf")
    else:
        out_pdf = root.parent / f"{root.name}_报告合并.pdf"

    include_slides = not args.no_slides
    info = build_notes_pdf(
        root,
        out_pdf,
        title=args.title,
        subtitle=args.subtitle,
        compress_images=not args.no_image_compress,
        max_width=args.max_width,
        quality=args.quality,
        toc_json=args.toc_json,
        include_slides=include_slides,
        start=args.start,
        end=args.end,
    )
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
