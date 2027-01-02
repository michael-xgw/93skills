#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图库一键入库编排：验纯 → OSS → 索引 → 标注 → 固定词 → 写回 → 校验。

四处 --target 由本脚本统一推导，避免手工串联时漏传导致 OSS URL 拼错。
默认视觉标注；仅 --no-vision 跳过。仅标准库，凭证/密钥由各子脚本读取，不打印。

示例：
  python scripts/ingest.py "D:\\活动照片\\拓印" --dest "/学校/十八中/261112" --keywords "十八中,拓印,学校" --labels "十八中,拓印,学校"
  python scripts/ingest.py "D:\\研学" --dest "/研学" --no-vision --keywords "研学,琉璃厂"
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent


def resolve_workdir(workdir_opt: str, leaf: str) -> Path:
    """中间产物目录：默认 <cwd>/ingest_<leaf>；cwd 在技能包内时改到活动工作区，避免污染技能包。"""
    if workdir_opt:
        return Path(workdir_opt).expanduser().resolve()
    cwd = Path.cwd().resolve()
    if not (".workbuddy" in cwd.parts and "skills" in cwd.parts):
        return cwd / f"ingest_{leaf}"
    wb = Path(os.environ.get("WORKBUDDY_WORKSPACE") or (Path.home() / "WorkBuddy"))
    if wb.is_dir():
        candidates = [p for p in wb.iterdir() if p.is_dir() and (p / ".workbuddy").is_dir()]
        base = max(candidates, key=lambda p: p.stat().st_mtime) if candidates else wb
    else:
        base = Path(tempfile.gettempdir())
    return base / f"ingest_{leaf}"


def resolve_dest(dest: str, local_name: str) -> tuple[str, str]:
    """返回 (target, leaf)；target 为空表示根目录单级。"""
    parts = [p for p in dest.strip("/").split("/") if p]
    if not parts:
        return "", local_name
    return "/".join(parts[:-1]), parts[-1]


