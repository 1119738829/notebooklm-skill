#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified single/multi-account 6-module NotebookLM generator with resume, failover, coverage ledger, and LaTeX guard."""

from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _runtime as rt

rt.configure_stdio()
rt.reexec_with_notebooklm_if_needed(__file__, sys.argv[1:])

try:
    import latex_guard
except Exception as _exc:
    latex_guard = None
    print(f"WARN latex_guard unavailable: {_exc}", flush=True)

try:
    import deep_research
except Exception as _exc:
    deep_research = None
    print(f"WARN deep_research module unavailable: {_exc}", flush=True)

from notebooklm import NotebookLMClient
from notebooklm.types import (
    InfographicDetail,
    InfographicOrientation,
    InfographicStyle,
    MindMapKind,
    QuizDifficulty,
    QuizQuantity,
    ReportFormat,
    SlideDeckFormat,
    SlideDeckLength,
)

DOMAIN_CONFIG = {
    "medical": {
        "role": "医学基础知识与临床备考资料",
        "facet5": "临床意义与应用场景（体表标志、操作规范、应用要点与注意事项）",
        "theme": "蓝色医学教学主题",
        "terms": "保留所有医学术语与标准缩写原文",
    },
    "civil": {
        "role": "考公考编备考资料（先说人话点破本质，再给标准表述，按“是什么→为什么→怎么用”逐项拆解；解题按“考点定位→破题切入点→逐项分析”）",
        "facet5": "高频考法与答题场景（题型识别、破题切入点、标准答题模板与注意事项）",
        "theme": "深蓝政务与结构化教学主题",
        "terms": "保留所有法条/公文/行测术语与规范表述",
    },
    "general": {
        "role": "系统化专业学习与深度备考资料",
        "facet5": "实战意义与应用场景（核心用途、操作步骤、适用边界与注意事项）",
        "theme": "专业蓝色教学主题",
        "terms": "保留所有专业术语与英文缩写原文",
    },
}

META_HEADING_PARTS = (
    "本章覆盖清单",
    "本章要点回顾",
    "全文知识点索引清单",
    "知识点索引清单",
    "覆盖总账",
    "覆盖统计",
)
INDEX_SECTION_RE = re.compile(r"(索引|覆盖总账|知识点清单|全量清单)")
SEVEN_FACET_RE = re.compile(
    r"^\s*[1-7][\.、]\s*(定义与概念|分类与分型|结构与机制|数值与计量单位|"
    r"临床意义与应用场景|应用与实战场景|易错点与鉴别要点|记忆口诀与技巧)"
)
MAX_COVERAGE_ITEMS = 2000
MAX_COVERAGE_CHARS = 120_000

SIX_PROFILE_PATH = Path(__file__).resolve().parent.parent / "references" / "six-module-max-profile.json"

DEFAULT_SIX_PROFILE: dict[str, Any] = {
    "version": "builtin",
    "language": "zh_Hans",
    "source_scope": "per_source",
    "report": {"format": "custom", "language": "zh_Hans"},
    "slides": {"format": "detailed_deck", "length": "default", "language": "zh_Hans"},
    "mindmap": {"kind": "interactive", "language": "zh_Hans"},
    "flashcards": {"quantity": "more", "difficulty": "hard", "include_images": True},
    "quiz": {
        "quantity": "more",
        "difficulty": "hard",
        "include_images": True,
        "question_types": ["single_choice", "multiple_choice", "fill_blank", "short_answer"],
    },
    "infographic": {
        "detail": "detailed",
        "orientation": "landscape",
        "style": "scientific",
        "language": "zh_Hans",
    },
    "coverage": {"max_items": MAX_COVERAGE_ITEMS, "max_chars": MAX_COVERAGE_CHARS, "on_overflow": "error_and_split"},
}

