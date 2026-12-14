#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-command finalizer for locked NotebookLM deliverables."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _runtime as rt

rt.configure_stdio()
rt.reexec_with_py314_if_needed(__file__, sys.argv[1:], ("fitz", "pptx"))

import audit_deliverables as audit
import export_anki
import merge_html
import merge_pdf
import merge_slide_pdfs
import merge_slide_pptx


def build(root: Path, out_dir: Path, *, title: str, subtitle: str, open_outputs: bool) -> dict[str, Any]:
    root = root.resolve()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    final_dir = out_dir / "_最终交付"
    final_dir.mkdir(parents=True, exist_ok=True)

    html_path = final_dir / "NotebookLM_云端新版_合并.html"
    notes_pdf = final_dir / "NotebookLM_云端新版_笔记.pdf"
    ppt_pdf = final_dir / "NotebookLM_官方PPT合并.pdf"
    pptx_path = final_dir / "NotebookLM_官方演示文稿合并.pptx"
    apkg_path = final_dir / "NotebookLM_交互式牌组.apkg"
    audit_path = out_dir / "_流水线验收" / "_audit_final.json"
    toc_path = out_dir / "_流水线验收" / "_notes_pdf_toc.json"
    audit_path.parent.mkdir(parents=True, exist_ok=True)

    for target_file in (html_path, notes_pdf, ppt_pdf, pptx_path, apkg_path):
        if target_file.exists():
            try:
                with open(target_file, "r+b"):
                    pass
            except PermissionError as exc:
                raise SystemExit(
                    f"ERROR: 输出文件正被占用（通常为 WPS Office 打开中）：{target_file}\n请关闭占用窗口后再运行一键收口。"
                ) from exc

    html_info = merge_html.build_merged_html(
        root,
        html_path,
        title=title,
        inline_d3=True,
    )
    pdf_info = merge_pdf.build_notes_pdf(
        root,
        notes_pdf,
        title=title,
        subtitle=subtitle,
        toc_json=toc_path,
    )
    slide_pdf_info = merge_slide_pdfs.merge_official_slide_pdfs(
        root,
        ppt_pdf,
        title=f"{title} · 官方PPT合并",
    )
    slide_pptx_info = merge_slide_pptx.build_merged_pptx(
        root,
        pptx_path,
        dedup_report=out_dir / "_流水线验收" / "_pptx_dedup_report.json",
    )
    anki_info = export_anki.build_apkg(root, apkg_path)

    content_res = audit.check_latex_and_quiz(root, html_path)
    audit_res = {
        "root": str(root),
        "content": content_res,
        "merged_pdf": audit.check_pdf(notes_pdf),
        "official_slide_pdf": audit.check_pdf(ppt_pdf, forbid_reportlab=True),
        "official_slide_pptx": audit.check_pptx(pptx_path),
        "apkg": audit.check_apkg(apkg_path),
        "playwright": audit.check_playwright_html(html_path),
        "nav_parity": audit.check_nav_parity(html_path, notes_pdf),
    }
    passed, failures = audit.evaluate_report(audit_res)
    audit_res["passed"] = passed
    audit_res["failures"] = failures
    audit_res["warnings"] = []
    if content_res.get("english_only_questions", 0):
        audit_res["warnings"].append(
            f"content.english_only_questions={content_res['english_only_questions']} (题干为英文，未计入硬失败)"
        )
    if content_res.get("english_only_options", 0):
        audit_res["warnings"].append(
            f"content.english_only_options={content_res['english_only_options']} (选项为英文，未计入硬失败)"
        )

    audit_path.write_text(json.dumps(audit_res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not audit_res["passed"]:
        raise SystemExit("FINALIZATION FAILED: " + "; ".join(audit_res["failures"]))

    deliverables = [html_path, notes_pdf, ppt_pdf, pptx_path, apkg_path]
    if open_outputs:
        import subprocess
        for path in deliverables:
            subprocess.Popen(["cmd", "/c", "start", "", str(path)], shell=False)

    return {
        "passed": True,
        "root": str(root),
        "final_dir": str(final_dir),
        "audit": str(audit_path),
        "deliverables": {p.name: str(p) for p in deliverables},
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "html": html_info,
        "notes_pdf": pdf_info,
        "official_ppt_pdf": slide_pdf_info,
        "official_pptx": slide_pptx_info,
        "apkg": anki_info,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="六模块批产根目录")
    parser.add_argument("--out", type=Path, default=None, help="成果输出根目录，默认为批产根目录")
    parser.add_argument("--title", default="NotebookLM · 云端新版六模块")
    parser.add_argument("--subtitle", default="报告·知识点·思维导图·测试+闪卡·信息图·演示文稿")
    parser.add_argument("--open", action="store_true", help="审计通过后打开五件最终成果")
    args = parser.parse_args()
    info = build(
        args.root,
        args.out or args.root,
        title=args.title,
        subtitle=args.subtitle,
        open_outputs=args.open,
    )
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
