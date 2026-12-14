#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Seventh pipeline module: NotebookLM Deep Research for one source.

Runs a deep web research run scoped to a source's chapter list, then writes:

- ``07_深度调研.md``   report body only (what HTML/PDF render)
- ``07_引用来源.json`` cited web sources (kept on disk, never rendered)

The research report and its web sources are never imported back into the
notebook unless ``--import-sources`` is passed, so the six-module chain keeps
its strict ``source_ids=[sid]`` isolation.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _runtime as rt

rt.configure_stdio()
rt.reexec_with_notebooklm_if_needed(__file__, sys.argv[1:])

try:
    import latex_guard
except Exception as _exc:  # noqa: BLE001
    latex_guard = None
    print(f"WARN latex_guard unavailable: {_exc}", flush=True)

try:
    import build_note_html as bnh
except Exception as _exc:  # noqa: BLE001
    bnh = None
    print(f"WARN build_note_html unavailable: {_exc}", flush=True)

from notebooklm import NotebookLMClient

REPORT_FILE = "07_深度调研.md"
SOURCES_FILE = "07_引用来源.json"
STATE_KEY = "deep_research"
DEFAULT_TIMEOUT = 2400
MAX_CHAPTERS = 24
MAX_QUERY_CHARS = 1800
CITATION_MARKER = re.compile(
    r"\[\s*(?:cite\s*[:：]\s*|\^\s*)?\d+(?:\s*[,，\-–—]\s*\d+)*\s*\](?!\()",
    re.IGNORECASE,
)
_REF_TAIL_LINE_RE = re.compile(
    r"^\s*(?:\d{1,3}[.、．\)]|[-*+]|\[\s*(?:\^\s*)?\d{1,3}\s*\]:?)\s+.*https?://\S+",
    re.IGNORECASE,
)
_HR_LINE_RE = re.compile(r"^\s*(?:---+|\*\*\*+|___+)\s*$")


def build_research_query(title: str, chapters: list[str], domain: str) -> str:
    """Turn a source's chapter list into one focused deep-research question."""
    cfg = {
        "medical": "医学考试备考",
        "civil": "考公考编备考",
        "general": "专业课程学习",
    }.get(domain, "专业课程学习")
    names: list[str] = []
    for chapter in chapters:
        text = re.sub(r"\s+", " ", str(chapter or "")).strip(" |#")
        if not text or text in names:
            continue
        names.append(text)
        if len(names) >= MAX_CHAPTERS:
            break
    focus = "、".join(names)
    if len(focus) > MAX_QUERY_CHARS:
        focus = focus[:MAX_QUERY_CHARS].rstrip("、，, ") + " 等"
    return (
        f"请围绕《{title}》做一次面向{cfg}的深度调研。"
        f"本来源的章节范围为：{focus or '全部章节'}。"
        "请联网检索权威资料（教材、指南、标准、官方公告与高质量综述），逐章梳理："
        "核心定义与分类、关键数值与阈值、易错易混点、近年变化或更新、有代表性的考法与辨析。"
        "要求：全部使用简体中文；保留专业术语与标准缩写；关键结论后标注来源编号；"
        "资料之间有分歧时并列呈现并说明差异，不要自行取舍；不要编造数据。"
    )


def _strip_citations(text: str) -> str:
    """Remove inline ``[1]`` / ``[^1]`` / ``[cite: 1, 2]`` citation markers."""
    if bnh is not None:
        return bnh.strip_citation_markers(text)
    return CITATION_MARKER.sub("", text)


def _drop_reference_sections(md_text: str) -> str:
    """Drop trailing reference/source-list sections so the reading copy has none."""
    lines = md_text.splitlines()
    drop_from: int | None = None
    for index, line in enumerate(lines):
        match = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if not match:
            continue
        title = re.sub(r"[\s:：\-—_|*]+", "", match.group(2))
        if re.fullmatch(
            r"(?:\d+|[一二三四五六七八九十]+)?[.、．]?"
            r"(?:引用来源|参考资料|参考文献|参考来源|资料来源|信息来源|来源清单|引用资料|引用文献|文献来源|Sources|References|WorksCited)",
            title,
            flags=re.IGNORECASE,
        ):
            drop_from = index
            break
    if drop_from is None:
        kept = lines
    else:
        heading_level = len(re.match(r"^\s{0,3}(#{1,6})", lines[drop_from]).group(1))
        kept = lines[:drop_from]
        for line in lines[drop_from + 1 :]:
            match = re.match(r"^\s{0,3}(#{1,6})\s+", line)
            if match and len(match.group(1)) < heading_level:
                kept.append(line)
    tail = len(kept) - 1
    while tail >= 0 and not kept[tail].strip():
        tail -= 1
    idx = tail
    ref_count = 0
    block_start: int | None = None
    while idx >= 0:
        cur = kept[idx]
        if not cur.strip():
            idx -= 1
            continue
        if _REF_TAIL_LINE_RE.match(cur):
            ref_count += 1
            block_start = idx
            idx -= 1
            continue
        break
    if block_start is not None and ref_count >= 1:
        probe = block_start - 1
        while probe >= 0 and not kept[probe].strip():
            probe -= 1
        if probe >= 0 and _HR_LINE_RE.match(kept[probe]):
            kept = kept[:probe]
        elif ref_count >= 2:
            kept = kept[:block_start]
    while kept and (not kept[-1].strip() or _HR_LINE_RE.match(kept[-1])):
        kept.pop()
    return "\n".join(kept).rstrip() + "\n"


