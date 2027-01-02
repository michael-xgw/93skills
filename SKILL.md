---
name: 93skills
version: 3.5.9
description: 93号院团队内部技能包，覆盖知识库、图库、日常记录、上传四条流程。常用调用：「入库」+链接或文档 → 知识库；「入库」+文件夹路径或图片 → 图库（默认视觉标注，除非明确说「不标注」，一键编排 ingest.py；含 Word 时自动另存为 PDF 原件入库且不标注）；「记录」+工作/活动/事件描述 → 日常记录；「上传」+附件或文件/文件夹路径 +「至 /目录」→ OSS 上传根目录（独立 RAM 凭证 config/up.env）。知识库用 ima 连接器分类入库与检索；图库走验纯→OSS→PhotoPrism 索引→视觉标注→写回；日常记录写入腾讯文档「93日常记录」智能表格；上传走独立 RAM 直传 oss://myzwen-oss/ossfs/upload/。
agent_created: true
---

# 93skills — 知识库 / 图库 / 日常记录 / 上传

## 每日更新检查（每次调用最先执行）

每次调用本 skill 时，**先执行**一次远端更新检查（脚本按日期去重，每天只实际请求一次 GitHub API）：

```bash
python scripts/check_update.py
```

- 检查 `https://github.com/michael-xgw/93skills` 的 `main` 分支；有更新则**保护性合并**到本地：远端新增/更新文件写入，`config/credentials.env` 等凭证与状态文件永不覆盖，本地独有文件不删，本地已修改的文件跳过并提示冲突。
- 网络异常或 API 限流时静默跳过，不阻塞后续流程。
- 同步后若 `SKILL.md` 或规则文件被更新，按**更新后的本地内容**继续执行当前任务。
- 手动强制检查 `--force`；只预演 `--dry-run -v`。

## Overview

按**调用词 + 输入类型**命中：

| 顺序 | 调用方式                       | 输入                  | 技能动作                                                               |
| -- | -------------------------- | ------------------- | ------------------------------------------------------------------ |
| 1  | **知识库**：`入库` + 链接或文档       | 公众号/网页 URL、本地文档     | 分类后加入 ima「93号院知识库」；检索按时间倒序返回可点击来源                                  |
| 2  | **图库**：`入库` + 文件夹路径或图片     | 本地图片/视频文件夹          | 验纯 → OSS → PhotoPrism 索引 → **默认视觉标注** → 写回 Caption/Keywords/Labels |
| 3  | **日常记录**：`记录` + 工作/活动/事件描述 | 一段文字，可带图片/文档/URL 附件 | 写入腾讯文档「93日常记录」智能表格                                                 |
| 4  | **上传**：`上传` + 附件或文件/文件夹路径 + `至 /目录` | 任意本地文件或文件夹 | 用独立 RAM 凭证直传 `oss://myzwen-oss/ossfs/upload/<目录>/`，不索引、不标注                   |

> 简记：**入库**看“给的是什么”——链接/文档进知识库，文件夹/图片进图库（**默认标注，仅明确说「不标注」才跳过；Word 自动另存为 PDF 原件入库，不标注**）；**记录**专门写工作事件；**上传**只传 OSS 附件目录，不进 PhotoPrism。  
> CRM / 联系人业务已独立为 `93crm`，本包不再处理。

**删除操作安全规则（最高优先级，适用于全部流程；下文不再重复）：**

- 任何删除前必须先提醒用户确认，列出目标与范围，得到明确同意后才执行；用户未明确要求删除时**一律不执行**，需要清理时先给建议方案。
- **批量删除必须二次确认**：第一次列完整清单并警告不可逆，确认后再问一次，第二次明确同意才动手。禁止把多次单条删除拼成“一次批量”绕过确认。
- 删除包含归档（`archive`）、彻底删除（`delete`）、记录/标签/文件移除等一切不可逆动作。

默认目标：