def main() -> None:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("folder", help="本地图片/视频文件夹")
    p.add_argument("--dest", default="", help="PhotoPrism 目标路径，如 /学校/十八中/261112；省略则用本地文件夹名")
    p.add_argument("--keywords", default="", help="固定关键词，逗号分隔")
    p.add_argument("--labels", default="", help="固定标签，逗号分隔")
    p.add_argument("--no-vision", action="store_true", help="跳过视觉标注（默认执行）")
    p.add_argument("--convert", action="store_true", help="图片非 png/jpg/jpeg 时自动转 JPG 并覆盖原文件（先备份）")
    p.add_argument("--no-convert", action="store_true", help="图片非 png/jpg/jpeg 时直接停止，不提示")
    p.add_argument("--no-pdf", action="store_true", help="遇到 PDF 直接停止（默认仅首页转 JPG，原文件不动）")
    p.add_argument("--no-word", action="store_true", help="遇到 Word 直接停止（默认另存为 PDF 原件入库，不标注）")
    p.add_argument("--face-match", action="store_true", help="追加人脸比对（需 config/faces.json）")
    p.add_argument("--rules", default="", help="传给 batch_vision.py 的规则文件")
    p.add_argument("--vision-limit", type=int, default=0, help="只标注前 N 条")
    p.add_argument("--workers-write", type=int, default=2, help="写回并发，默认 2（避免限流）")
    p.add_argument("--verify", choices=["full", "sample", "none"], default="full")
    p.add_argument("--workdir", default="", help="中间文件目录，默认 <cwd>/ingest_<目标叶子目录>；cwd 在技能包内时自动改用活动工作区")
    p.add_argument("--dry-run", action="store_true", help="只打印步骤命令，不执行")
    p.add_argument("-h", "--help", action="store_true")
    a = p.parse_args()
    if a.help:
        print(__doc__)
        return

    src = Path(a.folder).expanduser().resolve()
    if not src.is_dir():
        raise SystemExit(f"不是文件夹: {src}")

    if "\\" in a.dest or ":/" in a.dest or ":\\" in a.dest:
        raise SystemExit(
            "--dest 被识别为本地绝对路径（Git Bash 会把开头的 / 转成盘符路径）。"
            "请改用相对写法，例如 --dest 学校/十八中/261112 或 --dest 研学"
        )
    target, leaf = resolve_dest(a.dest, src.name)
    workdir = resolve_workdir(a.workdir, leaf)
    if not a.dry_run:
        workdir.mkdir(parents=True, exist_ok=True)
    print(f"中间文件目录: {workdir}")
    manifest = workdir / "manifest.json"
    oss_report = workdir / "oss_upload.json"

    steps: list[tuple[str, list[str]]] = []
    if leaf != src.name:
        print(f"目标叶子目录: {leaf}（直接用 --leaf-name 指定，原文件不动，无需 staging 复制）")

    def cmd(script: str, *args: str) -> list[str]:
        return [sys.executable, str(SCRIPTS / script), *args]

    tgt = ("--target", target) if target else ()
    leaf_arg = ("--leaf-name", leaf)
    check_args = ["check_images.py", str(src), *leaf_arg, "--out", str(manifest)]
    if a.convert:
        check_args.append("--convert")
    elif a.no_convert:
        check_args.append("--no-convert")
    if a.no_pdf:
        check_args.append("--no-pdf")
    if a.no_word:
        check_args.append("--no-word")
    steps.append(("验纯", cmd(*check_args)))
    steps.append(("上传 OSS", cmd("upload_to_oss.py", str(src), *tgt, *leaf_arg,
                                 "--manifest", str(manifest), "--out", str(oss_report))))
    steps.append(("索引", cmd("pp_write_manifest.py", "--manifest", str(manifest), *tgt, "--index-only")))

    if not a.no_vision:
        vargs = ["--manifest", str(manifest), *tgt]
        if a.rules:
            vargs += ["--rules", a.rules]
        if a.vision_limit:
            vargs += ["--limit", str(a.vision_limit)]
        steps.append(("视觉标注", cmd("batch_vision.py", *vargs)))

    if a.keywords or a.labels:
        targs = ["--manifest", str(manifest)]
        if a.keywords:
            targs += ["--keywords", a.keywords]
        if a.labels:
            targs += ["--labels", a.labels]
        steps.append(("追加固定词", cmd("add_tags.py", *targs)))

    if a.face_match:
        steps.append(("人脸比对", cmd("face_match.py", "--manifest", str(manifest), *tgt)))

    steps.append((
        "写回 PhotoPrism",
        cmd("pp_write_manifest.py", "--manifest", str(manifest), *tgt,
            "--write", "--workers", str(a.workers_write), "--verify", a.verify),
    ))

    if a.dry_run:
        for name, argv in steps:
            print(f"[dry-run] {name}: {' '.join(argv)}")
        return

    report = {"source": str(src), "dest": a.dest or leaf, "target": target, "leaf": leaf,
              "manifest": str(manifest), "steps": []}
    for name, argv in steps:
        print(f"==> {name}")
        # 验纯步骤在未指定 --convert/--no-convert 时可能需要交互确认，不捕获输出/输入
        interactive_check = name == "验纯" and not (a.convert or a.no_convert)
        res = subprocess.run(
            argv,
            capture_output=not interactive_check,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        out = (res.stdout or "").strip() if not interactive_check else ""
        if out:
            # 不转发 ossutil 命令行（含 OSS 路径），只转发结果摘要
            for line in out.splitlines():
                if not line.startswith("ossutil:"):
                    print(line)
        report["steps"].append({"step": name, "returncode": res.returncode})
        if res.returncode != 0:
            (workdir / "ingest_report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print((res.stderr or "").strip()[-2000:], file=sys.stderr)
            raise SystemExit(f"失败于步骤「{name}」，退出码 {res.returncode}；manifest 已保留可续跑")

    try:
        m = json.loads(manifest.read_text(encoding="utf-8"))
        report["count"] = m.get("count", 0)
    except (OSError, ValueError):
        pass
    (workdir / "ingest_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    docs = 0
    try:
        docs = sum(1 for x in json.loads(manifest.read_text(encoding="utf-8")).get("photos", [])
                   if x.get("skip_vision"))
    except (OSError, ValueError):
        pass
    note = f"（其中 Word 转 PDF {docs} 条不标注）" if docs else ""
    print(f"完成：{report.get('count', '?')} 条，标注={'否' if a.no_vision else '是'}{note}，报告 {workdir / 'ingest_report.json'}")


if __name__ == "__main__":
    main()
