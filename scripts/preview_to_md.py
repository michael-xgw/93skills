#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 ima 预览链接对应的文章解析为 Markdown，并将图片转存 OSS。

流程（前两步由 Agent 用 MCP 完成）：
  1. 从预览链接 URL 提取 retrievalDataId，用 search_knowledge_chunk_pro
     或 get_knowledge_list 找到 media_id；
  2. 用 mcp__ima-mcp__fetch_media_content(media_id) 取 XML 内容，存为本地文件；
  3. 本脚本：XML → Markdown，图片下载后上传 OSS `ossfs/files/ima/<文章标题>/`，
     Markdown 中图片 URL 替换为 OSS 公网 URL；
  4. Agent 用 create_media + add_knowledge 把生成的 .md 入库。

仅标准库；凭证复用 common.py。
"""

from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from common import credential, oss_public_url

DEFAULT_OSS_PREFIX = "ossfs/files/ima"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def safe_name(title: str, max_len: int = 80) -> str:
    """标题转安全文件名：去非法字符、去首尾空白、限长。"""
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", title).strip().strip(".")
    name = re.sub(r"\s+", " ", name)
    return (name[:max_len] or "untitled")


def parse_media_xml(path: Path) -> tuple[str, list[str], str]:
    """解析 fetch_media_content 的 XML。返回 (title, 图片URL列表, markdown)。"""
    raw = path.read_text(encoding="utf-8")
    # 部分响应带 <?xml?> 声明，ElementTree 可直接处理；兜底包裹 root
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        root = ET.fromstring("<root>" + raw + "</root>")

    title = ""
    blocks: list[str] = []
    images: list[str] = []

    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        text = (elem.text or "").strip()
        if tag == "h" and not title and text:
            title = text
        if tag in ("h", "p") and text:
            unescaped = html.unescape(text)
            blocks.append((f"## {unescaped}" if tag == "h" else unescaped))
        elif tag in ("image", "img"):
            src = (elem.get("src") or "").strip()
            if not src:
                continue
            src = html.unescape(src)
            # 去掉 #imgIndex 片段，保留查询参数
            src = src.split("#")[0]
            images.append(src)
            alt = html.unescape((elem.get("alt") or "").strip())
            blocks.append(f"![{alt}]({src})" if alt else f"![]({src})")

    md = "\n\n".join(blocks)
    if not title:
        title = safe_name(path.stem)
    return title, images, md


def download_image(url: str, dest: Path) -> bool:
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
        if not data:
            return False
        dest.write_bytes(data)
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"DOWNLOAD FAIL {url[:60]}: {exc}", file=sys.stderr)
        return False


def upload_images(image_urls: list[str], title: str, workers: int = 8) -> dict[str, str]:
    """图片下载 + 上传 OSS，返回 {原URL: OSS公网URL}。"""
    if not image_urls:
        return {}
    folder = safe_name(title)
    # 固定 ossfs/files/ima，不复用 OSS_PREFIX（那是 photoprism 图片流程的）
    prefix = DEFAULT_OSS_PREFIX
    remote_dir = f"{prefix}/{folder}"

    with tempfile.TemporaryDirectory(prefix="preview_md_") as tmp:
        tmp_path = Path(tmp)

        def task(idx_url: tuple[int, str]) -> tuple[str, str | None]:
            idx, url = idx_url
            ext_match = re.search(r"\.(jpg|jpeg|png|gif|webp|bmp)(?:\?|$)", url, re.I)
            ext = ext_match.group(1).lower() if ext_match else "jpg"
            local = tmp_path / f"img_{idx:04d}.{ext}"
            if not download_image(url, local):
                return url, None
            remote = f"oss://{credential('OSS_BUCKET','myzwen-oss')}/{remote_dir}/{local.name}"
            cmd = [
                "ossutil", "cp", str(local), remote,
                "-e", credential("OSS_ENDPOINT", "oss-cn-zhangjiakou.aliyuncs.com"),
                "--region", credential("OSS_REGION", "cn-zhangjiakou"),
                "--parallel", "10",
            ]
            ak = credential("OSS_ACCESS_KEY_ID")
            sk = credential("OSS_ACCESS_KEY_SECRET")
            if ak and sk:
                cmd += ["-i", ak, "-k", sk]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode != 0:
                print(f"UPLOAD FAIL {url[:60]}: rc={r.returncode} {r.stderr[-300:]}", file=sys.stderr)
                return url, None
            public = oss_public_url(prefix, folder, local.name)
            return url, public

        mapping: dict[str, str] = {}
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for url, public in pool.map(task, enumerate(image_urls)):
                if public:
                    mapping[url] = public
        return mapping


def main() -> None:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--xml", required=True, help="fetch_media_content 返回的 XML 本地文件")
    p.add_argument("--out-dir", default=".", help="Markdown 输出目录")
    p.add_argument("--title", default="", help="覆盖文章标题（用于 OSS 目录名与文件名）")
    p.add_argument("--workers", type=int, default=8, help="图片下载/上传并发，默认 8")
    p.add_argument("--dry-run", action="store_true", help="只解析并输出统计，不下载/上传")
    p.add_argument("-h", "--help", action="store_true")
    a = p.parse_args()
    if a.help:
        print(__doc__)
        return

    title, images, md = parse_media_xml(Path(a.xml).expanduser().resolve())
    if a.title:
        title = a.title
    print(f"标题: {title}")
    print(f"图片: {len(images)} 张 | Markdown: {len(md)} 字符")

    if a.dry_run:
        for u in images[:5]:
            print(f"  [dry-run] {u[:100]}")
        return

    mapping = upload_images(images, title, a.workers)
    # 替换：原 URL 和去片段版本都要替换
    for src, public in mapping.items():
        md = md.replace(src, public)
        md = md.replace(src.split("#")[0], public)

    out_dir = Path(a.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{safe_name(title)}.md"
    out.write_text(
        f"# {title}\n\n{md}\n",
        encoding="utf-8",
    )
    report = {
        "title": title,
        "markdown": str(out),
        "images_total": len(images),
        "images_unique": len(set(images)),
        "images_uploaded": len(mapping),
        "oss_dir": f"oss://{credential('OSS_BUCKET','myzwen-oss')}/{DEFAULT_OSS_PREFIX}/{safe_name(title)}",
    }
    rp = out_dir / f"{safe_name(title)}.report.json"
    rp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"MARKDOWN {out}")
    print(f"图片位置 {len(images)} 个 / 唯一文件 {len(set(images))} 个 / 上传成功 {len(mapping)} 个")


if __name__ == "__main__":
    main()
