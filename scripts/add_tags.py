#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在 batch_vision 之后、写入之前，给 manifest 中每张图整批追加固定的关键词/标签。

用途：用户要求「每张图都加某个关键词/标签」（如「全部加：餐台」）时，
不必再写一次性脚本。去重追加，重复运行安全（幂等）。

- keywords：逗号分隔字符串，去重后原样拼回。
- labels：对象数组 [{name, confidence, topicality}]，按 name 去重。
  PhotoPrism 写入时 Priority=round(topicality*100)、Uncertainty=round((1-confidence)*100)。
  用户强制指定的标签默认 confidence=1.0、topicality=0.9。
"""
import argparse
import json
from pathlib import Path


def split_kw(value: str) -> list[str]:
    out = []
    for chunk in value.replace("，", ",").replace("、", ",").split(","):
        k = chunk.strip()
        if k and k not in out:
            out.append(k)
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", required=True)
    p.add_argument("--keywords", default="", help="要追加的关键词，逗号分隔，如：餐台,非遗")
    p.add_argument("--labels", default="", help="要追加的标签名，逗号分隔，如：餐台,中荷")
    p.add_argument("--confidence", type=float, default=1.0, help="新增标签置信度，默认 1.0")
    p.add_argument("--topicality", type=float, default=0.9, help="新增标签主题度，默认 0.9")
    a = p.parse_args()

    path = Path(a.manifest).expanduser().resolve()
    data = json.loads(path.read_text(encoding="utf-8"))
    add_kw = split_kw(a.keywords)
    add_lb = [x.strip() for x in a.labels.replace("，", ",").split(",") if x.strip()]
    if not add_kw and not add_lb:
        raise SystemExit("未指定 --keywords 或 --labels")

    cnt_kw = cnt_lb = 0
    for item in data.get("photos", []):
        if add_kw:
            kw = split_kw(item.get("keywords", ""))
            before = len(kw)
            for k in add_kw:
                if k not in kw:
                    kw.append(k)
            if len(kw) != before:
                cnt_kw += 1
            item["keywords"] = ",".join(kw)
        if add_lb:
            labels = item.setdefault("labels", [])
            existing = {x.get("name") for x in labels if isinstance(x, dict)}
            hit = False
            for name in add_lb:
                if name not in existing:
                    labels.append({
                        "name": name,
                        "confidence": a.confidence,
                        "topicality": a.topicality,
                    })
                    hit = True
            if hit:
                cnt_lb += 1

    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"追加关键词到 {cnt_kw}/{len(data.get('photos', []))} 张 | "
          f"追加标签到 {cnt_lb}/{len(data.get('photos', []))} 张 | manifest={path}")


if __name__ == "__main__":
    main()
