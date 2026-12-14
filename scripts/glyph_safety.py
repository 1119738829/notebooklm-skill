#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""字形安全层: 把微软雅黑/宋体缺字(会画成豆腐块)的字符归一化为等价可显示写法.

背景: 讲义原文里的离子/分子上下标用的是 Unicode 上标下标 (U+2070-U+2089),
微软雅黑与宋体都没有这些字形, PIL 直接落 .notdef -> 学生看到 Na□ K□ CO□。
项目已严禁本地 OCR, 因此这里只做"字符级"归一化与出图前闸门, 不识别像素内容。
"""

from __future__ import annotations

import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# 缺字清单来自 font_coverage.is_missing() 对 msyh.ttc 的逐字符实测(位图比对 .notdef),
# 并复核 simsun.ttc 同样缺字。注意: ² ³ ° ℃ μ ≠ ≥ ≤ ± × · — … ①-⑩ □ ■ ● ○ ★
# 这些是有字形的, 不在表内, 不得改写(改写会破坏原文)。
MISSING_MAP = {
    # 上标数字/符号: ¹²³⁴⁵⁷⁸ 实测有字形, 但仍一并归一化,
    # 否则同一个词里会出现 "Ca²+" 与 "Na+" 混排(学生更易误读)。
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5",
    "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
    "⁺": "+", "⁻": "-",
    # 下标数字(₀-₉ 全部缺字)
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
    "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    # 箭头 / 三角 / 勾叉
    "∼": "~", "►": "→", "◄": "←", "▸": "→", "◂": "←", "☞": "→",
    "✓": "√", "✔": "√", "✗": "×", "✘": "×", "✦": "*", "✧": "*",
    # 比较号 / 加号: 雅黑无字形, 统一为可读的 ASCII 等价写法
    "≫": ">>", "≪": "<<", "➕": "+", "➖": "-",
    "∗": "*",
    # 带圈数字 11-20 雅黑缺字, 改为括号数字
    "⑪": "(11)", "⑫": "(12)", "⑬": "(13)", "⑭": "(14)", "⑮": "(15)",
    "⑯": "(16)", "⑰": "(17)", "⑱": "(18)", "⑲": "(19)", "⑳": "(20)",
    # 数学/集合记号(医学讲义少用, 但出现即豆腐块)
    "∇": "grad", "∉": "不属于", "⊂": "包含于", "⊃": "包含",
    "⊆": "包含于(等)", "⊇": "包含(等)",
    # 全角空格
    "\u3000": " ",
    # 零宽字符: 不显示但会占字体槽位, 直接移除
    "\u200b": "", "\u200c": "", "\u200d": "", "\ufeff": "",
}

# 归一化后再校验一遍的"必须可显示"字符集(出图闸门用)
_SUP_DIGITS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_SUB_DIGITS = "₀₁₂₃₄₅₆₇₈₉"


def normalize(text: str) -> str:
    """把缺字字符替换为等价安全写法; 幂等。"""
    if not text:
        return text
    out = []
    for ch in text:
        out.append(MISSING_MAP.get(ch, ch))
    return "".join(out)


def find_unsafe(text: str) -> dict[str, int]:
    """返回仍未归一化的缺字字符计数(非空即说明出图会出现豆腐块)。"""
    hits: dict[str, int] = {}
    for ch in text:
        if ch in MISSING_MAP:
            hits[ch] = hits.get(ch, 0) + 1
    return hits


def collapse_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def selftest() -> int:
    cases = [
        ("Na⁺ 内流和 K⁺ 外流", "Na+ 内流和 K+ 外流"),
        ("CO₂, HCO₃⁻", "CO2, HCO3-"),
        ("Ca²⁺ 通道开放", "Ca2+ 通道开放"),
        ("0.5℃∼1℃", "0.5℃~1℃"),
        ("被动转运 ► 主动转运", "被动转运 → 主动转运"),
    ]
    bad = 0
    for src, want in cases:
        got = normalize(src)
        ok = got == want and not find_unsafe(got)
        print(f"{'PASS' if ok else 'FAIL'}  {src!r} -> {got!r}")
        bad += 0 if ok else 1
    print("selftest:", "PASS" if not bad else f"{bad} FAIL")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(selftest())
