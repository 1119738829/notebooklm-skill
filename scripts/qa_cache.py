#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Quota-aware 3-round progressive NotebookLM Q&A with reference passage resolution and local cache."""

from __future__ import annotations

import argparse
import asyncio
import datetime
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _runtime as rt

rt.configure_stdio()

ROUND_PROMPTS = [
    (
        "round1_framework",
        "第一轮【框架与核心全景】",
        "请严格基于指定来源，用简体中文梳理本问题涉及的完整知识框架、精确定义、核心分类对比、关键数值/计量单位及原文依据：",
    ),
    (
        "round2_traps",
        "第二轮【机制推演与易错陷阱】",
        "基于上一轮回答与来源原文，深入拆解：1) 核心因果机制或解题切入点；2) 高频易混概念横向鉴别与反常/禁忌边界；3) 最容易失分的命题陷阱：",
    ),
    (
        "round3_transfer",
        "第三轮【迁移应用与记忆清单】",
        "结合来源原文给出：1) 可直接套用的记忆口诀/心象锚点；2) 典型场景或例题演练（分步解析）；3) 考前/实战自查清单：",
    ),
]


def query_key(notebook_id: str, question: str, source_ids: list[str] | None, progressive: bool) -> str:
    payload = json.dumps(
        {
            "notebook_id": notebook_id,
            "question": re.sub(r"\s+", " ", question.strip()),
            "source_ids": sorted(source_ids or []),
            "progressive": progressive,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def load_index(cache_dir: Path) -> dict[str, Any]:
    idx_path = cache_dir / "index.json"
    if idx_path.exists():
        try:
            return json.loads(idx_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"entries": {}}


def save_index(cache_dir: Path, data: dict[str, Any]) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp = cache_dir / "index.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, cache_dir / "index.json")


def cmd_search(args: argparse.Namespace) -> int:
    cache_dir = args.cache_dir.resolve()
    idx = load_index(cache_dir)
    kw = args.query.strip().lower()
    hits = []
    for k, entry in idx.get("entries", {}).items():
        hay = f"{entry.get('question','')} {entry.get('summary','')}".lower()
        if all(part in hay for part in kw.split()):
            hits.append({"key": k, **entry})
    if args.json:
        print(json.dumps({"hits": hits}, ensure_ascii=False, indent=2))
    else:
        print(f"Cache hits ({len(hits)}) in {cache_dir}:")
        for h in hits:
            print(f"  [{h['key']}] {h.get('created_at')} | {h.get('question')} -> {h.get('md_file')}")
    return 0 if hits else 1


def cmd_quota(args: argparse.Namespace) -> int:
    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    results = []
    for prof in profiles:
        rc, data, err = rt.run_cli_json(["usage", "--json"], profile=prof, timeout=30)
        results.append({"profile": prof, "rc": rc, "data": data, "error": err})
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for r in results:
            print(f"[{r['profile']}] rc={r['rc']} -> {json.dumps(r['data'], ensure_ascii=False)[:300]}")
    return 0


async def _ask_live(args: argparse.Namespace, key: str, source_ids: list[str] | None) -> dict[str, Any]:
    from notebooklm import NotebookLMClient, resolve_chat_reference_passage

    rounds_out: list[dict[str, Any]] = []
    conv_id: str | None = None
    async with await NotebookLMClient.from_storage(profile=args.profile) as client:
        if args.progressive:
            prompts = [(tag, title, f"{prefix}\n\n问题：{args.question}") for tag, title, prefix in ROUND_PROMPTS]
        else:
            prompts = [("single", "单轮精答", args.question)]

        for idx_r, (tag, title, prompt) in enumerate(prompts):
            if idx_r > 0 and tag != "round1_framework":
                prompt = f"{ROUND_PROMPTS[idx_r][2]}\n\n原问题：{args.question}"
            res = await client.chat.ask(
                args.notebook,
                prompt,
                source_ids=source_ids or None,
                conversation_id=conv_id,
            )
            conv_id = getattr(res, "conversation_id", None) or conv_id
            passages: list[dict[str, Any]] = []
            refs = getattr(res, "references", None) or []
            for ref in refs[:8]:
                try:
                    p = await resolve_chat_reference_passage(client, args.notebook, ref)
                    if p:
                        passages.append({
                            "source_id": getattr(ref, "source_id", None) or (ref.get("source_id") if isinstance(ref, dict) else ""),
                            "passage": str(p)[:800],
                        })
                except Exception:
                    pass
            rounds_out.append({
                "tag": tag,
                "title": title,
                "answer": getattr(res, "answer", "") or "",
                "conversation_id": conv_id,
                "passages": passages,
            })

    return {
        "key": key,
        "notebook_id": args.notebook,
        "profile": args.profile,
        "source_ids": source_ids or [],
        "question": args.question,
        "progressive": bool(args.progressive),
        "created_at": datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z"),
        "rounds": rounds_out,
    }


def cmd_ask(args: argparse.Namespace) -> int:
    cache_dir = args.cache_dir.resolve()
    source_ids = [s.strip() for s in args.source_ids.split(",") if s.strip()] if args.source_ids else []
    key = query_key(args.notebook, args.question, source_ids, bool(args.progressive))
    idx = load_index(cache_dir)
    cached = idx.get("entries", {}).get(key)
    if cached and not args.force:
        json_file = cache_dir / cached["json_file"]
        if json_file.exists():
            data = json.loads(json_file.read_text(encoding="utf-8"))
            data["cache_hit"] = True
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                print(f"[CACHE HIT] {cached['md_file']}\n")
                print((cache_dir / cached["md_file"]).read_text(encoding="utf-8"))
            return 0

    rt.reexec_with_notebooklm_if_needed(__file__, sys.argv[1:])
    result = asyncio.run(_ask_live(args, key, source_ids))

    cache_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r'[\\/:*?"<>|\s]+', "_", args.question.strip())[:24] or "qa"
    md_name = f"{key}_{slug}.md"
    json_name = f"{key}_{slug}.json"
    (cache_dir / json_name).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md_lines = [
        f"# {args.question}",
        f"- Notebook: `{args.notebook}` | Profile: `{args.profile}` | Key: `{key}`",
        f"- Time: {result['created_at']}",
        "",
    ]
    for r in result["rounds"]:
        md_lines.append(f"## {r['title']}")
        md_lines.append("")
        md_lines.append(r["answer"])
        if r["passages"]:
            md_lines.append("")
            md_lines.append("### 原文引文锚点")
            for p in r["passages"]:
                md_lines.append(f"- `{p['source_id']}`: {p['passage']}")
        md_lines.append("")
    (cache_dir / md_name).write_text("\n".join(md_lines), encoding="utf-8")

    idx.setdefault("entries", {})[key] = {
        "question": args.question,
        "notebook_id": args.notebook,
        "source_ids": source_ids,
        "progressive": bool(args.progressive),
        "created_at": result["created_at"],
        "md_file": md_name,
        "json_file": json_name,
        "summary": (result["rounds"][0]["answer"][:180] if result["rounds"] else ""),
    }
    save_index(cache_dir, idx)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print((cache_dir / md_name).read_text(encoding="utf-8"))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_q = sub.add_parser("quota", help="检查各账号 5 小时/周计算额度")
    p_q.add_argument("--profiles", default="default,altaccount")
    p_q.add_argument("--json", action="store_true")
    p_q.set_defaults(func=cmd_quota)

    p_s = sub.add_parser("search", help="优先检索本地 _qa_cache/")
    p_s.add_argument("--cache-dir", type=Path, default=Path("_qa_cache"))
    p_s.add_argument("--query", required=True)
    p_s.add_argument("--json", action="store_true")
    p_s.set_defaults(func=cmd_search)

    p_a = sub.add_parser("ask", help="带缓存与原文溯源的 NotebookLM 提问")
    p_a.add_argument("--notebook", required=True)
    p_a.add_argument("--question", required=True)
    p_a.add_argument("--source-ids", default="", help="逗号分隔的 source_id（单源/多源隔离）")
    p_a.add_argument("--profile", default="default")
    p_a.add_argument("--cache-dir", type=Path, default=Path("_qa_cache"))
    p_a.add_argument("--progressive", action="store_true", help="启用三轮递进深挖模式")
    p_a.add_argument("--force", action="store_true", help="忽略本地缓存强制联网刷新")
    p_a.add_argument("--json", action="store_true")
    p_a.set_defaults(func=cmd_ask)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
