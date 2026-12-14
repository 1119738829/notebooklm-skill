#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Multi-source no-OCR pre-collector and deduplicator for NotebookLM.

Supports:
- Local files: .pdf, .docx, .pptx, .md, .txt, .html, .epub (EPUB XHTML extracted cleanly without OCR)
- Public URLs: YouTube (passed directly), Bilibili (yt-dlp subtitles/metadata), Web pages (httpx + bs4/lxml)
- Pre-extracted WeChat markdown/text files (paired with wechat-mcp in session)

Strict rule: NEVER invokes local OCR on PDFs or images. Scanned PDFs are passed intact to NotebookLM,
or optionally rasterized via PyMuPDF (fitz) for LLM view_image inspection (--preview-pdf-pages).
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import html as html_lib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _runtime as rt

rt.configure_stdio()

DIRECT_UPLOAD_EXTS = {".pdf", ".docx", ".pptx", ".md", ".txt", ".html", ".htm", ".csv"}
CONVERT_EXTS = {".epub"}
SUPPORTED_EXTS = DIRECT_UPLOAD_EXTS | CONVERT_EXTS


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_slug(text: str, limit: int = 36) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", text).strip(" ._")
    return (cleaned or "source")[:limit]


def _has_lxml() -> bool:
    try:
        import lxml  # noqa: F401
        return True
    except ImportError:
        return False


def extract_epub_to_md(epub_path: Path, out_md: Path) -> Path:
    """Extract EPUB text/headings from internal XHTML spine items (no OCR)."""
    sections: list[str] = [f"# {epub_path.stem}\n"]
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        BeautifulSoup = None

    with zipfile.ZipFile(epub_path, "r") as zf:
        opf_path = None
        if "META-INF/container.xml" in zf.namelist():
            root = ET.fromstring(zf.read("META-INF/container.xml"))
            for elem in root.iter():
                if elem.tag.endswith("rootfile") and elem.attrib.get("full-path"):
                    opf_path = elem.attrib["full-path"]
                    break
        spine_files: list[str] = []
        if opf_path and opf_path in zf.namelist():
            opf_dir = str(Path(opf_path).parent)
            opf_dir = "" if opf_dir == "." else opf_dir + "/"
            opf = ET.fromstring(zf.read(opf_path))
            manifest: dict[str, str] = {}
            for item in opf.iter():
                if item.tag.endswith("item") and item.attrib.get("id") and item.attrib.get("href"):
                    manifest[item.attrib["id"]] = opf_dir + item.attrib["href"]
            for ref in opf.iter():
                if ref.tag.endswith("itemref") and ref.attrib.get("idref") in manifest:
                    spine_files.append(manifest[ref.attrib["idref"]])
        if not spine_files:
            spine_files = sorted(n for n in zf.namelist() if n.lower().endswith((".xhtml", ".html", ".htm")))

        parser = "lxml" if _has_lxml() else "html.parser"
        for name in spine_files:
            if name not in zf.namelist():
                continue
            raw = zf.read(name).decode("utf-8", errors="replace")
            if BeautifulSoup is not None:
                soup = BeautifulSoup(raw, parser)
                for tag in soup(["script", "style", "nav"]):
                    tag.decompose()
                text = soup.get_text("\n", strip=True)
            else:
                text = html_lib.unescape(re.sub(r"<[^>]+>", "\n", raw))
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            if lines:
                sections.append("\n".join(lines))

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n\n---\n\n".join(sections) + "\n", encoding="utf-8")
    return out_md


