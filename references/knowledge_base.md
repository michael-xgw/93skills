# 93号院知识库规则

知识库名称：`93号院知识库`
connector / MCP 侧 ID：`ima_kb_dr0G6hwU`
条目总数（2026-12-04 实测）：1093

## 通道优先级

**知识库操作一律使用 ima-mcp 连接器工具。** 连接器未开启时停止操作并提示用户启用，不使用脚本兜底。

执行前检查会话 `<connector-status>` 中 `ima` 是否为 `connected`；未开启时提示：
「请启用 ima 连接器后再执行知识库操作」。

| 意图 | MCP 工具 | 关键参数 |
|---|---|---|
| 按名称定位知识库 | `search_knowledge_base` | `query`, `limit`, `cursor` |
| 列出我可写入的知识库 | `get_addable_knowledge_base_list` | `limit`, `cursor` |
| 浏览根目录 / 文件夹 | `get_knowledge_list` | `knowledge_base_id`, `folder_id`, `limit`, `sort_type` |
| 搜索正文（主检索） | `search_knowledge_chunk_pro` | `query`, `knowledge_base_ids`, `top_k` |
| 导入 URL | `import_urls` | `knowledge_base_id`, `folder_id`, `urls`（≤10） |
| 创建媒体 | `create_media` | `apply_upload_mode: 1`, `content_type`, `file_name`, `file_size`, `knowledge_base_id` |
| 入库媒体 | `add_knowledge` | `knowledge_base_id`, `folder_id`, `media_id` |
| 读取原文 | `fetch_media_content` | `media_id` |

旧 OpenAPI 脚本已移除；知识库操作一律走 MCP 连接器。

## 实测文件夹结构（2026-12-04）

| 文件夹 | folder_id | 文件数 |
|---|---|---|
| 公众号 | `folder_7441068123488903` | 6 个直属 + 6 个年度子文件夹 |
| 政策动态 | `folder_7529390283962708` | 1 |
| 小红书 | `folder_7528679441720256` | 135 |
| 资源类 | `folder_7440330471269011` | 5 |
| 业务文档 | `folder_7440546251432735` | 23 |
| 93媒体报道 | `folder_7503281026762971` | 8 |

「公众号」年度子文件夹：

| 年度 | folder_id |
|---|---|
| 2027 | `folder_7534474078215379` |
| 2026 | `folder_7441068282897580` |
| 2025 | `folder_7441068261902396` |
| 2024 | `folder_7441085760538300` |
| 2023 | `folder_7441068144491127` |
| 2022及之前 | `folder_7441090030341822` |

**注意：当前没有「其他」文件夹**。其他类网页放入根目录或 `资源类`，或先请用户在 ima 客户端创建。

folder_id 可能随时间变化，**每次写入前用 `get_knowledge_list` 按标题重新定位**，上表仅作快速参考。

## 分类路由

| 素材 | 判定依据 | 目标文件夹 |
|---|---|---|
| 公众号文章 | URL 含 `mp.weixin.qq.com/s` | `公众号/<发布年份>` |
| 小红书笔记 | URL 含 `xiaohongshu.com` 或 `xhslink.com` | `小红书` |
| 93号院相关报道 | 主流媒体域名或标题含「报道/专访/记者」 | `93媒体报道` |
| 政策类 | `gov.cn` 或标题含「政策/通知/办法/规定/条例/意见/规划/实施方案」 | `政策动态` |
| 其他网页 | 以上均不命中 | 根目录或 `资源类` |
| 本地文档 | PDF/Word/PPT/Excel/Markdown/TXT/HTML/EPUB | `业务文档` |

优先级：公众号 > 小红书 > 政策 > 媒体报道 > 其他。
歧义场景（如标题看不出是报道还是普通文章）必须询问用户，不要凭 URL 猜测。
MCP 与 OpenAPI 均**不支持新建文件夹**；目标文件夹缺失时报告并停止。

公众号年度：从文章页抓取 `var ct` / `publish_time` / `datePublished`；失败时询问用户。
2022 及更早统一归入 `2022及之前`。

### 批量公众号链接去重入库（实战）

**去重必须用标题精确比对，不能用内容检索。** `search_knowledge_chunk_pro`
按正文分片检索，标题相同但分片未命中时会漏判，导致重复入库。

步骤：

1. Python 并发（5 线程）抓取每个 URL，UA 设 `Mozilla/5.0`：
   - 标题正则：`var msg_title = "..."` → `og:title` → `rich_media_title`；
   - 日期正则：`(20\d{2})年(\d{1,2})月(\d{1,2})日` → `var ct` → `publish_time`。
2. 按年份分组（2022 及更早归 `2022及之前`）。
3. 每个目标年份文件夹用 `get_knowledge_list` 分页拉全标题：
   `limit=50`，持续用 `next_cursor` 直到 `is_end=true`。
4. 标题去空白后精确比对，命中即跳过。
5. 每年份 ≤10 个 URL 调用 `import_urls`。
6. 报告提交/已存在/新入库/失败四项数量。

异常页识别：返回 HTML 约 18KB 且含「环境异常 / 验证」= 微信验证页，标题取不到但 URL 仍可导入，
在报告中标注「标题待 ima 解析」。