REPORT_FORMATS = {
    "custom": ReportFormat.CUSTOM,
    "briefing_doc": ReportFormat.BRIEFING_DOC,
    "study_guide": ReportFormat.STUDY_GUIDE,
}
SLIDE_FORMATS = {
    "detailed_deck": SlideDeckFormat.DETAILED_DECK,
    "presenter_slides": SlideDeckFormat.PRESENTER_SLIDES,
}
SLIDE_LENGTHS = {"default": SlideDeckLength.DEFAULT, "short": SlideDeckLength.SHORT}
MINDMAP_KINDS = {"interactive": MindMapKind.INTERACTIVE, "note_backed": MindMapKind.NOTE_BACKED}
QUIZ_QUANTITIES = {"fewer": QuizQuantity.FEWER, "standard": QuizQuantity.STANDARD, "more": QuizQuantity.MORE}
QUIZ_DIFFICULTIES = {"easy": QuizDifficulty.EASY, "medium": QuizDifficulty.MEDIUM, "hard": QuizDifficulty.HARD}
INFOGRAPHIC_DETAILS = {
    "concise": InfographicDetail.CONCISE,
    "standard": InfographicDetail.STANDARD,
    "detailed": InfographicDetail.DETAILED,
}
INFOGRAPHIC_ORIENTATIONS = {
    "landscape": InfographicOrientation.LANDSCAPE,
    "portrait": InfographicOrientation.PORTRAIT,
    "square": InfographicOrientation.SQUARE,
}
INFOGRAPHIC_STYLES = {
    "auto_select": InfographicStyle.AUTO_SELECT,
    "sketch_note": InfographicStyle.SKETCH_NOTE,
    "professional": InfographicStyle.PROFESSIONAL,
    "bento_grid": InfographicStyle.BENTO_GRID,
    "editorial": InfographicStyle.EDITORIAL,
    "instructional": InfographicStyle.INSTRUCTIONAL,
    "bricks": InfographicStyle.BRICKS,
    "clay": InfographicStyle.CLAY,
    "anime": InfographicStyle.ANIME,
    "kawaii": InfographicStyle.KAWAII,
    "scientific": InfographicStyle.SCIENTIFIC,
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_six_profile(path: Path | None) -> dict[str, Any]:
    """Load the max-tier Studio profile; every generation call gets explicit values."""
    profile_path = path or SIX_PROFILE_PATH
    if not profile_path.exists():
        print(f"WARN six-module profile missing: {profile_path}; using builtin max profile", flush=True)
        return DEFAULT_SIX_PROFILE
    data = json.loads(profile_path.read_text(encoding="utf-8"))
    return _deep_merge(DEFAULT_SIX_PROFILE, data)


def _enum(mapping: dict[str, Any], value: str, label: str):
    if value not in mapping:
        raise SystemExit(f"Invalid six-module {label}: {value!r}; allowed={sorted(mapping)}")
    return mapping[value]


def print_six_profile(profile: dict[str, Any]) -> None:
    print(
        "[six-module] "
        f"profile={profile.get('version')} scope={profile.get('source_scope')} "
        f"report={profile['report']['format']} slides={profile['slides']['format']}/{profile['slides']['length']} "
        f"mindmap={profile['mindmap']['kind']} flashcards={profile['flashcards']['quantity']}/{profile['flashcards']['difficulty']} "
        f"quiz={profile['quiz']['quantity']}/{profile['quiz']['difficulty']}/{'+'.join(profile['quiz']['question_types'])} "
        f"infographic={profile['infographic']['detail']}/{profile['infographic']['orientation']}/{profile['infographic']['style']} "
        f"language={profile.get('language')}",
        flush=True,
    )


def build_report_prompt(domain: str) -> str:
    cfg = DOMAIN_CONFIG[domain]
    return (
        f"你是零遗漏知识工程师。请基于【本来源的全部内容】生成一份极其详尽、知识点全覆盖的学习概览报告。"
        f"这是{cfg['role']}，要求地毯式扫盲，绝不允许抽样、省略、合并简化或以“代表性内容”代替。\n\n"
        "【防漏执行协议（最高优先级，必须执行）】\n"
        "A. 写前盘点：先按来源文件→章→节→小节→表格/图注建立《覆盖总账》，每个微知识点从 KP-0001 起编号，记录来源定位（文件名+页码/章节；无页码则写章节）与七维标签。\n"
        "B. 写中销账：按原书顺序写作；每写完一章，回查该章覆盖清单，发现缺项先补写，再进入下一章。长内容只能拆成更多小节或表格，不能删项。\n"
        "C. 严禁使用“等、略、其余同前、代表性内容、篇幅所限”跳过任何内容；跨页/分步表格必须先合并，再逐项展开。\n"
        "D. 同一知识点跨页时合并为一条，但必须保留全部数字、例外、条件、单位与图注要点。\n\n"
        "【覆盖范围要求】\n"
        "1. 逐章、逐节、逐小节、逐知识点覆盖来源中的全部内容，包括所有定义、分类、分型、数值、百分比、参考范围、计量单位、结构/机制、因果链条、操作步骤、适应/适用条件与注意事项。\n"
        "2. 来源中的每一个表格、每一个列表、每一组对比、每一条口诀、每一个重点/考点/易错点标记、每一处配图/示意图要点都必须完整保留并充分展开。\n"
        "3. 对跨页或分步拆分的表格必须整合为完整对比表后再逐项解读。\n\n"
        "【每个知识点的展开结构（七维全覆盖）】\n"
        "1. 定义与概念（精确表述，保留专业术语与英文缩写原文）\n"
        "2. 分类与分型（全部子类型、分级及判别标准，多型必配对比表）\n"
        "3. 结构与机制（组成结构、作用/生理/逻辑机制、因果推演链条）\n"
        "4. 数值与计量单位（列出全部数字、阈值、比例、时间、剂量及单位，禁止模糊概括）\n"
        f"5. {cfg['facet5']}\n"
        "6. 易错点与鉴别要点（常见混淆点、命题陷阱、相似概念横向对比）\n"
        "7. 记忆口诀与技巧（完整保留来源口诀，必要时附拆解与字符结构图/表格）\n\n"
        "【组织形式】\n"
        "- 严格按来源原有章节顺序组织，使用三级及以上 Markdown 标题（## / ### / ####），标题用中文主干+专业术语，不用裸数字。\n"
        "- 并列知识点必须使用同一级列表标记（统一用 1. 或统一用 -），严禁用逐层缩进制造“伪层级”；只有真正的子项才缩进两个空格。\n"
        "- 每个大章节开头写“本章覆盖清单”，结尾写“本章要点回顾”。\n"
        "- 报告末尾必须输出可直接机器核对的《全文知识点索引清单》Markdown 表格，列为：KP-ID、来源定位、章节路径、知识点/微考点、七维标签。每个微考点独立一行，不得合并行。\n"
        "- 表格之后输出“覆盖统计”，逐项写明：来源文件数、章节数、知识点数、表格数、图注数、未覆盖项（必须为 0）。无法确认来源定位时写“来源待核”，但不得删除该行。\n\n"
        "【字数与语言要求】\n"
        f"- 极长篇展开，禁止压缩简略；全文使用简体中文，{cfg['terms']}，禁用 LaTeX 源码语法（直接输出可读 Unicode 符号如 α、β、→、×、⁺、⁻、≥、≤）。"
    )


def _is_meta_heading(title: str) -> bool:
    compact = re.sub(r"[\s　:：|]+", "", title)
    return any(part in compact for part in META_HEADING_PARTS)


def _dedupe_texts(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = re.sub(r"[\s　|*_`#>：:；;，,。.、\-]+", "", item).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item.strip())
    return out


def build_coverage_checklist(items: list[Any]) -> str:
    lines: list[str] = []
    total_chars = 0
    for idx, item in enumerate(items[:MAX_COVERAGE_ITEMS], start=1):
        if isinstance(item, dict):
            text = str(item.get("path") or item.get("text") or "").strip()
        else:
            text = str(item).strip()
        if not text:
            continue
        line = f"- [C{idx:04d}] {text}"
        total_chars += len(line) + 1
        if total_chars > MAX_COVERAGE_CHARS:
            raise RuntimeError(
                f"覆盖清单超过 {MAX_COVERAGE_CHARS} 字符，拒绝静默截断；请按主题拆分来源后重跑。"
            )
        lines.append(line)
    if not lines:
        return "- [C0001] 覆盖本来源全部章节、表格、图注与微考点"
    if len(items) > MAX_COVERAGE_ITEMS:
        raise RuntimeError(
            f"覆盖清单超过 {MAX_COVERAGE_ITEMS} 条，拒绝静默截断；请按主题拆分来源后重跑。"
        )
    return "\n".join(lines)


COVERAGE_CONTRACT = (
    "【硬性覆盖合同】下面是全集清单，不是候选集。每个条目至少出现在一个页面/导图节点/闪卡/题目中；"
    "不得只做前几章，不得用“略、其他、同类、代表性内容”代替清单项。若内容长度受限，"
    "只能拆成更多页、更多节点、更多卡片或更多题目，绝不能删除清单项。完成后逐一级章自检，缺项必须补足再交付。\n"
)


def build_module_prompts(
    chapters: list[str],
    domain: str,
    coverage_items: list[Any] | None = None,
) -> dict[str, str]:
    cfg = DOMAIN_CONFIG[domain]
    checklist = build_coverage_checklist(coverage_items or chapters)
    return {
        "slides": (
            "按最高标准生成【详细版（DETAILED_DECK）】教学演示文稿（语言=中文简体，篇幅=完整详尽）。"
            f"{COVERAGE_CONTRACT}"
            "必须逐项覆盖以下完整章节与知识点清单，严禁抽样、合并省略或只做代表性页：\n"
            f"{checklist}\n\n"
            "【分页与覆盖铁律】每个知识点独立成页；内容丰满或含多组对比的知识点拆分为连续多页（概念分类→结构机制→数值与易错）。"
            "每页标题采用“中文核心标题（专业术语/英文缩写）”，必须保留定义、分类对比、机制流程图、全部数值单位、应用与易错陷阱。"
            "最后一页必须追加《覆盖核对表》，按一级章列出二级章名称及对应页码；若页数不足，只能增加页数，不能删章。"
            "所有标注使用清晰简体中文，图文无重叠无截断，保证每页可独立作为报告图解（07_图解）。"
        ),
        "mindmap": (
            "按最高标准生成全覆盖深度思维导图（语言=中文简体）。"
            f"{COVERAGE_CONTRACT}"
            "必须逐项覆盖以下完整章节与知识点清单，严禁抽样合并：\n"
            f"{checklist}\n\n"
            "严格按“总主题→一级章→二级节→三级小节→四级知识点→五级七维细项子节点（定义/分类/结构机制/关键数值/应用与标志/易错鉴别/口诀与图解）”建立父子层级树。"
            "节点采用“中文核心术语（英文缩写）｜关键结论/数值”，禁用 LaTeX 源码与裸数字标题。"
            "每个清单项至少落到一个末级节点；禁止出现“略/其他/同前”占位节点。"
        ),
        "flashcards": (
            "按最高标准生成高难度全覆盖抽认卡：卡片数量=更多（MORE），难度等级=困难（HARD），包含图片=开启（默认），语言=中文（简体）。"
            f"{COVERAGE_CONTRACT}"
            "必须逐项覆盖以下完整章节与知识点清单，严禁抽样或漏章：\n"
            f"{checklist}\n\n"
            "每个知识点至少 1 张卡；数值阈值、分类分型、对比鉴别、易错陷阱至少各 1 张。若卡片数量将到上限，"
            "先保证每个章节/知识点都有卡，再回头加密重点，禁止只做前几章。"
            "同一个知识点按定义、分类、机制、数值单位、识图/应用、易错对比、口诀拆成多张精准卡片。"
            "卡片正面提问明确唯一；背面给出完整不截断的简体中文答案（【直接答案】+【关键数值/依据】+【易错辨析/口诀提示】）。"
            "禁用英文回答、禁用 LaTeX 源码。"
        ),
        "quiz": (
            "按最高标准生成高难度全题型测验：问题数量=更多（MORE），难度等级=困难（HARD），包含图片=开启（默认），"
            "问题类型=单选题+多选题+填空题+简答题全部包含，语言=中文（简体）。"
            f"{COVERAGE_CONTRACT}"
            "必须逐项覆盖以下完整章节与知识点清单，严禁抽样或漏章：\n"
            f"{checklist}\n\n"
            "每个知识点至少有 1 道题；每个一级章至少有 1 题；每个关键数值/分型/对比/易错点至少有 1 题；最后必须有一道跨章综合题。"
            "若题量将到上限，先保证章节覆盖，再回头加密难点，禁止只做前几章。"
            "每道题必须给出唯一准确的【最终参考答案】与详尽的【简体中文逐项解析】（说明为何选对，并逐条拆解每个干扰项为何错），"
            "保留 A–J 完整选项字母，多选题明确标注，答案与解析前后一致，禁用英文解析与 LaTeX 源码。"
        ),
        "infographic": (
            f"按最高标准生成自定义信息图：语言=中文（简体），屏幕方向=横向，视觉风格=科学（SCIENTIFIC），详细程度=详细（BETA），{cfg['theme']}。"
            "信息图定位为章节导航图，不承担全部微考点的逐条罗列；但必须覆盖全部一级/二级章，并在每章旁标注知识点数量。"
            "禁止声称信息图已列全所有微考点；完整清单以 01_报告 的《全文知识点索引清单》为准。\n"
            f"章节覆盖清单：\n{checklist}"
        ),
    }


def safe_folder_name(title: str, idx: int) -> str:
    m = re.search(r"理论攻坚-([^+]+)", title)
    subject = m.group(1) if m else title.replace("+", " ").strip()[:24]
    subject = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", subject).strip(" ._") or f"source_{idx:02d}"
    return f"{idx:02d}_{subject}"


def extract_chapters(report_path: Path) -> list[str]:
    text = report_path.read_text(encoding="utf-8", errors="replace")
    chapters: list[str] = []
    for line in text.splitlines():
        m = re.match(r"^(#{2,4})\s+(.+)$", line.strip())
        if not m:
            continue
        title = m.group(2).strip()
        if _is_meta_heading(title):
            continue
        if SEVEN_FACET_RE.match(title) or INDEX_SECTION_RE.search(title):
            continue
        chapters.append(title)
    return _dedupe_texts(chapters)


def extract_coverage_items(report_path: Path) -> list[dict[str, Any]]:
    """Extract headings + machine-readable index rows without silent truncation."""
    text = report_path.read_text(encoding="utf-8", errors="replace")
    heading_items: list[dict[str, Any]] = []
    index_items: list[dict[str, Any]] = []
    stack: dict[int, str] = {}
    in_index = False
    index_level = 0
    index_lines: list[str] = []

    for raw in text.splitlines():
        line = raw.rstrip()
        m = re.match(r"^(#{1,6})\s+(.+?)\s*$", line.strip())
        if m:
            level = len(m.group(1))
            title = m.group(2).strip()
            if in_index and level <= index_level:
                in_index = False
            if INDEX_SECTION_RE.search(title):
                in_index = True
                index_level = level
                continue
            if _is_meta_heading(title):
                continue
            if SEVEN_FACET_RE.match(title) or INDEX_SECTION_RE.search(title):
                continue
            stack[level] = title
            for deeper in [k for k in stack if k > level]:
                stack.pop(deeper, None)
            if level >= 2:
                path = " > ".join(stack[k] for k in sorted(stack) if stack.get(k))
                heading_items.append({
                    "text": title,
                    "path": path,
                    "core": title,
                    "level": level,
                    "source": "heading",
                })
            continue
        if in_index:
            index_lines.append(line)

    for raw in index_lines:
        line = raw.strip()
        if not line or re.match(r"^\|?\s*:?-{3,}", line):
            continue
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            cells = [cell for cell in cells if cell]
            if len(cells) < 2:
                continue
            if any(h in cells[0] for h in ("KP-ID", "编号", "ID")):
                continue
            text_value = " | ".join(cells)
            core = cells[3] if len(cells) >= 4 else max(cells, key=len)
        else:
            bm = re.match(r"^(?:[-*+]|\d+[.)])\s+(.+)$", line)
            if not bm:
                continue
            text_value = bm.group(1).strip()
            core = text_value
        if _is_meta_heading(text_value):
            continue
        index_items.append({
            "text": text_value,
            "path": text_value,
            "core": core,
            "level": 0,
            "source": "index",
        })

    if index_items:
        index_cores = {
            re.sub(r"[\s　|*_`#>：:；;，,。.、\-]+", "", str(item.get("core") or "")).lower()
            for item in index_items
        }
        items = [
            item for item in heading_items
            if re.sub(r"[\s　|*_`#>：:；;，,。.、\-]+", "", str(item.get("core") or "")).lower()
            not in index_cores
        ] + index_items
    else:
        items = heading_items

    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        key = re.sub(r"[\s　|*_`#>：:；;，,。.、\-]+", "", item["path"]).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    if len(deduped) > MAX_COVERAGE_ITEMS:
        raise RuntimeError(
            f"{report_path} 提取到 {len(deduped)} 个知识点，超过 {MAX_COVERAGE_ITEMS} 条；"
            "请按主题拆分来源后重跑，禁止截断。"
        )
    return deduped


def write_coverage_ledger(
    folder: Path,
    *,
    source_id: str,
    title: str,
    headings: list[str],
    coverage_items: list[dict[str, Any]],
) -> None:
    ledger = {
        "source_id": source_id,
        "title": title,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "report": "01_报告.md",
        "headings": headings,
        "coverage_items": [
            {"id": f"C{idx:04d}", **item}
            for idx, item in enumerate(coverage_items, start=1)
        ],
        "counts": {
            "headings": len(headings),
            "coverage_items": len(coverage_items),
            "index_rows": sum(1 for item in coverage_items if item.get("source") == "index"),
        },
    }
    (folder / "_coverage_ledger.json").write_text(
        json.dumps(ledger, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_state(path: Path) -> dict[str, Any]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    state["_meta"] = {
        "updated_at": datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z"),
        "profile": os.environ.get("NOTEBOOKLM_PROFILE") or "default",
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def task_id_of(status: Any) -> str | None:
    val = getattr(status, "task_id", None)
    if val is None and isinstance(status, dict):
        val = status.get("task_id")
    return val


def is_rate_limit(message: str) -> bool:
    low = message.lower()
    return any(tok in low for tok in ("rate_limit", "rate limit", "resource_exhausted", "429", "quota", "too many requests"))


async def wait_gen(c: NotebookLMClient, nb: str, status: Any, label: str, timeout: int) -> str | None:
    tid = task_id_of(status)
    print(f"    [{label}] task={tid}", flush=True)
    if not tid:
        return None
    deadline = time.time() + timeout
    while True:
        rem = deadline - time.time()
        if rem <= 0:
            print(f"    [{label}] timeout after {timeout}s; try download anyway", flush=True)
            return tid
        chunk = min(120, int(rem))
        try:
            await c.artifacts.wait_for_completion(nb, tid, timeout=chunk)
            return tid
        except Exception as exc:
            msg = str(exc).lower()
            if "timed out" not in msg and "in_progress" not in msg:
                raise
            print(f"    [{label}] still running; wait {chunk}s more", flush=True)


def run_local_infographic(folder: Path, max_pages: int = 6) -> None:
    script = rt.SCRIPTS_DIR / "generate_clean_infographic.py"
    if not script.exists():
        print("  infographics: generate_clean_infographic.py missing; skipped", flush=True)
        return
    proc = subprocess.run(
        [rt.find_py314(), str(script), "--source", str(folder), "--max-pages", str(max_pages)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode == 0:
        print(f"  infographics(local): OK {proc.stdout.strip()}", flush=True)
    else:
        print(f"  infographics(local): WARN rc={proc.returncode} {proc.stderr.strip()[:200]}", flush=True)


async def process_source(
    c: NotebookLMClient,
    nb: str,
    src: dict[str, Any],
    args: argparse.Namespace,
    state: dict[str, Any],
    state_path: Path,
    report_prompt: str,
) -> None:
    sid = src["id"]
    idx = int(src["index"])
    title = src["title"]
    folder_name = src.get("folder") or safe_folder_name(title, idx)
    folder = args.out / folder_name
    folder.mkdir(parents=True, exist_ok=True)
    item = state.setdefault(sid, {"index": idx, "title": title, "folder": folder_name, "modules": {}})
    state_lock = asyncio.Lock()

    async def save_state_locked() -> None:
        async with state_lock:
            save_state(state_path, state)

    async def step(key: str, generate_fn, download_fn, filename: str, timeout: int = 420) -> dict[str, Any]:
        mod = item["modules"].get(key)
        if mod and mod.get("done"):
            print(f"  {key}: SKIP", flush=True)
            return mod
        if mod and mod.get("pending_download") and mod.get("artifact_id"):
            print(f"  {key}: pending_download -> {mod['artifact_id']}", flush=True)
            pending_path = folder / filename
            try:
                await asyncio.wait_for(download_fn(str(pending_path), mod["artifact_id"]), timeout=180)
                if latex_guard is not None:
                    latex_guard.normalize_file(str(pending_path))
                new_mod = {"done": True, "file": filename, "artifact_id": mod["artifact_id"]}
                item["modules"][key] = new_mod
                await save_state_locked()
                print(f"  {key}: OK -> {filename} (pending download)", flush=True)
                return new_mod
            except Exception as exc:
                print(f"  {key}: pending download retry failed: {str(exc)[:180]}", flush=True)

        print(f"  {key}: generating", flush=True)
        status = await generate_fn()
        tid = task_id_of(status)
        if args.later:
            item["modules"][key] = {
                "pending_download": True,
                "artifact_id": tid,
                "submitted_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
            }
            await save_state_locked()
            print(f"  {key}: SUBMITTED (--later) artifact={tid}", flush=True)
            return item["modules"][key]

        tid = await wait_gen(c, nb, status, key, timeout)
        out_path = folder / filename
        try:
            await asyncio.wait_for(download_fn(str(out_path), tid), timeout=180)
        except Exception as exc:
            item["modules"][key] = {
                "pending_download": True,
                "artifact_id": tid,
                "last_retry": time.strftime("%Y-%m-%d %H:%M:%S %z"),
                "error": str(exc)[:400],
            }
            await save_state_locked()
            raise RuntimeError(f"{key} download failed; pending_download retained ({tid}): {str(exc)[:240]}") from exc

        if latex_guard is not None:
            try:
                if latex_guard.normalize_file(str(out_path)):
                    print(f"  {key}: LaTeX normalized", flush=True)
            except Exception as exc:
                print(f"  {key}: normalize skipped ({type(exc).__name__})", flush=True)
        new_mod = {"done": True, "file": filename, "artifact_id": tid}
        item["modules"][key] = new_mod
        await save_state_locked()
        print(f"  {key}: OK -> {filename}", flush=True)
        return new_mod

    report_mod = await step(
        "report",
        lambda: c.artifacts.generate_report(
            nb,
            report_format=_enum(REPORT_FORMATS, args.six_profile["report"]["format"], "report.format"),
            source_ids=[sid],
            language=args.six_profile["report"].get("language") or args.six_profile["language"],
            custom_prompt=report_prompt,
            later=bool(args.later),
        ),
        lambda p, tid: c.artifacts.download_report(nb, p, artifact_id=tid),
        "01_报告.md",
        timeout=720,
    )

    if args.later:
        return

    report_path = folder / report_mod["file"]
    chapters = extract_chapters(report_path)
    coverage_items = extract_coverage_items(report_path)
    item["chapters"] = chapters
    item["coverage_count"] = len(coverage_items)
    await save_state_locked()
    write_coverage_ledger(
        folder,
        source_id=sid,
        title=title,
        headings=chapters,
        coverage_items=coverage_items,
    )
    print(f"  coverage: headings={len(chapters)} items={len(coverage_items)} -> _coverage_ledger.json", flush=True)
    prompts = build_module_prompts(chapters, args.domain, coverage_items=coverage_items)

    async def run_slides() -> None:
        if args.skip_slides:
            item["modules"].setdefault("slides", {})["error"] = "skipped by --skip-slides"
            await save_state_locked()
            print("  slides: SKIP (--skip-slides)", flush=True)
            return
        try:
            await step(
                "slides",
                lambda: c.artifacts.generate_slide_deck(
                    nb,
                    source_ids=[sid],
                    language=args.six_profile["slides"].get("language") or args.six_profile["language"],
                    instructions=prompts["slides"],
                    slide_format=_enum(SLIDE_FORMATS, args.six_profile["slides"]["format"], "slides.format"),
                    slide_length=_enum(SLIDE_LENGTHS, args.six_profile["slides"]["length"], "slides.length"),
                ),
                lambda p, tid: c.artifacts.download_slide_deck(nb, p, artifact_id=tid, output_format="pdf"),
                "02_演示文稿.pdf",
                timeout=900,
            )
        except Exception as exc:
            item["modules"].setdefault("slides", {})["error"] = str(exc)[:400]
            await save_state_locked()
            print(f"  slides: NONFATAL {str(exc)[:180]}", flush=True)

    async def run_mindmap() -> None:
        mind_mod = item["modules"].get("mindmap")
        if mind_mod and mind_mod.get("done"):
            print("  mindmap: SKIP", flush=True)
            return
        print("  mindmap: generating (INTERACTIVE)", flush=True)
        mm = await c.mind_maps.generate(
            nb,
            source_ids=[sid],
            kind=_enum(MINDMAP_KINDS, args.six_profile["mindmap"]["kind"], "mindmap.kind"),
            language=args.six_profile["mindmap"].get("language") or args.six_profile["language"],
            instructions=prompts["mindmap"],
            failure_policy="raise",
        )
        tree = getattr(mm, "tree", None) or (mm.get("tree") if isinstance(mm, dict) else None)
        if not tree:
            raise RuntimeError("MindMapsAPI.generate returned empty tree")
        if latex_guard is not None:
            tree = latex_guard.normalize_obj(tree)
        (folder / "03_思维导图.json").write_text(json.dumps(tree, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        item["modules"]["mindmap"] = {
            "done": True,
            "file": "03_思维导图.json",
            "mind_map_id": getattr(mm, "id", None),
        }
        await save_state_locked()
        print("  mindmap: OK -> 03_思维导图.json", flush=True)

    async def run_flashcards() -> None:
        await step(
            "flashcards",
            lambda: c.artifacts.generate_flashcards(
                nb,
                source_ids=[sid],
                instructions=prompts["flashcards"],
                quantity=_enum(QUIZ_QUANTITIES, args.six_profile["flashcards"]["quantity"], "flashcards.quantity"),
                difficulty=_enum(QUIZ_DIFFICULTIES, args.six_profile["flashcards"]["difficulty"], "flashcards.difficulty"),
            ),
            lambda p, tid: c.artifacts.download_flashcards(nb, p, artifact_id=tid, output_format="json"),
            "04_闪卡.json",
            timeout=480,
        )

    async def run_quiz() -> None:
        index_items = [x for x in coverage_items if x.get("source") == "index"]
        first_by_kp: dict[str, dict[str, Any]] = {}
        for cov in index_items:
            match = re.search(r"KP-\d{4}", f"{cov.get('text', '')} {cov.get('path', '')}")
            if match and match.group(0) not in first_by_kp:
                first_by_kp[match.group(0)] = cov
        ordered = [first_by_kp[key] for key in sorted(first_by_kp)]
        if len(ordered) <= 18:
            await step(
                "quiz",
                lambda: c.artifacts.generate_quiz(
                    nb,
                    source_ids=[sid],
                    instructions=prompts["quiz"],
                    quantity=_enum(QUIZ_QUANTITIES, args.six_profile["quiz"]["quantity"], "quiz.quantity"),
                    difficulty=_enum(QUIZ_DIFFICULTIES, args.six_profile["quiz"]["difficulty"], "quiz.difficulty"),
                ),
                lambda p, tid: c.artifacts.download_quiz(nb, p, artifact_id=tid, output_format="json"),
                "05_测验.json",
                timeout=480,
            )
            return

        batches = [ordered[i:i + 18] for i in range(0, len(ordered), 18)]
        merged: dict[str, Any] = {"title": "测验", "questions": []}
        for batch_no, batch in enumerate(batches, start=1):
            batch_prompt = build_module_prompts(chapters, args.domain, coverage_items=batch)["quiz"]
            filename = f"05_测验_part{batch_no:02d}.json"
            print(f"  quiz: batch {batch_no}/{len(batches)} ({len(batch)} KP)", flush=True)
            await step(
                f"quiz_part{batch_no:02d}",
                lambda prompt=batch_prompt: c.artifacts.generate_quiz(
                    nb,
                    source_ids=[sid],
                    instructions=prompt,
                    quantity=_enum(QUIZ_QUANTITIES, args.six_profile["quiz"]["quantity"], "quiz.quantity"),
                    difficulty=_enum(QUIZ_DIFFICULTIES, args.six_profile["quiz"]["difficulty"], "quiz.difficulty"),
                ),
                lambda p, tid: c.artifacts.download_quiz(nb, p, artifact_id=tid, output_format="json"),
                filename,
                timeout=480,
            )
            part = json.loads((folder / filename).read_text(encoding="utf-8"))
            merged["questions"].extend(part.get("questions") or [])
            if part.get("title"):
                merged["title"] = part["title"]

        seen_questions: set[str] = set()
        deduped: list[dict[str, Any]] = []
        for question in merged["questions"]:
            key = re.sub(r"\s+", "", str(question.get("question", "")))
            if key and key not in seen_questions:
                seen_questions.add(key)
                deduped.append(question)
        merged["questions"] = deduped
        (folder / "05_测验.json").write_text(
            json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        item["modules"]["quiz"] = {
            "done": True,
            "file": "05_测验.json",
            "batches": len(batches),
            "questions": len(deduped),
        }
        await save_state_locked()
        print(f"  quiz: OK -> 05_测验.json ({len(deduped)} questions from {len(batches)} batches)", flush=True)

    async def run_infographic() -> None:
        if not args.cloud_infographic:
            return
        ig_dir = folder / "06_信息图"
        ig_dir.mkdir(parents=True, exist_ok=True)
        await step(
            "infographic_cloud",
            lambda: c.artifacts.generate_infographic(
                nb,
                source_ids=[sid],
                language=args.six_profile["infographic"].get("language") or args.six_profile["language"],
                instructions=prompts["infographic"],
                orientation=_enum(
                    INFOGRAPHIC_ORIENTATIONS,
                    args.six_profile["infographic"]["orientation"],
                    "infographic.orientation",
                ),
                detail_level=_enum(
                    INFOGRAPHIC_DETAILS,
                    args.six_profile["infographic"]["detail"],
                    "infographic.detail",
                ),
                style=_enum(INFOGRAPHIC_STYLES, args.six_profile["infographic"]["style"], "infographic.style"),
            ),
            lambda p, tid: c.artifacts.download_infographic(nb, p, artifact_id=tid),
            "06_信息图/00_原版_01.png",
            timeout=480,
        )

    async def run_deep_research_step() -> None:
        if not getattr(args, "deep_research", False):
            return
        mod_key = getattr(deep_research, "STATE_KEY", "deep_research")
        if deep_research is None:
            item["modules"].setdefault(mod_key, {})["error"] = "deep_research.py not importable"
            await save_state_locked()
            print("  deep-research: NONFATAL module unavailable", flush=True)
            return
        mod = item["modules"].get(mod_key)
        if mod and mod.get("done"):
            print("  deep-research: SKIP", flush=True)
            return
        if str((mod or {}).get("error") or "").startswith("AUTH_EXPIRED"):
            print("  deep-research: SKIP (auth expired; rerun after re-login)", flush=True)
            return
        print("  deep-research: generating", flush=True)
        started_at = time.time()
        try:
            query = deep_research.build_research_query(title, list(chapters), args.domain)
            info = await deep_research.run_deep_research(
                c,
                nb,
                folder,
                query=query,
                timeout=args.deep_research_timeout,
                import_sources=bool(args.research_import),
                on_progress=lambda msg: print(f"  deep-research: {msg}", flush=True),
            )
            item["modules"][mod_key] = {
                **info,
                "elapsed_sec": round(time.time() - started_at, 1),
                "import_sources": bool(args.research_import),
            }
            await save_state_locked()
            print(f"  deep-research: OK -> {info['file']} (sources={info['cited_sources']})", flush=True)
        except Exception as exc:  # noqa: BLE001
            error_text = str(exc)
            auth_expired = type(exc).__name__ == "AuthError" or "AUTH_ERROR" in error_text
            item["modules"][mod_key] = {
                "done": False,
                "error": ("AUTH_EXPIRED: " if auth_expired else "") + error_text[:400],
                "at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
            }
            await save_state_locked()
            print(f"  deep-research: NONFATAL {type(exc).__name__}: {error_text[:180]}", flush=True)
            if auth_expired:
                raise

    jobs = {
        "slides": run_slides(),
        "mindmap": run_mindmap(),
        "flashcards": run_flashcards(),
        "quiz": run_quiz(),
        "infographic_cloud": run_infographic(),
    }
    print(f"  parallel: submitting {len(jobs)} modules after report", flush=True)
    results = await asyncio.gather(*jobs.values(), return_exceptions=True)
    for name, result in zip(jobs, results):
        if isinstance(result, Exception):
            print(f"  {name}: NONFATAL {str(result)[:200]}", flush=True)
            item["modules"].setdefault(name, {})["error"] = str(result)[:400]
    if any(isinstance(result, Exception) for result in results):
        await save_state_locked()

    # Deep research runs alone, after the five Studio modules settle, so one
    # source never fires six metered cloud jobs at the same time.
    await run_deep_research_step()

    if args.local_infographic and not args.skip_infographics:
        run_local_infographic(folder, max_pages=args.max_infographic_pages)


async def run_batch(args: argparse.Namespace) -> int:
    args.six_profile = load_six_profile(getattr(args, "profile_file", None))
    print_six_profile(args.six_profile)
    sources_path = args.sources
    if not sources_path and args.topic:
        reg_r = subprocess.run(
            [sys.executable, str(rt.SCRIPTS_DIR / "topic_registry.py"), "resolve", "--topic", args.topic, "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        if reg_r.returncode != 0:
            raise SystemExit(f"Topic not found in registry: {args.topic}")
        payload = json.loads(reg_r.stdout)
        nb_id = payload["notebook_id"]
        sources = payload.get("sources", [])
    else:
        if not sources_path or not sources_path.exists():
            raise SystemExit("--sources <sources.json> or --topic <name> is required")
        payload = json.loads(sources_path.read_text(encoding="utf-8"))
        nb_id = args.notebook or payload.get("notebook_id") or ""
        sources = payload.get("sources", [])

    if not nb_id:
        raise SystemExit("Notebook ID missing; pass --notebook or include notebook_id in sources.json")

    selected = [
        s for s in sources
        if (args.start is None or int(s["index"]) >= args.start)
        and (args.end is None or int(s["index"]) <= args.end)
    ]
    if not selected:
        raise SystemExit("No sources matched --start / --end range")

    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    if not profiles:
        raise SystemExit("No profiles configured")

    report_prompt = args.prompt_file.read_text(encoding="utf-8") if args.prompt_file else build_report_prompt(args.domain)
    state_path = args.state_file or (args.out / "_state.json")
    state = load_state(state_path)

    start_idx = random.randrange(len(profiles)) if args.random_start else 0
    ordered_profiles = profiles[start_idx:] + profiles[:start_idx]

    for src in selected:
        print(f"SOURCE [{src['index']:02d}] {src['title']}", flush=True)
        for attempt in range(len(ordered_profiles) * 2):
            prof = ordered_profiles[attempt % len(ordered_profiles)]
            os.environ["NOTEBOOKLM_PROFILE"] = prof
            print(f"  attempt {attempt + 1} profile={prof}", flush=True)
            try:
                async with await NotebookLMClient.from_storage(profile=prof) as client:
                    await process_source(client, nb_id, src, args, state, state_path, report_prompt)
                break
            except Exception as exc:
                msg = str(exc)
                print(f"  ERROR attempt {attempt + 1} profile={prof}: {msg[:260]}", flush=True)
                if attempt == len(ordered_profiles) * 2 - 1:
                    print(f"  TERMINAL: source {src['index']} failed across all profiles", flush=True)
                    break
                if is_rate_limit(msg):
                    delay = max(5, args.rate_limit_wait // len(ordered_profiles))
                    print(f"  rate-limit cooldown {delay}s before profile switch", flush=True)
                    await asyncio.sleep(delay)
                else:
                    await asyncio.sleep(5)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sources", type=Path, help="sources.json 清单路径")
    ap.add_argument("--topic", default="", help="专题注册表名（替代 --sources）")
    ap.add_argument("--notebook", default="", help="覆盖 notebook_id")
    ap.add_argument("--out", type=Path, required=True, help="输出目录（如 11_全模块_v2）")
    ap.add_argument("--state-file", type=Path, default=None, help="独立进度状态文件（并行分批时使用）")
    ap.add_argument("--start", type=int, default=None)
    ap.add_argument("--end", type=int, default=None)
    ap.add_argument("--profiles", default="default,altaccount,second,third")
    ap.add_argument("--random-start", action="store_true", help="从健康账号池随机选起始索引后轮询")
    ap.add_argument("--rate-limit-wait", type=int, default=900)
    ap.add_argument("--domain", choices=["medical", "civil", "general"], default="medical")
    ap.add_argument(
        "--profile-file",
        type=Path,
        default=None,
        help="六模块最高档配置（默认 references/six-module-max-profile.json）",
    )
    ap.add_argument("--prompt-file", type=Path, default=None, help="自定义 01_报告提示词文件")
    ap.add_argument("--skip-slides", action="store_true")
    ap.add_argument("--skip-infographics", action="store_true")
    ap.add_argument("--local-infographic", action="store_true", help="额外生成本地文字排版信息图（默认关闭，仅保留云端图形版）")
    ap.add_argument("--cloud-infographic", action="store_true", help="同时生成云端原版信息图并备份为 00_原版_01.png")
    ap.add_argument("--max-infographic-pages", type=int, default=6)
    ap.add_argument("--later", action="store_true", help="仅提交报告异步生成并记录 pending_download，不阻塞等待")
    ap.add_argument("--deep-research", action="store_true", help="生成第七模块 07_深度调研.md（NotebookLM Deep Research，联网检索）")
    ap.add_argument("--deep-research-timeout", type=int, default=2400, help="单来源深度调研等待上限（秒）")
    ap.add_argument("--research-import", action="store_true", help="深度调研完成后把引用网页导入笔记本（默认不导入，保持单来源隔离）")
    args = ap.parse_args()
    return asyncio.run(run_batch(args))


if __name__ == "__main__":
    raise SystemExit(main())
