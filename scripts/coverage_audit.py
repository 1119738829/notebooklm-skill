#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Audit knowledge-point coverage using the generated coverage ledger.

This script never reads source PDFs and never invokes OCR. It only inspects
generated Markdown/JSON deliverables and reports structural coverage gaps.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def norm(text: Any) -> str:
    return re.sub(r"[\s　|*_`#>：:；;，,。.、\-（）()\[\]【】]+", "", str(text or "")).lower()


def walk_nodes(node: Any) -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        for key in ("name", "title", "label", "text"):
            value = node.get(key)
            if isinstance(value, str) and value.strip():
                out.append(value.strip())
                break
        for key in ("children", "nodes", "items"):
            value = node.get(key)
            if isinstance(value, list):
                for child in value:
                    out.extend(walk_nodes(child))
    elif isinstance(node, list):
        for item in node:
            out.extend(walk_nodes(item))
    return out


def count_items(data: Any, keys: tuple[str, ...]) -> int:
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if isinstance(value, list):
                return len(value)
    return 0


def source_audit(folder: Path, min_ratio: float) -> dict[str, Any]:
    ledger_path = folder / "_coverage_ledger.json"
    result: dict[str, Any] = {
        "source": folder.name,
        "ledger_present": ledger_path.exists(),
        "warnings": [],
    }
    if not ledger_path.exists():
        result["warnings"].append("缺少 _coverage_ledger.json；请用新版 batch_modules.py 重跑报告阶段")
        return result
    ledger = load_json(ledger_path)
    if not isinstance(ledger, dict):
        result["warnings"].append("_coverage_ledger.json 无法解析")
        return result

    headings = [str(x).strip() for x in ledger.get("headings") or [] if str(x).strip()]
    coverage_items = [x for x in ledger.get("coverage_items") or [] if isinstance(x, dict)]
    counts = ledger.get("counts") if isinstance(ledger.get("counts"), dict) else {}
    result["headings"] = len(headings)
    result["coverage_items"] = len(coverage_items)
    result["index_rows"] = int(counts.get("index_rows") or 0)
    kp_ids: set[str] = set()
    for item in coverage_items:
        if item.get("source") != "index":
            continue
        match = re.search(r"KP-\d{4}", f"{item.get('text', '')} {item.get('path', '')}")
        if match:
            kp_ids.add(match.group(0))
    kp_count = len(kp_ids) or len(headings)
    result["kp_count"] = kp_count
    if not coverage_items:
        result["warnings"].append("覆盖台账为空；检查 01_报告.md 的标题与索引表")
    elif result["index_rows"] == 0:
        result["warnings"].append("未检测到《全文知识点索引清单》表格；覆盖清单目前仅来自标题")

    mindmap_path = folder / "03_思维导图.json"
    mindmap_nodes = walk_nodes(load_json(mindmap_path) or {})
    node_norms = [norm(node) for node in mindmap_nodes if norm(node)]
    matched: list[str] = []
    missing: list[str] = []
    for heading in headings:
        key = norm(heading)
        if len(key) < 3:
            matched.append(heading)
            continue
        hit = any(key in node or (len(node) >= 4 and node in key) for node in node_norms)
        (matched if hit else missing).append(heading)
    ratio = len(matched) / max(1, len(headings))
    result.update({
        "mindmap_nodes": len(mindmap_nodes),
        "mindmap_heading_hits": len(matched),
        "mindmap_heading_ratio": round(ratio, 4),
        "mindmap_missing_samples": missing[:15],
    })
    if headings and ratio < min_ratio:
        result["warnings"].append(f"导图标题覆盖 {ratio:.0%}，低于阈值 {min_ratio:.0%}")

    cards = count_items(load_json(folder / "04_闪卡.json") or {}, ("cards", "flashcards", "items", "data"))
    quizzes = count_items(load_json(folder / "05_测验.json") or {}, ("questions", "quiz", "items", "data"))
    result["flashcards"] = cards
    result["quizzes"] = quizzes
    if cards < kp_count:
        result["warnings"].append(f"闪卡 {cards} 张少于唯一知识点 {kp_count} 个")
    if quizzes < kp_count:
        result["warnings"].append(f"测验 {quizzes} 题少于唯一知识点 {kp_count} 个")
    result["flashcards_per_item"] = round(cards / max(1, kp_count), 2)
    result["quizzes_per_item"] = round(quizzes / max(1, kp_count), 2)
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit coverage ledger, mindmap, flashcards, and quiz")
    ap.add_argument("--root", type=Path, required=True, help="批产根目录")
    ap.add_argument("--min-mindmap-ratio", type=float, default=0.8)
    ap.add_argument("--strict", action="store_true", help="有告警时返回非零退出码")
    ap.add_argument("--json-out", type=Path, default=None)
    args = ap.parse_args()
    root = args.root.resolve()
    if not root.exists():
        print(f"ERROR root not found: {root}", flush=True)
        return 2

    sources = [
        source_audit(folder, args.min_mindmap_ratio)
        for folder in sorted(root.iterdir())
        if folder.is_dir() and re.match(r"^\d", folder.name) and (folder / "01_报告.md").exists()
    ]
    warnings = [f"{item['source']}: {msg}" for item in sources for msg in item.get("warnings", [])]
    passed = not (args.strict and warnings)
    report = {
        "root": str(root),
        "passed": passed,
        "strict": bool(args.strict),
        "sources": sources,
        "warnings": warnings,
    }
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