实测（2026-12-04）：19 个链接中 13 篇已存在、6 篇新入库；
2026 文件夹 177 篇，需 4 页拉取。

## 上传文件的 content_type 对照

`create_media` 的 `content_type` 必须按扩展名精确填写，禁止用 `application/octet-stream` 兜底：

| 扩展名 | content_type |
|---|---|
| pdf | application/pdf |
| doc | application/msword |
| docx | application/vnd.openxmlformats-officedocument.wordprocessingml.document |
| ppt | application/vnd.ms-powerpoint |
| pptx | application/vnd.openxmlformats-officedocument.presentationml.presentation |
| xls | application/vnd.ms-excel |
| xlsx | application/vnd.openxmlformats-officedocument.spreadsheetml.sheet |
| csv | text/csv |
| md / markdown | text/markdown |
| txt | text/plain |
| png | image/png |
| jpg / jpeg | image/jpeg |
| webp | image/webp |
| mp3 | audio/mpeg |
| wav | audio/wav |
| html | text/html |
| epub | application/epub+zip |

`upload_mode` 分支：

- `1`（预签名直传）：用 `upload_url.presigned_url` 发 HTTP PUT，原样携带 `upload_url.auth_headers`；`Content-Length` 必须等于 `file_size`；不返回 `cos_key`，不要索要或拼接 COS 信息。
- `2` 或未返回：用 `cos_credential` 的 STS 临时凭证按 COS SDK 上传，目标 key 为 `cos_credential.cos_key`。

## 搜索结果呈现规范

用户说「知识库中搜索」「查一下知识库」「基于知识库写……」时：

1. **先检索，再回答**。写作类需求未完成检索前不要动笔。
2. 调用 `search_knowledge_chunk_pro`，限定 `knowledge_base_ids: ["ima_kb_dr0G6hwU"]`，`top_k` 建议 10。
3. 输出格式（按 `media_meta.updated_at` 从新到旧，同日按 `created_at`）：

   ```markdown
   ### 知识库检索结果（N 条 · 93号院知识库）

   1. [文章标题](https://ima.qq.com/wiki/buddy-knowledge/...?...) · 2026-03-21 · 公众号
      > 命中片段
   2. [文章标题](...) · 2025-11-02 · 93媒体报道
   ```

4. `url` 必须原样完整转述（含 `?` 后全部参数），不能截断或改写。
5. `score.rerank_score`、`doc_id` 不展示给用户。
6. 同一 `media_id` 的多条分片合并为一条，取最新 `updated_at`。
7. `chunk` 为空时不要按标题推测正文；只列标题与来源。
8. 检索无结果时如实说明，不要编造。
9. 写作时每条引用都应能在上表中找到可点击来源；正文引用标注来源标题。

## 公众号发布账号判断（入库前必做）

链接为 `mp.weixin.qq.com/...` 或 ima 预览链接时，先判断发布账号再定文件夹：
`93号院博物馆`（去空白后精确比对）→ `公众号/<发布年份>`；其他账号或取不到 → `资源类`，不凭标题/正文猜测。

判断方法：原文 URL 用 `urllib` 抓 HTML（UA `Mozilla/5.0`），依次尝试正则，命中即停：

1. `var nickname = "([^"]+)"` 或单引号变体
2. `og:article:author" content="([^"]+)"`
3. `id="js_name"[^>]*>([^<]+)<`
4. `nickname\s*[:=]\s*["']([^"']+)["']`

ima 预览链接本身无账号字段：先 `fetch_media_content` 取 XML，从中找 `公众号`/`nickname`/`来源` 字段；
仍取不到归 `资源类`（若能拿到原文 URL，优先抓原文 HTML 判断）。

## 预览链接入库（公众号文章转 Markdown）

`https://ima.qq.com/wiki/buddy-knowledge/...` 为文章预览链接，按公众号文章规则分流账号，
仅改为存 `.md` 文件：

1. 从 `get_knowledge_list` / `search_knowledge_chunk_pro` 取 `media_id`，调 `fetch_media_content` 得带 `<h>`/`<p>`/`<image src>` 的 XML，写 `<工作区>/article.xml`。年份从 XML 的 `发布时间: YYYY年M月D日` 解析，失败则问用户。
   **不要用预览页 HTML 直接解析**（只有 JS 壳，正文在 `window.__remixContext`，无图片标签）。
2. 转 Markdown + 图片转存：
   ```bash
   python scripts/preview_to_md.py --xml "<工作区>/article.xml" --out-dir "<工作区>/preview_md" --workers 8
   ```
   先 `--dry-run` 确认标题与图片数；图片并发下载上传至 `oss://myzwen-oss/ossfs/files/ima/<标题>/`，Markdown 中替换为 OSS 公网 URL，输出 `<标题>.md` + report.json。
3. `create_media`（`content_type: text/markdown`、`file_name: <标题>.md`、`file_size` 取实际字节）→ 按 `upload_mode` 上传 → `add_knowledge`，`folder_id` 由发布账号决定（不新建文件夹）。
4. 报告标题、图片上传数、入库结果与目标文件夹；不输出 OSS 路径。
