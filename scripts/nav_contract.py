#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Single source of truth for the reader directory (left sidebar + PDF bookmarks).

The approved layout is "read it like a PDF e-book": ONE directory on the left,
content on the right. The HTML left sidebar and the PDF bookmark tree must be
item-for-item identical (same labels, same order, same nesting), so both are
generated from the rows produced here. Never hand-write either list elsewhere.

Rules locked by the user:
- No right-hand module list, no second directory, no "overview" block.
- Optional modules (信息图 / 深度调研) are omitted entirely when a source has
  no content for them, in BOTH HTML and PDF.
- ``深度调研`` is always the last module.
- A module that has no page in the PDF is also dropped from the HTML directory,
  because a directory entry must always lead somewhere.
- The source row itself opens the report, so there is no separate ``01 报告``
  child. Two entries on the same page are exactly the duplicate bookmarks the
  user asked to remove; numbering continues at ``02 知识点``.
"""

from __future__ import annotations

import re
from typing import Any

REPORT = "01 报告"
KNOWLEDGE = "02 知识点"
MINDMAP = "03 思维导图"
MIXED = "04 测试+闪卡"
INFOGRAPHICS = "信息图"
SLIDES = "演示文稿"
RESEARCH = "深度调研"

# (label, html module key, pdf marker key). Marker keys are defined in
# merge_pdf.py; a module whose marker is absent for a source has no PDF page.
MODULES: tuple[tuple[str, str, str], ...] = (
    (REPORT, "report", "report"),
    (KNOWLEDGE, "knowledge", "knowledge"),
    (MINDMAP, "diagrams", "mindmap"),
    (MIXED, "mixed", "test"),
    (INFOGRAPHICS, "infographics", "info"),
    (SLIDES, "slides", "slides"),
    (RESEARCH, "research", "research"),
)

MODULE_KEYS = {label: key for label, key, _marker in MODULES}
MODULE_MARKERS = {label: marker for label, _key, marker in MODULES}


def source_label(folder_name: str, index: int) -> str:
    """Return the display label of a source folder, e.g. ``01 解剖学1``."""
    number = re.match(r"^(\d+)", folder_name or "")
    prefix = number.group(1) if number else f"{index:02d}"
    short = re.sub(r"^\d+[_\s-]+", "", folder_name or "").strip()
    if not short:
        short = folder_name or f"来源{index:02d}"
    return f"{prefix} {short}"


def directory_labels(
    *,
    has_infographics: bool,
    has_slides: bool,
    has_research: bool,
    has_knowledge: bool = True,
) -> list[str]:
    """Return the ordered module labels that really exist for one source."""
    present = {
        KNOWLEDGE: has_knowledge,
        MINDMAP: True,
        MIXED: True,
        INFOGRAPHICS: has_infographics,
        SLIDES: has_slides,
        RESEARCH: has_research,
    }
    return [label for label, _key, _marker in MODULES if label != REPORT and present[label]]
