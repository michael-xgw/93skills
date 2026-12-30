#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按需人脸比对：仅当图片检测到清晰人脸时才调用比对，无人图直接跳过。

流程（省 token）：
  0) 预筛（0 次 API）：caption/keywords/labels 无人物线索 → 整条跳过
  1) 检测（1 次 API）：极简 prompt，问「有无清晰人脸」。无 → 结束，不再比对
  2) 粗筛（0 次 API）：按检测出的外貌描述 vs 头像库 desc，选 top-N 候选
  3) 精比（候选数 × 人脸数 次 API）：极简 prompt，头像 512px + 裁剪脸 512px

- 命中专名写入 keywords 与 face_matches 字段；不写 labels（专名非受控词表词）。
- 断点续跑：已有 face_matches 的条目跳过（--force 重跑）。
- 头像库：config/faces.json（key=专名，value={url, desc}）。

用法：
  python scripts/face_match.py --manifest <manifest.json> --target 中荷
  python scripts/face_match.py --manifest <m.json> --limit 3 --dry-run
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from common import credential, http_json, photo_oss_url

DEFAULT_FACES = Path(__file__).resolve().parents[1] / "config" / "faces.json"
DEFAULT_MODEL = "qwen3.7-flash"
DASHSCOPE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"

# 检测：无人脸必须明确返回 false，脚本据此跳过比对
DETECT_SYSTEM = (
    "你是人脸检测助手。只判断图中是否有清晰可识别的人脸（正脸或近正脸，五官可见）。"
    "若无人脸、人脸过小/模糊/背影/遮挡严重，返回 has_faces:false 且 faces 为空数组。"
    "有则输出每个人脸：box 为 0-1000 归一化整数坐标 [x1,y1,x2,y2]，desc 为简短外貌描述"
    "（性别、大致年龄、发型、是否戴眼镜）。只输出 JSON，不要额外文字："
    '{"has_faces":true,"faces":[{"box":[x1,y1,x2,y2],"desc":"...","confidence":0.9}]}'
)

# 精比：极简 prompt，不带标注规则
COMPARE_SYSTEM = (
    "判断两张图是否为同一人。以面部特征为准，发型、衣着、眼镜变化不影响判断。"
    "不确定一律判 false。只输出 JSON："
    '{"match":true,"evidence":"一句话依据"}'
)

# 预筛人物线索词
PERSON_HINTS = (
    "单人", "双人", "多人", "团体", "合影", "亲子", "外国人", "儿童", "少年",
    "授课", "体验", "参观", "进校园", "聚会", "手作", "人物", "人像", "讲座", "对话",
)

# 粗筛特征词典
FEATURE_DICT = {
    "gender": {"男": ("男", "男性", "男士", "先生"), "女": ("女", "女性", "女士")},
    "glasses": {"有": ("眼镜", "镜框"), "无": ("无眼镜", "不戴眼镜")},
    "age": {"老年": ("老年", "老人", "花白", "白发"), "中年": ("中年",),
            "青年": ("青年", "年轻"), "儿童": ("儿童", "小孩", "孩子")},
    "hair": {"偏分": ("偏分",), "短发": ("短发",), "长发": ("长发",),
             "光头": ("光头", "秃"), "马尾": ("马尾",), "卷发": ("卷发",)},
}


class RateLimiter:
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


def load_faces(path: Path) -> dict[str, dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    faces = {k: v for k, v in data.items() if not k.startswith("_") and isinstance(v, dict)}
    if not faces:
        raise SystemExit(f"头像库为空: {path}")
    for name, meta in faces.items():
        if not meta.get("url"):
            raise SystemExit(f"头像 {name} 缺少 url")
    return faces


def parse_json(text: str) -> dict:
    text = re.sub(r"^\s*```(?:json)?|```\s*$", "", text.strip())
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型返回中未找到 JSON 对象")
    return json.loads(text[start:end + 1])


def chat_json(images: list[str], system: str, model: str, api_key: str,
              limiter: RateLimiter, max_tokens: int = 500) -> dict:
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                *[{"type": "image_url", "image_url": {"url": u}} for u in images],
                {"type": "text", "text": "只输出 JSON，不要额外文字。"},
            ]},
        ],
        "temperature": 0.05,
        "max_tokens": max_tokens,
        "enable_thinking": False,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "93skills-face/1.0",
    }
    last = None
    for attempt in range(4):
        limiter.wait()
        try:
            result = http_json(DASHSCOPE_URL, method="POST", body=body,
                               headers=headers, timeout=120, retries=1)
            content = result["choices"][0]["message"]["content"]
            if isinstance(content, list):
                content = "".join(x.get("text", "") for x in content if isinstance(x, dict))
            parsed = parse_json(content)
            if not isinstance(parsed, dict):
                raise ValueError("模型返回不是 JSON 对象")
            return parsed
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < 3:
                time.sleep(2 * (attempt + 1))
                continue
            raise
    raise last


