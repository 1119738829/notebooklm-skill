#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify that the six-module profile is set to the highest available tier."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROFILE = SKILL_ROOT / "references" / "six-module-max-profile.json"

MAX_TIERS = {
    "report.format": {"custom"},
    "slides.format": {"detailed_deck"},
    "slides.length": {"default"},
    "mindmap.kind": {"interactive"},
    "flashcards.quantity": {"more"},
    "flashcards.difficulty": {"hard"},
    "quiz.quantity": {"more"},
    "quiz.difficulty": {"hard"},
    "infographic.detail": {"detailed"},
    "infographic.orientation": {"landscape"},
}

ALL_QUESTION_TYPES = {
    "single_choice",
    "multiple_choice",
    "fill_blank",
    "short_answer",
}


def get_path(data: dict, dotted: str):
    cur = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def verify(profile: dict) -> list[str]:
    errors: list[str] = []
    for key, allowed in MAX_TIERS.items():
        value = get_path(profile, key)
        if value is None:
            errors.append(f"缺少项: {key}")
        elif value not in allowed:
            errors.append(f"非最高档: {key}={value!r}，应为 {sorted(allowed)}")
    if profile.get("language") != "zh_Hans":
        errors.append("language 必须为 zh_Hans")
    if profile.get("source_scope") != "per_source":
        errors.append("source_scope 必须为 per_source（逐来源防压缩）")
    quiz = profile.get("quiz", {})
    types = set(quiz.get("question_types") or [])
    missing = ALL_QUESTION_TYPES - types
    if missing:
        errors.append(f"测验缺少题型: {sorted(missing)}")
    for key in ("flashcards", "quiz"):
        if profile.get(key, {}).get("include_images") is not True:
            errors.append(f"{key}.include_images 必须为 true")
    if get_path(profile, "infographic.style") != "scientific":
        errors.append("infographic.style 必须为 scientific（医学科学风）")
    coverage = profile.get("coverage", {})
    if coverage.get("max_items") != 2000:
        errors.append("coverage.max_items 必须为 2000")
    if coverage.get("max_chars") != 120000:
        errors.append("coverage.max_chars 必须为 120000")
    if coverage.get("on_overflow") != "error_and_split":
        errors.append("coverage.on_overflow 必须为 error_and_split")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify six-module max profile")
    parser.add_argument("--profile", type=Path, default=DEFAULT_PROFILE)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    data = json.loads(args.profile.read_text(encoding="utf-8"))
    errors = verify(data)
    result = {
        "ok": not errors,
        "profile": str(args.profile),
        "version": data.get("version"),
        "errors": errors,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif errors:
        print("FAIL")
        for err in errors:
            print(f" - {err}")
    else:
        print(f"PASS: six-module max profile {data.get('version')} is valid")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
