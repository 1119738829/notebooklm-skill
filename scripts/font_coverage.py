#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""字体覆盖检测器: 判定某个字符在指定字体里是否会被画成豆腐块(.notdef).

原理: 用私有区码位 U+E000(微软雅黑必然缺字)生成"豆腐块参考位图", 再把待测字符
画进同尺寸画布, 忽略 advance width 只比对像素模式。命中即说明该字符缺字形。
本模块只读字体覆盖信息, 不做任何 OCR, 也不识别像素里的文字内容。
"""

from __future__ import annotations

import functools
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

FONT_REG = Path(r"C:\Windows\Fonts\msyh.ttc")
FONT_BOLD = Path(r"C:\Windows\Fonts\msyhbd.ttc")
NOTDEF = "\ue000"
CANVAS = (140, 140)


# 空白类字符本来就没有墨迹, 其空位图与 .notdef 空位图相同, 不得判成缺字。
BLANK_OK = frozenset(" \t\n\r\v\f\u00a0\u2007\u202f\u2028\u2029")


@functools.lru_cache(maxsize=None)
def _notdef_pattern(path: str, size: int) -> bytes:
    font = ImageFont.truetype(path, size)
    img = Image.new("L", CANVAS, 0)
    ImageDraw.Draw(img).text((10, 10), NOTDEF, font=font, fill=255)
    return img.tobytes()


@functools.lru_cache(maxsize=None)
def _char_pattern(path: str, size: int, ch: str) -> bytes:
    font = ImageFont.truetype(path, size)
    img = Image.new("L", CANVAS, 0)
    ImageDraw.Draw(img).text((10, 10), ch, font=font, fill=255)
    return img.tobytes()


def is_missing_in(ch: str, path: str, size: int = 25) -> bool:
    """指定字体路径下该字符是否落 .notdef(豆腐块)。纯位图比对, 不识别文字内容。"""
    if ch == NOTDEF:
        return True
    if ch in BLANK_OK:
        return False
    data = _char_pattern(path, size, ch)
    ref = _notdef_pattern(path, size)
    if data == ref:
        return True
    # 某些字号下 .notdef 会带边距差异: 空位图同样视为缺字
    if not any(data) and any(ref):
        return True
    return False


def is_missing(ch: str, size: int = 25, bold: bool = False) -> bool:
    return is_missing_in(ch, str(FONT_BOLD if bold else FONT_REG), size)


def missing_in(text: str, sizes: tuple[int, ...] = (22, 24, 25, 30, 31, 62)) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for ch in text:
        if ch in seen or ch in "\n\r\t " or ord(ch) < 0x80:
            continue
        seen.add(ch)
        if any(is_missing(ch, size) for size in sizes):
            out.append(ch)
        if any(is_missing(ch, size, bold=True) for size in sizes):
            out.append(ch)
    return sorted(set(out))


def selftest() -> int:
    known_missing = "⁺⁻₂₃∼"
    known_ok = "²³→←αβγδμπΩ≠≥≤±×·—…①②③℃中文"
    bad = [c for c in known_missing if not is_missing(c)]
    wrong = [c for c in known_ok if is_missing(c)]
    print("自检: 应判缺字 =", list(known_missing))
    print("      漏报 =", bad)
    print("      误报 =", wrong)
    return 1 if (bad or wrong) else 0


if __name__ == "__main__":
    if selftest():
        raise SystemExit(1)
    if len(sys.argv) > 1:
        text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
        print("缺字字符:", missing_in(text))
