#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pure-stdlib Anki 2.1 (.apkg) exporter for flashcards, quizzes, and optional Q&A cache."""

from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import json
import re
import sqlite3
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _runtime as rt

rt.configure_stdio()

try:
    import latex_guard as _latex_guard
except Exception:
    _latex_guard = None

import build_note_html as bnh


def det_id(seed: str, bits: int = 31) -> int:
    raw = int(hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12], 16)
    mask = (1 << bits) - 1
    val = raw & mask
    return max(1000, val)


def anki_checksum(first_field: str) -> int:
    plain = re.sub(r"<[^>]+>", "", first_field)
    return int(hashlib.sha1(plain.encode("utf-8")).hexdigest()[:8], 16)


def norm_str(val: Any) -> str:
    text = str(val or "").strip()
    if _latex_guard is not None and text:
        text = _latex_guard.normalize_text(text)
    return text


def build_models(now_sec: int) -> dict[str, Any]:
    css = (
        '.card{font-family:"Microsoft YaHei",SimHei,sans-serif;font-size:15px;color:#1d2536;background:#fff;text-align:left;line-height:1.7}\n'
        '.box{padding:14px}.meta{font-size:12px;color:#627084;margin-bottom:8px}\n'
        '.stem{font-size:16px;font-weight:700;margin-bottom:12px;white-space:pre-wrap}\n'
        '.opt{padding:8px 12px;margin:6px 0;border:1.5px solid #dbe2ee;border-radius:8px;cursor:pointer}\n'
        '.opt.sel{border-color:#4259ff;background:#eef1ff}\n'
        '.opt.ok{border-color:#2f9e62!important;background:#eefaf2!important;color:#1d6b42}\n'
        '.opt.bad{border-color:#d64545!important;background:#fdf0f0!important;color:#8f2626}\n'
        '.ans{margin-top:12px;padding:10px 12px;border-radius:8px;background:#eefaf2;border:1px solid #b8e3c7;white-space:pre-wrap}\n'
        '.exp{margin-top:8px;padding:10px 12px;border-radius:8px;background:#eef4ff;border:1px solid #c5d8ff;white-space:pre-wrap}\n'
        '.hint{margin-top:8px;padding:8px 12px;border-radius:8px;background:#fffaf0;border:1px solid #eedd9f;font-size:13px}\n'
        '.btn{margin-top:10px;padding:7px 16px;border-radius:7px;background:#4259ff;color:#fff;border:0;cursor:pointer}'
    )

    m_flash_id = str(det_id("NotebookLM::Model::Flashcard::v1"))
    m_quiz_id = str(det_id("NotebookLM::Model::Quiz::v1"))
    m_qa_id = str(det_id("NotebookLM::Model::QA::v1"))

    def _flds(names: list[str]) -> list[dict[str, Any]]:
        return [{"name": n, "ord": i, "sticky": False, "rtl": False, "font": "Microsoft YaHei", "size": 15, "media": []} for i, n in enumerate(names)]

    flash_qfmt = '<div class="box"><div class="meta">{{来源}} · 闪卡</div><div class="stem">{{正面}}</div>{{#提示}}<div class="hint">💡 {{提示}}</div>{{/提示}}</div>'
    flash_afmt = '{{FrontSide}}<hr id=answer><div class="box"><div class="ans"><b>参考答案：</b><br>{{背面}}</div>{{#解析}}<div class="exp"><b>解析：</b><br>{{解析}}</div>{{/解析}}</div>'

    quiz_qfmt = (
        '<div class="box"><div class="meta">{{来源}} · {{题型}}</div><div class="stem">{{题干}}</div>'
        '<div id="qopts">{{选项HTML}}</div>'
        '<button class="btn" id="qbtn" onclick="nbCheck()">查看答案与解析</button>'
        '<div id="qres" style="display:none"><div class="ans"><b>参考答案：</b>{{答案}}</div>'
        '{{#解析}}<div class="exp"><b>解析：</b><br>{{解析}}</div>{{/解析}}</div>'
        '{{#提示}}<div class="hint">💡 {{提示}}</div>{{/提示}}</div>'
        '<script>(function(){var done=false;document.querySelectorAll("#qopts .opt").forEach(function(el){'
        'el.onclick=function(){if(done)return;el.classList.toggle("sel");};});'
        'window.nbCheck=function(){if(done)return;done=true;document.querySelectorAll("#qopts .opt").forEach(function(el){'
        'if(el.dataset.ok==="1")el.classList.add("ok");else if(el.classList.contains("sel"))el.classList.add("bad");});'
        'var r=document.getElementById("qres");if(r)r.style.display="block";var b=document.getElementById("qbtn");if(b)b.disabled=true;};})();</script>'
    )
    quiz_afmt = (
        '<div class="box"><div class="meta">{{来源}} · {{题型}}</div><div class="stem">{{题干}}</div>'
        '<div>{{选项HTML}}</div>'
        '<div class="ans"><b>参考答案：</b>{{答案}}</div>'
        '{{#解析}}<div class="exp"><b>解析：</b><br>{{解析}}</div>{{/解析}}</div>'
    )

    qa_qfmt = '<div class="box"><div class="meta">{{专题}} · 原文溯源问答</div><div class="stem">{{问题}}</div></div>'
    qa_afmt = '{{FrontSide}}<hr id=answer><div class="box"><div class="ans"><b>回答：</b><br>{{回答}}</div>{{#引文锚点}}<div class="exp"><b>原文锚点：</b><br>{{引文锚点}}</div>{{/引文锚点}}</div>'

    def _model_obj(mid: str, name: str, flds: list[str], qfmt: str, afmt: str, tname: str) -> dict[str, Any]:
        return {
            mid: {
                "id": int(mid),
                "name": name,
                "type": 0,
                "mod": now_sec,
                "usn": -1,
                "sortf": 0,
                "did": 1,
                "tmpls": [{"name": tname, "ord": 0, "qfmt": qfmt, "afmt": afmt, "bqfmt": "", "bafmt": "", "did": None, "bfont": "", "bsize": 0}],
                "flds": _flds(flds),
                "css": css,
                "latexPre": "",
                "latexPost": "",
                "latexsvg": False,
                "req": [[0, "any", [0]]],
                "tags": [],
                "vers": [],
            }
        }

    models: dict[str, Any] = {}
    models.update(_model_obj(m_flash_id, "NotebookLM 闪卡", ["来源", "正面", "背面", "解析", "提示"], flash_qfmt, flash_afmt, "闪卡"))
    models.update(_model_obj(m_quiz_id, "NotebookLM 测验", ["来源", "题型", "题干", "选项HTML", "答案", "解析", "提示"], quiz_qfmt, quiz_afmt, "测验"))
    models.update(_model_obj(m_qa_id, "NotebookLM 问答", ["专题", "问题", "回答", "引文锚点"], qa_qfmt, qa_afmt, "问答"))
    return {
        "models": models,
        "m_flash": int(m_flash_id),
        "m_quiz": int(m_quiz_id),
        "m_qa": int(m_qa_id),
    }


