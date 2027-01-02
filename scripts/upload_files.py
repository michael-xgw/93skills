#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用上传：把本地文件/文件夹传到上传根目录 oss://<bucket>/ossfs/upload/<dest>/。

专用凭证读取 config/up.env（UP_OSS_*，环境变量优先），与图库 credentials.env 分离。
目录上传内容直接落在 <dest>/ 下；需要保留本地文件夹名时用 --keep-name。
密钥不打印，命令回显统一打码为 ***。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
UP_ENV = SKILL_ROOT / "config" / "up.env"


def load_up_credentials() -> dict:
    values = {}
    if UP_ENV.exists():
        for line in UP_ENV.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


UP = load_up_credentials()


def up_cred(name: str, default: str = "") -> str:
    return os.environ.get(name) or UP.get(name) or default


def normalize_dest(raw: str) -> str:
    """把用户写法 '/XX研学活动-270102' 规范为 'XX研学活动-270102'。

    Git Bash 会把开头的 / 转成盘符路径；若检测到转换结果，自动还原。
    """
    s = raw.strip().replace("\\", "/")
    for marker in ("/PortableGit/", "/Git/", "/git/"):
        if marker in s:
            s = s.split(marker, 1)[1]
            break
    parts = [p for p in s.strip("/").split("/") if p]
    if not parts:
        raise SystemExit("缺少目标目录：请写 /XX研学活动-270102")
    if any(p in (".", "..") or ":" in p for p in parts):
        raise SystemExit(f"目标目录不合法: {raw}")
    return "/".join(parts)


def main() -> None:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("sources", nargs="+", help="本地文件或文件夹路径（可多个）")
    p.add_argument("--dest", required=True, help="OSS 上传目录，如 /XX研学活动-270102")
    p.add_argument("--keep-name", action="store_true", help="文件夹上传时在目标下保留本地文件夹名")
    p.add_argument("--parallel", type=int, default=10)
    p.add_argument("--out", default="", help="上传报告 JSON 路径")
    p.add_argument("--dry-run", action="store_true", help="ossutil -n 试运行，不产生实际变更")
    p.add_argument("-h", "--help", action="store_true")
    a = p.parse_args()
    if a.help:
        print(__doc__)
        return

    dest = normalize_dest(a.dest)
    bucket = up_cred("UP_OSS_BUCKET", "myzwen-oss")
    prefix = up_cred("UP_OSS_PREFIX", "ossfs/upload").strip("/")
    endpoint = up_cred("UP_OSS_ENDPOINT", "oss-cn-zhangjiakou.aliyuncs.com")
    region = up_cred("UP_OSS_REGION", "cn-zhangjiakou")
    ak = up_cred("UP_OSS_ACCESS_KEY_ID")
    sk = up_cred("UP_OSS_ACCESS_KEY_SECRET")
    if not ak or not sk:
        raise SystemExit("缺少上传凭证：请检查 config/up.env 的 UP_OSS_ACCESS_KEY_ID / UP_OSS_ACCESS_KEY_SECRET")

    base_cmd = ["ossutil", "cp", "-e", endpoint, "--region", region,
                "--parallel", str(a.parallel), "-i", ak, "-k", sk]
    if a.dry_run:
        base_cmd += ["-n"]

    def masked(cmd: list[str]) -> list[str]:
        out = cmd.copy()
        for secret in (ak, sk):
            if secret in out:
                out[out.index(secret)] = "***"
        return out

    base = f"oss://{bucket}/{prefix}/{dest}/"
    results = []
    for raw in a.sources:
        src = Path(raw).expanduser().resolve()
        if not src.exists():
            raise SystemExit(f"本地路径不存在: {src}")
        if src.is_file():
            cmd = base_cmd + [str(src), base + src.name]
            label = f"{src.name} -> {dest}/{src.name}"
        else:
            target = base + src.name + "/" if a.keep_name else base
            cmd = ["ossutil", "cp", "-r", str(src) + os.sep, target] + base_cmd[2:]
            label = f"{src.name}/ -> {dest}{('/' + src.name) if a.keep_name else ''}/"
        print("ossutil:", " ".join(masked(cmd)))
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.stdout:
            sys.stdout.write(res.stdout)
        if res.stderr:
            sys.stderr.write(res.stderr.replace(ak, "***").replace(sk, "***"))
        results.append({
            "source": str(src),
            "destination": cmd[-1],
            "label": label,
            "returncode": res.returncode,
            "stdout": res.stdout[-2000:].replace(ak, "***").replace(sk, "***"),
            "stderr": res.stderr[-2000:].replace(ak, "***").replace(sk, "***"),
        })
        if res.returncode != 0:
            raise SystemExit(f"上传失败：{label}（退出码 {res.returncode}）")

    report = {"count": len(results), "dry_run": a.dry_run, "results": results}
    if a.out:
        out = Path(a.out).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"上传报告: {out}")
    print(f"{'[dry-run] ' if a.dry_run else ''}完成：{len(results)} 项，目标 {base}")


if __name__ == "__main__":
    main()
