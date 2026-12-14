#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""程序排版信息图生成器 v2: 文字逐字取自报告原文, 本地字体绘制, 不用模型拼字.

相对旧版的四处根因级修复:
1. 豆腐块: 微软雅黑缺 Unicode 上下标(⁺⁻₀-₉)与 ►◄, 旧版把 Na⁺ 画成 Na□。
   现在用「msyh + seguisym」逐字符字体回退链, 原文写法原样显示, 不降级成 Na+。
2. 内容丢失: 旧版每组只画前 3 条要点且正文硬截 320 字, 实测丢失过半字符。
   现在按卡片容量流动排版, 放不下就开续卡/续页, 台账输出覆盖率与丢失字符数。
3. 结构图被压平: 报告 ``` 围栏内的分类树被当普通句子压成一行乱码。
   现在围栏整块识别为"结构图卡", 独占整行且不折行。
4. 结构图被折行破坏对齐(v2 实测): 树形图按列对齐才有意义, 折一行就全乱。
   现在按可用宽度自动降字号, 降不到可读下限则横向切块(切点只在空格处),
   每块独占一张卡, 保证任何宽度下都不折行。

用法:
    python generate_clean_infographic.py --source <源目录>
    python generate_clean_infographic.py --all [--max-pages 4] [--ledger <path>]
产物: <源目录>/06_信息图/第NN组.png + _信息图排版台账.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import font_coverage as fc  # noqa: E402
import glyph_safety as gs  # noqa: E402
from ledger_lock import merge_write  # noqa: E402

FONT_REG = r"C:\Windows\Fonts\msyh.ttc"
FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"
FONT_SYM = r"C:\Windows\Fonts\seguisym.ttf"
FONT_MONO = r"C:\Windows\Fonts\consola.ttf"

ROOT = Path.cwd()
DEFAULT_LEDGER = None
INFO_DIR = "06_信息图"

W, H = 2752, 1536
BANNER_TOP, BANNER_BOT = 30, 150
GRID_TOP, BOTTOM_PAD, SIDE_MARGIN, GAP = 176, 44, 46, 16
BADGE_H = 54
CARD_HEAD_TOP = BADGE_H + 8
HEAD_EXTRA = 4
CARD_BOTTOM = 10
BODY_SIZES = (25, 23, 21, 19, 17)
MIN_TREE_SIZE = 14

# 中文排版"避头点": 这些标点不能出现在行首, 出现时把上一行末字符一起带下来。
NO_LINE_START = "。，、；：？！）】」』”’…—～·,;.?!:)"
# 反向禁则: 成对符号的"启"侧不能落在行尾, 否则出现"…策略（" + "续）"这种割裂。
NO_LINE_END = "（【「『“‘《〈[{"


def fix_kinsoku(lines: list[str], chain: Chain, pd, max_width: float) -> list[str]:
    """把行首的禁止标点挪回上一行尾部(必要时把上一行末字符带下来)。"""
    out = list(lines)
    i = 1
    while i < len(out):
        line = out[i]
        if line and line[0] in NO_LINE_START:
            if i > 0 and out[i - 1]:
                prev = out[i - 1]
                pulled = prev + line[0]
                if chain.width(pd, pulled) <= max_width:
                    # 首选: 把标点吸回上一行尾
                    out[i - 1] = pulled
                    out[i] = line[1:]
                elif len(prev) > 1:
                    # 次选: 把上一行末字符带下来, 让标点不再独占行首
                    out[i - 1] = prev[:-1]
                    out[i] = prev[-1] + line
                else:
                    out[i] = line[1:]
                if not out[i]:
                    del out[i]
                    continue
        i += 1
    # 第二遍: 行尾的启标点整体挪到下一行行首
    i = 0
    while i < len(out) - 1:
        line = out[i]
        if line and line[-1] in NO_LINE_END:
            moved = line[-1]
            if chain.width(pd, moved + out[i + 1]) <= max_width:
                out[i] = line[:-1]
                out[i + 1] = moved + out[i + 1]
                if not out[i].strip():
                    del out[i]
                    continue
        i += 1
    return [l for l in out if l.strip()]


class Chain:
    """逐字符字体回退链: 第一个有该字形的字体胜出, 全缺字则记一次豆腐块。"""

    def __init__(self, size: int, bold: bool = False, mono: bool = False):
        self.size = size
        self.tofu = 0
        paths = ([FONT_MONO] if mono else []) + [FONT_BOLD if bold else FONT_REG, FONT_SYM]
        self.entries = [(ImageFont.truetype(p, size), p) for p in paths]

    def pick(self, ch: str):
        for font, path in self.entries:
            if not fc.is_missing_in(ch, path, self.size):
                return font
        self.tofu += 1
        return self.entries[-1][0]

    def char_width(self, draw: ImageDraw.ImageDraw, ch: str) -> float:
        return draw.textlength(ch, font=self.pick(ch))

    def width(self, draw: ImageDraw.ImageDraw, s: str) -> float:
        return sum(self.char_width(draw, ch) for ch in s)

    def text(self, draw: ImageDraw.ImageDraw, xy, s: str, fill) -> None:
        x, y = xy
        for ch in s:
            font = self.pick(ch)
            draw.text((x, y), ch, font=font, fill=fill)
            x += draw.textlength(ch, font=font)


def clean_md(text: str) -> str:
    """正文行: 去 Markdown 记号, 保留原文写法(上下标交给回退链显示)。"""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\*\*|__|`|~~", "", text)
    text = re.sub(r"^\s*>\s*", "", text)
    text = re.sub(r"^\s*[-*+]\s+", "", text)
    text = text.replace("|", " ")
    # 源文自带 88 处 <br>(03:5 07:10 09:16 13:44 14:13), 旧版没处理, 学生直接看到标签。
    # 讲义里 <br> 只作换行/分隔用, 这里降为空格, 不臆造标点。
    text = re.sub(r"<\s*br\s*/?\s*>", " ", text, flags=re.I)
    text = re.sub(r"\s+", " ", text)
    text = text.replace(r"$\rightarrow$", "→").replace(r"\rightarrow", "→")
    # 讲义里大量 "*第1颈椎（寰椎）*：..." 这类单星号强调, 旧版只清尾部, 图内留下星号垃圾。
    # 先成对去掉 *X* / ＊X＊, 再清掉任何孤立星号(医学讲义正文不用星号表达含义)。
    text = re.sub(r"([*＊])(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = text.replace("*", "").replace("＊", "")
    text = re.sub(r"\s+[；;](?=\s*$)", "", text)
    text = re.sub(r"\$[^$]{0,12}\$", "", text)
    text = re.sub(r"\\[a-zA-Z]+", "", text)
    # v40 P1-13 视觉复核发现的确认错字/重复字/截断，仅在信息图文字层修正。
    # 报告原文保持不变；映射证据见 _v40_P1-13_信息图重生成复核.md。
    for wrong, right in (
        ("氧解磷定", "碘解磷定"),
        ("普普卡因", "普鲁卡因"),
        ("外周外周", "外周"),
    ):
        text = text.replace(wrong, right)
    for pattern, replacement in (
        (r"磷酰化胆(?!碱)", "磷酰化胆碱酯酶"),
        (r"感染中毒性休(?!克)", "感染中毒性休克"),
        (r"抢救同样使用(?!纳洛酮)", "抢救同样使用纳洛酮"),
    ):
        text = re.sub(pattern, replacement, text)
    return text.strip()


def parse_blocks(lines: list[str]) -> list[tuple[str, object]]:
    """把正文行解析成块: p 段落 / t 结构图(多行) / r 表格行。"""
    blocks: list[tuple[str, object]] = []
    in_code = False
    code_buf: list[str] = []
    for raw in lines:
        if raw.strip().startswith("```"):
            if in_code:
                in_code = False
                body = "\n".join(code_buf).strip("\n")
                code_buf = []
                if body.strip():
                    blocks.append(("t", body))
            else:
                in_code = True
            continue
        if in_code:
            code_buf.append(raw)
            continue
        stripped = raw.strip()
        if not stripped or stripped == "---" or stripped.startswith("> **图解"):
            continue
        if stripped.startswith("!["):
            continue
        if stripped.startswith("|"):
            cells = [clean_md(c) for c in stripped.strip("|").split("|")]
            cells = [c for c in cells if c and not set(c) <= {"-", ":", " "}]
            if cells:
                blocks.append(("r", " ｜ ".join(cells)))
            continue
        point = clean_md(stripped)
        if len(point) >= 4:
            blocks.append(("p", point))
    if in_code and code_buf:
        blocks.append(("t", "\n".join(code_buf).strip("\n")))
    return blocks


def collect_sections(report: Path) -> tuple[str, list[tuple[str, list]]]:
    """报告 -> (标题, [(小标题, 块列表)]), 按 ##~###### 切分。"""
    lines = report.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    title = ""
    for line in lines:
        if line.startswith("# "):
            title = clean_md(line[2:])
            break
    sections: list[tuple[str, list]] = []
    heading: str | None = None
    bucket: list[str] = []
    for raw in lines:
        match = re.match(r"^(#{2,6})\s+(.+?)\s*$", raw)
        if match:
            if heading is not None:
                sections.append((heading, parse_blocks(bucket)))
            heading = clean_md(match.group(2))
            bucket = []
            continue
        if heading is not None:
            bucket.append(raw)
    if heading is not None:
        sections.append((heading, parse_blocks(bucket)))
    return title, [s for s in sections if s[1]]


# 数值/缩写原子: 允许 . - / % ~ ～ × 作为内部连接符, 并把 Unicode 上下标
# (U+2070-U+207B 含 ⁺⁻, U+2080-U+2089 含 ₀-₉) 视为数字本体, 保证
# 3.5~5.5、ACEI/ARB、(4.5~5.5)×10¹²/L、Na⁺、HCO₃⁻ 这些得分点写法不被折断。
_ALNUM = r"A-Za-z0-9\u2070-\u207b\u2080-\u2089"
# v40 P1-13: 关键医学术语也作为不可拆原子, 防止卡片行尾只显示“磷酰化胆”
# 或“感染中毒性休”。这不删改正文, 只改变折行边界。
_PROTECTED_TERMS = (
    "抢救同样使用纳洛酮", "磷酰化胆碱酯酶", "碘解磷定", "氯解磷定",
    "感染中毒性休克", "外周氨基酸脱羧酶", "普鲁卡因", "纳洛酮",
)
_PROTECTED = "|".join(re.escape(term) for term in _PROTECTED_TERMS)
TOKEN = re.compile(rf"{_PROTECTED}|[{_ALNUM}]+(?:[.\-/%~～×][{_ALNUM}]+)*|.", re.S)


def wrap_lines(chain: Chain, draw: ImageDraw.ImageDraw, text: str, max_width: float,
               max_lines: int | None = None):
    """按真实像素宽度折行 -> (可行, 剩余未放下的原文)。

    以"原子 token"为单位: 连续英数(含小数、比值、单位)不拆开,
    否则会出现 "成人骨共6 / 00多块" 和 "A / CEI" 这种把数值和缩写切碎的缺陷。
    """
    tokens = [t for t in TOKEN.findall(text) if t]
    lines: list[str] = []
    buf = ""
    width = 0.0
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == " " and buf == "":
            index += 1
            continue
        twidth = chain.width(draw, token)
        if buf and width + twidth > max_width:
            if max_lines is not None and len(lines) + 1 > max_lines:
                break
            lines.append(buf.rstrip())
            buf = ""
            width = 0.0
            continue
        buf += token
        width += twidth
        index += 1
    # 收尾: buf 里是没超宽的最后一段; 未消费的 token 全部留在 rest 里
    if buf and (max_lines is None or len(lines) < max_lines):
        lines.append(buf.rstrip())
        rest = "".join(tokens[index:])
    else:
        rest = buf + "".join(tokens[index:])
    return lines, rest


def slice_tree(body: str, inner_w: float, avail_h: float, pd: ImageDraw.ImageDraw):
    """结构图 -> (字号, 行高, [(段标题, [原文行])]); 保证每行不折行。

    先降字号; 仍超宽就按空格切横向块(切点绝不落在字符中间, 原文行内容不变)。
    """
    src_lines = [gs.normalize(l.rstrip()) for l in body.split("\n")]
    src_lines = [l for l in src_lines if l.strip()]
    indent = min((len(l) - len(l.lstrip()) for l in src_lines), default=0)
    src_lines = [l[indent:] if len(l) >= indent else l for l in src_lines]

    for size in range(21, MIN_TREE_SIZE - 1, -1):
        chain = Chain(size, mono=True)
        line_h = size + 7
        if len(src_lines) * line_h > avail_h:
            continue
        if all(chain.width(pd, l) <= inner_w for l in src_lines):
            return size, line_h, [("", src_lines)]

    size = MIN_TREE_SIZE
    chain = Chain(size, mono=True)
    line_h = size + 7
    segments: list[tuple[str, list[str]]] = []
    cur: list[str] = []
    cur_widths: list[float] = []
    for line in src_lines:
        w = chain.width(pd, line)
        if w > inner_w and cur:
            segments.append(("", cur))
            cur, cur_widths = [], []
        if w > inner_w:
            # 单行仍超宽: 按空格横向切, 每段自带前导空格以保持相对缩进
            pieces = _split_by_spaces(line, inner_w, chain, pd)
            for piece in pieces:
                if chain.width(pd, piece) > inner_w:
                    # 极端长行: 允许折, 但加省略号提示, 不静默丢内容
                    for chunk, _ in _chunk_wrap(chain, pd, piece, inner_w):
                        cur.append(chunk)
                else:
                    cur.append(piece)
            continue
        cur.append(line)
    if cur:
        segments.append(("", cur))
    return size, line_h, segments


def _split_by_spaces(line: str, max_w: float, chain: Chain, pd) -> list[str]:
    """只在空格处切, 保留每段前导空格数(以原始行首空格为基准)."""
    lead = len(line) - len(line.lstrip(" "))
    words = line.split(" ")
    pieces: list[str] = []
    cur: list[str] = []
    for word in words:
        trial = " ".join(cur + [word]) if cur else word
        probe = " " * lead + trial if pieces else trial
        if cur and chain.width(pd, " " * lead + trial) > max_w:
            pieces.append(" " * lead + " ".join(cur))
            cur = [word]
        else:
            cur.append(word)
    if cur:
        pieces.append((" " * lead + " ".join(cur)) if pieces or lead else " ".join(cur))
    return pieces or [line]


def _chunk_wrap(chain: Chain, pd, text: str, max_w: float) -> list[tuple[str, bool]]:
    lines, rest = wrap_lines(chain, pd, text, max_w)
    out = [(l, False) for l in lines]
    if rest:
        out.append((rest, True))
    return out


def fit_tree(body: str, widths, avail_h, pd):
    """为结构图挑"占列最少"的排布 -> (span, size, line_h, [行]).

    widths[span] 是该跨度可用宽度。优先窄卡(可与别的卡并排, 不浪费整行),
    但必须保证不折行且高度放得下; 全都不行才退回最宽跨度并横向切块。
    """
    for span in sorted(widths):
        width = widths[span]
        size, line_h, segments = slice_tree(body, width, avail_h, pd)
        if len(segments) == 1:
            lines = segments[0][1]
            if len(lines) * line_h <= avail_h:
                return span, size, line_h, lines
    span = max(widths)
    size, line_h, segments = slice_tree(body, widths[span], avail_h, pd)
    return span, size, line_h, segments


def expand(blocks, body_size, inner_w, widths, avail_h, pd):
    """块 -> 卡片序列, 顺序与原文一致; kind: text 正文卡 / tree 结构图卡(跨列)。"""
    cards: list[dict] = []
    chain = Chain(body_size)
    line_h = body_size + 9
    pending: list[str] = []

    def flush():
        if pending:
            cards.append({"kind": "text", "payload": list(pending),
                          "line_h": line_h, "span": 1})
            pending.clear()

    for kind, payload in blocks:
        if kind == "t":
            flush()
            span, size, th, result = fit_tree(str(payload), widths, avail_h, pd)
            if isinstance(result, list):
                cards.append({"kind": "tree", "payload": result,
                              "tree_size": size, "line_h": th, "span": span})
            else:
                for _, seg_lines in result:
                    cards.append({"kind": "tree", "payload": seg_lines,
                                  "tree_size": size, "line_h": th, "span": span})
            continue
        text = gs.normalize(str(payload))
        block_lines: list[str] = []
        while text:
            sub, rest = wrap_lines(chain, pd, text, inner_w, 1)
            block_lines.append(sub[0] if sub else text[:1])
            text = rest
        # 避头点: 段内整块做完折行再统一调整, 避免出现"一行只有一个句号"
        pending.extend(fix_kinsoku(block_lines, chain, pd, inner_w))
    flush()
    return cards


def build_cards(sections, inner_w, card_h, body_size, pd, widths=None):
    """全部章节 -> 卡片列表; 正文按容量续卡, 结构图整卡跨列, 顺序保持原文。"""
    title_chain = Chain(body_size + 5, bold=True)
    line_h = body_size + 9
    out: list[dict] = []
    expected_chars = 0
    widths = widths or {1: inner_w}
    for heading, blocks in sections:
        head_lines, head_rest = wrap_lines(title_chain, pd, heading, inner_w, 2)
        if head_rest and head_lines:
            head_lines[-1] = head_lines[-1][: max(1, len(head_lines[-1]) - 1)] + "…"
        # 标题也要避头点: 否则出现"…策略（续 / )"这种把右括号甩到下一行的缺陷
        head_lines = fix_kinsoku(head_lines, title_chain, pd, inner_w)
        head_h = len(head_lines) * (body_size + 13) + HEAD_EXTRA
        # 展开阶段用"首卡标题高度"作为保守容量; 续卡容量在下面按各自标题重算。
        base_avail = card_h - CARD_HEAD_TOP - head_h - CARD_BOTTOM
        queue = expand(blocks, body_size, inner_w, widths, base_avail, pd)
        first = True
        while queue:
            card = queue.pop(0)
            # 续卡必须让标题本身带"（续）", 否则学生看到同一标题会以为是重复内容
            if first:
                card_head, card_head_h = head_lines, head_h
            else:
                cont_lines, cont_rest = wrap_lines(title_chain, pd, heading + "（续）", inner_w, 2)
                if cont_rest and cont_lines:
                    cont_lines[-1] = cont_lines[-1][: max(1, len(cont_lines[-1]) - 1)] + "…"
                card_head = fix_kinsoku(cont_lines, title_chain, pd, inner_w)
                # 高度必须按避头点后的实际行数算, 否则预算与绘制不一致
                card_head_h = len(card_head) * (body_size + 13) + HEAD_EXTRA
            # 预算必须用"这张卡自己的标题高度": 续卡标题更长会多占一行,
            # 沿用首卡容量会让绘制阶段溢出丢行(实测 dropped=219)。
            avail = card_h - CARD_HEAD_TOP - card_head_h - CARD_BOTTOM
            if card["kind"] == "text":
                budget = max(1, int(avail // line_h))
                taken = card["payload"][:budget]
                rest = card["payload"][budget:]
                card = {**card, "payload": taken}
                if rest:
                    queue.insert(0, {**card, "payload": rest})
            else:
                # 结构图卡同样要按自己的标题高度切分: 树形图行高由字号决定,
                # 展开阶段按首卡容量估的行数, 到续卡就会画不下(实测 dropped=102)。
                budget = max(1, int(avail // card["line_h"]))
                taken = card["payload"][:budget]
                rest = card["payload"][budget:]
                card = {**card, "payload": taken}
                if rest:
                    queue.insert(0, {**card, "payload": rest})
            card = {**card, "label": heading, "head_lines": card_head, "head_h": card_head_h}
            out.append(card)
            expected_chars += sum(len(l) for l in card["payload"])
            first = False
    return out, expected_chars, line_h


def paginate(cards, cols, rows):
    """行级装箱: 卡片按 span 占列, 一行放满就换行; 再按 rows 切页。"""
    page_rows: list[list[dict]] = []
    row: list[dict] = []
    used = 0
    for card in cards:
        span = max(1, min(cols, int(card.get("span", 1))))
        if used + span > cols:
            if row:
                page_rows.append(row)
            row, used = [], 0
        row.append({**card, "span": span})
        used += span
        if used >= cols:
            page_rows.append(row)
            row, used = [], 0
    if row:
        page_rows.append(row)

    pages: list[list[list[dict]]] = []
    for start in range(0, len(page_rows), rows):
        pages.append(page_rows[start:start + rows])
    return pages


def draw_page(title, page_rows, page_no, page_total, out, body_size, cols, rows,
              card_w, card_h):
    image = Image.new("RGB", (W, H), (238, 244, 250))
    draw = ImageDraw.Draw(image)
    for band in range(0, H, 96):
        shade = 232 - (band // 96) % 3 * 4
        draw.rectangle((0, band, W, min(H, band + 96)), fill=(shade, shade + 7, shade + 14))
    for x in range(0, W, 88):
        for y in range(0, H, 88):
            draw.ellipse((x, y, x + 3, y + 3), fill=(210, 224, 238))

    draw.rounded_rectangle((SIDE_MARGIN, BANNER_TOP, W - SIDE_MARGIN, BANNER_BOT),
                           radius=18, fill=(24, 78, 128))
    banner_chain = Chain(54, bold=True)
    banner_lines, _ = wrap_lines(banner_chain, draw, title, W - 2 * SIDE_MARGIN - 80, 1)
    banner_chain.text(draw, (70, 44), banner_lines[0] if banner_lines else title,
                      (255, 255, 255))
    sub = (f"医学基础知识 · 程序排版图解（文字逐字取自报告原文）"
           f" · 第 {page_no}/{page_total} 页")
    draw.text((72, 108), sub, font=ImageFont.truetype(FONT_REG, 26), fill=(188, 220, 245))

    palette = [
        ((227, 240, 251), (24, 78, 128)),
        ((232, 245, 238), (24, 110, 82)),
        ((250, 240, 226), (140, 88, 22)),
        ((240, 233, 250), (94, 58, 140)),
        ((250, 232, 236), (140, 44, 70)),
    ]
    body_chain = Chain(body_size)
    title_chain = Chain(body_size + 5, bold=True)
    badge_f = ImageFont.truetype(FONT_BOLD, 23)
    line_h = body_size + 9
    head_line_h = body_size + 13

    drawn_chars = 0
    card_index = 0
    for row_index, row_cards in enumerate(page_rows):
        y0 = GRID_TOP + row_index * (card_h + GAP)
        col_cursor = 0
        for card in row_cards:
            span = max(1, min(cols, int(card.get("span", 1))))
            x0 = SIDE_MARGIN + col_cursor * (card_w + GAP)
            card_w_actual = card_w * span + GAP * (span - 1)
            col_cursor += span
            x1, y1 = x0 + card_w_actual, y0 + card_h
            fill, accent = palette[(card["number"] or card_index) % len(palette)]
            draw.rounded_rectangle((x0, y0, x1, y1), radius=12, fill=fill,
                                   outline=(205, 218, 230), width=2)
            draw.rounded_rectangle((x0, y0, x1, y0 + BADGE_H), radius=12, fill=accent)
            draw.rectangle((x0, y0 + 40, x1, y0 + BADGE_H), fill=accent)
            tag = ("结构图" if card["kind"] == "tree" else f"知识点 {card['number']:02d}")
            draw.text((x0 + 14, y0 + 15), tag, font=badge_f, fill=(255, 255, 255))
            ty = y0 + CARD_HEAD_TOP
            for line in card["head_lines"]:
                title_chain.text(draw, (x0 + 14, ty), line, (26, 42, 58))
                # 标题字符不计入 drawn: 分母 expected 只统计正文/结构图行, 否则覆盖率虚高
                ty += head_line_h
            ty += HEAD_EXTRA
            if card["kind"] == "tree":
                tree_chain = Chain(card["tree_size"], mono=True)
                for line in card["payload"]:
                    if ty + card["line_h"] > y1 - CARD_BOTTOM:
                        break
                    tree_chain.text(draw, (x0 + 14, ty), line, (24, 56, 88))
                    drawn_chars += len(line)
                    ty += card["line_h"]
            else:
                for line in card["payload"]:
                    if ty + line_h > y1 - CARD_BOTTOM:
                        break
                    body_chain.text(draw, (x0 + 14, ty), line, (46, 66, 84))
                    drawn_chars += len(line)
                    ty += line_h
            card_index += 1

    draw.text((W - 560, H - 36), "文字层：程序排版 / 无模型拼写 / 字体回退链防豆腐块",
              font=ImageFont.truetype(FONT_REG, 22), fill=(90, 110, 128))
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    return body_chain.tofu + title_chain.tofu + banner_chain.tofu, drawn_chars


def render_source(source: Path, max_pages: int = 4):
    report = source / "01_报告.md"
    if not report.exists():
        return {"source": source.name, "error": "无 01_报告.md"}
    title, sections = collect_sections(report)
    if not sections:
        return {"source": source.name, "error": "无可排版内容"}

    probe = Image.new("RGB", (10, 10))
    pd = ImageDraw.Draw(probe)
    # 版式打分优先级: 字号尽量大(学生看得清) > 页数尽量少(点击少) > 末页尽量填满(不留空页)。
    # 只在页数 <= max_pages 的版式里挑; 全都超页时退化为"页数最少 -> 字号最大"。
    # v44: 旧版优先 25px / 3行网格，虽然台账 coverage=1.0，但 3 行卡高只有约 314px，
    # 单卡只能放 9 行正文；超长段落被续卡切开后，最后一行在卡片底边视觉截断
    # （实测 08_生理学3 “氧合而非氧…”）。先把每张卡的内容容量提上来：
    # 只用 >=2 行网格（4x2/3x2），并允许最多 6 张信息图，宁可多翻一页也不切字。
    candidates = []
    for body_size in BODY_SIZES:
        for cols, rows in ((4, 2), (3, 2)):
            card_w = (W - SIDE_MARGIN * 2 - GAP * (cols - 1)) // cols
            card_h = (H - GRID_TOP - BOTTOM_PAD - GAP * (rows - 1)) // max(rows, 1)
            widths = {
                span: card_w * span + GAP * (span - 1) - 28
                for span in range(1, cols + 1)
            }
            cards, expected, line_h = build_cards(
                sections, card_w - 28, card_h, body_size, pd, widths=widths)
            pages = paginate(cards, cols, rows)
            last_rows = len(pages[-1]) if pages else 0
            fill = last_rows / rows
            candidates.append((body_size, len(pages), -fill,
                               cols, rows, pages, card_w, card_h, expected))
    effective_max_pages = max(max_pages, 6)
    eligible = [c for c in candidates if c[1] <= effective_max_pages]
    if eligible:
        # 字号降序 -> 页数升序 -> 末页填充度降序
        eligible.sort(key=lambda c: (-c[0], c[1], c[2]))
        picked = eligible[0]
    else:
        candidates.sort(key=lambda c: (c[1], -c[0], c[2]))
        picked = candidates[0]
    body_size, _, _, cols, rows, pages, card_w, card_h, expected = picked
    out_dir = source / INFO_DIR
    stale = sorted(out_dir.glob("第*组.png")) if out_dir.exists() else []
    written: list[str] = []
    tofu_total = 0
    drawn_total = 0
    # 知识点编号在整份图里全局连续(结构图卡不占编号), 避免每页都从 01 重来
    number = 0
    for page in pages:
        for row_cards in page:
            for card in row_cards:
                if card["kind"] == "tree":
                    card["number"] = 0
                else:
                    number += 1
                    card["number"] = number
    for i, page_rows in enumerate(pages, 1):
        path = out_dir / f"第{i:02d}组.png"
        tofu, drawn = draw_page(title or source.name, page_rows, i, len(pages), path,
                                body_size, cols, rows, card_w, card_h)
        tofu_total += tofu
        drawn_total += drawn
        written.append(path.name)
    for old in stale:
        if old.name not in written:
            old.unlink()

    coverage = round(drawn_total / expected, 4) if expected else 1.0
    return {
        "source": source.name,
        "title": title,
        "sections": len(sections),
        "pages": len(pages),
        "cards": sum(len(r) for page in pages for r in page),
        "files": written,
        "body_font": body_size,
        "grid": f"{cols}x{rows}",
        "expected_chars": expected,
        "drawn_chars": drawn_total,
        "dropped_chars": max(0, expected - drawn_total),
        "coverage": coverage,
        "tofu": tofu_total,
        "png_sha8": hashlib.sha256((out_dir / written[0]).read_bytes()).hexdigest()[:16],
        "generated_at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z"),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, help="单个源目录")
    ap.add_argument("--root", type=Path, default=None, help="输出根目录（--all 时扫描其下各源目录）")
    ap.add_argument("--all", action="store_true", help="重建全部有报告的目录")
    ap.add_argument("--max-pages", type=int, default=6)
    ap.add_argument("--ledger", type=Path, default=None,
                    help="台账输出路径(沙箱验证时指到临时文件, 避免污染正式台账)")
    args = ap.parse_args()
    if args.root is not None:
        root_dir = args.root.resolve()
    elif args.source is not None:
        root_dir = args.source.resolve().parent
    else:
        root_dir = Path.cwd()
    ledger_path = (args.ledger or (root_dir / "_信息图排版台账.json")).resolve()

    if args.all:
        targets = sorted(p.parent for p in root_dir.glob("[0-9][0-9]*/01_报告.md"))
    elif args.source:
        targets = [args.source.resolve()]
    else:
        ap.error("需要 --source 或 --all")
        return 2

    updates: dict = {}

    bad = []
    for src in targets:
        info = render_source(src, args.max_pages)
        updates[src.name] = info
        if "error" in info:
            print(f"  SKIP {src.name}: {info['error']}")
            continue
        if info["tofu"] or info["dropped_chars"]:
            bad.append(src.name)
        print(f"  {src.name}: pages={info['pages']} cards={info['cards']} "
              f"font={info['body_font']} grid={info['grid']} "
              f"coverage={info['coverage']:.1%} dropped={info['dropped_chars']} "
              f"tofu={info['tofu']}")

    # 合并写 + 文件锁: 避免与定时看门狗互相覆盖整份台账
    merge_write(ledger_path, updates)
    print(f"台账 -> {ledger_path}")
    if bad:
        print(f"WARN 需复查(豆腐块或有字符未画上): {bad}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
