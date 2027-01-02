#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按 vision_prompts 规则批量生成 caption / keywords / labels 并写回 manifest。

- 模型：百炼 qwen3.7-flash 原生多模态 /chat/completions
- 图片用 OSS 公网 URL，视频用 OSS 视频截帧 URL
- 受控词表校验；断点续跑；增量写回；并发 + RPS 限流
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from common import credential, http_json, photo_oss_url

DEFAULT_RULES = Path(__file__).resolve().parents[1] / "references" / "vision_prompts_v1.5.yml"
DEFAULT_MODEL = "qwen3.7-flash"
DASHSCOPE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"


class RateLimiter:
    """简单令牌桶：控制每秒 API 请求数。"""

    def __init__(self, rps: float):
        self.interval = 1.0 / rps if rps > 0 else 0
        self.lock = threading.Lock()
        self.next_at = 0.0

    def wait(self) -> None:
        if not self.interval:
            return
        with self.lock:
            now = time.monotonic()
            if now < self.next_at:
                time.sleep(self.next_at - now)
            self.next_at = max(now, self.next_at) + self.interval


def parse_rules(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    blocks = {}
    heads = list(re.finditer(r"(?m)^  - Type:\s*(\w+)\s*$", text))
    for idx, head in enumerate(heads):
        end = heads[idx + 1].start() if idx + 1 < len(heads) else len(text)
        block = text[head.end():end]
        fields = {}
        for field in re.finditer(r"(?m)^    (System|Prompt):\s*>-\s*$", block):
            lines = []
            for line in block[field.end():].splitlines():
                if line.startswith("      "):
                    lines.append(line[6:])
                elif not line.strip():
                    continue
                else:
                    break
            fields[field.group(1)] = "\n".join(lines).strip()
        blocks[head.group(1)] = fields
    return blocks


def extract_vocab(labels_prompt: str) -> set:
    vocab = set()
    match = re.search(r"name 只能从以下受控词表选择.*?：(.*?)专名白名单", labels_prompt, re.S)
    if match:
        for line in match.group(1).splitlines():
            if "：" in line:
                line = line.split("：", 1)[1]
            vocab.update(w.strip() for w in re.split(r"[、,，]", line.strip()) if w.strip())
    match = re.search(r"专名白名单[^\n]*\n(.+?)命中规则", labels_prompt, re.S)
    if match and "无（" not in match.group(1):
        vocab.update(w.strip() for w in re.split(r"[、,，]", match.group(1).strip()) if w.strip())
    return vocab


def build_system(cap: dict, lab: dict) -> str:
    return (
        cap.get("System", "") + "\n" + cap.get("Prompt", "")
        + "\n\n" + lab.get("System", "") + "\n" + lab.get("Prompt", "")
        + "\n\n同时输出 keywords：逗号分隔的关键词，建议为「专名 + 主题词 + 工艺/器物 + 空间」，"
          "只使用受控词表或专名白名单中的词，不要写编号或解释。\n"
          "只输出一个紧凑 JSON 对象，不要 Markdown 代码块：\n"
          '{"caption":"1到2句中文画面描述","keywords":"关键词1,关键词2",'
          '"labels":[{"name":"受控标签","confidence":0.9,"topicality":0.8}]}'
    )


def parse_json(text: str) -> dict:
    text = re.sub(r"^\s*```(?:json)?|```\s*$", "", text.strip())
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型返回中未找到 JSON 对象")
    return json.loads(text[start:end + 1])


def normalize(result: dict, vocab: set) -> dict:
    labels = []
    for lab in result.get("labels") or []:
        if not isinstance(lab, dict):
            continue
        name = str(lab.get("name") or "").strip()
        if not name or name not in vocab:
            continue
        try:
            conf = float(lab.get("confidence", 0.8))
            top = float(lab.get("topicality", 0.8))
        except (TypeError, ValueError):
            conf = top = 0.8
        labels.append({
            "name": name,
            "confidence": round(min(1.0, max(0.0, conf)), 2),
            "topicality": round(min(1.0, max(0.0, top)), 2),
        })
    return {
        "caption": str(result.get("caption") or "").strip(),
        "keywords": str(result.get("keywords") or "").strip(),
        "labels": labels,
    }


def call_api(image_url: str, system: str, model: str, api_key: str, limiter: RateLimiter) -> dict:
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": image_url}},
                {"type": "text", "text": "请按系统规则输出 JSON，不要额外文字。"},
            ]},
        ],
        "temperature": 0.05,
        "max_tokens": 700,
        "enable_thinking": False,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "93skills/3.1",
    }
    last = None
    for attempt in range(4):
        limiter.wait()
        try:
            result = http_json(DASHSCOPE_URL, method="POST", body=body, headers=headers, timeout=120, retries=1)
            content = result["choices"][0]["message"]["content"]
            if isinstance(content, list):
                content = "".join(x.get("text", "") for x in content if isinstance(x, dict))
            return parse_json(content)
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < 3:
                time.sleep(2 * (attempt + 1))
                continue
            raise
    raise last