- **知识库**：ima「93号院知识库」，分类与字段细节见 `references/knowledge_base.md`。
- **图库**：PhotoPrism `https://s.myzwen.com`；OSS 根 `oss://myzwen-oss/ossfs/photoprism/`；标注规则 `references/vision_prompts_v1.5.yml`。
- **日常记录**：腾讯文档「93日常记录」智能表格（`CambhkRlBelR` / `t1iYz3`），见 `references/daily_log.md`；文档附件存 OSS `oss://myzwen-oss/ossfs/files/<YYMM>/`。查看时用右侧浏览器打开完整链接（保留 `scene` / `tab` 参数）。
- **上传**：OSS `oss://myzwen-oss/ossfs/upload/<目录>/`，凭证单独存 `config/up.env`，与图库凭证隔离。

**上传目标路径规则（本地文件夹名作默认落目录；不同时用 `--leaf-name`，无需 staging 复制）：**

- 未指明上传目录：上传到 `oss://myzwen-oss/ossfs/photoprism/<本地文件夹名>/`，`--target` 留空。
- 指明目标且本地文件夹名即目标叶子目录：上传到 `oss://myzwen-oss/ossfs/photoprism/<父路径>/<本地文件夹名>/`，`--target <父路径>`。
- **目标叶子目录 ≠ 本地文件夹名**（如 `D:\新建文件夹` → `/场馆/场馆_汲古阁/`）：`check_images.py` 与 `upload_to_oss.py` 均传 `--leaf-name <目标叶子目录>`（前者写入 manifest.folder，后者决定 OSS 落目录），上传 `--target <父路径>`、索引 `<父路径>/<目标叶子目录>`。不要把本地名带进 PhotoPrism 路径，也不要复制 staging。
- **目标为根目录单级**（如 `/研学`、`/文创`）：`--leaf-name <目标目录名>`，上传 / 索引 / 标注 / 写回均**不传 `--target`**（否则拼成 `研学/研学`）。
- 上传、索引、标注、写回四处 `--target` 始终保持一致；推荐直接用 `scripts/ingest.py` 自动推导，避免漏传。
- **Git Bash 路径坑**：命令行传目标路径**不要带前导 `/`**（如 `--dest 学校/十八中/261112`），否则 Git Bash 会转成 `C:/.../PortableGit/学校/...`；`ingest.py` 会检测并报错提示。

### PhotoPrism 搜索语法（实测规则）

- 过滤器名必须**英文 + 英文冒号 `:`**：`label:外国人`、`path:研学`；中文冒号 `：` 会降级为全文搜索，`标签:外国人` 返回 400。
- `path:` 前缀搜索不准，**须用完整路径**；`q=` 按文件名搜索不可靠（英文数字名也可能 0 命中），建 `name → UID` 映射优先用 `path:<完整路径>` + 详情 `Files[].Name`，或全库分页扫描。  
  |  |  |  
  | --- | --- |
- 多条件 AND 用 `&` 或**两侧带空格的 `+`**：`三位女性 + 中荷` / `三位女性&中荷`；`三位女性+中荷` 无效会变宽松。OR 用 `|`。
- 详见 `references/photoprism_api.md`。

## Prerequisites