def build_apkg(
    root: Path,
    out_apkg: Path,
    *,
    deck_name: str = "",
    qa_cache: Path | None = None,
    include_qa: bool = True,
    start: int | None = None,
    end: int | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    out_apkg = out_apkg.resolve()
    out_apkg.parent.mkdir(parents=True, exist_ok=True)

    root_deck = deck_name.strip() or f"NotebookLM::{root.name}"
    now_sec = int(time.time())
    now_ms = int(time.time() * 1000)
    model_info = build_models(now_sec)

    decks: dict[str, dict[str, Any]] = {
        "1": {
            "id": 1, "name": "Default", "mod": now_sec, "usn": -1, "lrnToday": [0, 0],
            "revToday": [0, 0], "newToday": [0, 0], "timeToday": [0, 0], "collapsed": False,
            "browserCollapsed": False, "desc": "", "dyn": 0, "conf": 1, "extendNew": 0, "extendRev": 0,
        }
    }

    def ensure_deck(full_name: str) -> int:
        did = det_id(f"deck::{full_name}")
        key = str(did)
        if key not in decks:
            decks[key] = {
                "id": did, "name": full_name, "mod": now_sec, "usn": -1, "lrnToday": [0, 0],
                "revToday": [0, 0], "newToday": [0, 0], "timeToday": [0, 0], "collapsed": False,
                "browserCollapsed": False, "desc": "", "dyn": 0, "conf": 1, "extendNew": 0, "extendRev": 0,
            }
        return did

    notes_rows: list[tuple[Any, ...]] = []
    cards_rows: list[tuple[Any, ...]] = []
    seen_nid: set[int] = set()
    due_seq = 1
    stats = {"flashcards": 0, "quiz": 0, "qa": 0, "sources": 0}

    def add_note(seed: str, mid: int, did: int, fields: list[str], tags: str) -> None:
        nonlocal due_seq
        nid = det_id(f"note::{seed}", bits=46)
        while nid in seen_nid:
            nid += 1
        seen_nid.add(nid)
        cid = det_id(f"card::{seed}::{nid}", bits=46)
        while cid in seen_nid:
            cid += 1
        seen_nid.add(cid)
        guid = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]
        flds = "\x1f".join(fields)
        sfld = re.sub(r"<[^>]+>", "", fields[1] if len(fields) > 1 else fields[0])[:120]
        notes_rows.append((nid, guid, mid, now_sec, -1, f" {tags.strip()} " if tags.strip() else "", flds, sfld, anki_checksum(sfld), 0, ""))
        cards_rows.append((cid, nid, did, 0, now_sec, -1, 0, 0, due_seq, 0, 0, 0, 0, 0, 0, 0, 0, ""))
        due_seq += 1

    folders = sorted(
        [p for p in root.iterdir() if p.is_dir() and re.match(r"^\d+", p.name) and not p.name.startswith("_")],
        key=lambda p: (int(re.match(r"^(\d+)", p.name).group(1)), p.name),
    )

    type_cn = {
        "multiple_choice": "单选题",
        "multiple_select": "多选题",
        "fill_in_the_blank": "填空题",
        "short_answer": "简答题",
    }

    for folder in folders:
        m_num = re.match(r"^(\d+)", folder.name)
        src_num = int(m_num.group(1)) if m_num else 0
        if start is not None and src_num < start:
            continue
        if end is not None and src_num > end:
            continue
        flash_raw = bnh.load_json(folder / "04_闪卡.json")
        flashcards = bnh.normalize_flashcards(flash_raw) if flash_raw else []
        quiz_raw = bnh.load_json(folder / "05_测验.json")
        quiz = bnh.normalize_quiz(quiz_raw) if quiz_raw else []
        if not flashcards and not quiz:
            continue
        stats["sources"] += 1

        stem_grp = re.sub(r"^\d+[_\-\s]+", "", folder.name)
        group = re.sub(r"\d+$", "", stem_grp).strip(" _-") or "学习专题"
        sub_prefix = f"{root_deck}::{group}::{folder.name}"

        if flashcards:
            did_f = ensure_deck(f"{sub_prefix}::01 闪卡")
            for idx, card in enumerate(flashcards, start=1):
                front = html_lib.escape(norm_str(card.get("front")))
                back = html_lib.escape(norm_str(card.get("back")))
                exp = html_lib.escape(norm_str(card.get("explanation")))
                hint = html_lib.escape(norm_str(card.get("hint")))
                add_note(
                    f"{folder.name}::flash::{idx}",
                    model_info["m_flash"],
                    did_f,
                    [folder.name, front, back, exp, hint],
                    f"notebooklm flash {group}",
                )
                stats["flashcards"] += 1

        if quiz:
            did_q = ensure_deck(f"{sub_prefix}::02 测验")
            for idx, q in enumerate(quiz, start=1):
                qt = type_cn.get(q.get("type") or "", str(q.get("type") or "测验"))
                stem = html_lib.escape(norm_str(q.get("question")))
                opts_html_parts: list[str] = []
                for opt in q.get("options") or []:
                    ok_flag = "1" if opt.get("correct") else "0"
                    letter = html_lib.escape(norm_str(opt.get("letter")))
                    otext = html_lib.escape(norm_str(opt.get("text")))
                    rat = html_lib.escape(norm_str(opt.get("rationale")))
                    rat_div = f'<div style="font-size:12px;color:#586a85;margin-top:3px">{rat}</div>' if rat else ""
                    opts_html_parts.append(f'<div class="opt" data-ok="{ok_flag}"><b>{letter}.</b> {otext}{rat_div}</div>')
                opts_html = "".join(opts_html_parts)
                ans = html_lib.escape(norm_str(q.get("answer")))
                exp = html_lib.escape(norm_str(q.get("explanation")))
                hint = html_lib.escape(norm_str(q.get("hint")))
                add_note(
                    f"{folder.name}::quiz::{idx}",
                    model_info["m_quiz"],
                    did_q,
                    [folder.name, qt, stem, opts_html, ans, exp, hint],
                    f"notebooklm quiz {group}",
                )
                stats["quiz"] += 1

    if include_qa:
        qdir = (qa_cache or (root / "_qa_cache")).resolve()
        idx_file = qdir / "index.json"
        if not idx_file.exists():
            idx_file = qdir / "_qa_index.json"
        if idx_file.exists():
            try:
                idx_data = json.loads(idx_file.read_text(encoding="utf-8-sig"))
                entries = idx_data.get("entries") or {}
                if entries:
                    did_qa = ensure_deck(f"{root_deck}::03 问答追溯")
                    for key, entry in entries.items():
                        jf = qdir / str(entry.get("json_file") or "")
                        if not jf.exists():
                            continue
                        payload = json.loads(jf.read_text(encoding="utf-8-sig"))
                        rounds = payload.get("rounds") or []
                        ans_text = "\n\n".join(
                            f"【{r.get('title') or r.get('tag')}】\n{norm_str(r.get('answer'))}"
                            for r in rounds if r.get("answer")
                        )
                        cites: list[str] = []
                        for r in rounds:
                            for p in r.get("passages") or []:
                                cites.append(f"[{p.get('source_id')}] {norm_str(p.get('passage'))[:260]}")
                        add_note(
                            f"qa::{key}",
                            model_info["m_qa"],
                            did_qa,
                            [root.name, html_lib.escape(norm_str(entry.get("question"))), html_lib.escape(ans_text), html_lib.escape("\n".join(cites))],
                            "notebooklm qa",
                        )
                        stats["qa"] += 1
            except Exception:
                pass

    if not notes_rows:
        raise SystemExit(f"ERROR: no flashcards, quiz, or Q&A entries found under {root}")

    dconf = {
        "1": {
            "id": 1, "name": "Default", "mod": 0, "usn": 0, "maxTaken": 60, "autoplay": True,
            "timer": 0, "replayq": True,
            "new": {"bury": False, "delays": [1, 10], "initialFactor": 2500, "ints": [1, 4, 7], "order": 1, "perDay": 20},
            "rev": {"bury": False, "ease4": 1.3, "fuzz": 0.05, "ivlFct": 1.0, "maxIvl": 36500, "minSpace": 1, "perDay": 200},
            "lapse": {"delays": [10], "leechAction": 0, "leechFails": 8, "minInt": 1, "mult": 0.0},
        }
    }
    conf = {
        "activeDecks": [1], "curDeck": 1, "newSpread": 0, "collapseTime": 1200, "timeLim": 0,
        "estTimes": True, "dueCounts": True, "curModel": model_info["m_flash"],
        "nextPos": due_seq, "sortType": "noteFld", "sortBackwards": False, "addToCur": True,
    }

    with tempfile.TemporaryDirectory(prefix="nb_apkg_") as td:
        db_path = Path(td) / "collection.anki21"
        conn = sqlite3.connect(str(db_path))
        cur = conn.cursor()
        cur.executescript(
            """
            CREATE TABLE col (id integer primary key, crt integer not null, mod integer not null, scm integer not null, ver integer not null, dty integer not null, usn integer not null, ls integer not null, conf text not null, models text not null, decks text not null, dconf text not null, tags text not null);
            CREATE TABLE notes (id integer primary key, guid text not null, mid integer not null, mod integer not null, usn integer not null, tags text not null, flds text not null, sfld integer not null, csum integer not null, flags integer not null, data text not null);
            CREATE TABLE cards (id integer primary key, nid integer not null, did integer not null, ord integer not null, mod integer not null, usn integer not null, type integer not null, queue integer not null, due integer not null, ivl integer not null, factor integer not null, reps integer not null, lapses integer not null, left integer not null, odue integer not null, odid integer not null, flags integer not null, data text not null);
            CREATE TABLE revlog (id integer primary key, cid integer not null, usn integer not null, ease integer not null, ivl integer not null, lastIvl integer not null, factor integer not null, time integer not null, type integer not null);
            CREATE TABLE graves (usn integer not null, oid integer not null, type integer not null);
            CREATE INDEX ix_notes_usn on notes (usn);
            CREATE INDEX ix_cards_usn on cards (usn);
            CREATE INDEX ix_revlog_usn on revlog (usn);
            CREATE INDEX ix_cards_nid on cards (nid);
            CREATE INDEX ix_cards_sched on cards (did, queue, due);
            CREATE INDEX ix_revlog_cid on revlog (cid);
            CREATE INDEX ix_notes_csum on notes (csum);
            """
        )
        cur.execute(
            "INSERT INTO col VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                1,
                now_sec,
                now_ms,
                now_ms,
                11,
                0,
                0,
                0,
                json.dumps(conf, ensure_ascii=False),
                json.dumps(model_info["models"], ensure_ascii=False),
                json.dumps(decks, ensure_ascii=False),
                json.dumps(dconf, ensure_ascii=False),
                "{}",
            ),
        )
        cur.executemany("INSERT INTO notes VALUES (?,?,?,?,?,?,?,?,?,?,?)", notes_rows)
        cur.executemany("INSERT INTO cards VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", cards_rows)
        conn.commit()
        conn.close()

        with zipfile.ZipFile(out_apkg, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(db_path, "collection.anki21")
            zf.write(db_path, "collection.anki2")
            zf.writestr("media", "{}")

    return {
        "root": str(root),
        "output_apkg": str(out_apkg),
        "deck_name": root_deck,
        "decks": len(decks) - 1,
        "notes": len(notes_rows),
        "cards": len(cards_rows),
        **stats,
        "bytes": out_apkg.stat().st_size,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True, help="批产根目录")
    ap.add_argument("--out", type=Path, default=None, help="输出 .apkg 路径")
    ap.add_argument("--deck-name", default="", help="Anki 根牌组名称")
    ap.add_argument("--qa-cache", type=Path, default=None, help="_qa_cache 目录路径")
    ap.add_argument("--no-qa", action="store_true", help="不包含 _qa_cache 问答卡片")
    ap.add_argument("--start", type=int, default=None)
    ap.add_argument("--end", type=int, default=None)
    args = ap.parse_args()
    out_apkg = args.out or (args.root.resolve().parent / f"{args.root.resolve().name}_交互式牌组.apkg")
    info = build_apkg(
        args.root,
        out_apkg,
        deck_name=args.deck_name,
        qa_cache=args.qa_cache,
        include_qa=not args.no_qa,
        start=args.start,
        end=args.end,
    )
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
