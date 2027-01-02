#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用本机 Microsoft Word COM 将 Word 文档批量另存为 PDF（不改原文件）。

仅 Windows + 已安装 Microsoft Word 时可用。通过 UTF-8 JSON 传路径，
PowerShell 脚本本身全 ASCII，避免中文文件名编码损坏。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import zipfile
from pathlib import Path

WORD_EXTS = {"doc", "docx", "docm"}
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

_PS = r"""$ErrorActionPreference = 'Stop'
$jobsPath = $args[0]
$jobs = Get-Content -LiteralPath $jobsPath -Raw -Encoding UTF8 | ConvertFrom-Json
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {
    foreach ($j in $jobs) {
        $doc = $word.Documents.Open($j.src, $false, $true)
        $doc.SaveAs2($j.dst, 17)
        $doc.Close(0)
        [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($doc)
    }
} finally {
    $word.Quit()
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($word)
}
"""


def is_word(path: Path) -> bool:
    """按扩展名 + 文件头识别 Word 文档（doc/docx/docm）。"""
    ext = path.suffix.lower().lstrip(".")
    if ext not in WORD_EXTS:
        return False
    try:
        head = path.open("rb").read(16)
    except OSError:
        return False
    if ext == "doc":
        return head.startswith(OLE_MAGIC)
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            return "word/document.xml" in z.namelist()
    return False


def convert_words(files: list[Path], out_dir: Path, reserved: set[str] | None = None) -> dict[Path, Path]:
    """批量另存为 PDF，返回 {源 Word 路径: 生成 PDF 路径}。reserved 为需避让的已有文件名。"""
    if not files:
        return {}
    out_dir.mkdir(parents=True, exist_ok=True)
    jobs = []
    used: set[str] = set(reserved or ())
    mapping: dict[Path, Path] = {}
    for src in files:
        base = src.stem
        candidates = [f"{base}.pdf"] + [f"{base}_word{i}.pdf" for i in range(1, 100)]
        name = next(c for c in candidates if c not in used and not (out_dir / c).exists())
        used.add(name)
        dst = out_dir / name
        jobs.append({"src": str(src.resolve()), "dst": str(dst.resolve())})
        mapping[src.resolve()] = dst.resolve()

    jobs_json = out_dir / "_word_jobs.json"
    ps_file = out_dir / "_word_convert.ps1"
    jobs_json.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")
    ps_file.write_text(_PS, encoding="ascii")

    res = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(ps_file), str(jobs_json)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if res.returncode != 0:
        raise SystemExit("Word 另存为 PDF 失败：\n" + (res.stderr or res.stdout)[-1200:])

    for src, dst in mapping.items():
        try:
            ok = dst.is_file() and dst.stat().st_size > 0 and dst.open("rb").read(5) == b"%PDF-"
        except OSError:
            ok = False
        if not ok:
            raise SystemExit(f"Word 转换未生成有效 PDF: {src.name} -> {dst.name}")
    return mapping


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True, help="PDF 输出目录")
    p.add_argument("files", nargs="+", help="Word 文件路径")
    a = p.parse_args()
    files = [Path(x).expanduser() for x in a.files]
    bad = [x.name for x in files if not is_word(x)]
    if bad:
        raise SystemExit("不是有效 Word 文档:\n" + "\n".join(bad))
    mapping = convert_words(files, Path(a.out).expanduser().resolve())
    for src, dst in mapping.items():
        print(f"{src.name} -> {dst.name} ({dst.stat().st_size:,} B)")


if __name__ == "__main__":
    main()