1. **Python 3.9+**，仅用标准库（每日更新检查另需 `curl`）；`ossutil` 可用（图库与上传流程需要）。
2. 用户提供**本地文件夹路径**，且顶层只含图片、视频、PDF 或 Word；含其他文件时停止并报告。Word 另存 PDF 依赖本机 Microsoft Word（Windows COM）。
3. 凭证从 `config/credentials.env` 读取，环境变量同名项优先。键名见 `config/credentials.example.env`：`PP_API_TOKEN`、`BAILIAN_API_KEY`、`OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET`、`OSS_ENDPOINT` / `OSS_REGION` / `OSS_BUCKET` / `OSS_PREFIX`（均有内置默认值）。**密钥不得写入日志或回复**，脚本打印时显示为 `***`。
4. 桶与区域以 `config/credentials.env` 为准（默认 `myzwen-oss` + `oss-cn-zhangjiakou.aliyuncs.com` + `cn-zhangjiakou`）；上传与标注脚本均显式指定 endpoint/region，不依赖本机 ossutil 默认配置。OSS Key 无删除权限。
5. **上传流程专用凭证**在 `config/up.env`（键名 `UP_OSS_ACCESS_KEY_ID`、`UP_OSS_ACCESS_KEY_SECRET`、`UP_OSS_BUCKET`、`UP_OSS_ENDPOINT`、`UP_OSS_REGION`、`UP_OSS_PREFIX`；环境变量同名优先）。该文件受每日更新检查保护、不推送远端；密钥不得写入日志或回复，脚本回显统一打码 `***`。
6. 规则文件优先级：工作区若存在更高版本的 `vision_prompts_recommended_v*.yml`，把最高版本路径传给 `--rules`；否则用内置 `references/vision_prompts_v1.5.yml`。不覆盖用户手改的规则文件。
7. **连接器**：知识库需 `ima`，日常记录需 `tencent-docs`。未开启时停止对应操作并提示用户启用，不改用脚本兜底。

## 知识库流程

默认知识库 ID `ima_kb_dr0G6hwU`（connector 侧）。所有操作**一律使用 ima-mcp 连接器工具**，不使用脚本、不走 OpenAPI。

| 场景               | MCP 工具                                         |
| ---------------- | ---------------------------------------------- |
| 搜索正文 / 写作前检索     | `search_knowledge_chunk_pro`                   |
| 按名称定位知识库 / 浏览文件夹 | `search_knowledge_base` / `get_knowledge_list` |
| 添加 URL           | `import_urls`（≤10 个/批）                         |
| 添加本地文件           | `create_media` + `add_knowledge`               |

执行前检查 `<connector-status>` 中 `ima` 是否为 `connected`；未开启则提示「请启用 ima 连接器后再执行知识库操作」。

| 用户表述                                       | 动作                    |
| ------------------------------------------ | --------------------- |
| 「加入知识库」「存到知识库」「把这篇/这个链接加入 93号院知识库」         | 添加素材                  |
| `ima.qq.com/wiki/buddy-knowledge/...` 预览链接 | 按发布账号分流，转 Markdown 入库 |
| 「知识库里搜一下」「查知识库」「基于知识库写……」                  | 先检索，再回答/写作            |
| 同时包含两者                                     | 先检索返回来源，再写入素材         |

**添加素材**：`search_knowledge_base` 定位知识库 → `get_knowledge_list` 按标题精确匹配文件夹 → `import_urls` 或 `create_media`（`apply_upload_mode: 1`、`content_type` 按扩展名精确填写）→ 按 `upload_mode` 上传（`presigned_url` 直传原样带 `auth_headers`，`Content-Length` 等于 `file_size`）→ `add_knowledge`（带 `media_id`）。

分类路由（歧义时先问用户，不凭 URL 猜）：

| 素材                    | 目标文件夹                             |
| --------------------- | --------------------------------- |
| 公众号文章（发布账号=`93号院博物馆`） | `公众号/<发布年份>`（2022 及更早归 `2022及之前`） |
| 公众号文章（其他账号或取不到账号）     | `资源类`                             |
| 小红书                   | `小红书`                             |
| 93号院相关报道              | `93媒体报道`                          |
| 政策类                   | `政策动态`                            |
| 其他网页                  | 根目录或 `资源类`（无「其他」文件夹）              |
| 本地文档                  | `业务文档`                            |

**发布账号判断、批量公众号链接去重、预览链接转 Markdown 入库** 详见 `references/knowledge_base.md`。文件夹必须已存在，MCP 不支持新建文件夹。

