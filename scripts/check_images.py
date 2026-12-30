#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查文件夹内是否全部为图片或视频，并生成标注 manifest。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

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


def main() -> None:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("folder")
    p.add_argument("--out", required=True)
    p.add_argument("--leaf-name", default="", help="写入 manifest 的叶子目录名；目标目录名 ≠ 本地文件夹名时用，免去 staging 复制")
    p.add_argument("-h", "--help", action="store_true")
    a = p.parse_args()
    if a.help:
        print(__doc__)
        return

    folder = Path(a.folder).expanduser()
    if not folder.is_dir():
        raise SystemExit(f"不是文件夹: {folder}")

    files = [x for x in folder.iterdir() if x.is_file()]
    if not files:
        raise SystemExit("文件夹内没有文件")

    media, bad, mismatches = [], [], []
    for f in sorted(files):
        result = media_type(f)
        if not result:
            bad.append(f.name)
            continue
        kind, ext = result
        declared_ext = f.suffix.lower().lstrip(".")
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
        raise SystemExit("发现非图片或视频文件，停止处理:\n" + "\n".join(bad))

    out = Path(a.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    images = sum(1 for x in media if x["kind"] == "image")
    videos = sum(1 for x in media if x["kind"] == "video")
    logical_folder = str(folder.parent / a.leaf_name) if a.leaf_name else str(folder.resolve())
    out.write_text(
        json.dumps(
            {"folder": logical_folder, "count": len(media), "photos": media},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"OK  {len(media)} 个媒体文件（{images} 图片、{videos} 视频），全部通过检查")
    if mismatches:
        print("扩展名与文件头不一致（已按真实文件头识别，原文件未改动）:")
        for item in mismatches:
            print("  " + item)
    print(f"manifest {out}")


if __name__ == "__main__":
    main()
