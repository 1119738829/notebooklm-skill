#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stage 3 visual processor: unique slide diagram linking (07_图解) + programmatic infographics (06_信息图).

Strictly no local OCR. Uses PyMuPDF solely to rasterize official 02_演示文稿.pdf pages into PNGs
so LLM view_image can inspect them, deduplicates by SHA-256 hash, attaches 07_图解/fig_NN.png
to 01_报告.md and 03_思维导图.json, and renders 06_信息图/第NN组.png via generate_clean_infographic.py.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _runtime as rt

rt.configure_stdio()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_component(text: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", text).strip(" ._")
    return (cleaned or "图解")[:40]


def report_headings(report: Path) -> list[str]:
    text = report.read_text(encoding="utf-8", errors="replace")
    clean = re.sub(r"\n> \*\*图解 \d+.*?\n!\[.*?\]\(07_图解/[^)]+\)\n*", "\n", text, flags=re.S)
    out: list[str] = []
    for line in clean.splitlines():
        m = re.match(r"^(#{2,4})\s+(.+)$", line.strip())
        if m:
            title = m.group(2).strip()
            if title and not title.startswith("本章覆盖清单") and not title.startswith("本章要点回顾"):
                out.append(title)
    return out


def clean_existing_figure_blocks(report: Path) -> str:
    text = report.read_text(encoding="utf-8", errors="replace")
    return re.sub(r"\n> \*\*图解 \d+.*?\n!\[.*?\]\(07_图解/[^)]+\)\n*", "\n", text, flags=re.S).rstrip()


def walk_nodes(node: Any) -> Iterable[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for key in ("children", "nodes", "items"):
            val = node.get(key)
            if isinstance(val, list):
                for child in val:
                    yield from walk_nodes(child)
    elif isinstance(node, list):
        for item in node:
            yield from walk_nodes(item)


def title_of(node: dict[str, Any]) -> str:
    for key in ("name", "title", "label", "text"):
        val = node.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def link_figures_for_source(
    source: Path,
    *,
    include_cover: bool = False,
    dpi: int = 160,
    attach_legacy: bool = False,
) -> dict[str, Any]:
    import fitz

    report = source / "01_报告.md"
    pdf = source / "02_演示文稿.pdf"
    mindmap_path = source / "03_思维导图.json"
    figure_dir = source / "07_图解"
    if not report.exists() or report.stat().st_size == 0:
        raise FileNotFoundError(f"missing 01_报告.md in {source}")
    if not pdf.exists() or pdf.stat().st_size == 0:
        figure_dir.mkdir(parents=True, exist_ok=True)
        note = figure_dir / "无官方演示文稿说明.md"
        note.write_text(f"# {source.name}\n\n当前目录未提供 `02_演示文稿.pdf`，因此未伪造图解。\n", encoding="utf-8")
        return {"source": source.name, "figures": 0, "skipped_reason": "missing 02_演示文稿.pdf"}

    for name in ("01_报告.md.原版", "03_思维导图.json.原版"):
        orig = source / name.replace(".原版", "")
        bak = source / name
        if orig.exists() and not bak.exists():
            shutil.copy2(orig, bak)

    figure_dir.mkdir(parents=True, exist_ok=True)
    slides_cache = figure_dir / "_slides"
    slides_cache.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(pdf)
    unique_slides: list[tuple[int, Path, str]] = []
    seen_hashes: set[str] = set()
    try:
        start_idx = 0 if include_cover or len(doc) <= 1 else 1
        for i in range(start_idx, len(doc)):
            pix = doc[i].get_pixmap(dpi=dpi)
            png_bytes = pix.tobytes("png")
            digest = sha256_bytes(png_bytes)
            if digest in seen_hashes:
                continue
            seen_hashes.add(digest)
            p = slides_cache / f"slide_{i + 1:02d}.png"
            p.write_bytes(png_bytes)
            unique_slides.append((i + 1, p, digest))
    finally:
        doc.close()

    headings = report_headings(report)
    if not headings:
        headings = [source.name]

    manifest: list[dict[str, Any]] = []
    for idx_s, (pdf_page, slide_path, digest) in enumerate(unique_slides, start=1):
        fig_name = f"fig_{idx_s:02d}.png"
        fig_path = figure_dir / fig_name
        shutil.copy2(slide_path, fig_path)
        heading = headings[min(idx_s - 1, len(headings) - 1)]
        manifest.append({
            "id": f"fig_{idx_s:02d}",
            "title": safe_component(heading),
            "image": f"07_图解/{fig_name}",
            "source": f"02_演示文稿.pdf 第 {pdf_page} 页",
            "report_heading": heading,
            "slide_page": pdf_page,
            "sha256": digest[:16],
            "看图三句话": {
                "图上标了什么": "待大模型 view_image 复核后补写精确图面要素。",
                "考点落在哪个结构": f"对应《01_报告.md》「{heading}」。",
                "易错点与混淆项": "待结合报告原文核对数值、方向或分型陷阱。",
            },
        })

    cleaned_report = clean_existing_figure_blocks(report)
    if attach_legacy:
        blocks = [
            f"\n> **图解 {i:02d}｜{item['report_heading']}**（图源：`02_演示文稿.pdf` 第 {item['slide_page']} 页）\n"
            f"![{item['title']}]({item['image']})\n"
            for i, item in enumerate(manifest, start=1)
        ]
        report.write_text(cleaned_report + "\n" + "".join(blocks), encoding="utf-8")
    else:
        report.write_text(cleaned_report + "\n", encoding="utf-8")

    attached = 0
    if attach_legacy and mindmap_path.exists() and mindmap_path.stat().st_size > 0:
        mm = json.loads(mindmap_path.read_text(encoding="utf-8-sig"))
        for node in walk_nodes(mm):
            title = title_of(node)
            if not title:
                continue
            best = None
            best_score = 0.0
            for item in manifest:
                for key in (item["report_heading"], item["title"]):
                    score = len(set(title) & set(key)) / max(1, len(set(key)))
                    if score > best_score:
                        best_score, best = score, item
            if best and best_score >= 0.15:
                node["image"] = best["image"]
                attached += 1
        mindmap_path.write_text(json.dumps(mm, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    (figure_dir / "图解清单.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (figure_dir / "图解清单.md").write_text(
        "\n".join([
            f"# {source.name} 图解覆盖清单",
            "",
            f"- 报告标题数：{len(headings)}",
            f"- 去重后图解数量：{len(manifest)}",
            f"- 导图关联节点数：{attached}",
            "- 图源：02_演示文稿.pdf 栅格化（PyMuPDF 仅栅格化，无本地 OCR）",
            "",
        ] + [f"- {item['id']} → {item['report_heading']} → {item['image']} (P{item['slide_page']})" for item in manifest]),
        encoding="utf-8",
    )
    return {
        "source": source.name,
        "report_headings": len(headings),
        "figures": len(manifest),
        "mindmap_images_attached": attached,
    }


def run_infographics(target: Path, is_root: bool, max_pages: int) -> int:
    script = rt.SCRIPTS_DIR / "generate_clean_infographic.py"
    cmd = [rt.find_py314(), str(script), "--max-pages", str(max_pages)]
    if is_root:
        cmd += ["--root", str(target), "--all"]
    else:
        cmd += ["--source", str(target)]
    proc = subprocess.run(cmd)
    return proc.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, help="批产根目录（扫描其下 [0-9][0-9]* 子目录）")
    ap.add_argument("--source-dir", type=Path, help="单个源目录")
    ap.add_argument("--skip-figures", action="store_true")
    ap.add_argument("--skip-infographics", action="store_true")
    ap.add_argument("--include-cover", action="store_true", help="默认跳过第 1 页封面，传入则包含")
    ap.add_argument("--attach-legacy", action="store_true", help="显式将 07_图解 写回报告与导图（默认关闭，防止与演示文稿重复）")
    ap.add_argument("--dpi", type=int, default=160)
    ap.add_argument("--max-pages", type=int, default=6)
    args = ap.parse_args()

    if not args.root and not args.source_dir:
        raise SystemExit("Pass --root <dir> or --source-dir <dir>")

    targets: list[Path] = []
    if args.source_dir:
        targets = [args.source_dir.resolve()]
    else:
        root = args.root.resolve()
        targets = sorted(p.parent for p in root.glob("[0-9][0-9]*/01_报告.md"))

    if not args.skip_figures:
        for src in targets:
            res = link_figures_for_source(
                src,
                include_cover=args.include_cover,
                dpi=args.dpi,
                attach_legacy=args.attach_legacy,
            )
            print("FIGURES:", json.dumps(res, ensure_ascii=False))

    if not args.skip_infographics:
        rc = run_infographics((args.root or args.source_dir).resolve(), is_root=bool(args.root), max_pages=args.max_pages)
        if rc != 0:
            return rc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