**知识库搜索（写作前必做）**：未完成检索不得直接写正文。用 `search_knowledge_chunk_pro`（`knowledge_base_ids: ["ima_kb_dr0G6hwU"]`, `top_k: 10`），先返回检索结果给用户：按 `media_meta.updated_at` 从新到旧（同日按 `created_at`），同 `media_id` 分片合并取最新时间，`url` 原样完整转述（含 `?` 后参数），不展示 `score.rerank_score` / `doc_id`；无结果如实说明，不编造来源。写作时每条引用须对应可点击来源。完整格式见 `references/knowledge_base.md`「搜索结果呈现规范」。

## 图库流程

全部脚本位于本技能 `scripts/`，`<工作区>` 用于存放中间文件；`scripts/common.py` 为共享凭证/HTTP/URL 工具。

### 推荐：一键编排 `ingest.py`

一次完成 **验纯 → OSS → 索引 → 视觉标注 → 追加固定词 → 写回 → 校验**，四处 `--target` 与叶子目录名自动推导，无需 staging 复制：

```bash
python scripts/ingest.py "<本地文件夹>" \
  --dest "学校/十八中/261112" \
  --keywords "十八中,拓印,学校" --labels "十八中,拓印,学校"
```

- `--dest` 为 PhotoPrism 目标路径（**不带前导 `/`**）：`研学` 表示根目录单级；`学校/十八中/261112` 表示 `<父路径>/<叶子目录>`；省略则用本地文件夹名。叶子目录 ≠ 本地文件夹名时自动传 `--leaf-name`，原文件不动、零复制。
- 默认视觉标注；仅 `--no-vision` 跳过。固定词用 `--keywords` / `--labels` 逗号分隔。  
  |  |  |  |  
  | --- | --- | --- |
- 常用可选参数：`--convert` / `--no-convert`（非 png/jpg/jpeg 图片自动转 JPG 覆盖 / 直接停止；默认交互提示）、`--no-pdf`（遇到 PDF 直接停止；默认仅首页转 JPG，原文件不动）、`--no-word`（遇到 Word 直接停止；默认另存为 PDF 原件入库、不标注）、`--face-match`（人脸比对）、`--rules PATH`、`--vision-limit N`、`--workers-write 2`（默认 2，避免限流）、`--verify full|sample|none`、`--workdir PATH`、`--dry-run`（只打印步骤命令）。
- 中间文件落在 `<cwd>/ingest_<目标叶子目录>/`（manifest、上传报告、ingest_report.json）；若从 `skills/` 目录内启动，自动改到活动工作区（`WORKBUDDY_WORKSPACE` 或 `~/WorkBuddy` 下最新工作区）以免污染技能包，`--workdir` 可显式指定；`--dry-run` 不创建目录。任一步失败即停并保留 manifest 供续跑。
- 先 `--dry-run` 核对路径，再正式跑；大批量可先 `--vision-limit 3` 试标。

### 备选：分步执行（排错或需逐步核对时）

```bash
# 1. 验纯（按文件头识别，仅允许 png/jpg/jpeg；非这三类图片提示是否转 JPG 覆盖原文件，转换前先备份到 <工作区>/convert_backup；PDF 默认仅首页转 JPG 到 <工作区>/pdf_pages；Word 默认另存为 PDF 原件到 <工作区>/word_pdfs 且不标注；目标叶子名 ≠ 本地名时加 --leaf-name <叶子名>）
python scripts/check_images.py "<本地文件夹>" --out "<工作区>/manifest.json"
# 2. 上传 OSS（--target 与后续保持一致；根目录单级省略；叶子名不同时同样加 --leaf-name <叶子名>；含 PDF 转图时必须加 --manifest 仅上传 manifest 内文件）
python scripts/upload_to_oss.py "<本地文件夹>" --target "93环境" --manifest "<工作区>/manifest.json" --out "<工作区>/oss_upload.json"
# 3. 触发索引（--target 一致）
python scripts/pp_write_manifest.py --manifest "<工作区>/manifest.json" --target "93环境" --index-only
# 4. 视觉标注（默认执行；--no-vision 时跳过）
python scripts/batch_vision.py --manifest "<工作区>/manifest.json" --target "93环境"
# 4.5 追加固定词（按需，幂等）
python scripts/add_tags.py --manifest "<工作区>/manifest.json" --keywords "餐台" --labels "餐台"
# 4.6 人脸比对（按需，仅提供头像库时；config/faces.json）
python scripts/face_match.py --manifest "<工作区>/manifest.json" --target "93环境"
# 5. 写回并回读验证（--target 一致；限流时降 --workers 2）
python scripts/pp_write_manifest.py --manifest "<工作区>/manifest.json" --target "93环境" --write --workers 2 --verify full
```

