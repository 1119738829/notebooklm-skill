#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LaTeX -> Unicode 归一化工具 (监控方提供, 由项目侧执行).

设计原则: 只做等价字符替换, 绝不删内容、不改数值、不改医学语义。
每个替换都可用 --dry-run 打印 before/after 对照供人工核验。
"""

from __future__ import annotations

import argparse
import os
import io
import json
import re
import time
import sys
from pathlib import Path

BASE = Path.cwd()
ROOT = BASE.parent

SUP = {"0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶",
       "7": "⁷", "8": "⁸", "9": "⁹", "+": "⁺", "-": "⁻", "n": "ⁿ", "m": "ᵐ"}
SUB = {"0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅", "6": "₆",
       "7": "₇", "8": "₈", "9": "₉", "+": "₊", "-": "₋"}

CMD = {
    "\\rightarrow": "→", "\\leftarrow": "←", "\\Rightarrow": "⇒", "\\to": "→",
    "\\times": "×", "\\cdot": "·", "\\div": "÷", "\\pm": "±", "\\sim": "~",
    "\\approx": "≈", "\\leq": "≤", "\\geq": "≥", "\\neq": "≠", "\\equiv": "≡",
    "\\alpha": "α", "\\beta": "β", "\\gamma": "γ", "\\delta": "δ", "\\epsilon": "ε",
    "\\zeta": "ζ", "\\eta": "η", "\\theta": "θ", "\\lambda": "λ", "\\mu": "μ",
    "\\nu": "ν", "\\xi": "ξ", "\\pi": "π", "\\rho": "ρ", "\\sigma": "σ",
    "\\tau": "τ", "\\phi": "φ", "\\chi": "χ", "\\psi": "ψ", "\\omega": "ω",
    "\\Gamma": "Γ", "\\Delta": "Δ", "\\Theta": "Θ", "\\Lambda": "Λ", "\\Xi": "Ξ",
    "\\Pi": "Π", "\\Sigma": "Σ", "\\Phi": "Φ", "\\Psi": "Ψ", "\\Omega": "Ω",
    "\\degree": "°", "\\celsius": "℃", "\\%": "%", "\\&": "&", "\\$": "$",
}

# 实测漏检清单(review_latex_strict 普查 84 个 canonical 产物得到的真实乱码形态):
#   \ge \le \xrightarrow \textbf \max \varepsilon \kappa \Omega \cmH \O \pH \mL \L \~
# 旧 CMD 表没有这些 -> residual() 判 0 而 normalize() 也不替换, 属于检测器假阴性。
# 前缀冲突(\rightarrow vs \right、\textbf vs \text)由"按长度降序替换"消除。
CMD.update({
    "\\le": "≤", "\\ge": "≥", "\\ll": "≪", "\\gg": "≫", "\\ne": "≠",
    "\\notin": "∉", "\\in": "∈", "\\pm": "±", "\\mp": "∓",
    "\\subseteq": "⊆", "\\subset": "⊂", "\\supseteq": "⊇",
    "\\infty": "∞", "\\partial": "∂", "\\forall": "∀", "\\exists": "∃",
    "\\ast": "*", "\\star": "★",
    "\\varepsilon": "ε", "\\vartheta": "ϑ", "\\varphi": "φ", "\\varrho": "ρ",
    "\\varsigma": "ς", "\\varpi": "ϖ", "\\varGamma": "Γ", "\\varDelta": "Δ",
    "\\kappa": "κ", "\\iota": "ι", "\\upsilon": "υ",
    "\\xrightarrow": "→", "\\xleftarrow": "←", "\\longrightarrow": "→",
    "\\longleftarrow": "←", "\\Leftrightarrow": "⇔", "\\leftrightarrow": "↔",
    "\\Rightarrow": "⇒", "\\Leftarrow": "⇐", "\\mapsto": "↦",
    "\\uparrow": "↑", "\\downarrow": "↓", "\\nearrow": "↗", "\\searrow": "↘",
    "\\hline": "", "\\cline": "", "\\arraybracket": "",
    "\\quad": " ", "\\qquad": "  ", "\\,": " ", "\\;": " ", "\\!": "",
    "\\limits": "", "\\nolimits": "", "\\displaystyle": "", "\\nonumber": "",
    "\\mathsf": "", "\\mathbb": "", "\\boldsymbol": "", "\\textnormal": "",
    "\\cmH": "cmH", "\\pH": "pH", "\\mL": "mL", "\\mm": "mm", "\\kg": "kg",
    "\\Hg": "Hg", "\\Na": "Na", "\\K": "K", "\\Cl": "Cl", "\\Ca": "Ca",
    "\\Mg": "Mg", "\\Fe": "Fe", "\\Cu": "Cu", "\\Zn": "Zn", "\\Se": "Se",
    "\\max": "max", "\\min": "min", "\\~": "~",
})


def _apply_cmd(s: str) -> str:
    """按命令名长度降序替换, 保证 \rightarrow 先于 \right、\textbf 先于 \text。"""
    for k, v in _CMD_ORDERED:
        if k in s:
            s = s.replace(k, v)
    return s


_CMD_ORDERED = sorted(CMD.items(), key=lambda kv: -len(kv[0]))

# "1/2V\max" 这类单反字母/短词命令: 脱掉反斜杠保留字母, 语义写成 Vmax 不影响得分点。
BARE_WORD = re.compile(r"\\(?:max|min|O|L|I|Hg|Na|K|Cl|Ca|Mg|Fe|Cu|Zn|Se)\b")

# \textbf{...} / \emph{...} 等强调壳: 内容必须原样保留, 只脱壳(与 \text{} 同理)。
TEXTBF = re.compile(r"\\(?:textbf|textit|emph|texttt|underline)\{([^{}]*)\}")
# 带标签箭头: `\xrightarrow{室间孔}` -> `→室间孔→`, 保留路径语义且脱掉 LaTeX。
XARROW = re.compile(r"\\xrightarrow\s*\{([^{}]*)\}")

# `\$70` 是 LaTeX 的字面美元号转义。必须在行内公式通道之前把它藏起来, 否则
# `\$70 … \$180` 会被 INLINE 当成一对公式定界符, 静默吃掉中间正文(数字指纹查不出)。
ESC_DOLLAR = "\ue000dollar\ue001"
# 关系运算符后紧跟数值时不应留空格: `\ge 130` -> `≥130`(只影响空白, 不动数值)
REL_GAP = re.compile(r"(?<=[≥≤≈≠∈∉⊂⊆≫≪])[ \t]{1,2}(?=[\d.])")


def _md_table(block: str) -> str:
    r"""把 `\begin{array}{|l|l|} \hline a & b \\ \hline ... \end{array}` 转 Markdown 表格。

    两个渲染器(build_html / merge_reports)都已支持 Markdown 表格, 因此转换后学生看到
    的是真表格而不是 LaTeX 源码。内容指纹会校验中文与数字逐字不变。
    """
    body = block
    body = re.sub(r"\\begin\{array\}(?:\{[^{}]*\})?", "", body)
    body = re.sub(r"\\end\{array\}", "", body)
    body = body.replace("$$", "")
    rows: list[list[str]] = []
    for raw_row in re.split(r"\\\\", body):
        cells = [c.strip() for c in raw_row.split("&")]
        cells = [re.sub(r"\\hline", "", c).strip() for c in cells]
        cells = [c.replace("|", "/") for c in cells]
        if any(cells):
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |"]
    if width > 1 or len(rows) > 1:
        out.append("| " + " | ".join(["---"] * width) + " |")
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(out)


ARRAY_BLOCK = re.compile(r"\\begin\{array\}(?:\{[^{}]*\})?.*?\\end\{array\}", re.S)

# 依次执行: 块公式 -> 行内公式 -> \text/\mathrm -> \frac -> 上下标 -> 命令 -> 空格收尾
# 关键: 一律禁止跨行匹配。曾用 re.S 导致最长 1267 字符的跨段匹配, 会吞掉整段正文。
BLOCK = re.compile(r"\$\$([^$\n]{1,400}?)\$\$")
INLINE = re.compile(r"\$([^$\n]{1,200}?)\$")
TEXTCMD = re.compile(r"\\(?:text|mathrm|mathbf|mathit|operatorname)\{([^{}]*)\}")

# 唯一允许跨行的特例: array 环境整块转 Markdown 表格。
# 必须同时含 \begin{array} 与 \end{array} 才会触发, 且结果由内容指纹把关,
# 因此不可能像历史 re.S 事故那样吞掉正文。
MATH_ARRAY = re.compile(
    r"\$\$(?:(?!\$\$)[\s\S])*?\\begin\{array\}(?:(?!\$\$)[\s\S])*?\\end\{array\}"
    r"(?:(?!\$\$)[\s\S])*?\$\$")

FRAC = re.compile(r"\\frac\{([^{}]+)\}\{([^{}]+)\}")
SUPBRACE = re.compile(r"\^\{([^{}]+)\}")
SUBBRACE = re.compile(r"_\{([^{}]+)\}")
SUP1 = re.compile(r"\^([0-9+\-nm])")
SUB1 = re.compile(r"_([0-9+\-])")
CIRC = re.compile(r"\\circ")
# `^\circ` 必须整体变 °, 否则 CIRC 先跑会留下孤立 `^`(实测 37.2^°C)
SUP_CIRC = re.compile(r"\^\s*\\circ")
# 公式内的字母下标(`$V_A/Q$`)没有可用的 Unicode 下标字母, 脱掉下划线保留字母,
# 得到 `VA/Q` 这种通行写法。只在公式通道生效, 因此不会碰到 fig_21.png 这类文件名。
LETTER_SUB = re.compile(r"_([A-Za-z])")
# 数字区间 `70\sim 180` 归一化后不应留空格: 70~ 180 -> 70~180
TILDE_GAP = re.compile(r"(?<=[\d.])~\s+(?=[\d.])")
# 科学计数法 `(4.5~5.5)\times 10^{12}/L` 归一化后应为 ×10¹², 不应留空格
TIMES_GAP = re.compile(r"×\s+(?=10[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]?)")
# 数值区间 `25--30` / `3%--5%` / `10⁶--5×10⁶` 是 LaTeX en-dash 未清洗的典型残留,
# 统一为排版用的 –(U+2013)。左侧可能是数字、百分号或 Unicode 上下标数字。
NUM_RANGE = re.compile(
    r"(?<=[\d%⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉])\s*--\s*(?=[\d⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉])"
)
# `AUC₀₋₋₂₄` 是下标负号重复, 应为 `AUC₀₋₂₄`
SUB_DOUBLE_MINUS = re.compile(r"(?<=[₀₁₂₃₄₅₆₇₈₉])₋₋(?=[₀₁₂₃₄₅₆₇₈₉])")


def _map(s: str, table: dict[str, str]) -> str:
    return "".join(table.get(ch, ch) for ch in s)


def normalize(text: str) -> str:
    out = text
    # 先保护字面美元号 `\$`, 避免 `\$70 … \$180` 被当成一对行内公式定界符而吞掉正文
    out = out.replace("\\$", ESC_DOLLAR)
    # array 表格先整体转 Markdown, 否则 $ 定界符与 \hline 会整块留成乱码源码
    out = MATH_ARRAY.sub(lambda m: "\n" + _md_table(m.group(0)) + "\n", out)
    # 先做行内/块内归一化, 再对全文做"裸命令"归一化(报告里存在没被美元号包住的 \text)
    out = BLOCK.sub(lambda m: " " + normalize_inline(m.group(1)) + " ", out)
    out = INLINE.sub(lambda m: normalize_inline(m.group(1)), out)
    out = normalize_inline(out, allow_scripts=False)
    return out.replace(ESC_DOLLAR, "$")


CJK = re.compile(r"[\u4e00-\u9fff]")
DIGIT = re.compile(r"\d+")

# 归一化会把 O_2 变成 O₂; 而 ² 属 Unicode 类别 No, 不被 \d 匹配,
# 因此比对数字序列前必须先把上下标字符还原成 ASCII, 否则会误判为"数值丢失"。
# 注意: 不能写 {**SUP, **SUB} —— 两表键 0-9 相同, 合并会丢掉上标 ¹²³,
# 必须分别反向再合并。
REV_SCRIPTS: dict[str, str] = {}
for _table in (SUP, SUB):
    for _ascii, _char in _table.items():
        REV_SCRIPTS.setdefault(_char, _ascii)
SCRIPT_TRANS = str.maketrans(REV_SCRIPTS)


def content_signature(text: str) -> tuple[str, str]:
    """内容指纹 = 中文逐字序列 + 数字串序列。

    归一化只应删除 LaTeX 语法字符(反斜杠/花括号/美元号), 中文与数值必须逐字不变;
    跨段误吞会立刻改变中文序列, 数值丢失(渗透压/占比)会改变数字序列。
    不再用长度比例做判据: 短串如 "$20\\%$" -> "20%" 长度减半却是正确替换。

    数字用拼接串而非元组: `10^{12}` 归一化成 10¹² 后反向还原为 1012,
    分词边界会合法合并; 任何数值被删或新增仍会改变拼接串, 判据强度不变。
    """
    canon = text.translate(SCRIPT_TRANS)
    return "".join(CJK.findall(canon)), "".join(DIGIT.findall(canon))


def safe_normalize(text: str) -> tuple[str, bool, str]:
    """返回 (结果, 是否可写回, 原因). 内容指纹变化即拒绝, 防止吞正文或丢数值."""
    out = normalize(text)
    if content_signature(out) != content_signature(text):
        a, b = content_signature(text), content_signature(out)
        why = "中文序列变化(疑似跨段误吞)" if a[0] != b[0] else f"数字序列变化 {a[1]}->{b[1]}"
        return out, False, why
    if len(out) > len(text):
        return out, False, f"长度反增 {len(text)}->{len(out)}, 疑似异常"
    return out, True, "ok"


def normalize_inline(body: str, allow_scripts: bool = True) -> str:
    """allow_scripts=False 用于全文裸命令通道: 禁止上下标映射,
    否则 fig_21 / 01_报告 这类文件名里的下划线会被改成 fig₂₁, 造成路径与引用损坏。"""
    s = body
    # \text{} 内容要先取出, 否则内部空格会被后面的空白压缩误伤
    for _ in range(4):
        new = TEXTCMD.sub(lambda m: m.group(1), s)
        if new == s:
            break
        s = new
    # 强调壳(\textbf/\emph 等)同理脱壳, 内容逐字保留
    for _ in range(3):
        new = TEXTBF.sub(lambda m: m.group(1), s)
        if new == s:
            break
        s = new
    # 带标签箭头 `\xrightarrow{室间孔}` -> `→室间孔`(脑脊液循环等关键流程)
    s = XARROW.sub(lambda m: "\u2192" + m.group(1), s)
    s = FRAC.sub(lambda m: f"{m.group(1)}/{m.group(2)}", s)
    s = SUP_CIRC.sub("°", s)
    s = CIRC.sub("°", s)
    # 单反字母/短词命令先脱掉反斜杠(`1/2V\max` -> `1/2Vmax`), 再走 CMD 表。
    s = BARE_WORD.sub(lambda m: m.group(0)[1:], s)
    s = _apply_cmd(s)
    if not allow_scripts:
        # 只处理明确成对的 \text{}/\frac{}{}, 不做 ^+ / _2 这类裸上下标映射
        s = s.replace("\\,", " ").replace("\\;", " ")
        # 报告正文里的裸 `\ge 130 mmHg` 也走这条通道, 同样需要去掉关系符后的排版空白
        s = REL_GAP.sub("", s)
        s = TILDE_GAP.sub("~", s)
        s = NUM_RANGE.sub("–", s)
        s = SUB_DOUBLE_MINUS.sub("₋", s)
        return s
    s = SUPBRACE.sub(lambda m: _map(m.group(1), SUP), s)
    s = SUBBRACE.sub(lambda m: _map(m.group(1), SUB), s)
    s = SUP1.sub(lambda m: SUP.get(m.group(1), m.group(1)), s)
    s = SUB1.sub(lambda m: SUB.get(m.group(1), m.group(1)), s)
    # 公式里的字母下标没有可用 Unicode 字符(`$V_A/Q$`), 脱掉下划线保留字母 -> `VA/Q`
    s = LETTER_SUB.sub(lambda m: m.group(1), s)
    s = s.replace("\\,", " ").replace("\\;", " ").replace("\\ ", " ")
    s = TILDE_GAP.sub("~", s)
    s = TIMES_GAP.sub("×", s)
    # `\ge 130` -> `≥130`: 关系符与数值之间的空白属排版噪声, 删空格不动数值
    s = REL_GAP.sub("", s)
    s = NUM_RANGE.sub("–", s)
    s = SUB_DOUBLE_MINUS.sub("₋", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    return s.strip()


# 检测器曾是硬编码 22 个命令, 直接漏检 \ge \le \xrightarrow \textbf \max \varepsilon
# \kappa \Omega \cmH \O \pH \mL 等真实乱码, 于是"残留=0"变成假阴性。
# 现在命令清单从 CMD 表 + 结构命令派生, 新增命令即刻被检测到, 不会再脱同步。
_RES_COMMANDS = sorted(
    {k[1:] for k in CMD}
    | {
        "begin", "end", "hline", "cline", "array", "textbf", "textit", "emph",
        "texttt", "underline", "sqrt", "sum", "prod", "int", "lim", "binom",
        "left", "right", "quad", "qquad", "limits", "displaystyle", "nonumber",
        "mathbb", "mathsf", "boldsymbol", "textnormal", "overline", "underbrace",
        "overbrace", "cdots", "ldots", "vdots",
    },
    key=lambda w: (-len(w), w),
)
RES_CMD = re.compile(r"\\(?:" + "|".join(re.escape(w) for w in _RES_COMMANDS) + r")\b")
# LaTeX 符号转义(`\%` `\&` `\_` 等)同样是乱码; 注意不加 (?<!\\) 负向前后视图,
# 因为 JSON 原文里每个反斜杠都被写成 `\\`, 加了会整体漏检(process_json 依赖此口径)。
RES_SYM = re.compile(r"\\(?:[%&$#_{}~^])")

# 定界符前若是反斜杠, 那是"字面美元号"转义(\$ / JSON 里的 \\$), 不算公式。
# 用负向后视而不是先 replace, 这样同一段正则在"解码文本"和"JSON 转义文本"两种
# 语境下口径一致, 不会因转义层不同而漏检或多检。
RES_DOLLAR_INLINE = re.compile(r"(?<!\\)\$([^$\n]{1,200}?)(?<!\\)\$")
RES_DOLLAR_BLOCK = re.compile(r"(?<!\\)\$\$[\s\S]{1,4000}?(?<!\\)\$\$")


def residual(text: str) -> int:
    """严格口径: 任何字面 LaTeX 形态都算残留(供闸门与验收引用)."""
    n = len(RES_CMD.findall(text)) + len(RES_SYM.findall(text))
    blocks = list(RES_DOLLAR_BLOCK.finditer(text))
    n += len(blocks)
    covered = [(m.start(), m.end()) for m in blocks]
    for m in RES_DOLLAR_INLINE.finditer(text):
        if any(a <= m.start() < b for a, b in covered):
            continue
        n += 1
    return n


PATHLIKE = re.compile(r"(?:^|[/\\])[\w\-. /\\]*\.(?:png|jpg|jpeg|pdf|json|md|html|svg)$|^\.\.?[/\\]")
# 真·资源名特征: 整串以扩展名结尾, 或形如 `xxx_yyy.png` 的短引用
RESOURCE_TAIL = re.compile(r"^[\w\-. /\\\u4e00-\u9fff]*\.(?:png|jpg|jpeg|gif|svg|webp|pdf)$")


def is_pathlike(s: str) -> bool:
    """图片/文件引用字符串一律不碰: fig_21.png 的下标映射会把资源名改坏。"""
    t = s.strip()
    # 关键修正: 带 `$` 或 LaTeX 命令的串一定是"内容"而不是路径。
    # 旧实现只看 `/`+`_`+短+无空格, 于是 `通气/血流比值（$V_A/Q$）` 被判成文件路径跳过,
    # 导致学生端残留 LaTeX(实测沙箱 08_生理学3 闪卡/测验 各漏 1 处)。
    if "$" in t or RES_CMD.search(t):
        return False
    if RESOURCE_TAIL.match(t) or PATHLIKE.search(t):
        return True
    # 兜底: 短、含分隔符与下划线、且不含中文标点/问号这类正文特征
    return ("/" in t and "_" in t and len(t) < 90 and " " not in t
            and not re.search(r"[，。？；：（）]", t))


SKIP_RECENT_MINUTES = 20


def dump_like(raw: str, original_obj, cleaned_obj) -> str:
    """按"原文件的序列化风格"重新输出, 避免归一化顺手改掉整份 diff。

    现网实测三种风格并存: 云端导出用 ensure_ascii=True(\\uXXXX), 批处理与
    样板脚本用 ensure_ascii=False + indent=2, 导图早期版本 indent=1。
    做法: 用"原文 vs 原始解析对象"试各候选风格, 逐字节相同即沿用该风格来
    输出清洗后的对象; 都不匹配时退到项目当前主流风格 ensure_ascii=False + indent=2。
    必须用 original_obj 而不是 cleaned_obj 做探测: 清洗会改内容, 拿清洗结果
    比对原文永远不相等, 风格探测就会全部落空。
    """
    for kw in (
        {"ensure_ascii": True, "indent": 2},
        {"ensure_ascii": False, "indent": 2},
        {"ensure_ascii": False, "indent": 1},
        {"ensure_ascii": True, "indent": 1},
        {"ensure_ascii": False, "indent": 4},
        {"ensure_ascii": True, "indent": 4},
    ):
        if json.dumps(original_obj, **kw) == raw:
            return json.dumps(cleaned_obj, **kw)
    return json.dumps(cleaned_obj, ensure_ascii=False, indent=2)


def recently_written(path: Path) -> bool:
    """批处理可能正在写同一文件: 近期改动过的一律跳过, 避免读到半写内容或抢写覆盖。"""
    try:
        age_minutes = (time.time() - path.stat().st_mtime) / 60.0
    except OSError:
        return True
    return age_minutes < SKIP_RECENT_MINUTES


def process_md(path: Path, apply: bool) -> tuple[int, int]:
    if recently_written(path):
        print(f"    [跳过] {path.name}: {SKIP_RECENT_MINUTES} 分钟内被写过, 疑似正在生成")
        return 0, 0
    src = path.read_text(encoding="utf-8")
    before = residual(src)
    if not before:
        return 0, 0
    dst, ok, why = safe_normalize(src)
    after = residual(dst)
    if not ok:
        rel = path.relative_to(base_dir) if path.is_relative_to(BASE) else path.name
        print(f"    [拒绝写回] {rel}: {why}")
        return before, before
    if apply:
        path.write_text(dst, encoding="utf-8")
    return before, after


APP_ATTR = re.compile(r'(data-app-data=")(.*?)(")', re.S)


def _sem_signature(obj) -> tuple[str, str]:
    """解析后的语义指纹: 只统计字符串值里的中文与数字, 与 \\uXXXX 转义风格无关。

    载荷 JSON 常用 ensure_ascii=True 写中文(`\\u4eba`), 直接对"原始 JSON 文本"
    做内容指纹会得到中文数 0, 与 ensure_ascii=False 的输出永远对不上 -> 整份文件
    被误判"指纹变化"而拒绝修复(实测 02_测验/医学题库.html 46 处因此漏修)。
    """
    out: list[str] = []
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            out.append(cur)
        elif isinstance(cur, dict):
            stack.extend(cur.keys())
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    joined = "".join(out).translate(SCRIPT_TRANS)
    return "".join(CJK.findall(joined)), "".join(DIGIT.findall(joined))


def _fix_app_payload(match: re.Match) -> tuple[str, int, int]:
    """云端导出把闪卡/题库正文塞在 data-app-data 属性里(HTML 转义的 JSON)。

    正确做法是"解到语义层再回填": html.unescape -> json.loads -> 逐个字符串值
    归一化 -> json.dumps(原风格) -> html.escape。绝不能在"转义后的文本层"上直接
    替换, 因为 JSON 源里 `\\times` 的第二个反斜杠会被当成命令起点, 一旦改坏就
    毁掉整份题库数据。

    安全闸门: 先用"未改动"的对象做一次 re-encode, 只有与原属性逐字节相同才说明
    往返无损, 才允许写回; 否则原样返回(宁可不修, 也不能改坏结构)。
    """
    import html as _html

    blob = match.group(2)
    decoded = _html.unescape(blob)
    before = residual(decoded)
    if not before:
        return match.group(0), 0, 0
    try:
        obj = json.loads(decoded)
    except json.JSONDecodeError as exc:
        print(f"    [跳过属性] JSON 不可解析: {exc.msg}")
        return match.group(0), before, before

    roundtrip_kw = None
    for kw in ({"ensure_ascii": True}, {"ensure_ascii": False},
               {"ensure_ascii": True, "indent": 2}, {"ensure_ascii": False, "indent": 2}):
        if _html.escape(json.dumps(obj, **kw), quote=True) == blob:
            roundtrip_kw = kw
            break
    if roundtrip_kw is None:
        # 逐字节往返匹配不上并不代表不能改: 属性里 `'` 与 `&#x27;` 之类实体差异
        # 不影响浏览器解析后的数据。此时改用"语义闸门": 解析成功 + 中文/数字序列
        # 逐字不变 + 残留归零 才允许写回, 任一不满足就原样返回。
        roundtrip_kw = {"ensure_ascii": False, "indent": 2}

    cleaned_obj = _walk_payload(obj)
    new_blob = _html.escape(json.dumps(cleaned_obj, **roundtrip_kw), quote=True)
    new_decoded = _html.unescape(new_blob)
    if _sem_signature(cleaned_obj) != _sem_signature(obj):
        print("    [跳过属性] 内容指纹变化, 不改")
        return match.group(0), before, before
    try:
        json.loads(new_decoded)
    except json.JSONDecodeError as exc:
        print(f"    [跳过属性] 改写后不可解析: {exc.msg}")
        return match.group(0), before, before
    return f'{match.group(1)}{new_blob}{match.group(3)}', before, residual(new_decoded)


def _walk_payload(node):
    """归一化 data-app-data 里的字符串值; KaTeX 符号表键(纯 `\\cmd`)原样保留."""
    if isinstance(node, str):
        if is_pathlike(node) or re.fullmatch(r"\\[A-Za-z]+", node.strip()):
            return node
        cleaned, ok, why = safe_normalize(node)
        if not ok:
            print(f"    [拒绝改写属性字符串] {node[:40]!r} {why[:60]}")
            return node
        return cleaned
    if isinstance(node, dict):
        return {k: _walk_payload(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_walk_payload(v) for v in node]
    return node


def process_html(path: Path, apply: bool) -> tuple[int, int]:
    r"""分两层处理 HTML: 正文层归一化 + data-app-data 载荷按 JSON 语义归一化。

    必须"先藏后改"的原因(实测踩过):
      1. <script>/<style> 里打包了 KaTeX/MathJax 整库, 库源码含成千上万个
         \\rightarrow / \\hline, 对它们做字符串替换会改坏渲染器本身。
      2. data-app-data 属性存的是 HTML 转义后的 JSON。JSON 源里 `\\text{}` 是两个
         反斜杠, 正文通道按"单反斜杠"口径替换后会剩下 `\°C`、`\α`、`\RNA` 这类
         非法转义, 整份题库 JSON 直接不可解析(实测 14 个闪卡文件全部中招)。
    所以正文通道只碰真正的正文; 载荷走 _fix_app_payload 的 parse->walk->re-encode。
    """
    if recently_written(path):
        print(f"    [跳过] {path.name}: {SKIP_RECENT_MINUTES} 分钟内被写过, 疑似正在生成")
        return 0, 0
    src = path.read_text(encoding="utf-8-sig")
    stash: list[str] = []

    def hide(match: re.Match) -> str:
        stash.append(match.group(0))
        return f"\ue001H{len(stash) - 1}\ue002"

    masked = re.sub(r"<script\b[^>]*>.*?</script>", hide, src, flags=re.S | re.I)
    masked = re.sub(r"<style\b[^>]*>.*?</style>", hide, masked, flags=re.S | re.I)
    masked = APP_ATTR.sub(hide, masked)          # 属性载荷同样先藏起来

    body_before = residual(masked)
    if body_before:
        dst, ok, why = safe_normalize(masked)
        if not ok:
            print(f"    [拒绝写回] {path.name}: {why}")
            return body_before, body_before
        masked = dst
    out = re.sub(r"\ue001H(\d+)\ue002", lambda m: stash[int(m.group(1))], masked)
    for i, blob in enumerate(stash):
        if blob not in out:
            print(f"    [拒绝写回] {path.name}: 第 {i} 段被保护内容未能原样还原")
            return body_before, body_before

    # 载荷层: 逐属性按 JSON 语义归一化(内含指纹 + 往返双重闸门)
    payload_before = payload_after = 0
    rebuilt: list[str] = []
    pos = 0
    for m in APP_ATTR.finditer(out):
        new_seg, b, a = _fix_app_payload(m)
        payload_before += b
        payload_after += a
        rebuilt.append(out[pos:m.start()])
        rebuilt.append(new_seg)
        pos = m.end()
    if payload_before:
        rebuilt.append(out[pos:])
        out = "".join(rebuilt)

    visible_part = re.sub(r"<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>",
                          " ", out, flags=re.S | re.I)
    after = residual(re.sub(APP_ATTR, " ", visible_part)) + payload_after
    if apply:
        path.write_text(out, encoding="utf-8")
    return body_before + payload_before, after


def process_json(path: Path, apply: bool) -> tuple[int, int]:
    if recently_written(path):
        print(f"    [跳过] {path.name}: {SKIP_RECENT_MINUTES} 分钟内被写过, 疑似正在生成")
        return 0, 0
    src = path.read_text(encoding="utf-8-sig")
    before = residual(src)
    if not before:
        return 0, 0
    try:
        data = json.loads(src)
    except json.JSONDecodeError as exc:
        # 半写状态必须跳过, 而不是崩溃或把损坏内容写回
        print(f"    [跳过] {path.name}: JSON 不可解析({exc.msg}), 疑似正在被写入")
        return 0, 0

    def walk(node):
        if isinstance(node, str):
            if is_pathlike(node):
                return node
            cleaned, ok, why = safe_normalize(node)
            if not ok:
                print(f"    [拒绝改写] {node[:60]!r} -> {why}")
                return node
            return cleaned
        if isinstance(node, dict):
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    cleaned = walk(data)
    # 沿用原文件自身的序列化风格, 避免归一化把 \\uXXXX 全变成裸中文造成巨量无意义 diff
    dumped = dump_like(src, data, cleaned)
    after = residual(dumped)
    if apply:
        path.write_text(dumped, encoding="utf-8")
    return before, after


def samples(path: Path, n: int = 3) -> list[tuple[str, str]]:
    src = path.read_text(encoding="utf-8")
    pairs = []
    for m in re.finditer(r"\$[^$\n]{1,60}\$", src):
        frag = src[max(0, m.start() - 25):m.end() + 10]
        pairs.append((re.sub(r"\s+", " ", frag), re.sub(r"\s+", " ", normalize(frag))))
        if len(pairs) >= n:
            break
    return pairs


def main() -> int:
    ap = argparse.ArgumentParser(description="LaTeX -> Unicode 归一化工具（带内容指纹防误删保护）")
    ap.add_argument("--root", type=Path, default=Path.cwd(), help="项目根目录（默认当前目录）")
    ap.add_argument("--apply", action="store_true", help="真正写回文件(默认只 dry-run)")
    ap.add_argument("--show", type=int, default=2, help="每类文件打印几条 before/after 对照")
    ap.add_argument("--include-legacy", action="store_true",
                    help="一并处理 canonical 之外的学生可见产物(单源报告/旧报告/样板 md+html)")
    args = ap.parse_args()
    base_dir = args.root.resolve()
    root_dir = base_dir.parent

    md = sorted(base_dir.glob("[0-9][0-9]*/01_报告.md"))
    js = (sorted(base_dir.glob("[0-9][0-9]*/04_闪卡.json"))
          + sorted(base_dir.glob("[0-9][0-9]*/05_测验.json"))
          + sorted(base_dir.glob("[0-9][0-9]*/03_思维导图.json")))
    legacy_md: list[Path] = []
    legacy_html: list[Path] = []
    if args.include_legacy:
        legacy_md = (sorted(root_dir.glob("07_单源报告/*.md"))
                     + sorted(root_dir.glob("06_报告/*.md"))
                     + sorted(root_dir.glob("10_六模块样板/*.md")))
        legacy_html = (sorted(root_dir.glob("06_报告/*.html"))
                       + sorted(root_dir.glob("01_闪卡/*.html"))
                       + sorted(root_dir.glob("02_测验/*.html")))
    total_before = total_after = 0
    touched = 0
    for group, files, fn in (("报告 md", md, process_md), ("JSON 产物", js, process_json)):
        print(f"=== {group} ({len(files)} 个) ===")
        for path in files:
            b, a = fn(path, args.apply)
            if not b:
                continue
            touched += 1
            total_before += b
            total_after += a
            rel = path.relative_to(base_dir)
            print(f"  {rel}: {b} -> {a}")
            for src_frag, dst_frag in samples(path, args.show):
                print(f"      旧: {src_frag[:100]}")
                print(f"      新: {dst_frag[:100]}")
    for group, files, fn in (("legacy md", legacy_md, process_md),
                             ("legacy html", legacy_html, process_html)):
        if not files:
            continue
        print(f"=== {group} ({len(files)} 个) ===")
        for path in files:
            b, a = fn(path, args.apply)
            if not b:
                continue
            touched += 1
            total_before += b
            total_after += a
            print(f"  {path.name[:52]}: {b} -> {a}")
    mode = "已写回" if args.apply else "DRY-RUN(未写回)"
    print(f"\n[{mode}] 涉及文件 {touched}, 残留 {total_before} -> {total_after}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
