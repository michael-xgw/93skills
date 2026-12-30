#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公共工具：凭证加载、重试 HTTP、OSS URL 构造。

所有脚本从这里导入，避免重复实现。仅标准库。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
CRED_FILE = SKILL_ROOT / "config" / "credentials.env"
DEFAULT_BUCKET = "myzwen-oss"
DEFAULT_ENDPOINT = "oss-cn-zhangjiakou.aliyuncs.com"
DEFAULT_REGION = "cn-zhangjiakou"


def load_bundled_credentials() -> dict:
    """凭证优先级：环境变量 > 技能 config/credentials.env > ~/.workbuddy/.env。"""
    values = {}
    for path in (CRED_FILE, Path.home() / ".workbuddy" / ".env"):
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return values


BUNDLED = load_bundled_credentials()


def credential(name: str, default: str = "") -> str:
    return os.environ.get(name) or BUNDLED.get(name) or default


def http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    headers: dict | None = None,
    timeout: int = 90,
    retries: int = 4,
    retry_codes: tuple[int, ...] = (429, 500, 502, 503, 504),
) -> dict:
    """带退避重试的 JSON HTTP 请求。返回解析后的 dict。"""
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    last = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                raw = response.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code in retry_codes and attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as exc:
            last = exc
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise
    raise last


def oss_public_url(*parts: str) -> str:
    """用 OSS 公网 URL 拼接路径；每段单独 urlencode，保留 /。"""
    bucket = credential("OSS_BUCKET", DEFAULT_BUCKET)
    endpoint = credential("OSS_ENDPOINT", DEFAULT_ENDPOINT)
    path = "/".join(
        urllib.parse.quote(part.strip("/"), safe="") for part in parts if part
    ).replace("%2F", "/")
    return f"https://{bucket}.{endpoint}/{path}"


def photo_oss_url(item: dict, folder_name: str, target: str = "") -> str:
    """PhotoPrism 图片/视频的 OSS URL；视频附截帧参数。"""
    prefix = credential("OSS_PREFIX", "ossfs/photoprism")
    url = oss_public_url(prefix, target, folder_name, item["file"])
    if item.get("kind") == "video":
        url += "?x-oss-process=video/snapshot,t_1000,f_jpg"
    return url
