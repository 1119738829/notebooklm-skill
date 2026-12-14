#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Merge official 02_演示文稿.pdf decks into 16:9 PPTX with provenance speaker notes & dedup audit."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _runtime as rt

rt.configure_stdio()
rt.reexec_with_py314_if_needed(__file__, sys.argv[1:], ("fitz", "PIL", "pptx"))

import fitz  # type: ignore
from PIL import Image  # type: ignore
from pptx import Presentation  # type: ignore
from pptx.util import Inches  # type: ignore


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


def has_reportlab_producer(doc: fitz.Document) -> bool:
    prod = str((doc.metadata or {}).get("producer") or "")
    creator = str((doc.metadata or {}).get("creator") or "")
    if "reportlab" in prod.lower() or "reportlab" in creator.lower():
        return True
    for i in range(min(3, len(doc))):
        for font in doc[i].get_fonts():
            if "reportlab" in str(font).lower():
                return True
    return False


def compute_dhash64(img: Image.Image) -> int:
    gray = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = list(gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata())
    bits = 0
    bit_pos = 0
    for row in range(8):
        row_start = row * 9
        for col in range(8):
            if pixels[row_start + col] > pixels[row_start + col + 1]:
                bits |= 1 << bit_pos
            bit_pos += 1
    return bits


def hamming64(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def build_merged_pptx(
    root: Path,
    out_pptx: Path,
    *,
    dedup_report: Path | None = None,
    scale: float = 1.5,
    quality: int = 88,
    dhash_threshold: int = 5,
    start: int | None = None,
    end: int | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    out_pptx = out_pptx.resolve()
    out_pptx.parent.mkdir(parents=True, exist_ok=True)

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

    prs = Presentation()
    prs.slide_width = Inches(13.333333)
    prs.slide_height = Inches(7.5)
    sized = False
    blank_layout = prs.slide_layouts[6]

    seq = 0
    total_slides = 0
    records: list[dict[str, Any]] = []
    sha_seen: dict[str, list[dict[str, Any]]] = {}
    reportlab_hits: list[str] = []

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

        with fitz.open(slide_pdf) as doc:
            if has_reportlab_producer(doc):
                reportlab_hits.append(str(slide_pdf))
                continue
            if len(doc) == 0:
                continue
            seq += 1
            group, src_title = infer_group_and_title(
                folder, state_by_key.get(folder.name) or state_by_key.get(f"idx:{src_num}")
            )
            if not sized:
                r0 = doc[0].rect
                if r0.width > 0 and r0.height > 0:
                    prs.slide_height = Inches(13.333333 * (r0.height / r0.width))
                sized = True

            mat = fitz.Matrix(scale, scale)
            for page_idx in range(len(doc)):
                page = doc[page_idx]
                pix = page.get_pixmap(matrix=mat, alpha=False)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=quality, optimize=True)
                jpeg_bytes = buf.getvalue()
                sha = hashlib.sha256(jpeg_bytes).hexdigest()
                dh = compute_dhash64(img)
                buf.seek(0)

                slide = prs.slides.add_slide(blank_layout)
                slide.shapes.add_picture(buf, Inches(0), Inches(0), width=prs.slide_width, height=prs.slide_height)
                notes_tf = slide.notes_slide.notes_text_frame
                notes_tf.text = (
                    f"来源 {seq:02d}｜{folder.name}\n"
                    f"学科：{group}\n"
                    f"官方材料：{src_title}\n"
                    f"原演示文稿：02_演示文稿.pdf\n"
                    f"原页码：{page_idx + 1}"
                )
                total_slides += 1
                rec = {
                    "slide_index": total_slides,
                    "source_seq": seq,
                    "folder": folder.name,
                    "page": page_idx + 1,
                    "sha256": sha[:16],
                    "dhash64": f"{dh:016x}",
                    "_dhash_int": dh,
                }
                records.append(rec)
                sha_seen.setdefault(sha, []).append({"slide_index": total_slides, "folder": folder.name, "page": page_idx + 1})

    if reportlab_hits:
        raise SystemExit(
            "ERROR: ReportLab-generated slide PDF(s) detected:\n  - " + "\n  - ".join(reportlab_hits)
        )
    if total_slides == 0:
        raise SystemExit(f"ERROR: no official 02_演示文稿.pdf pages found under {root}")

    prs.save(str(out_pptx))

    exact_dups = [grp for grp in sha_seen.values() if len(grp) > 1]
    near_dups: list[dict[str, Any]] = []
    for i in range(len(records)):
        for j in range(i + 1, len(records)):
            dist = hamming64(records[i]["_dhash_int"], records[j]["_dhash_int"])
            if dist <= dhash_threshold and records[i]["sha256"] != records[j]["sha256"]:
                near_dups.append({
                    "a": {"slide_index": records[i]["slide_index"], "folder": records[i]["folder"], "page": records[i]["page"]},
                    "b": {"slide_index": records[j]["slide_index"], "folder": records[j]["folder"], "page": records[j]["page"]},
                    "hamming": dist,
                })

    for rec in records:
        rec.pop("_dhash_int", None)

    report_path = dedup_report or out_pptx.with_suffix(".dedup_report.json")
    report_payload = {
        "note": "只生成候选重复报告，严禁未看图自动删页；请先用 fitz 抽图并用 view_image 复核。",
        "total_sources": seq,
        "total_slides": total_slides,
        "exact_sha256_duplicate_groups": exact_dups,
        "near_dhash_candidates": near_dups[:200],
    }
    report_path.write_text(json.dumps(report_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "root": str(root),
        "output_pptx": str(out_pptx),
        "dedup_report": str(report_path),
        "sources": seq,
        "total_slides": total_slides,
        "exact_duplicate_groups": len(exact_dups),
        "near_duplicate_candidates": len(near_dups),
        "bytes": out_pptx.stat().st_size,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True, help="批产根目录")
    ap.add_argument("--out", type=Path, default=None, help="输出合并 PPTX 路径")
    ap.add_argument("--dedup-report", type=Path, default=None, help="输出候选重复审计 JSON 路径")
    ap.add_argument("--scale", type=float, default=1.5, help="光栅化倍率（默认 1.5）")
    ap.add_argument("--quality", type=int, default=88, help="JPEG 质量（默认 88）")
    ap.add_argument("--dhash-threshold", type=int, default=5, help="dHash 汉明距离阈值（默认 5）")
    ap.add_argument("--start", type=int, default=None)
    ap.add_argument("--end", type=int, default=None)
    args = ap.parse_args()
    out_pptx = args.out or (args.root.resolve().parent / f"{args.root.resolve().name}_官方演示文稿合并.pptx")
    info = build_merged_pptx(
        args.root,
        out_pptx,
        dedup_report=args.dedup_report,
        scale=args.scale,
        quality=args.quality,
        dhash_threshold=args.dhash_threshold,
        start=args.start,
        end=args.end,
    )
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
