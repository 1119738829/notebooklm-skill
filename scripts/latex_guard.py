#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一 LaTeX 归一化入口: 供批处理/渲染/合并三条管线调用。

只替换等价字符, 不改内容; 由 fix_latex_residue.safe_normalize 的内容指纹
(中文逐字序列 + 数字串序列)把关, 不通过就原样返回, 因此不会吞正文或丢医学数值。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# embeddable Python(如 D:\ai\apps\Python314) 以 sys.flags.safe_path=True 启动,
# 脚本所在目录不进 sys.path, 裸 `import fix_latex_residue` 会 ModuleNotFoundError,
# 而上层调用把异常吞掉 -> LaTeX 归一化整条链路静默失效(实测合并页残留 1531 未清)。
# 显式补路径, 保证无论从哪个解释器/工作目录启动都能真正生效。
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import fix_latex_residue as _fx

_PATHLIKE = re.compile(r"\.(?:png|jpg|jpeg|gif|svg|pdf|webp)$", re.I)


def normalize_text(text: str) -> str:
    if not text:
        return text
    cleaned, ok, _why = _fx.safe_normalize(text)
    return cleaned if ok else text


def normalize_obj(node):
    """递归归一化 JSON 里的字符串值; 资源路径类字符串跳过, 避免 fig_21.png 被改坏。"""
    if isinstance(node, str):
        if _PATHLIKE.search(node.strip()):
            return node
        return normalize_text(node)
    if isinstance(node, dict):
        return {k: (v if _PATHLIKE.search(str(k)) else normalize_obj(v)) for k, v in node.items()}
    if isinstance(node, list):
        return [normalize_obj(v) for v in node]
    return node


def normalize_file(path: Path | str) -> bool:
    """就地归一化一个 md/json 产物; 返回是否发生改写。异常一律吞掉, 不阻断主流程。"""
    try:
        p = Path(path)
        raw = p.read_text(encoding="utf-8-sig")
        if p.suffix.lower() == ".json":
            obj = json.loads(raw)
            # 沿用文件自身风格重新序列化, 否则批处理会把 \uXXXX 全刷成裸中文(整份 diff)
            dumped = _fx.dump_like(raw, obj, normalize_obj(obj))
            if dumped != raw:
                p.write_text(dumped, encoding="utf-8")
                return True
            return False
        cleaned = normalize_text(raw)
        if cleaned != raw:
            p.write_text(cleaned, encoding="utf-8")
            return True
        return False
    except Exception:  # noqa: BLE001
        return False
