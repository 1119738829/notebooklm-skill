#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Split PDFs by bookmark/TOC into NotebookLM-friendly chapter chunks.

No OCR is used. This script only reads PDF bookmarks/page ranges and copies
page ranges with PyMuPDF. Prefer one chunk per chapter or 10-20 dense pages.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import fitz

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


def safe_name(text: str, fallback: str) -> str:
    value = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", text).strip(" ._")
    return (value or fallback)[:80]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def toc_ranges(doc: fitz.Document, level: int) -> list[tuple[str, int, int]]:
    toc = [(int(lv), str(title).strip(), int(page)) for lv, title, page in doc.get_toc(simple=True)]
    if not toc:
        return []
    levels = sorted({lv for lv, _, _ in toc})
    base_level = levels[0]
    chosen_level = level if level in levels else base_level
    entries = [(title, page) for lv, title, page in toc if lv == chosen_level]
    if not entries:
        entries = [(title, page) for lv, title, page in toc if lv == base_level]
    out: list[tuple[str, int, int]] = []
    total = len(doc)
    for idx, (title, start) in enumerate(entries):
        start_page = max(1, min(start, total))
        next_start = entries[idx + 1][1] if idx + 1 < len(entries) else total + 1
        end_page = max(start_page, min(next_start - 1, total))
        out.append((title, start_page, end_page))
    return out


def split_file(
    pdf_path: Path,
    out_root: Path,
    *,
    level: int,
    max_pages: int,
    fallback_pages: int,
) -> dict[str, Any]:
    src = fitz.open(pdf_path)
    if src.needs_pass:
        src.close()
        raise RuntimeError(f"encrypted PDF is not supported: {pdf_path}")
    ranges = toc_ranges(src, level)
    mode = "toc"
    if not ranges:
        if fallback_pages <= 0:
            src.close()
            raise RuntimeError(
                f"{pdf_path} has no usable bookmarks. Re-run with --fallback-pages 15 "
                "or split the original by chapter first."
            )
        mode = "page-fallback"
        ranges = []
        for start in range(1, len(src) + 1, fallback_pages):
            end = min(len(src), start + fallback_pages - 1)
            ranges.append((f"分块_{start:04d}-{end:04d}", start, end))

    target_dir = out_root / safe_name(pdf_path.stem, "source")
    target_dir.mkdir(parents=True, exist_ok=True)
    chunks: list[dict[str, Any]] = []
    seq = 0
    for title, start_page, end_page in ranges:
        cursor = start_page
        while cursor <= end_page:
            part_end = min(end_page, cursor + max_pages - 1) if max_pages > 0 else end_page
            seq += 1
            suffix = ""
            if part_end < end_page or cursor > start_page:
                suffix = f"_part{cursor:04d}-{part_end:04d}"
            name = f"{seq:03d}_{safe_name(title, 'chunk')}{suffix}.pdf"
            target = target_dir / name
            out = fitz.open()
            out.insert_pdf(src, from_page=cursor - 1, to_page=part_end - 1)
            meta = dict(src.metadata or {})
            meta.update({
                "title": title,
                "subject": f"NotebookLM chunk {seq} | source pages {cursor}-{part_end}",
                "producer": "NotebookLM skill split_pdf_by_toc.py",
            })
            out.set_metadata(meta)
            out.save(target, garbage=4, deflate=True)
            out.close()
            chunks.append({
                "file": str(target),
                "title": title,
                "start_page": cursor,
                "end_page": part_end,
                "pages": part_end - cursor + 1,
                "sha256": sha256_file(target),
            })
            cursor = part_end + 1
    src.close()

    manifest = {
        "source_pdf": str(pdf_path.resolve()),
        "source_sha256": sha256_file(pdf_path),
        "mode": mode,
        "level": level,
        "max_pages": max_pages,
        "chunks": chunks,
        "total_chunks": len(chunks),
    }
    (target_dir / "_chunks_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdf", type=Path, action="append", default=[], help="待拆分 PDF（可多次传入）")
    ap.add_argument("--input-dir", type=Path, default=None, help="批量扫描该目录下所有 PDF")
    ap.add_argument("--out", type=Path, required=True, help="分块输出根目录")
    ap.add_argument("--level", type=int, default=1, help="按第几层书签切分；默认 1=一级章")
    ap.add_argument("--max-pages", type=int, default=20, help="单块最大页数；0=不限制")
    ap.add_argument("--fallback-pages", type=int, default=0, help="无书签时的固定页数兜底；0=拒绝切分")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    paths = list(args.pdf)
    if args.input_dir:
        paths.extend(sorted(args.input_dir.rglob("*.pdf")))
    if not paths:
        ap.error("pass --pdf or --input-dir")
    manifests: list[dict[str, Any]] = []
    for path in sorted({p.resolve() for p in paths}):
        print(f"SPLIT {path}")
        try:
            manifest = split_file(
                path,
                args.out.resolve(),
                level=max(1, args.level),
                max_pages=max(0, args.max_pages),
                fallback_pages=max(0, args.fallback_pages),
            )
        except Exception as exc:
            print(f"ERROR {path}: {exc}")
            return 1
        manifests.append(manifest)
        print(f"  chunks={manifest['total_chunks']} mode={manifest['mode']}")
    (args.out / "_all_chunks_manifest.json").write_text(
        json.dumps({"sources": manifests}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"MANIFEST {args.out / '_all_chunks_manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