`check_images.py` 按文件头识别真实类型；图片**仅允许 png / jpg / jpeg**，CR2/TIFF/HEIC/GIF/WEBP/BMP 等非这三类图片会列出清单并提示「是否转换为 JPG 并覆盖原文件？[y/N]」：确认后转 JPG（quality 95、EXIF 方向校正、透明底白底合成）覆盖原文件，原文件先备份至 `<工作区>/convert_backup`，同名 `.jpg` 已存在时自动加 `_1` 后缀避免误覆盖；非交互环境提示加 `--convert` / `--no-convert`。png/jpg/jpeg 内部扩展名与内容不符（如 PNG 命名为 `.jpg`）只提示、不动原文件，manifest 沿用原文件名。

**PDF 处理**：按 `%PDF-` 文件头识别，默认仅将**首页**用 PyMuPDF 渲染为 180dpi JPG（quality 95）输出到 `<工作区>/pdf_pages/<PDF名>.jpg`，**原 PDF 与原目录不动**，生成图写入 manifest 并按普通图片走视觉标注；`--no-pdf` 改为遇 PDF 停止。含 PDF 生成图时，上传必须走 `--manifest`（由 `ingest.py` 自动传入），避免 `ossutil cp -r` 把源 PDF 一并上传。其他非媒体文件（xmp、txt 等）仍报错停止，需跳过时用临时硬链接目录。

**Word 处理**：按扩展名 + 文件头识别 `doc` / `docx` / `docm`，默认调用本机 Microsoft Word COM（`scripts/convert_word.py`）批量**另存为同名 PDF** 至 `<工作区>/word_pdfs/`，**原 Word 与原目录不动**。转换出的 PDF 以**原件**写入 manifest（`kind=document`、`skip_vision=true`），上传 OSS 并索引为文档（自动生成 `.pdf.jpg` 预览），**Caption 留空、跳过视觉标注与首页转图**；用户指定的固定 `--keywords` / `--labels` 照常写回，且保留 PhotoPrism 从 PDF 自动提取的关键词。`--no-word` 改为遇 Word 停止。依赖本机已安装 Microsoft Word；无 Word 环境时停止并提示。

> 转换覆盖会改动本地原文件，须先向用户确认；不可在用户未同意时用 `--convert` 静默覆盖。

### 视觉标注要点（Step 4）