def fetch_web_to_md(url: str, out_dir: Path, idx: int) -> tuple[str, Path]:
    import httpx
    from bs4 import BeautifulSoup

    resp = httpx.get(url, follow_redirects=True, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml" if _has_lxml() else "html.parser")
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else urlparse(url).netloc
    for junk in soup(["script", "style", "noscript", "nav", "footer", "aside"]):
        junk.decompose()
    main = soup.find("article") or soup.find("main") or soup.body or soup
    lines: list[str] = [f"# {title}", f"> Source URL: {url}", ""]
    for elem in main.find_all(["h1", "h2", "h3", "h4", "p", "li", "pre", "blockquote"]):
        txt = elem.get_text(" ", strip=True)
        if not txt:
            continue
        if elem.name in ("h1", "h2", "h3", "h4"):
            lvl = int(elem.name[1])
            lines.append(f"{'#' * lvl} {txt}")
        elif elem.name == "li":
            lines.append(f"- {txt}")
        else:
            lines.append(txt)
    out_md = out_dir / f"{idx:02d}_{safe_slug(title)}.md"
    out_md.write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    return title, out_md


def _clean_subtitle_text(raw: str) -> str:
    out_lines: list[str] = []
    seen: set[str] = set()
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith(("WEBVTT", "Kind:", "Language:")) or "-->" in s or s.isdigit():
            continue
        s = re.sub(r"<[^>]+>", "", s).strip()
        if s and s not in seen:
            seen.add(s)
            out_lines.append(s)
    return "\n".join(out_lines)


def fetch_bilibili_to_md(url: str, out_dir: Path, idx: int) -> tuple[str, Path]:
    tmp_sub_dir = out_dir / f"_bili_{idx:02d}"
    tmp_sub_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        rt.find_py314(), "-m", "yt_dlp",
        "--skip-download", "--write-subs", "--write-auto-subs",
        "--sub-lang", "zh-CN,zh-Hans,zh,en,ai-zh",
        "--write-info-json",
        "-o", str(tmp_sub_dir / "video.%(ext)s"),
        url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    info_files = list(tmp_sub_dir.glob("*.info.json"))
    title = urlparse(url).path.strip("/").split("/")[-1] or "bilibili_video"
    desc = ""
    if info_files:
        info = json.loads(info_files[0].read_text(encoding="utf-8", errors="replace"))
        title = info.get("title") or title
        desc = info.get("description") or ""

    sub_parts: list[str] = []
    for sub_file in sorted(tmp_sub_dir.glob("*.*")):
        if sub_file.suffix.lower() in (".vtt", ".srt", ".ass"):
            sub_parts.append(f"## 字幕轨道 ({sub_file.name})\n\n{_clean_subtitle_text(sub_file.read_text(encoding='utf-8', errors='replace'))}")
        elif sub_file.suffix.lower() == ".json" and not sub_file.name.endswith(".info.json"):
            try:
                j = json.loads(sub_file.read_text(encoding="utf-8", errors="replace"))
                body = "\n".join(str(row.get("content", "")).strip() for row in j.get("body", []) if row.get("content"))
                if body:
                    sub_parts.append(f"## 字幕正文\n\n{body}")
            except Exception:
                pass

    md_parts = [f"# {title}", f"> Bilibili URL: {url}"]
    if desc:
        md_parts.append(f"## 视频简介\n\n{desc}")
    if sub_parts:
        md_parts.extend(sub_parts)
    else:
        md_parts.append(f"## 备注\n\n未检测到公开字幕轨道（yt-dlp rc={proc.returncode}），已保留视频简介与链接。")
    out_md = out_dir / f"{idx:02d}_{safe_slug(title)}.md"
    out_md.write_text("\n\n".join(md_parts) + "\n", encoding="utf-8")
    shutil.rmtree(tmp_sub_dir, ignore_errors=True)
    return title, out_md


def rasterize_pdf_preview(pdf_path: Path, preview_dir: Path, max_pages: int = 3) -> list[str]:
    import fitz

    preview_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(pdf_path)
    out: list[str] = []
    try:
        for i in range(min(max_pages, len(doc))):
            pix = doc[i].get_pixmap(dpi=150)
            p = preview_dir / f"{pdf_path.stem}_p{i + 1:02d}.png"
            pix.save(str(p))
            out.append(str(p))
    finally:
        doc.close()
    return out


def is_youtube_url(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(h in host for h in ("youtube.com", "youtu.be"))


def is_bilibili_url(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(h in host for h in ("bilibili.com", "b23.tv"))


def collect_local_files(inputs: list[Path]) -> list[Path]:
    files: list[Path] = []
    for p in inputs:
        if not p.exists():
            raise SystemExit(f"Input path not found: {p}")
        if p.is_file():
            if p.suffix.lower() in SUPPORTED_EXTS:
                files.append(p)
        else:
            for item in sorted(p.rglob("*")):
                if item.is_file() and item.suffix.lower() in SUPPORTED_EXTS and not item.name.startswith("_"):
                    files.append(item)
    return files


def upload_and_wait(item: dict[str, Any], notebook_id: str, profile: str) -> str:
    target = item.get("upload_path") or item.get("url")
    if not target:
        raise RuntimeError(f"Missing upload target for {item}")
    rc, data, err = rt.run_cli_json(["source", "add", str(target), "-n", notebook_id, "--json"], profile=profile, timeout=180)
    if rc != 0 or not isinstance(data, dict):
        if item.get("kind") == "url" or item.get("url"):
            rc2, data2, err2 = rt.run_cli_json(["source", "add", str(item.get("url") or target), "--fallback-fetch", "-n", notebook_id, "--json"], profile=profile, timeout=180)
            if rc2 == 0 and isinstance(data2, dict):
                data = data2
            else:
                raise RuntimeError(f"source add failed: {err or data} / fallback: {err2 or data2}")
        else:
            raise RuntimeError(f"source add failed: {err or data}")
    sid = (data.get("source") or {}).get("id") or data.get("id")
    if not sid:
        raise RuntimeError(f"source add returned no source id: {data}")
    rc_w, data_w, err_w = rt.run_cli_json(["source", "wait", sid, "-n", notebook_id, "--json"], profile=profile, timeout=300)
    if rc_w != 0:
        raise RuntimeError(f"source wait failed (rc={rc_w}) for {sid}: {err_w or data_w}")
    return sid


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", type=Path, action="append", default=[], help="本地文件或目录（可多次传入）")
    ap.add_argument("--url", action="append", default=[], help="网页 / YouTube / B站 URL（可多次传入）")
    ap.add_argument("--wechat-md", type=Path, action="append", default=[], help="由 wechat-mcp 提取好的公众号 Markdown 文件")
    ap.add_argument("--out", type=Path, required=True, help="输出工作目录（生成 _ingested/ 与 sources.json）")
    ap.add_argument("--group", default="", help="所属专题/学科分组名")
    ap.add_argument("--notebook", default="", help="目标 NotebookLM notebook_id（传入则自动上传并等待 ready）")
    ap.add_argument("--topic", default="", help="专题注册表名（可与 --notebook 配合自动登记 topic_registry.py）")
    ap.add_argument("--profile", default="default", help="NotebookLM profile")
    ap.add_argument("--preview-pdf-pages", type=int, default=0, help="可选：使用 PyMuPDF 仅栅格化前 N 页 PNG 供 view_image 目视校验（无本地 OCR）")
    ap.add_argument("--dry-run", action="store_true", help="仅预采集、去重和生成待上传清单一览，不上传云端")
    args = ap.parse_args()

    out_dir = args.out.resolve()
    ingested_dir = out_dir / "_ingested"
    ingested_dir.mkdir(parents=True, exist_ok=True)

    entries: list[dict[str, Any]] = []
    seen_hashes: dict[str, str] = {}
    seen_urls: set[str] = set()
    idx = 0

    local_paths = collect_local_files(args.input) + [p for p in args.wechat_md if p.exists()]
    for fp in local_paths:
        digest = sha256_file(fp)
        if digest in seen_hashes:
            print(f"DEDUP skip {fp} (identical sha256 to {seen_hashes[digest]})")
            continue
        seen_hashes[digest] = str(fp)
        idx += 1
        title = fp.stem
        upload_path = fp
        kind = fp.suffix.lower().lstrip(".")
        if fp.suffix.lower() in CONVERT_EXTS:
            upload_path = extract_epub_to_md(fp, ingested_dir / f"{idx:02d}_{safe_slug(title)}.md")
            kind = "epub->md"
        previews: list[str] = []
        if args.preview_pdf_pages > 0 and fp.suffix.lower() == ".pdf":
            previews = rasterize_pdf_preview(fp, ingested_dir / "_pdf_previews", args.preview_pdf_pages)
        entries.append({
            "index": idx,
            "id": "",
            "title": title,
            "group": args.group or fp.parent.name,
            "folder": f"{idx:02d}_{safe_slug(title, 24)}",
            "source_file": str(fp.resolve()),
            "upload_path": str(upload_path.resolve()),
            "sha256": digest,
            "kind": kind,
            "previews": previews,
        })

    for url in args.url:
        norm_url = url.strip()
        if not norm_url or norm_url in seen_urls:
            continue
        seen_urls.add(norm_url)
        idx += 1
        if is_youtube_url(norm_url):
            entries.append({
                "index": idx,
                "id": "",
                "title": f"YouTube_{idx:02d}",
                "group": args.group or "web",
                "folder": f"{idx:02d}_YouTube",
                "source_file": norm_url,
                "url": norm_url,
                "sha256": hashlib.sha256(norm_url.encode("utf-8")).hexdigest(),
                "kind": "youtube",
            })
        elif is_bilibili_url(norm_url):
            title, md_path = fetch_bilibili_to_md(norm_url, ingested_dir, idx)
            entries.append({
                "index": idx,
                "id": "",
                "title": title,
                "group": args.group or "bilibili",
                "folder": f"{idx:02d}_{safe_slug(title, 24)}",
                "source_file": norm_url,
                "upload_path": str(md_path.resolve()),
                "sha256": sha256_file(md_path),
                "kind": "bilibili->md",
            })
        else:
            title, md_path = fetch_web_to_md(norm_url, ingested_dir, idx)
            entries.append({
                "index": idx,
                "id": "",
                "title": title,
                "group": args.group or "web",
                "folder": f"{idx:02d}_{safe_slug(title, 24)}",
                "source_file": norm_url,
                "url": norm_url,
                "upload_path": str(md_path.resolve()),
                "sha256": sha256_file(md_path),
                "kind": "web->md",
            })

    if not entries:
        print("WARN: no sources collected.")
        return 1

    nb_id = args.notebook
    if not nb_id and args.topic:
        reg_cmd = [sys.executable, str(rt.SCRIPTS_DIR / "topic_registry.py"), "resolve", "--topic", args.topic, "--json"]
        r_reg = subprocess.run(reg_cmd, capture_output=True, text=True, encoding="utf-8")
        if r_reg.returncode == 0:
            nb_id = json.loads(r_reg.stdout).get("notebook_id", "")

    if nb_id and not args.dry_run:
        for item in entries:
            sid = upload_and_wait(item, nb_id, args.profile)
            item["id"] = sid
            print(f"UPLOADED [{item['index']:02d}] {sid} | {item['title']}")
            if args.topic:
                subprocess.run([
                    sys.executable, str(rt.SCRIPTS_DIR / "topic_registry.py"),
                    "add-source",
                    "--topic", args.topic,
                    "--source-id", sid,
                    "--title", item["title"],
                    "--file", item["source_file"],
                    "--group", item["group"],
                    "--folder", item["folder"],
                    "--index", str(item["index"]),
                    "--sha256", item["sha256"],
                ], check=False)

    manifest = {
        "notebook_id": nb_id,
        "topic": args.topic,
        "profile": args.profile,
        "generated_at": datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z"),
        "count": len(entries),
        "sources": entries,
    }
    out_json = out_dir / "sources.json"
    out_json.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OK wrote {len(entries)} sources -> {out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
