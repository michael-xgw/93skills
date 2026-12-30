# PhotoPrism API Notes

## Base

- Origin: `https://s.myzwen.com`
- Authorization: `Bearer <PP_API_TOKEN>`

## Index

```http
POST /api/v1/index
Content-Type: application/json

{"path":"<FolderName>","rescan":true}
```

## Find UIDs

Prefer search with the **full path** (English filter + English colon):

```http
GET /api/v1/photos?count=1000&offset=0&q=path%3A<完整路径>
```

`q=` filename search is unreliable (even exact ASCII names can return 0 hits) and `path:` prefix search is not accurate — always use the complete path, or fall back to paging all photos (`GET /api/v1/photos?count=1000&offset=N&order=newest`) and matching `FileName` against `<完整路径>/`.

### Search syntax (verified)

- Filter names must be **English + English colon `:`**: `label:外国人`, `path:研学`.
- Chinese colon `：` degrades to full-text search; `标签:外国人` returns 400 (unknown filter).
- AND: `&` or ` + ` (spaces on both sides of `+`), e.g. `三位女性 + 中荷` / `三位女性&中荷`. Without spaces (`三位女性+中荷`) the terms are not intersected.
- OR: `|`.

## Write Caption and Keywords

```http
PUT /api/v1/photos/<uid>
Content-Type: application/json

{
  "Title": "<original title>",
  "TitleSrc": "manual",
  "Caption": "<中文画面描述>",
  "CaptionSrc": "manual",
  "Details": {
    "PhotoID": <数据库 ID>,
    "Keywords": "<逗号分隔关键词>",
    "KeywordsSrc": "manual"
  }
}
```

Critical: `SavePhotoForm` only saves `Details` when `Details.PhotoID == photo.ID`. Missing this field causes Keywords to be silently ignored.

## Write Labels

```http
POST /api/v1/photos/<uid>/label
Content-Type: application/json

{
  "Name": "<受控标签名>",
  "Priority": <topicality * 100>,
  "Uncertainty": <(1 - confidence) * 100>
}
```

The endpoint sets `LabelSrc=manual`; PhotoPrism does not accept a source field here.

## Verification

```http
GET /api/v1/photos/<uid>
```

Compare:

- `Caption`
- `Details.Keywords`
- `Labels[].Label.Name`

Allow extra labels with `LabelSrc=keyword`: after Keywords are written, PhotoPrism may derive additional labels from them.

**Space-containing keywords get split — causes false verification failure.**
PhotoPrism normalizes a keyword containing a space (e.g. `荷兰 NL`) into separate tokens
(`荷兰`, `nl`) and reorders the list. So a strict set/order comparison of written vs. read-back
Keywords reports `keywords=False` even though the write succeeded. This is a **false negative**,
not a lost write. When verification fails, read back `Details.Keywords` from the detail endpoint
and check that the intended keywords are present as substrings before treating it as an error.
User-requested keywords without spaces (e.g. `高宇`, `青瓷`) are unaffected.

**Critical — use the single-photo detail endpoint, not the list endpoint.**
`GET /api/v1/photos` (list) does **not** return `Details.Keywords` or `Labels`; it only returns
`Caption` and a few summary fields. Verifying via the list endpoint makes Keywords/Labels look
empty (`0`) even when they were written correctly — a false negative. Always call
`GET /api/v1/photos/<uid>` per photo and read `Details.Keywords` / `Labels[].Label.Name`.
Note the detail response also omits `FileName` (match by UID, not filename).

## Directory rename / post-delete metadata restore

When a gallery folder is renamed (e.g. `93场馆` → `93环境`) or old indexed photos are
permanently deleted, PhotoPrism dedupes by file hash — copying files under the new folder
with the old records still archived will not create new records. Correct sequence:

1. **Back up metadata first** — dump each photo's `file`, `caption`, `Details.Keywords`,
   `Labels[].Label.Name` to JSON **before** archiving/deleting the old records.
2. **Fully delete old records** — `POST /api/v1/batch/photos/archive` then
   `POST /api/v1/batch/photos/delete` (admin required; see Deletion below).
3. **Re-index the new path** — `POST /api/v1/index` `{"path":"<新目录>","rescan":true}`.
   Indexing is asynchronous: poll `GET /api/v1/photos` until the new-path photo count reaches
   the expected backup count before writing back.
4. **Write metadata back** — match new UIDs by relative filename (strip old/new folder prefix),
   then `PUT` Caption/Keywords (`Details.PhotoID` must equal the photo's DB `ID`) and
   `POST` each label. Reference implementation: `scripts/restore_93env.py`.
5. **Verify via detail endpoint** (see above), not the list endpoint.

Rate limiting: indexing + write-back is heavy. Use ≤2 concurrent workers, add a short sleep
after each PUT and label POST, and retry on 429/5xx with backoff. Without this, the run can be
throttled mid-way.

## Deletion (not part of this skill)

Permanent file deletion requires two steps:

```http
POST /api/v1/batch/photos/archive   {"photos":[uid,...]}
POST /api/v1/batch/photos/delete    {"photos":[uid,...]}
```

Label deletion:

```http
POST /api/v1/batch/labels/delete    {"labels":[label_uid,...]}
```

`GET /api/v1/labels` hides labels with zero photos; use `?all=true` when deleting all labels.
