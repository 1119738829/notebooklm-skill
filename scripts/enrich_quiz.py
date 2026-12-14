#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fill missing quiz explanations from existing option-level rationales.

No OCR, no network, no fabrication: the synthesized explanation is assembled
only from answer options that NotebookLM already generated. Questions that
still have no answer/explanation are written to _needs_ai.json for a later
NotebookLM or web-assisted pass.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


def option_rationale(option: dict[str, Any]) -> str:
    for key in ("rationale", "explanation", "reason", "analysis"):
        value = option.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def synthesize_explanation(question: dict[str, Any]) -> str:
    options = question.get("answerOptions") or question.get("options") or []
    if not isinstance(options, list) or not options:
        return ""
    lines: list[str] = []
    correct_letters = [
        chr(65 + index)
        for index, option in enumerate(options)
        if isinstance(option, dict) and (option.get("isCorrect") or option.get("correct"))
    ]
    if correct_letters:
        lines.append("正确答案：" + "、".join(correct_letters) + "。")
    for index, option in enumerate(options):
        if not isinstance(option, dict):
            continue
        letter = chr(65 + index)
        is_correct = bool(option.get("isCorrect") or option.get("correct"))
        verdict = "正确" if is_correct else "错误"
        rationale = option_rationale(option)
        lines.append(f"{letter}. {verdict}。{rationale}" if rationale else f"{letter}. {verdict}。")
    return "\n".join(lines).strip()


def existing_explanation(question: dict[str, Any]) -> str:
    for key in ("explanation", "rationale", "analysis", "feedback"):
        value = question.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    grading = question.get("grading")
    if isinstance(grading, dict):
        value = grading.get("rationale")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def enrich_file(path: Path, write: bool) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    questions = data.get("questions") if isinstance(data, dict) else data
    if not isinstance(questions, list):
        return {"file": str(path), "error": "questions list not found"}
    synthesized = 0
    already = 0
    needs_ai: list[dict[str, Any]] = []
    for index, question in enumerate(questions, start=1):
        if not isinstance(question, dict):
            continue
        if existing_explanation(question):
            already += 1
            continue
        explanation = synthesize_explanation(question)
        if explanation:
            question["explanation"] = explanation
            synthesized += 1
        else:
            needs_ai.append(
                {
                    "number": index,
                    "type": question.get("type"),
                    "question": question.get("question"),
                }
            )
    if write and (synthesized or needs_ai):
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if needs_ai:
        needs_path = path.with_name("_needs_ai.json")
        needs_path.write_text(
            json.dumps({"source": path.parent.name, "questions": needs_ai}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return {
        "file": str(path),
        "questions": len(questions),
        "already_had_explanation": already,
        "synthesized_from_options": synthesized,
        "needs_ai": len(needs_ai),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Fill missing quiz explanations")
    parser.add_argument("--root", type=Path, required=True, help="批次根目录或单个来源目录")
    parser.add_argument("--write", action="store_true", help="写回 05_测验.json")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()
    root = args.root.resolve()
    if (root / "05_测验.json").exists():
        targets = [root / "05_测验.json"]
    else:
        targets = sorted(root.glob("*/05_测验.json"))
    results = [enrich_file(path, args.write) for path in targets]
    report = {"root": str(root), "write": bool(args.write), "results": results}
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
