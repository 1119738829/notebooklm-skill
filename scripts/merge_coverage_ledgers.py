#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Merge per-chunk `_coverage_ledger.json` files into one master knowledge index.

This is a deterministic local merge. It never asks an LLM to summarize and
never drops rows; duplicate texts are reported but retained.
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


def norm(text: Any) -> str:
    return re.sub(r"[\s　|*_`#>：:；;，,。.、\-（）()\[\]【】]+", "", str(text or "")).lower()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True, help="六模块批产根目录")
    ap.add_argument("--out", type=Path, default=None, help="主台账 JSON，默认 <root>/_master_coverage_ledger.json")
    ap.add_argument("--md", type=Path, default=None, help="主台账 Markdown，默认 <root>/_主知识点总表.md")
    args = ap.parse_args()
    root = args.root.resolve()
    if not root.exists():
        print(f"ERROR root not found: {root}", flush=True)
        return 2
    out_json = args.out or (root / "_master_coverage_ledger.json")
    out_md = args.md or (root / "_主知识点总表.md")

    chunks: list[dict[str, Any]] = []
    master_items: list[dict[str, Any]] = []
    seen: dict[str, list[str]] = {}
    serial = 0
    for ledger_path in sorted(root.glob("*/_coverage_ledger.json")):
        try:
            ledger = load_json(ledger_path)
        except Exception as exc:
            print(f"ERROR invalid ledger {ledger_path}: {exc}", flush=True)
            return 1
        if not isinstance(ledger, dict):
            print(f"ERROR ledger is not an object: {ledger_path}", flush=True)
            return 1
        source = ledger_path.parent.name
        title = str(ledger.get("title") or source)
        items = [item for item in ledger.get("coverage_items") or [] if isinstance(item, dict)]
        counts = ledger.get("counts") if isinstance(ledger.get("counts"), dict) else {}
        chunks.append({
            "source": source,
            "title": title,
            "ledger": str(ledger_path),
            "headings": int(counts.get("headings") or len(ledger.get("headings") or [])),
            "coverage_items": len(items),
            "index_rows": int(counts.get("index_rows") or 0),
        })
        for item in items:
            serial += 1
            text = str(item.get("path") or item.get("text") or "").strip()
            if not text:
                continue
            master_id = f"M{serial:05d}"
            key = norm(text)
            if key:
                seen.setdefault(key, []).append(master_id)
            master_items.append({
                "id": master_id,
                "source": source,
                "source_title": title,
                "source_item_id": item.get("id") or "",
                "path": text,
                "source_kind": item.get("source") or "",
                "level": item.get("level") or 0,
            })

    duplicate_groups = [ids for ids in seen.values() if len(ids) > 1]
    master = {
        "root": str(root),
        "source_count": len(chunks),
        "total_coverage_items": len(master_items),
        "chunks": chunks,
        "duplicate_groups": duplicate_groups,
        "duplicate_rows": sum(len(group) for group in duplicate_groups),
        "items": master_items,
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(master, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# 全量知识点总表",
        "",
        f"- 来源分块数：{len(chunks)}",
        f"- 总知识点条目：{len(master_items)}",
        f"- 重复提示组：{len(duplicate_groups)}（保留全部行，仅提示核对）",
        "",
    ]
    for chunk in chunks:
        lines.extend([
            f"## {chunk['source']}｜{chunk['title']}",
            f"- 标题数：{chunk['headings']}；覆盖条目：{chunk['coverage_items']}；索引表行：{chunk['index_rows']}",
            "",
        ])
        rows = [item for item in master_items if item["source"] == chunk["source"]]
        if rows:
            lines.extend(["| 主编号 | 章节/知识点路径 | 来源类型 |", "|---|---|---|"])
            for item in rows:
                lines.append(f"| {item['id']} | {item['path']} | {item['source_kind']} |")
        else:
            lines.append("_该分块没有覆盖条目_")
        lines.append("")
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({
        "root": str(root),
        "sources": len(chunks),
        "items": len(master_items),
        "duplicate_groups": len(duplicate_groups),
        "json": str(out_json),
        "markdown": str(out_md),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