def strip_reference_matter(md_text: str) -> str:
    """Return the reading copy of a research report: no citation markers, no source list."""
    if bnh is not None:
        return bnh.strip_reference_matter(md_text)
    text = _drop_reference_sections(md_text)
    return _strip_citations(text)


def extract_cited_sources(task: Any) -> list[dict[str, Any]]:
    """Collect web sources from a completed research task (report row excluded)."""
    rows: list[dict[str, Any]] = []
    for source in getattr(task, "sources", ()) or ():
        url = str(getattr(source, "url", "") or "")
        if not url or getattr(source, "is_report", False):
            continue
        rows.append(
            {
                "url": url,
                "title": str(getattr(source, "title", "") or ""),
                "hint": str(getattr(source, "hint", "") or ""),
            }
        )
    return rows


def report_text_of(task: Any) -> str:
    text = str(getattr(task, "report", "") or "")
    if text.strip():
        return text
    for source in getattr(task, "sources", ()) or ():
        markdown = str(getattr(source, "report_markdown", "") or "")
        if markdown.strip():
            return markdown
    return ""


def _status_text(task: Any) -> str:
    status = getattr(task, "status", "")
    return str(getattr(status, "value", status) or "")


def _write_outputs(folder: Path, report: str, sources: list[dict[str, Any]]) -> dict[str, Any]:
    reading = strip_reference_matter(report)
    if latex_guard is not None:
        reading = latex_guard.normalize_text(reading)
    (folder / REPORT_FILE).write_text(reading.rstrip() + "\n", encoding="utf-8")
    (folder / SOURCES_FILE).write_text(
        json.dumps(sources, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "done": True,
        "file": REPORT_FILE,
        "sources_file": SOURCES_FILE,
        "report_chars": len(reading),
        "cited_sources": len(sources),
    }


async def run_deep_research(
    c: Any,
    nb: str,
    folder: Path,
    *,
    query: str,
    timeout: int,
    import_sources: bool = False,
    on_progress=None,
) -> dict[str, Any]:
    """Start one deep run, wait for it, and persist the report plus source list."""
    on_progress = on_progress or (lambda _msg: None)
    started = await c.research.start(nb, query, "web", "deep")
    run_id = getattr(started, "report_id", None) or getattr(started, "task_id", None)
    if not run_id:
        raise RuntimeError("deep research started but returned no report_id/task_id")
    on_progress(f"started run={run_id}")
    task = await c.research.wait_for_completion(nb, run_id, timeout=timeout)
    status = _status_text(task)
    if status != "completed":
        reason = getattr(task, "reason_message", "") or getattr(task, "hint", "") or status
        raise RuntimeError(f"deep research ended with status={status or 'unknown'}: {str(reason)[:200]}")
    report = report_text_of(task)
    if not report.strip():
        raise RuntimeError("deep research completed but returned an empty report")
    sources = extract_cited_sources(task)
    imported = 0
    if import_sources and sources:
        rows = await c.research.import_sources_with_verification(nb, run_id, list(task.sources))
        imported = len(rows or [])
    info = _write_outputs(folder, report, sources)
    info.update({"run_id": run_id, "imported_sources": imported})
    on_progress(f"completed report_chars={info['report_chars']} sources={info['cited_sources']}")
    return info


async def _async_main(args: argparse.Namespace) -> int:
    folder: Path = args.source
    report_path = folder / "01_报告.md"
    chapters: list[str] = []
    title = folder.name
    if report_path.exists():
        raw = report_path.read_text(encoding="utf-8-sig", errors="replace")
        title_match = re.search(r"^#\s+(.+)$", raw, flags=re.M)
        if title_match:
            title = title_match.group(1).strip()
        chapters = [
            re.sub(r"\s+", " ", line.strip("# ").strip())
            for line in re.findall(r"^##\s+(.+)$", raw, flags=re.M)
        ]
    query = args.query or build_research_query(
        args.title or title,
        chapters,
        args.domain,
    )
    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    last_error = ""
    for attempt, profile in enumerate(profiles):
        os.environ["NOTEBOOKLM_PROFILE"] = profile
        print(f"  deep-research: attempt {attempt + 1} profile={profile}", flush=True)
        try:
            async with NotebookLMClient.from_storage(profile=profile) as client:
                info = await run_deep_research(
                    client,
                    args.notebook,
                    folder,
                    query=query,
                    timeout=args.timeout,
                    import_sources=args.import_sources,
                    on_progress=lambda msg: print(f"  deep-research: {msg}", flush=True),
                )
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 0
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {str(exc)[:240]}"
            print(f"  deep-research: attempt {attempt + 1} failed: {last_error}", flush=True)
            if attempt == len(profiles) - 1:
                break
            await asyncio.sleep(5)
    print(f"ERROR: deep research failed across {len(profiles)} profile(s): {last_error}", flush=True)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="单个来源目录（含 01_报告.md）")
    parser.add_argument("--notebook", required=True, help="NotebookLM notebook_id")
    parser.add_argument("--query", default="", help="自定义调研问题（默认按来源章节自动生成）")
    parser.add_argument("--title", default="", help="覆盖调研对象标题（默认取 01_报告.md 一级标题）")
    parser.add_argument("--domain", choices=["medical", "civil", "general"], default="medical")
    parser.add_argument("--profiles", default="default,altaccount")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="单次调研等待上限（秒）")
    parser.add_argument("--import-sources", action="store_true", help="同时把引用网页导入笔记本（默认不导入）")
    args = parser.parse_args()
    return asyncio.run(_async_main(args))


if __name__ == "__main__":
    raise SystemExit(main())