- 每张图默认标注；仅明确说「不标注」跳过，`skip_vision=true` 的 Word 转 PDF 条目自动跳过。先说「不标注」后说「补充标注」时，对同一 manifest 补跑并把固定词追加写回（保留原有固定项）。
- 规则 v1.5.7：受控词表 + 客户当次指定词；**不强制标签数量**，无合适标签可输出 `{"labels":[]}`；命中项（多人、亲子、外国人、手作、体验等）仍必选；不识别人脸身份、不转写证件与一般文档。v1.5.1–v1.5.7 已移除标签清单见 `references/vision_prompts_v1.5.yml` 文件头，不得再产出。
- 模型 `qwen3.7-flash`（`temperature=0.05`、`max_tokens=700`、`enable_thinking=false`）；视频自动附 OSS 截帧参数 `x-oss-process=video/snapshot,t_1000,f_jpg`。
- **大图降级坑**：>3MB 原图自动加 `?x-oss-process=image/resize,w_1600`，空结果判为失败；跑完仍需检查 `caption` 为空的条目并重跑。
- 常用参数：`--force`、`--limit N`、`--workers 6`、`--rps 8`、`--rules PATH`、`--dry-run`、`--out PATH`；每完成一条原子写回 manifest，可断点续跑。
- `add_tags.py` 新增标签默认 `confidence=1.0`、`topicality=0.9`；`pp_write_manifest.py` 不做词表校验。
- `face_match.py` 四级过滤省 token（无人物线索→0 次、无清晰人脸→1 次、描述粗筛→0 次、头像+裁剪脸精比）；命中专名只写 `keywords`/`face_matches`，不写 labels；英文专名会被 PhotoPrism 自动小写（`Richard`→`richard`），属正常；正式入库前人工复核 `face_matches` 的 evidence 与 box。

### 写入与验证要点（Step 5）

- 先 `--dry-run` 核对 UID 映射与写入内容，再 `--write --workers 2 --verify full`；大批量可 `--verify sample`。`skip_vision` 的文档条目允许空 Caption/Labels，写回时保留自动提取关键词并追加固定词，验证按固定词子集通过。
- **Label 写入四条实测坑**（已存在高 Priority、并发静默丢弃、删除接口参数、移除与 Keywords 联动）见下方「Label 添加 / 删除」专节；`--workers 4` 偶发限流致 label 静默漏写，降 `--workers 2` 重跑即补上。
- **验证一律用详情接口** `/api/v1/photos/<uid>`；列表接口不返回 `Details.Keywords` 与 `Labels`，会假阴性。含空格关键词会被拆分重排，按子串核验；英文专名小写化属正常规范化。
- **自动堆叠**：同尺寸/同软件/同批上传图会被自动堆进一个记录；用 `POST /api/v1/photos/{photo_uid}/files/{file_uid}/unstack` 逐个拆非 primary 文件（`/batch/photos/unstack` 404）。视频与 `.mp4.jpg` 封面属正常堆叠，不要拆。unstack 后新记录文件名加 `.xxxxxxxx` 后缀，须按正则还原映射并补回固定词；OSS 文件与 hash 不变。
- **关键词规范化**：`下划线 + 纯数字`（如 `泰国团_260823`）会被拆成 `泰国团`、纯数字段丢弃，加引号无效；需完整保留时去掉下划线（`泰国团260823`），按客户确认写法统一覆盖全批。
- **索引接口偶发 500**：后台索引可能仍在进行，先轮询 `path:<完整路径>` 到预期数量，不要盲目重触发。
- 目录改名/删除后恢复、跨目录 hash 去重合并等非常规流程见 `references/ingest_playbook.md`；API 字段与删除接口见 `references/photoprism_api.md`。

### Label 添加 / 删除（实测四条坑）

添加接口为 `POST /api/v1/photos/{uid}/label`，body `{"Name":"周边","Priority":90,"Uncertainty":0}`；`Priority = round(topicality*100)`、`Uncertainty = round((1-confidence)*100)`（用户指定固定标签默认 `confidence=1.0`、`topicality=0.9`，即 `Priority=90`）。写入前先读 `GET /api/v1/photos/{uid}` 的 `Labels` 去重，仅添加尚不存在的标签。

