#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按 manifest 写入 PhotoPrism Caption / Keywords / Labels，回读验证。

并发写入不同 UID；标签逐条 POST（PhotoPrism 无批量加标签接口）。
token 从环境变量 PP_API_TOKEN 或 config/credentials.env 读取，不打印。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from common import BUNDLED, credential, http_json

ORIGIN = (credential("PP_ORIGIN") or "https://s.myzwen.com").rstrip("/")


def token() -> str:
    value = credential("PP_API_TOKEN").strip()
    if not value:
        raise SystemExit("缺少 PP_API_TOKEN")
    return value


HEADERS = {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "User-Agent": "93skills/3.1",
}


def api(method: str, path: str, body: dict | None = None, timeout: int = 90) -> dict:
    headers = dict(HEADERS)
    headers["Authorization"] = f"Bearer {token()}"
    return http_json(ORIGIN + path, method=method, body=body, headers=headers, timeout=timeout)


def _paged_photos(path_template: str, page_size: int = 1000, max_pages: int = 100) -> list:
    all_items = []
    for page in range(max_pages):
        batch = api("GET", path_template.format(count=page_size, offset=page * page_size))
        if not batch:
            break
        all_items.extend(batch)
        if len(batch) < page_size:
            break
    return all_items


def find_photos(search_path: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    q = urllib.parse.quote(f"path:{search_path}")
    try:
        items = _paged_photos(f"/api/v1/photos?count={{count}}&offset={{offset}}&q={q}")
    except urllib.error.HTTPError:
        items = []
    for x in items:
        name = (x.get("FileName") or "").split("/")[-1]
        if name and x.get("UID"):
            mapping[name] = x["UID"]

    if not mapping:
        prefix = search_path.rstrip("/") + "/"
        items = _paged_photos("/api/v1/photos?count={count}&offset={offset}&order=newest")
        for x in items:
            file_name = x.get("FileName") or ""
            if not file_name.startswith(prefix):
                continue
            name = file_name[len(prefix):].split("/")[-1]
            if name and x.get("UID"):
                mapping[name] = x["UID"]
    return mapping


def index(search_path: str) -> None:
    res = api("POST", "/api/v1/index", {"path": search_path, "rescan": True})
    print(f"index: {res.get('message') or res}")


def keywords_list(value: str) -> list[str]:
    out = []
    for chunk in value.replace("，", ",").replace("、", ",").split(","):
        k = chunk.strip()
        if k and k not in out:
            out.append(k)
    return out


def write_one(item: dict, uid: str, verify: str) -> tuple[str, str]:
    detail = api("GET", f"/api/v1/photos/{uid}")
    photo_id = detail.get("ID")
    if not photo_id:
        return "", f"照片 {uid} 缺少 ID"

    skip_vision = bool(item.get("skip_vision"))
    want_kws = keywords_list(item.get("keywords", ""))
    if skip_vision:
        # Word 转 PDF 原件：保留 PhotoPrism 自动提取的关键词，仅追加固定词，Caption 留空
        existing_kws = keywords_list((detail.get("Details") or {}).get("Keywords") or "")
        for k in existing_kws:
            if k not in want_kws:
                want_kws.append(k)

    payload = {
        "Title": detail.get("Title") or "",
        "TitleSrc": "manual",
        "Caption": item["caption"],
        "CaptionSrc": "manual",
        "Details": {
            "PhotoID": photo_id,
            "Keywords": ", ".join(want_kws),
            "KeywordsSrc": "manual",
        },
    }
    existing_labels = {(x.get("Label") or {}).get("Name") for x in (detail.get("Labels") or [])}
    to_add = [x for x in item["labels"] if x.get("name") not in existing_labels]

    api("PUT", f"/api/v1/photos/{uid}", payload)
    for lab in to_add:
        conf = float(lab.get("confidence", 0.8))
        top = float(lab.get("topicality", 0.8))
        api("POST", f"/api/v1/photos/{uid}/label", {
            "Name": lab["name"],
            "Priority": int(round(top * 100)),
            "Uncertainty": int(round((1 - conf) * 100)),
        })

    cap_ok = kw_ok = lab_ok = True
    if verify != "none":
        check = verify == "full" or (verify == "sample" and hash(uid) % 10 == 0)
        if check:
            v = api("GET", f"/api/v1/photos/{uid}")
            vcap = v.get("Caption") or ""
            vkw = (v.get("Details") or {}).get("Keywords") or ""
            vlabels = {(x.get("Label") or {}).get("Name") for x in (v.get("Labels") or [])}
            expected = {x["name"] for x in item["labels"]}
            cap_ok = vcap == item["caption"]
            want_set = set(keywords_list(item.get("keywords", "")))
            got_set = set(keywords_list(vkw))
            kw_ok = want_set.issubset(got_set) if skip_vision else want_set == got_set
            lab_ok = expected.issubset(vlabels)

    return (
        f"OK {item['file']:<40s} uid={uid} labels+{len(to_add)} "
        f"caption={cap_ok} keywords={kw_ok} labels={lab_ok}",
        "",
    )


def main() -> None:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--manifest", required=True)
    p.add_argument("--target", default="")
    p.add_argument("--folder-name", default="", help="兼容旧用法")
    p.add_argument("--index", action="store_true")
    p.add_argument("--index-only", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--write", action="store_true")
    p.add_argument("--workers", type=int, default=4, help="并发写 UID 数，默认 4")
    p.add_argument("--verify", choices=["full", "sample", "none"], default="full",
                   help="回读验证策略；sample 抽 10%%，none 不验证")
    p.add_argument("-h", "--help", action="store_true")
    a = p.parse_args()
    if a.help:
        print(__doc__)
        return

    data = json.loads(Path(a.manifest).expanduser().resolve().read_text(encoding="utf-8"))
    target = (a.target or a.folder_name or "").strip("/")
    local_name = Path(data.get("folder", "")).name
    search_path = f"{target}/{local_name}" if target else local_name

    if a.index or a.index_only:
        index(search_path)
    if a.index_only:
        return

    photos = data.get("photos") or []
    missing = [x for x in photos
               if not x.get("skip_vision") and (not x.get("caption") or not x.get("labels"))]
    if missing:
        raise SystemExit(f"manifest 有 {len(missing)} 张图缺少 caption 或 labels，拒绝写入")

    mapping = find_photos(search_path)
    not_found = [x["file"] for x in photos if x["file"] not in mapping]
    if not_found:
        raise SystemExit("以下文件未找到 UID:\n" + "\n".join(not_found))

    seen_uids: dict[str, str] = {}
    deduped = []
    for item in photos:
        uid = mapping[item["file"]]
        if uid in seen_uids:
            print(f"跳过堆叠/重复 UID {uid}: {item['file']}")
            continue
        seen_uids[uid] = item["file"]
        deduped.append(item)
    photos = deduped

    if a.dry_run or not a.write:
        for item in photos:
            uid = mapping[item["file"]]
            print(f"[dry-run] {item['file']} -> {uid}")
            print(f"  Caption: {item['caption']}")
            print(f"  Keywords: {item.get('keywords','')}")
            print(f"  Labels: {[x['name'] for x in item['labels']]}")
        return

    ok_count = 0
    errors = []
    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
        futures = {
            pool.submit(write_one, item, mapping[item["file"]], a.verify): item["file"]
            for item in photos
        }
        for future in as_completed(futures):
            name = futures[future]
            try:
                line, err = future.result()
                if err:
                    errors.append(f"{name}: {err}")
                    print(f"FAIL {name}: {err}", file=sys.stderr)
                else:
                    ok_count += 1
                    print(line)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {exc}")
                print(f"FAIL {name}: {exc}", file=sys.stderr)

    print(f"写入完成 {ok_count}/{len(photos)} | 失败 {len(errors)} | verify={a.verify}")
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
