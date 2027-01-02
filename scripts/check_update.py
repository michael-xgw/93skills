#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日首次调用检查 GitHub 远端更新并做保护性合并（Python 标准库 + curl）。

用 curl 走系统 Schannel 证书库，避免 Python 内置 certifi 过期导致 HTTPS 失败；
curl 默认校验证书，不关闭 SSL 验证。

策略：
- 每天最多实际请求一次 GitHub API（状态记在 config/.update_state.json）。
- 保护性合并：远端新增文件写入；本地未改动的已同步文件可更新；
  本地已修改的文件跳过并提示冲突；本地独有文件不删除。
- 永不覆盖/删除 config/credentials.env、config/up.env 及任何凭证/状态文件。
- 网络异常或 API 限流时静默跳过，不阻塞主流程。

用法：
  python scripts/check_update.py                # 每日首次自动检查并同步
  python scripts/check_update.py --force        # 强制检查（忽略当天去重）
  python scripts/check_update.py --dry-run -v   # 只预演，不写入
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
import sys
import urllib.parse
from pathlib import Path

REPO = "michael-xgw/93skills"
BRANCH = "main"
ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "config" / ".update_state.json"
API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
HEADERS = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "93skills-update-check",
}

# 永不覆盖、删除或同步的本地/远端路径
PROTECTED_PREFIXES = (
    "config/credentials.env",
    "config/up.env",
    "config/.update_state.json",
    "scripts/__pycache__/",
    "__pycache__/",
    ".git/",
)
PROTECTED_EXACT = {"config/credentials.env", "config/up.env", "config/.update_state.json"}


def is_protected(path: str) -> bool:
    p = path.replace("\\", "/").lstrip("/")
    if p.startswith("../") or ".." in p.split("/") or p.startswith("/"):
        return True
    if p in PROTECTED_EXACT or any(p.startswith(x) for x in PROTECTED_PREFIXES):
        return True
    name = p.split("/")[-1].lower()
    return name.endswith(".env") and not name.endswith(".example.env")


def sha256(data: bytes) -> str:
    """统一换行符后取 hash，避免 Windows CRLF 与远端 LF 被误判为本地改动。"""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def read_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE)


def curl_get(url: str, timeout: int = 15) -> bytes:
    cmd = ["curl", "-sS", "-f", "-m", str(timeout), "--retry", "2", "--retry-delay", "1"]
    for key, value in HEADERS.items():
        cmd += ["-H", f"{key}: {value}"]
    cmd.append(url)
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.decode("utf-8", "replace").strip()[:200])
    return res.stdout


def fetch_json(url: str, timeout: int = 15) -> dict | list:
    return json.loads(curl_get(url, timeout).decode("utf-8"))


def main() -> None:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--force", action="store_true", help="忽略当天去重，强制检查")
    p.add_argument("--dry-run", action="store_true", help="只预演不写入")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("-h", "--help", action="store_true")
    a = p.parse_args()
    if a.help:
        print(__doc__)
        return

    today = dt.date.today().isoformat()
    state = read_state()
    if not a.force and state.get("last_check_date") == today:
        if a.verbose:
            print(f"今日已检查过（{today}），跳过")
        return

    try:
        commits = fetch_json(
            f"{API}/repos/{REPO}/commits?sha={BRANCH}&per_page=1",
            timeout=12,
        )
        if not isinstance(commits, list) or not commits:
            raise ValueError("empty commits")
        remote_sha = commits[0]["sha"]
    except Exception as exc:  # noqa: BLE001
        if a.verbose:
            print(f"远端检查失败，跳过：{exc}", file=sys.stderr)
        return

    if not a.dry_run:
        state["last_check_date"] = today

    if remote_sha == state.get("remote_sha"):
        if not a.dry_run:
            write_state(state)
        if a.verbose:
            print("远端无更新")
        return

    try:
        tree = fetch_json(
            f"{API}/repos/{REPO}/git/trees/{BRANCH}?recursive=1",
            timeout=15,
        )
        entries = [x for x in tree.get("tree", []) if x.get("type") == "blob"]
    except Exception as exc:  # noqa: BLE001
        if a.verbose:
            print(f"文件树获取失败，跳过：{exc}", file=sys.stderr)
        return

    synced: dict[str, str] = state.get("synced_hashes", {})
    added, updated, conflicts, skipped = [], [], [], []

    for entry in entries:
        path = entry.get("path", "")
        if not path or is_protected(path):
            skipped.append(path)
            continue
        url = f"{RAW}/{REPO}/{remote_sha}/{urllib.parse.quote(path, safe='/')}"
        try:
            remote_data = curl_get(url)
        except Exception as exc:  # noqa: BLE001
            if a.verbose:
                print(f"下载失败 {path}: {exc}", file=sys.stderr)
            continue
        remote_hash = sha256(remote_data)
        local = ROOT / path
        if not local.exists():
            added.append((path, remote_data, remote_hash))
        else:
            local_hash = sha256(local.read_bytes())
            if local_hash == remote_hash:
                synced[path] = remote_hash  # 与远端一致时建立基线，便于后续自动更新
                continue
            baseline = synced.get(path)
            if baseline is None:
                # 本地已有但无同步基线：视为本地改动，不覆盖
                conflicts.append(path)
            elif local_hash == baseline:
                updated.append((path, remote_data, remote_hash))
            else:
                conflicts.append(path)

    if a.verbose:
        print(f"远端 {REPO}@{remote_sha[:8]} | 新增 {len(added)} 更新 {len(updated)} 冲突 {len(conflicts)} 受保护/跳过 {len(skipped)}")
        for c in conflicts:
            print(f"  跳过（本地已修改）: {c}")

    if not a.dry_run:
        for path, data, digest in added + updated:
            dest = ROOT / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            synced[path] = digest
        state["remote_sha"] = remote_sha
        state["synced_hashes"] = synced
        state["last_sync_at"] = dt.datetime.now().isoformat(timespec="seconds")
        state["last_result"] = {"added": len(added), "updated": len(updated), "conflicts": conflicts}
        write_state(state)

    if added or updated or conflicts:
        print(f"93skills 更新检查：新增 {len(added)}、更新 {len(updated)}" +
              (f"、跳过本地已修改 {len(conflicts)} 项" if conflicts else ""))


if __name__ == "__main__":
    main()
