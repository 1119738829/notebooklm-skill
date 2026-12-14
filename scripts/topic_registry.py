#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""专题笔记本注册表管理工具：跨会话复用长期 NotebookLM 专题库并保持单源隔离。"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path
from typing import Any

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

DEFAULT_REGISTRY = Path.home() / ".notebooklm" / "topic_registry.json"


def now_iso() -> str:
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def load_registry(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"version": 1, "updated_at": now_iso(), "topics": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("topics"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"version": 1, "updated_at": now_iso(), "topics": {}}


def save_registry(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = now_iso()
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def cmd_register(args: argparse.Namespace) -> int:
    reg = load_registry(args.registry)
    topics = reg["topics"]
    entry = topics.get(args.topic, {
        "topic": args.topic,
        "created_at": now_iso(),
        "sources": [],
    })
    entry["notebook_id"] = args.notebook
    entry["profile"] = args.profile or entry.get("profile") or "default"
    entry["domain"] = args.domain or entry.get("domain") or "general"
    if args.note:
        entry["note"] = args.note
    entry["updated_at"] = now_iso()
    topics[args.topic] = entry
    save_registry(args.registry, reg)
    print(json.dumps(entry, ensure_ascii=False, indent=2))
    return 0


def cmd_add_source(args: argparse.Namespace) -> int:
    reg = load_registry(args.registry)
    entry = reg["topics"].get(args.topic)
    if not entry:
        raise SystemExit(f"Topic not found: {args.topic}. Register it first.")
    sources: list[dict[str, Any]] = entry.setdefault("sources", [])
    existing = next(
        (s for s in sources if s.get("id") == args.source_id or (args.sha256 and s.get("sha256") == args.sha256)),
        None,
    )
    if existing:
        existing["id"] = args.source_id
        existing["title"] = args.title or existing.get("title")
        if args.file:
            existing["source_file"] = args.file
        if args.group:
            existing["group"] = args.group
        if args.folder:
            existing["folder"] = args.folder
        existing["updated_at"] = now_iso()
        record = existing
    else:
        next_idx = max((int(s.get("index") or 0) for s in sources), default=0) + 1
        record = {
            "index": args.index or next_idx,
            "id": args.source_id,
            "title": args.title,
            "group": args.group or args.topic,
            "folder": args.folder or f"{(args.index or next_idx):02d}_{args.title[:24]}",
            "source_file": args.file or "",
            "sha256": args.sha256 or "",
            "added_at": now_iso(),
        }
        sources.append(record)
    entry["updated_at"] = now_iso()
    save_registry(args.registry, reg)
    print(json.dumps(record, ensure_ascii=False, indent=2))
    return 0


def cmd_resolve(args: argparse.Namespace) -> int:
    reg = load_registry(args.registry)
    entry = reg["topics"].get(args.topic)
    if not entry:
        print(json.dumps({"found": False, "topic": args.topic}, ensure_ascii=False))
        return 1
    if args.json:
        print(json.dumps({"found": True, **entry}, ensure_ascii=False, indent=2))
    else:
        print(f"Topic: {entry['topic']} | notebook_id={entry['notebook_id']} | profile={entry.get('profile')} | domain={entry.get('domain')} | sources={len(entry.get('sources', []))}")
        for s in entry.get("sources", []):
            print(f"  [{s.get('index', 0):02d}] {s.get('id')} | {s.get('title')}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    reg = load_registry(args.registry)
    topics = reg["topics"]
    if args.json:
        print(json.dumps(reg, ensure_ascii=False, indent=2))
        return 0
    if not topics:
        print("(empty topic registry)")
        return 0
    for name, entry in sorted(topics.items()):
        print(f"- {name}: notebook={entry.get('notebook_id')} profile={entry.get('profile')} domain={entry.get('domain')} sources={len(entry.get('sources', []))}")
    return 0


def cmd_export_sources(args: argparse.Namespace) -> int:
    reg = load_registry(args.registry)
    entry = reg["topics"].get(args.topic)
    if not entry:
        raise SystemExit(f"Topic not found: {args.topic}")
    payload = {
        "topic": entry["topic"],
        "notebook_id": entry["notebook_id"],
        "profile": entry.get("profile", "default"),
        "domain": entry.get("domain", "general"),
        "exported_at": now_iso(),
        "sources": entry.get("sources", []),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Exported {len(payload['sources'])} sources -> {args.out}")
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    reg = load_registry(args.registry)
    entry = reg["topics"].get(args.topic)
    if not entry:
        raise SystemExit(f"Topic not found: {args.topic}")
    if not args.yes:
        print(json.dumps({"needs_confirmation": True, "topic": args.topic, "notebook_id": entry.get("notebook_id"), "sources_count": len(entry.get("sources", []))}, ensure_ascii=False))
        return 2
    del reg["topics"][args.topic]
    save_registry(args.registry, reg)
    print(json.dumps({"removed": True, "topic": args.topic}, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY, help="注册表 JSON 路径")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_reg = sub.add_parser("register", help="绑定或更新专题笔记本")
    p_reg.add_argument("--topic", required=True)
    p_reg.add_argument("--notebook", required=True)
    p_reg.add_argument("--profile", default="default")
    p_reg.add_argument("--domain", choices=["medical", "civil", "general"], default="general")
    p_reg.add_argument("--note", default="")
    p_reg.set_defaults(func=cmd_register)

    p_add = sub.add_parser("add-source", help="登记专题内单源映射")
    p_add.add_argument("--topic", required=True)
    p_add.add_argument("--source-id", required=True)
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--file", default="")
    p_add.add_argument("--group", default="")
    p_add.add_argument("--folder", default="")
    p_add.add_argument("--index", type=int, default=0)
    p_add.add_argument("--sha256", default="")
    p_add.set_defaults(func=cmd_add_source)

    p_res = sub.add_parser("resolve", help="按专题名查找笔记本和源列表")
    p_res.add_argument("--topic", required=True)
    p_res.add_argument("--json", action="store_true")
    p_res.set_defaults(func=cmd_resolve)

    p_lst = sub.add_parser("list", help="列出所有已注册专题")
    p_lst.add_argument("--json", action="store_true")
    p_lst.set_defaults(func=cmd_list)

    p_exp = sub.add_parser("export-sources", help="导出可供 batch_modules.py 使用的 sources.json")
    p_exp.add_argument("--topic", required=True)
    p_exp.add_argument("--out", type=Path, required=True)
    p_exp.set_defaults(func=cmd_export_sources)

    p_rm = sub.add_parser("remove", help="从注册表移除专题（不删除云端笔记本）")
    p_rm.add_argument("--topic", required=True)
    p_rm.add_argument("--yes", action="store_true")
    p_rm.set_defaults(func=cmd_remove)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