def image_size(url: str, cache: dict) -> tuple[int, int]:
    """取原图宽高（OSS image/info），带缓存。失败返回 (0,0)。"""
    base = url.split("?")[0]
    if base in cache:
        return cache[base]
    result = (0, 0)
    try:
        info_url = base + "?x-oss-process=image/info"
        with urllib.request.urlopen(info_url, timeout=30) as resp:
            info = json.load(resp)
        w = int(info.get("ImageWidth", {}).get("value", 0))
        h = int(info.get("ImageHeight", {}).get("value", 0))
        result = (w, h)
    except Exception:  # noqa: BLE001
        pass
    cache[base] = result
    return result


def crop_face_url(base_url: str, box: list, w: int, h: int, pad: float = 0.2) -> str:
    """0-1000 归一化框 → OSS crop + resize,w_512。图片尺寸未知时返回 None。"""
    if not w or not h or len(box) != 4:
        return ""
    try:
        x1, y1, x2, y2 = [float(v) for v in box]
    except (TypeError, ValueError):
        return ""
    bw, bh = x2 - x1, y2 - y1
    if bw <= 0 or bh <= 0:
        return ""
    x1 -= bw * pad
    y1 -= bh * pad
    x2 += bw * pad
    y2 += bh * pad
    px1 = max(0, int(x1 / 1000 * w))
    py1 = max(0, int(y1 / 1000 * h))
    pw = min(w - px1, max(10, int((x2 - x1) / 1000 * w)))
    ph = min(h - py1, max(10, int((y2 - y1) / 1000 * h)))
    if pw <= 0 or ph <= 0:
        return ""
    proc = f"image/crop,x_{px1},y_{py1},w_{pw},h_{ph}/resize,w_512"
    return base_url.split("?")[0] + "?x-oss-process=" + proc


def avatar_url(url: str) -> str:
    return url.split("?")[0] + "?x-oss-process=image/resize,w_512"


def has_person_hint(item: dict) -> bool:
    text = " ".join(str(item.get(k) or "") for k in ("caption", "keywords"))
    text += " " + " ".join(str(l.get("name") or "") for l in (item.get("labels") or []))
    return any(h in text for h in PERSON_HINTS)


def extract_features(desc: str) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for dim, groups in FEATURE_DICT.items():
        found = set()
        for label, words in groups.items():
            if any(word in desc for word in words):
                found.add(label)
        if found:
            out[dim] = found
    return out


def coarse_score(face_desc: str, avatar_desc: str) -> float:
    f, a = extract_features(face_desc), extract_features(avatar_desc)
    score = 0.0
    for dim in FEATURE_DICT:
        fs, as_ = f.get(dim, set()), a.get(dim, set())
        if not fs and not as_:
            continue
        if fs & as_:
            score += 2.0
        elif fs and as_:
            score -= 1.0
    return score


def pick_candidates(faces: list[dict], faces_db: dict[str, dict], max_n: int) -> list[str]:
    if len(faces_db) <= max_n:
        return list(faces_db)
    desc = " ".join(str(f.get("desc") or "") for f in faces)
    scored = [(coarse_score(desc, m.get("desc", "")), name)
              for name, m in faces_db.items()]
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = [name for score, name in scored if score > 0][:max_n]
    return picked or [name for _, name in scored[:max_n]]