1. **已存在高 Priority 标签静默不生效**：标签名已由其他批次创建且已有较高 Priority（如 90）时，用相同/更高 Priority 再 `POST .../label` 会返回 200 但 `Labels` 不变。补加时改用**较低 Priority（如 50）**才会生效；补完必须回读详情确认，不要凭接口 200 判断成功。
2. **并发写标签被静默丢弃**：并发 `POST .../label`（`--workers 4` 或线程池）会被 PhotoPrism 静默丢弃。写标签一律**串行逐条**添加，每条随后回读 `GET /api/v1/photos/{uid}` 验证；若 `verify=full` 报 `labels=False`，按串行方式补加（不要仅靠重跑并发写回）。
3. **删除接口的参数区分**：移除照片上的单个标签用 `DELETE /api/v1/photos/{uid}/label/{id}`，其中 `{id}` 是**数字 LabelID**（如 `81`），不是 LabelUID（如 `ltpnqw0613ny4mmj`）；删除整个标签用 `POST /api/v1/batch/labels/delete {"labels":[LabelUID]}`（`DELETE /api/v1/labels/{uid}` 返回 404）。标签/照片删除均须遵守 Overview 的确认与二次确认规则。
4. **移除标签与 Keywords 联动、Uncertainty=100 删不掉**：`DELETE /api/v1/photos/{uid}/label/{id}` 仅当关联为 manual/batch 且 `Uncertainty < 100` 时才真正删除；对 `Uncertainty=100` 的手动标签只保存不删除（返回 200 但标签仍在），须先 `PUT /api/v1/photos/{uid}/label/{id} {"Uncertainty":0}` 再 DELETE。DELETE 还会从 `Details.Keywords` 移除同名关键词；若需保留原关键词，删除后用 `PUT /api/v1/photos/{uid}` 补回 Keywords（会重新生成同名 keyword 标签，`Uncertainty=25`），再对该标签 `PUT {"Uncertainty":100}` 置为 UI 移除态，即可同时保住原关键词与有效标签集合。迁移/重建后核验有效标签时按 `Uncertainty < 100` 过滤，避免把 UI 移除态误判为多余标签。

## 日常记录流程

用户提到「日常记录」「记录一下」「记入日常」时：

1. 读 `references/daily_log.md`，按其固定目标与字段定义执行。
2. 提取事件描述与附件；**记录人写会话身份名字**（如 Michael）；日期列已删除，用户输入中的日期（如 11.28）原样写入事件列。
3. 「事件」写核心事项，「备注」只写非关键内容；附件分流：图片→「图片」、文档→OSS 上传后写「链接」、URL→「链接」。文档保存位置不写备注。
4. 无对应列的新附件类型：先 `smartsheet.add_fields` 建列，再写入。
5. 文档走 OSS：`oss://myzwen-oss/ossfs/files/<YYMM>/`（当前 `2612`），上传成功后把链接写入表格。
6. 用 `smartsheet.add_records` 写入，`list_records` 回读验证。调用腾讯文档工具前先 `tdoc_schema` 查参数；写入是外部操作，目标与内容确认后再执行。

## 上传流程

用户表述：`上传 <附件或文件/文件夹路径> 至 /<目录>`（如 `上传 E:\...\附件 至 /XX研学活动-270102`）。仅直传 OSS 附件目录，**不进 PhotoPrism、不索引、不标注**。

- 默认上传根目录：`oss://myzwen-oss/ossfs/upload/`；`/XX研学活动-270102` 对应完整路径 `oss://myzwen-oss/ossfs/upload/XX研学活动-270102/`。
- 凭证只从 `config/up.env` 读取（见 Prerequisites 第 5 条），**不使用** `config/credentials.env` 的图库凭证。
- 一键脚本 `scripts/upload_files.py`（`--dest` 必须放在本地路径之前）：

```bash
python scripts/upload_files.py --dest "/XX研学活动-270102" "<本地附件或文件/文件夹路径>"
```

| 输入 | OSS 落点 |
| --- | --- |
| 单个文件 `a.pdf` | `oss://myzwen-oss/ossfs/upload/XX研学活动-270102/a.pdf` |
| 文件夹 `D:\材料` | 内容直接落 `oss://myzwen-oss/ossfs/upload/XX研学活动-270102/`（保留子目录结构，不额外套 `材料/`） |

