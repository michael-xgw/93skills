# 日常记录流程

用户提到「日常记录」「记录一下」「记入日常」等意图时，把用户输入写进腾讯文档智能表格「93日常记录」，
并按附件类型决定是否存入 OSS。

## 固定目标

| 项 | 值 |
|---|---|
| 腾讯文档 | 「93日常记录」（智能表格 smartsheet） |
| 文档 file_id | `CambhkRlBelR` |
| 工作表 sheet_id | `t1iYz3` |
| 表格 URL | https://docs.qq.com/smartsheet/DQ2FtYmhrUmxCZWxS?scene=52b90894aa35fc719e758e5cRPwbx1&tab=t1iYz3 |
| OSS 文档目录 | `oss://myzwen-oss/ossfs/files/<YYMM>/`（YYMM 如 `2612`） |
| OSS 公网前缀 | `https://myzwen-oss.oss-cn-zhangjiakou.aliyuncs.com/ossfs/files/<YYMM>/` |

file_id / sheet_id 若失效，用 `manage.search_file` 按标题重新定位，不要硬编码到底。

## 表格字段（实测）

| 字段 | 类型 | 写入格式 |
|---|---|---|
| 记录人 | `text` | 直接写会话身份名字（如 `Michael`）；`text_value.items` |
| 事件 | `text` | `text_value.items`: `[{"text":"...","type":"text"}]`（type 必填） |
| 图片 | `image` | 先 `upload_image` 得 `image_id`，再 `image_value.items` |
| 备注 | `text` | 记录用户输入中**非关键内容**；同事件格式。不写文档保存位置 |
| 链接 | `url` | `url_value.items`: `[{"text":"...","type":"url","link":"https://..."}]`；文档存储位置写在这里，不写备注 |
| 创建时间 | `createdTime` | 系统自动列，不写入 |

当前 6 列。**「日期」列已删除，记录日期是系统「创建时间」列，不用手动填。**
用户输入中的日期（如「11.28」）属于**事件内容**，原样写进「事件」列，不要解析成日期字段。

**字段语义**：「事件」写核心事项；「备注」写用户输入中非关键、但需要留存的内容（如补充说明、背景）；
文档/链接的存储位置一律写「链接」列，**不要写进备注**。

若将来出现新附件类型（如视频、音频）且无对应列，用 `smartsheet.add_fields` 新建对应类型列，
命名与附件类型一致；新增前先 `list_fields` 确认不存在同名列。

**历史变更**：原「记录人」是 `user` 成员列，API 无法写入文本（无 `user_value`，且 user 列不支持改类型），
已按用户要求删除原列并新建同名 `text` 列。若再遇到成员列，按此方式处理：
`delete_fields` 删旧列 → `add_fields` 建同名 text 列（用 `before_field_id` 保持列序）。

## 执行步骤

1. **解析输入**：从用户消息提取事件描述与附件（图片/文件/链接）。日期不单独处理。
2. **记录人**：直接写会话身份名字（如 `Michael`），来自 USER.md / 上下文；无法确定时询问用户。
3. **记录日期**：系统「创建时间」列自动生成，不写入。
4. **事件 / 备注**：事件写核心事项，保留用户输入中的日期表述（如「11.28 蒲公英中学探问教育论坛」）；
   备注写输入中的非关键内容。文档保存位置不写备注，写「链接」列。
5. **附件分流**：
   - **图片** → `upload_image` 上传后写入「图片」列。
   - **本地文档**（pdf/doc/docx/ppt/pptx/xls/xlsx/md/txt 等）→ 上传到 OSS `oss://myzwen-oss/ossfs/files/<YYMM>/`，拿到公网 URL 后写入「链接」列。
   - **URL 链接** → 直接写入「链接」列。
   - 无对应列的新类型 → 先 `add_fields` 建列再写。
6. **写入表格**：`smartsheet.add_records`，一次提交一条记录、多个 `field_values`。
7. **回读验证**：`smartsheet.list_records` 确认写入成功。

## OSS 上传要点

- 凭证：`config/credentials.env` 中的 `OSS_ACCESS_KEY_ID` / `OSS_ACCESS_KEY_SECRET`（环境变量优先）。
- endpoint/region 必须显式指定：`-e oss-cn-zhangjiakou.aliyuncs.com --region cn-zhangjiakou`。
- 命令：

  ```bash
  ossutil cp "<本地文件>" "oss://myzwen-oss/ossfs/files/<YYMM>/<文件名>" \
    -e oss-cn-zhangjiakou.aliyuncs.com --region cn-zhangjiakou
  ```

- 公网 URL：`https://myzwen-oss.oss-cn-zhangjiakou.aliyuncs.com/ossfs/files/<YYMM>/<urlencode文件名>`
- **中文长文件名会导致腾讯文档 URL 字段写入失败（code 22003）**：遇到时用简短 ASCII 文件名上传
  （如 `qianyue.pdf`），「链接」列显示文本写中文标题，实际 link 用短名 URL。
- 不创建分享链接；OSS 公网 URL 直接可用。

**旧方案已废弃**：不再使用百度网盘（`/93号院/工作日常/<YYMM>`），也不使用 bdpan CLI。
若历史记录中仍有百度网盘链接，应迁移到 OSS 并替换表格链接。

## 命令模板

```bash
SKILL_DIR="<tencent-docs skill 目录>"
python "$SKILL_DIR/tencentdocs.py" tdoc_init
python "$SKILL_DIR/tencentdocs.py" tdoc_call tencent-docs smartsheet.list_fields \
  '{"file_id":"CambhkRlBelR","sheet_id":"t1iYz3"}'
python "$SKILL_DIR/tencentdocs.py" tdoc_call tencent-docs smartsheet.add_records \
  '{"file_id":"CambhkRlBelR","sheet_id":"t1iYz3","records":[{"field_values":[
     {"field":"记录人","text_value":{"items":[{"text":"Michael","type":"text"}]}},
     {"field":"事件","text_value":{"items":[{"text":"11.28 事件描述","type":"text"}]}},
     {"field":"链接","url_value":{"items":[{"text":"<标题>","type":"url","link":"<url>"}]}}
   ]}]}'
```

调用任何工具前先用 `tdoc_schema <service> <tool>` 核对参数，不要凭记忆拼参数。
写入是外部操作，执行前确认目标表格与内容无误。
注意：`smartsheet.update_records` 可能返回 22003；此时用 `delete_records` + `add_records` 重建记录。

## 查看表格

用户说「查看表格 / 打开日常记录」时，用右侧浏览器（内置预览面板）打开完整链接：
`https://docs.qq.com/smartsheet/DQ2FtYmhrUmxCZWxS?scene=52b90894aa35fc719e758e5cRPwbx1&tab=t1iYz3`
参数原样保留，不要删 `scene` / `tab`。