def write_manifest(output: Path, data: dict) -> None:
    tmp = output.with_suffix(output.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(output)


def append_keywords(old: str, names: list[str]) -> str:
    parts = [x.strip() for x in str(old or "").split(",") if x.strip()]
    for name in names:
        if name not in parts:
            parts.append(name)
    return ",".join(parts)


def main() -> None:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--manifest", required=True)
    p.add_argument("--faces", default=str(DEFAULT_FACES), help="头像库 JSON 路径")
    p.add_argument("--target", default="")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--rps", type=float, default=5.0)
    p.add_argument("--max-candidates", type=int, default=3)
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

    faces_db = load_faces(Path(args.faces).expanduser().resolve())
    photos = data.get("photos") or []
    pending = [x for x in photos if args.force or "face_matches" not in x]
    if args.limit:
        pending = pending[:args.limit]

    print(f"头像库 {len(faces_db)} 人 | 候选上限 {args.max_candidates} | "
          f"待处理 {len(pending)}/{len(photos)} | 模型 {args.model}")
    if args.dry_run:
        for item in pending:
            print(f"[dry-run] {item['file']} | 人物线索={has_person_hint(item)}")
        return

    api_key = credential("BAILIAN_API_KEY")
    if not api_key:
        raise SystemExit("缺少 BAILIAN_API_KEY")
    limiter = RateLimiter(args.rps)
    size_cache: dict[str, tuple[int, int]] = {}
    results: dict[str, dict] = {}
    failures: dict[str, str] = {}
    write_lock = threading.Lock()
    stats = {"skipped_no_hint": 0, "skipped_no_face": 0, "compared": 0, "matched": 0}
    stats_lock = threading.Lock()
    done = 0

    def task(item: dict) -> tuple[str, dict | None, str]:
        try:
            # 0) 预筛：无人物线索直接跳过（0 次 API）
            if not has_person_hint(item):
                return item["file"], {"face_matches": [], "face_scan": "no_hint"}, "no_hint"

            base_url = photo_oss_url(item, folder, args.target)
            # 检测统一缩放，避免大图降级
            sep = "&" if "?" in base_url else "?"
            detect_url = base_url + sep + "x-oss-process=image/resize,w_1600"

            # 1) 检测：无人脸直接结束，不再比对
            # 多人合影人脸多，描述长，max_tokens 需放宽，避免 JSON 截断
            det = chat_json([detect_url], DETECT_SYSTEM, args.model, api_key, limiter, 2000)
            faces = [f for f in (det.get("faces") or []) if isinstance(f, dict)]
            if not det.get("has_faces") or not faces:
                return item["file"], {"face_matches": [], "face_scan": "no_face"}, "no_face"

            # 2) 粗筛候选
            candidates = pick_candidates(faces, faces_db, args.max_candidates)

            # 3) 精比：头像 512 + 裁剪脸 512，极简 prompt
            w, h = image_size(base_url, size_cache)
            matches: list[dict] = []
            compared = 0
            for face in faces:
                crop = crop_face_url(base_url, face.get("box") or [], w, h)
                if not crop:
                    continue
                for name in candidates:
                    compared += 1
                    try:
                        res = chat_json([avatar_url(faces_db[name]["url"]), crop],
                                        COMPARE_SYSTEM, args.model, api_key, limiter, 200)
                        if res.get("match"):
                            matches.append({
                                "name": name,
                                "evidence": str(res.get("evidence") or "").strip(),
                                "box": face.get("box"),
                            })
                    except Exception:  # noqa: BLE001
                        continue  # 单比对失败不影响整条

            result = {
                "face_matches": matches,
                "face_scan": {"faces": len(faces), "candidates": candidates,
                              "compared": compared},
            }
            if matches:
                names = sorted({m["name"] for m in matches})
                result["keywords"] = append_keywords(item.get("keywords"), names)
            return item["file"], result, "matched" if matches else "no_match"
        except Exception as exc:  # noqa: BLE001
            return item["file"], None, str(exc)

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(task, item): item["file"] for item in pending}
        for future in as_completed(futures):
            name, result, status = future.result()
            if result is None:
                failures[name] = status
                print(f"FAIL {name}: {status}", file=sys.stderr)
            else:
                results[name] = result
                done += 1
                with stats_lock:
                    if status == "no_hint":
                        stats["skipped_no_hint"] += 1
                    elif status == "no_face":
                        stats["skipped_no_face"] += 1
                    elif status == "matched":
                        stats["matched"] += 1
                    fs = result.get("face_scan")
                    stats["compared"] += int(fs.get("compared", 0)) if isinstance(fs, dict) else 0
                hit = [m["name"] for m in result.get("face_matches", [])] or []
                print(f"OK [{done}/{len(pending)}] {name} | {status} | 命中={hit}")
            with write_lock:
                for item in photos:
                    if item["file"] in results:
                        item.update(results[item["file"]])
                write_manifest(output, data)

    print(f"完成 {len(results)} | 失败 {len(failures)} | 统计 {stats} | manifest {output}")
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