- 常用参数：`--keep-name`（文件夹上传时额外保留本地文件夹名 `.../XX研学活动-270102/材料/`）、多个本地路径一次传入、`--parallel N`（默认 10）、`--dry-run`（`ossutil -n` 试运行）、`--out PATH`（上传报告 JSON，密钥已打码）。
- **Git Bash 路径坑**：命令行的 `/XX研学活动-270102` 会被转成盘符路径，脚本自动识别 `/Git/` 或 `/PortableGit/` 前缀并还原；也可加 `MSYS_NO_PATHCONV=1` 或写相对形式 `--dest XX研学活动-270102`。
- 上传前核对目标目录名与文件清单；上传失败即停并报错。该 RAM 对 `ossfs/upload/` 前缀**已实测有删除权限**（`ossutil rm -r -f`），但删除仍须遵守 Overview 的确认与二次确认规则。

## 团队分享与新设备安装

**技能维护人：Michael。适用范围：仅团队内部。禁止对外分享。**  
包内 `config/credentials.env`（图库/知识库/百炼）与 `config/up.env`（上传专用 RAM）均含团队共享凭证，外泄即等于泄露访问权；`README_团队内部使用.txt` 为随包声明，分享时必须一并保留。

安装：复制整个目录到 `~/.workbuddy/skills/93skills/`；凭证已随包提供（环境变量优先）；确认 Python 3.9+ 与 `ossutil`；规则文件内置无需同步。首次跑新批次建议 `ingest.py --dry-run` 与 `--vision-limit 3` 小批量验证。

**安装后首次交互（必须执行）**：先介绍四条流程，再提示启用连接器。

| 顺序     | 对成员这样说                                              | 示例                       |
| ------ | --------------------------------------------------- | ------------------------ |
| 1 知识库  | “把链接或文档发来，说‘入库’，我分类存进 93号院知识库；也可以直接问我知识库里的内容。”      | `入库：这篇公众号文章 https://...` |
| 2 图库   | “给我图片文件夹路径或图片，说‘入库’，我上传、索引、默认自动标注并写回；不想要标注就说‘不标注’。” | `入库 D://餐台 到 /93环境`      |
| 3 日常记录 | “把工作、活动、事件描述发来，说‘记录’，我写进 93日常记录表格。”                 | `记录 11.28 蒲公英论坛 AI 同传`   |
| 4 上传   | “把附件或文件/文件夹发来，说‘上传 … 至 /目录’，我传到 OSS 上传目录，不进图库。”         | `上传 D://附件 至 /XX研学活动-270102` |

> 一句话记忆：**入库看输入类型**——链接/文档进知识库，文件夹/图片进图库（默认标注）；**记录**专门写工作事件；**上传**只传 OSS 附件目录。CRM / 联系人请改用 `93crm`。

**必须提示启用连接器**：**ima**（知识库入库与检索）、**腾讯文档**（日常记录写入「93日常记录」）。

常问三点：图库默认标注，仅明确说「不标注」才跳过，补标注直接说「补充标注」；包内含团队共享凭证，不得发给外部人员；流程有歧义先问一句，不直接写。

## Output Expectations

按流程顺序报告（只报结果，不报底层标识）：

1. **知识库**：分类结果与目标文件夹、成功/失败条数；检索任务另报结果条数与可点击来源（按时间倒序）。
2. **图库**：索引成功状态、处理图片数、是否标注、写入的 Caption/Keywords/Labels 数量、回读验证结果、本地 manifest 与上传结果文件路径。**不要报告 OSS 路径**（含 `oss://`、桶名、前缀）。
3. **日常记录**：是否写入成功、表格链接；不报告 OSS 存储路径。
4. **上传**：上传成功状态、文件/目录数、目标完整 OSS 路径（`oss://myzwen-oss/ossfs/upload/<目录>/`）、上传报告路径；不输出凭证。

不要输出 token 内容，不要暴露 `knowledge_base_id` / `media_id` / `folder_id`；面向用户只用知识库名、标题与文件夹名。删除规则见 Overview，除非用户明确要求并确认，否则不执行任何删除。