def write_manifest(output: Path, data: dict) -> None:
    """原子写：先写临时文件再替换，避免中断损坏。"""
    tmp = output.with_suffix(output.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(output)


def main() -> None:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--manifest", required=True)
    p.add_argument("--target", default="")
    p.add_argument("--rules", default=str(DEFAULT_RULES))
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--rps", type=float, default=8.0, help="每秒最大 API 请求数，0 表示不限")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--out", default="")
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("-h", "--help", action="store_true")
    args = p.parse_args()
    if args.help:
        print(__doc__)
        return

    manifest = Path(args.manifest).expanduser().resolve()
    output = Path(args.out).expanduser().resolve() if args.out else manifest
    data = json.loads(manifest.read_text(encoding="utf-8"))
    folder = Path(data.get("folder", "")).name
    if not folder:
        raise SystemExit("manifest 缺少 folder 字段")

    rules = parse_rules(Path(args.rules).expanduser().resolve())
    cap, lab = rules.get("caption", {}), rules.get("labels", {})
    if not cap.get("System") or not lab.get("Prompt"):
        raise SystemExit(f"规则解析失败: {args.rules}")
    vocab = extract_vocab(lab["Prompt"])
    system = build_system(cap, lab)

    photos = data.get("photos") or []
    pending = [x for x in photos
               if not x.get("skip_vision") and (args.force or not x.get("caption") or not x.get("labels"))]
    if args.limit:
        pending = pending[:args.limit]

    print(f"规则受控词 {len(vocab)} | 模型 {args.model} | 待标注 {len(pending)}/{len(photos)}")
    if args.dry_run:
        for item in pending:
            print(f"[dry-run] {item['file']} -> {photo_oss_url(item, folder, args.target)}")
        return

    api_key = credential("BAILIAN_API_KEY")
    if not api_key:
        raise SystemExit("缺少 BAILIAN_API_KEY")
    limiter = RateLimiter(args.rps)
    results: dict[str, dict] = {}
    failures: dict[str, str] = {}
    write_lock = threading.Lock()
    done = 0

    def task(item: dict) -> tuple[str, dict | None, str]:
        try:
            url = photo_oss_url(item, folder, args.target)
            # 大图（>3MB）原图直传会让 qwen3.7-flash 降级为纯文本描述（非 JSON），
            # 脚本会把空结果当成功写入。统一加 OSS 缩放参数，强制模型按 JSON 输出。
            if item.get("kind") != "video" and item.get("size", 0) > 3 * 1024 * 1024:
                sep = "&" if "?" in url else "?"
                url += sep + "x-oss-process=image/resize,w_1600"
            raw = call_api(url, system, args.model, api_key, limiter)
            normalized = normalize(raw, vocab)
            if not normalized["caption"] and not normalized["labels"]:
                raise ValueError("模型返回空结果（疑似大图降级），已跳过")
            return item["file"], normalized, ""
        except Exception as exc:  # noqa: BLE001
            return item["file"], None, str(exc)

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(task, item): item["file"] for item in pending}
        for future in as_completed(futures):
            name, normalized, error = future.result()
            if error:
                failures[name] = error
                print(f"FAIL {name}: {error}", file=sys.stderr)
            else:
                results[name] = normalized
                done += 1
                print(f"OK [{done}/{len(pending)}] {name} labels={len(normalized['labels'])}")
            # 增量写回：每完成一条即时保存，崩溃可续跑
            with write_lock:
                for item in photos:
                    if item["file"] in results:
                        item.update(results[item["file"]])
                write_manifest(output, data)

    print(f"完成 {len(results)} | 失败 {len(failures)} | manifest {output}")
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
