# 图库非常规入库 Playbook

常规入库优先用 `scripts/ingest.py`（见主 SKILL.md）。以下两类非常规场景按需执行。

## 目录改名 / 删除后的元数据恢复

图库目录改名（如 `93场馆` → `93环境`）或旧图被彻底删除后，PhotoPrism 按文件 hash 去重，
仅把文件复制到新目录不会生成新记录，标注会丢失。按此顺序恢复（API 细节见 `photoprism_api.md`）：

1. **删除前先备份**每张图的 `file` / `caption` / `Details.Keywords` / `Labels`，存为 JSON。
2. 旧记录归档 + 彻底删除（需管理员权限，且必须二次确认）。
3. `POST /api/v1/index` 重新索引新目录；索引异步，轮询 `path:<完整路径>` 到预期数量。
4. 按相对文件名匹配新 UID，`PUT` 写回 Caption/Keywords（`Details.PhotoID` 必须等于照片 DB ID）、
   `POST` 写回各 Label。参考实现：`scripts/restore_93env.py`。
5. **验证必须用单张详情接口** `/api/v1/photos/<uid>`；列表接口不返回 `Details.Keywords` 与 `Labels`，会假阴性。

写回较重，务必用 ≤2 并发、每次 PUT/label 后短暂休眠、对 429/5xx 退避重试，否则会中途限流。

## 同一批图部分 hash 去重（跨目录重复图）

若这批图有部分已在**其他目录**建过记录（如院子批里 14 张此前已在 `雪景`/`门口`），
PhotoPrism 按 hash 去重，新目录只会索引出未重复的那些（如 31 张只索引 17 张）。
不要试图删旧记录重建，改为「新记录走标准写回 + 去重记录写回到旧 UID 并合并」：

1. 对比 manifest 文件名与 `<target>/<文件夹名>` 已索引文件名，拆成两个子 manifest：
   `manifest_new.json`（新记录）与 `manifest_dedup.json`（去重记录）。
2. 新记录子 manifest 走 `pp_write_manifest.py --write --workers 2 --verify full`。
3. 去重记录：对全库分页扫描（`GET /api/v1/photos?count=1000&offset=N&order=newest`）
   按文件名末段建立 `name → UID` 映射，写回前**逐个试探详情接口** `/api/v1/photos/<uid>` 确认可用
   （索引期间的列表 UID 可能已失效、详情返回 404，须用最新扫描值）。
4. 对去重 UID 写回时：Caption 用本批标注覆盖；Keywords 必须**合并保留原值**（雪景原有词不丢），
   再追加本批词与固定词（如「院子」）；Labels 逐个 `POST .../label` 追加、跳过已存在的。
   不可用本批 manifest 直接整包覆盖——会抹掉旧目录语义。
5. 最终全量回读用最新 `name → UID` 映射逐个查详情，核对 caption / 完整 keywords / 完整 labels /
   固定 label+keyword 四项；不要用列表接口核对 Keywords/Labels（会假阴性）。

这样处理后，图在 PhotoPrism 中仍归原路径（雪景/门口），但按固定 label/keyword 搜索能全部命中本批。
向用户说明这一点，避免其以为图片已物理移动到新目录。
