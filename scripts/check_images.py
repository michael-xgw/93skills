#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查文件夹内是否全部为图片、视频、PDF 或 Word，并生成标注 manifest。

图片仅允许 png / jpg / jpeg（真实文件头 + 扩展名均须命中）；
其余图片格式（CR2/TIFF/HEIC/GIF/WEBP/BMP 等）提示是否转换为 JPG 并覆盖原文件，
转换前自动备份原文件到 <manifest 同级>/convert_backup。
PDF 默认仅将首页渲染为 JPG 输出到 <manifest 同级>/pdf_pages，原 PDF 不动；
用 --no-pdf 可改为遇到 PDF 直接停止。
Word 文档（doc/docx/docm）默认另存为同名 PDF 到 <manifest 同级>/word_pdfs，
以 PDF 原件入库且不标注（原 Word 不动）；用 --no-word 可停止。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from convert_word import convert_words, is_word

ALLOWED_IMAGE_EXTS = {"jpg", "jpeg", "png"}
CONVERT_TO = "jpg"

IMAGE_MAGIC = {
    "jpg": [lambda b: b.startswith(b"\xff\xd8\xff")],
    "jpeg": [lambda b: b.startswith(b"\xff\xd8\xff")],
    "png": [lambda b: b.startswith(b"\x89PNG\r\n\x1a\n")],
    "gif": [lambda b: b.startswith((b"GIF87a", b"GIF89a"))],
    "webp": [lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP"],
    "bmp": [lambda b: b.startswith(b"BM")],
    "tif": [lambda b: b.startswith((b"II*\x00", b"MM\x00*"))],
    "tiff": [lambda b: b.startswith((b"II*\x00", b"MM\x00*"))],
    "heic": [lambda b: b[4:8] == b"ftyp" and b[8:12] in (b"heic", b"heix", b"mif1", b"msf1")],
    "heif": [lambda b: b[4:8] == b"ftyp" and b[8:12] in (b"heic", b"heix", b"mif1", b"msf1")],
    "avif": [lambda b: b[4:8] == b"ftyp" and b[8:12] in (b"avif", b"avis")],
}

_FTYP_MP4 = (b"isom", b"iso2", b"avc1", b"mp41", b"mp42", b"M4V ", b"M4VP", b"dash", b"iso5", b"iso6")
_FTYP_3GP = (b"3gp4", b"3gp5", b"3g2a", b"3g2b")

VIDEO_MAGIC = {
    "mp4": [lambda b: b[4:8] == b"ftyp" and b[8:12] in _FTYP_MP4],
    "m4v": [lambda b: b[4:8] == b"ftyp" and b[8:12] in _FTYP_MP4],
    "mov": [lambda b: b[4:8] == b"ftyp" and b[8:12] == b"qt  "],
    "3gp": [lambda b: b[4:8] == b"ftyp" and b[8:12] in _FTYP_3GP],
    "avi": [lambda b: b[:4] == b"RIFF" and b[8:12] == b"AVI "],
    "mkv": [lambda b: b[:4] == b"\x1a\x45\xdf\xa3"],
    "webm": [lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBM"],
    "flv": [lambda b: b.startswith(b"FLV")],
    "wmv": [lambda b: b.startswith(b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c")],
    "mpg": [lambda b: b.startswith((b"\x00\x00\x01\xba", b"\x00\x00\x01\xb3"))],
    "mpeg": [lambda b: b.startswith((b"\x00\x00\x01\xba", b"\x00\x00\x01\xb3"))],
    "ts": [lambda b: b[:1] == b"\x47"],
}


def media_type(path: Path) -> tuple[str, str] | None:
    """按文件头识别真实类型，返回 (kind, true_ext)；无法识别返回 None。

    不依赖扩展名，避免「PNG 内容命名为 .jpg」被误判为非图片导致整批失败。
    """
    try:
        head = path.open("rb").read(64)
    except OSError:
        return None

    for kind, table in (("image", IMAGE_MAGIC), ("video", VIDEO_MAGIC)):
        for ext, checks in table.items():
            if any(check(head) for check in checks):
                return kind, ext
    return None


def is_pdf(path: Path) -> bool:
    """按文件头识别 PDF（不依赖扩展名）。"""
    try:
        return path.open("rb").read(5).startswith(b"%PDF-")
    except OSError:
        return False


def render_pdf_first_page(pdf: Path, out_dir: Path, used_names: set[str]) -> Path:
    """仅将 PDF 首页渲染为 JPG，写入 out_dir，不改动原 PDF。"""
    import pymupdf
    from PIL import Image

    out_dir.mkdir(parents=True, exist_ok=True)
    base = pdf.stem
    candidates = [f"{base}.jpg"] + [f"{base}_pdf{i}.jpg" for i in range(1, 100)]
    name = next(c for c in candidates if c not in used_names and not (out_dir / c).exists())
    used_names.add(name)
    target = out_dir / name

    with pymupdf.open(str(pdf)) as doc:
        if doc.page_count == 0:
            raise SystemExit(f"PDF 无页面: {pdf.name}")
        pix = doc[0].get_pixmap(dpi=180, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        img.save(target, "JPEG", quality=95, subsampling=0, optimize=True)
    return target


def is_allowed_image(ext: str, declared_ext: str) -> bool:
    """真实格式与声明扩展名均为 png/jpg/jpeg，且两者一致（jpg/jpeg 视为同类）。"""
    if ext not in ALLOWED_IMAGE_EXTS or declared_ext not in ALLOWED_IMAGE_EXTS:
        return False
    return ext == declared_ext or {ext, declared_ext} == {"jpg", "jpeg"}


def convert_to_jpg(src: Path, backup_dir: Path) -> Path:
    """转为 JPG 并覆盖原文件；原文件先备份到 backup_dir，避免误删损失。"""
    from PIL import Image, ImageOps

    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / src.name
    if not backup.exists():
        shutil.copy2(src, backup)

    with Image.open(src) as opened:
        img = ImageOps.exif_transpose(opened)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")

        target = src.with_suffix("." + CONVERT_TO)
        # 同名 .jpg 已存在时换名，避免误覆盖其他原图
        if target.exists() and target.resolve() != src.resolve():
            i = 1
            while True:
                cand = src.with_name(f"{src.stem}_{i}.{CONVERT_TO}")
                if not cand.exists():
                    break
                i += 1
            target = cand

        tmp = target.with_suffix(".jpg.tmp")
        img.save(tmp, "JPEG", quality=95, subsampling=0, optimize=True)
        tmp.replace(target)

    if src.resolve() != target.resolve():
        src.unlink()
    return target


def main() -> None:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("folder")
    p.add_argument("--out", required=True)
    p.add_argument("--leaf-name", default="", help="写入 manifest 的叶子目录名；目标目录名 ≠ 本地文件夹名时用，免去 staging 复制")
    p.add_argument("--convert", action="store_true", help="自动将非 png/jpg/jpeg 图片转为 JPG 并覆盖原文件（先备份）")
    p.add_argument("--no-convert", action="store_true", help="遇到非 png/jpg/jpeg 图片直接停止，不提示")
    p.add_argument("--no-pdf", action="store_true", help="遇到 PDF 直接停止（默认仅首页渲染为 JPG，原文件不动）")
    p.add_argument("--no-word", action="store_true", help="遇到 Word 直接停止（默认另存为 PDF 原件入库，不标注）")
    p.add_argument("--backup-dir", default="", help="转换前原文件备份目录；默认 <manifest 同级>/convert_backup")
    p.add_argument("-h", "--help", action="store_true")
    a = p.parse_args()
    if a.help:
        print(__doc__)
        return

    folder = Path(a.folder).expanduser()
    if not folder.is_dir():
        raise SystemExit(f"不是文件夹: {folder}")

    out = Path(a.out).expanduser().resolve()
    backup_dir = Path(a.backup_dir).expanduser().resolve() if a.backup_dir else out.parent / "convert_backup"

    while True:
        files = [x for x in folder.iterdir() if x.is_file()]
        if not files:
            raise SystemExit("文件夹内没有文件")

        media, bad, mismatches, unsupported, pdfs, words = [], [], [], [], [], []
        for f in sorted(files):
            if is_word(f):
                words.append(f)
                continue
            if is_pdf(f):
                pdfs.append(f)
                continue
            result = media_type(f)
            if not result:
                bad.append(f.name)
                continue
            kind, ext = result
            declared_ext = f.suffix.lower().lstrip(".")
            if kind == "image" and not is_allowed_image(ext, declared_ext):
                unsupported.append((f, ext, declared_ext))
                continue
            if declared_ext != ext:
                mismatches.append(f"{f.name}（声明 .{declared_ext or '无'}，实际 {ext}）")
            media.append(
                {
                    "file": f.name,
                    "ext": ext,
                    "declared_ext": declared_ext,
                    "kind": kind,
                    "size": f.stat().st_size,
                    "absolute_path": str(f.resolve()),
                }
            )

        if bad:
            raise SystemExit("发现非图片、视频、PDF 或 Word 文件，停止处理:\n" + "\n".join(bad))

        if pdfs and a.no_pdf:
            raise SystemExit("发现 PDF（默认仅首页转 JPG），已按 --no-pdf 停止:\n" + "\n".join(x.name for x in pdfs))

        if words and a.no_word:
            raise SystemExit("发现 Word（默认另存为 PDF 入库，不标注），已按 --no-word 停止:\n" + "\n".join(x.name for x in words))

        if unsupported:
            print("发现非 png/jpg/jpeg 图片：")
            for f, ext, declared_ext in unsupported:
                print(f"  {f.name}（声明 .{declared_ext or '无'}，实际 {ext}，{f.stat().st_size / 1048576:.2f} MiB）")
            if a.no_convert:
                raise SystemExit("已停止；如需转 JPG 覆盖原文件请改用 --convert")
            if a.convert:
                answer = True
            elif sys.stdin.isatty():
                try:
                    answer = input("是否转换为 JPG 并覆盖原文件？[y/N] ").strip().lower() in ("y", "yes", "是")
                except EOFError:
                    answer = False
            else:
                raise SystemExit("非交互环境：确认后加 --convert 转换覆盖，或加 --no-convert 停止处理")

            if not answer:
                raise SystemExit("已取消转换，停止处理")

            for f, ext, declared_ext in unsupported:
                target = convert_to_jpg(f, backup_dir)
                print(f"转换覆盖: {f.name} -> {target.name}（原文件备份至 {backup_dir}）")
            continue

        break

    out.parent.mkdir(parents=True, exist_ok=True)
    if pdfs:
        pdf_dir = out.parent / "pdf_pages"
        used_names = {x["file"] for x in media}
        for f in sorted(pdfs):
            target = render_pdf_first_page(f, pdf_dir, used_names)
            print(f"PDF 首页转图: {f.name} -> {target.name}（原文件未改动）")
            media.append(
                {
                    "file": target.name,
                    "ext": "jpg",
                    "declared_ext": "jpg",
                    "kind": "image",
                    "size": target.stat().st_size,
                    "absolute_path": str(target.resolve()),
                }
            )
    if words:
        word_dir = out.parent / "word_pdfs"
        reserved = {x["file"] for x in media} | {f.name for f in files}
        mapping = convert_words(words, word_dir, reserved)
        for f in sorted(words):
            target = mapping[f.resolve()]
            print(f"Word 另存 PDF（不标注）: {f.name} -> {target.name}（原文件未改动）")
            media.append(
                {
                    "file": target.name,
                    "ext": "pdf",
                    "declared_ext": "pdf",
                    "kind": "document",
                    "size": target.stat().st_size,
                    "absolute_path": str(target.resolve()),
                    "skip_vision": True,
                    "source_word": f.name,
                    "caption": "",
                    "keywords": "",
                    "labels": [],
                }
            )
    images = sum(1 for x in media if x["kind"] == "image")
    videos = sum(1 for x in media if x["kind"] == "video")
    docs = sum(1 for x in media if x.get("skip_vision"))
    logical_folder = str(folder.parent / a.leaf_name) if a.leaf_name else str(folder.resolve())
    out.write_text(
        json.dumps(
            {"folder": logical_folder, "count": len(media), "photos": media},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    extras = []
    if pdfs:
        extras.append(f"PDF 首页转图 {len(pdfs)}")
    if words:
        extras.append(f"Word 转 PDF {len(words)}（不标注）")
    extra = "，" + "、".join(extras) if extras else ""
    print(f"OK  {len(media)} 个媒体文件（{images} 图片、{videos} 视频、{docs} 文档{extra}），全部通过检查")
    if mismatches:
        print("扩展名与文件头不一致（已按真实文件头识别，原文件未改动）:")
        for item in mismatches:
            print("  " + item)
    print(f"manifest {out}")


if __name__ == "__main__":
    main()
