#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Merge official NotebookLM 02_演示文稿.pdf files with ReportLab=0 guard, uniform width, and unique short-name TOC."""

from __future__ import annotations

import argparse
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
rt.reexec_with_py314_if_needed(__file__, sys.argv[1:], ("fitz",))

import fitz  # type: ignore


def infer_group_and_title(folder: Path, state_item: dict[str, Any] | None) -> tuple[str, str]:
    group = ""
    title = ""
    if state_item:
        group = str(state_item.get("group") or "").strip()
    if not group:
        stem = re.sub(r"^\d+[_\-\s]+", "", folder.name)
        group = re.sub(r"\d+$", "", stem).strip(" _-") or "学习专题"
    rep = folder / "01_报告.md"
    if rep.exists():
        for ln in rep.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            m = re.match(r"^#\s+(.+?)\s*$", ln)
            if m:
                title = m.group(1).strip()
                break
    if not title and state_item:
        title = str(state_item.get("title") or "").strip()
    if not title:
        title = re.sub(r"^\d+[_\-\s]+", "", folder.name) or folder.name
    return group, title


def infer_short_label(folder: Path, seq: int, used_labels: set[str]) -> str:
    short = re.sub(r"^\d+[_\s-]*", "", folder.name).replace("_", " ").strip() or folder.name
    if short in used_labels:
        short = f"{seq:02d} {short}"
    used_labels.add(short)
    return short


def has_reportlab_producer(doc: fitz.Document) -> bool:
    prod = str((doc.metadata or {}).get("producer") or "")
    creator = str((doc.metadata or {}).get("creator") or "")
    if "reportlab" in prod.lower() or "reportlab" in creator.lower():
        return True
    for i in range(min(3, len(doc))):
        try:
            xref_str = doc.xref_object(doc.pdf_catalog())
            if "reportlab" in xref_str.lower():
                return True
        except Exception:
            pass
        for font in doc[i].get_fonts():
            if "reportlab" in str(font).lower():
                return True
    return False


def _restore_inherited_acl(path: Path) -> None:
    """Reset Windows DACL after os.replace from temp dir so WPS/Python can read the PDF."""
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


def merge_official_slide_pdfs(
    root: Path,
    out_pdf: Path,
    *,
    title: str = "",
    start: int | None = None,
    end: int | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    out_pdf = out_pdf.resolve()
    out_pdf.parent.mkdir(parents=True, exist_ok=True)

    state_by_key: dict[str, dict[str, Any]] = {}
    state_path = root / "_state.json"
    if state_path.exists():
        try:
            raw = json.loads(state_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                items: list[Any] = list(raw.get("sources") or []) if isinstance(raw.get("sources"), list) else []
                for k, v in raw.items():
                    if k not in ("sources", "_meta") and isinstance(v, dict):
                        items.append(v)
                for item in items:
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

    output = fitz.open()
    toc: list[list[Any]] = []
    seq = 0
    reportlab_hits: list[str] = []
    used_labels: set[str] = set()
    target_width: float | None = None

    for folder in folders:
        m_num = re.match(r"^(\d+)", folder.name)
        src_num = int(m_num.group(1)) if m_num else 0
        if start is not None and src_num < start:
            continue
        if end is not None and src_num > end:
            continue
        slide_pdf = folder / "02_演示文稿.pdf"
        if not slide_pdf.exists() or slide_pdf.stat().st_size == 0:
            continue

        with fitz.open(slide_pdf) as src_doc:
            if has_reportlab_producer(src_doc):
                reportlab_hits.append(str(slide_pdf))
                continue
            if len(src_doc) == 0:
                continue
            seq += 1
            start_page = len(output) + 1
            if target_width is None:
                first_rect = src_doc[0].rect
                target_width = round(float(first_rect.width), 2) if first_rect.width > 0 else 1376.0
            needs_norm = any(
                abs(float(src_doc[i].rect.width) - target_width) > 0.5 or src_doc[i].rotation != 0
                for i in range(len(src_doc))
            )
            if not needs_norm:
                output.insert_pdf(src_doc)
            else:
                for i in range(len(src_doc)):
                    srect = src_doc[i].rect
                    sh = (
                        round(target_width * (float(srect.height) / float(srect.width)), 2)
                        if srect.width > 0 and srect.height > 0
                        else round(target_width * 9 / 16, 2)
                    )
                    page = output.new_page(width=target_width, height=max(120.0, sh))
                    page.show_pdf_page(page.rect, src_doc, i)
            short_label = infer_short_label(folder, seq, used_labels)
            toc.append([1, short_label, start_page])

    if reportlab_hits:
        output.close()
        raise SystemExit(
            "ERROR: ReportLab-generated slide PDF(s) detected (strictly prohibited in official slide merger):\n  - "
            + "\n  - ".join(reportlab_hits)
        )
    if len(output) == 0:
        output.close()
        raise SystemExit(f"ERROR: no official 02_演示文稿.pdf files found under {root}")

    output.set_toc(toc)
    output.set_pagemode("UseNone")
    output.set_metadata({
        "title": title.strip() or f"NotebookLM {seq}份官方演示文稿合并",
        "subject": f"{seq}份官方演示文稿连续合并版",
        "author": "Codex",
        "creator": "NotebookLM Skill (PyMuPDF)",
    })
    total_pages = len(output)
    with tempfile.TemporaryDirectory(prefix="_nb_slidepdf_", dir=out_pdf.parent) as td:
        tmp_out = Path(td) / "slides.pdf"
        output.save(str(tmp_out), deflate=True, garbage=3)
        output.close()
        try:
            os.replace(tmp_out, out_pdf)
        except PermissionError as exc:
            raise SystemExit(
                f"ERROR: 官方 PPT PDF 正被其他程序（如 WPS Office）占用，无法覆盖：{out_pdf}\n请先关闭该文件后重试。"
            ) from exc
    _restore_inherited_acl(out_pdf)

    return {
        "root": str(root),
        "output_pdf": str(out_pdf),
        "sources": seq,
        "total_pages": total_pages,
        "toc_entries": len(toc),
        "reportlab_pages": 0,
        "bytes": out_pdf.stat().st_size,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True, help="批产根目录")
    ap.add_argument("--out", type=Path, default=None, help="输出合并官方 PPT PDF 路径")
    ap.add_argument("--title", default="", help="PDF 标题")
    ap.add_argument("--start", type=int, default=None)
    ap.add_argument("--end", type=int, default=None)
    args = ap.parse_args()
    out_pdf = args.out or (args.root.resolve().parent / f"{args.root.resolve().name}_官方PPT合并.pdf")
    info = merge_official_slide_pdfs(
        args.root,
        out_pdf,
        title=args.title,
        start=args.start,
        end=args.end,
    )
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
