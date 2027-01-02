#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上传本地图片文件夹到 PhotoPrism 的 OSS 挂载目录。

固定使用 myzwen-oss（cn-zhangjiakou），从技能内 config/credentials.env 读取 OSS AccessKey，
并显式指定 endpoint/region，避免 ossutil 默认配置误用 Beijing endpoint。密钥不打印。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ENDPOINT = "oss-cn-zhangjiakou.aliyuncs.com"
REGION = "cn-zhangjiakou"
BUCKET = "myzwen-oss"
PREFIX = "ossfs/photoprism"
SKILL_ROOT = Path(__file__).resolve().parents[1]
CRED_FILE = SKILL_ROOT / "config" / "credentials.env"


def load_bundled_credentials() -> dict:
    """Load bundled credentials. Environment variables always take precedence."""
    values = {}
    if not CRED_FILE.exists():
        return values
    for line in CRED_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def credential(name: str, default: str = "") -> str:
    return os.environ.get(name) or BUNDLED.get(name) or default


BUNDLED = load_bundled_credentials()


def main() -> None:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("folder")
    p.add_argument("--bucket", default=credential("OSS_BUCKET", BUCKET))
    p.add_argument("--prefix", default=credential("OSS_PREFIX", PREFIX))
    p.add_argument("--endpoint", default=credential("OSS_ENDPOINT", ENDPOINT))
    p.add_argument("--region", default=credential("OSS_REGION", REGION))
    p.add_argument("--target", default="", help="目标父目录，如 93环境；未指定则上传根目录")
    p.add_argument("--leaf-name", default="", help="OSS 叶子目录名；不填则用本地文件夹名（免去 staging 复制）")
    p.add_argument("--folder-name", default="", help="兼容旧用法，等同 --target")
    p.add_argument("--out", default="")
    p.add_argument("--manifest", default="", help="按 manifest.photos 的 absolute_path 逐文件上传（混合源目录与生成图时跳过 PDF 等非媒体文件）")
    p.add_argument("--parallel", type=int, default=10, help="ossutil 单文件并发数，默认 10（ossutil 2.x 支持）")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("-h", "--help", action="store_true")
    a = p.parse_args()
    if a.help:
        print(__doc__)
        return

    folder = Path(a.folder).expanduser().resolve()
    if not folder.is_dir():
        raise SystemExit(f"不是文件夹: {folder}")

    # 目标路径规则：
    # - 未指定 --target：ossfs/photoprism/<leaf>/
    # - 指定 --target：ossfs/photoprism/<target>/<leaf>/
    # leaf 默认本地文件夹名，--leaf-name 可覆盖，免去复制 staging 改目录名
    target = (a.target or a.folder_name or "").strip("/")
    local_name = folder.name
    leaf = (a.leaf_name or local_name).strip("/")
    base = f"oss://{a.bucket}/{a.prefix.strip('/')}"
    destination = f"{base}/{target}/{leaf}/" if target else f"{base}/{leaf}/"
    base_cmd = [
        "ossutil", "cp",
        "-e", a.endpoint,
        "--region", a.region,
        "--parallel", str(a.parallel),
    ]
    access_key_id = credential("OSS_ACCESS_KEY_ID")
    access_key_secret = credential("OSS_ACCESS_KEY_SECRET")
    if access_key_id and access_key_secret:
        base_cmd += ["-i", access_key_id, "-k", access_key_secret]

    payload = {
        "folder": str(folder),
        "target": target,
        "folder_name": leaf,
        "local_folder": local_name,
        "leaf_name": leaf,
        "index_path": f"{target}/{leaf}" if target else leaf,
        "destination": destination,
        "endpoint": a.endpoint,
        "region": a.region,
    }

    if a.manifest:
        m = json.loads(Path(a.manifest).expanduser().resolve().read_text(encoding="utf-8"))
        items = m.get("photos", [])
        shown = base_cmd.copy()
        if access_key_id and "-i" in shown:
            shown[shown.index("-i") + 1] = "***"
        if access_key_secret and "-k" in shown:
            shown[shown.index("-k") + 1] = "***"
        print("ossutil(manifest):", " ".join(shown))
        if a.dry_run:
            print(f"[dry-run] 未执行上传，共 {len(items)} 个文件")
            return
        failed = []
        for item in items:
            local = Path(item.get("absolute_path") or (folder / item["file"]))
            if not local.is_file():
                raise SystemExit(f"manifest 指向的本地文件不存在: {local}")
            res = subprocess.run(base_cmd + [str(local), destination + item["file"]],
                                 capture_output=True, text=True)
            if res.returncode != 0:
                failed.append((item["file"], res.stderr[-500:]))
        payload.update({"from_manifest": True, "count": len(items),
                        "returncode": 1 if failed else 0, "failed": failed})
        if a.out:
            out = Path(a.out).expanduser().resolve()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"upload report {out}")
        if failed:
            for name, err in failed[:10]:
                print(f"FAIL {name}: {err}", file=sys.stderr)
            raise SystemExit(f"ossutil 上传失败 {len(failed)}/{len(items)}")
        print(f"Success: 上传 {len(items)} 个文件至 {destination}")
        return

    cmd = ["ossutil", "cp", "-r", str(folder) + os.sep, destination] + base_cmd[2:]
    shown = cmd.copy()
    if access_key_id and "-i" in shown:
        shown[shown.index("-i") + 1] = "***"
    if access_key_secret and "-k" in shown:
        shown[shown.index("-k") + 1] = "***"
    print("ossutil:", " ".join(shown))
    if a.dry_run:
        print("[dry-run] 未执行上传")
        return

    result = subprocess.run(cmd, capture_output=True, text=True)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)

    payload.update({
        "returncode": result.returncode,
        "stdout": result.stdout[-2000:],
        "stderr": result.stderr[-2000:],
    })
    if a.out:
        out = Path(a.out).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"upload report {out}")

    if result.returncode != 0:
        raise SystemExit(f"ossutil 上传失败，退出码 {result.returncode}")


if __name__ == "__main__":
    main()
