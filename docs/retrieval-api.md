# 召回接口使用说明

给接入知识库平台的应用开发者。下文的 `http://平台地址:8200` 换成实际部署的地址。

完整的接口定义（含所有字段）可以在浏览器里打开 `http://平台地址:8200/api/v1/docs` 查看。

## 调用链路

平台分为认证服务和知识库服务（设计文档第 20 章）。调用方不需要分别对接，所有请求都发到 `http://平台地址:8200`：

```
调用方 ──Authorization: Bearer <密钥>──▶ nginx(8200) ──▶ 知识库服务 ──校验密钥、取得权限──▶ 认证服务
                                                            │
                                                            └─ 鉴权通过后检索，返回结果
```

- 召回：`POST /open/v1/retrieval/search`，请求头 `Authorization: Bearer <密钥>`。
- 密钥无效、过期或被吊销：返回 401 `INVALID_KEY`；超过每分钟上限：返回 429 `RATE_LIMITED`。这两项都由认证服务判断。
- 认证服务暂时不可用：返回 503 `AUTH_UNAVAILABLE`，稍后重试即可。

最简单的调用：

```bash
curl http://平台地址:8200/open/v1/retrieval/search \
  -H "Authorization: Bearer $KB_KEY" \
  -H "Content-Type: application/json" \
  -d '{"query": "划线机卡料怎么处理"}'
```

不写 `kb_ids` 时，检索这把密钥能访问的全部知识库。

## 平台做什么，不做什么

- **做**：校验权限，把问题转成向量，在你指定的知识库（或密钥能访问的全部知识库）里取回相关的切片；知识库设置了重排序模型时，再用它给结果重新排序。
- **不做**：问题改写、多轮检索、生成答案。这些由应用自己决定怎么做。

重排序在知识库「设置」里开启（选一个重排序模型），对调用方透明：请求不用改，响应的 `reranked` 表示这次是否重排序过。

## 1. 准备密钥

所有调用都要在请求头里带密钥：

```
Authorization: Bearer kb-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

密钥代表创建它的账号。**不加限制时，密钥能访问的知识库就是这个账号有权限的全部知识库**，包括这个账号自己创建的库。

| 用途 | 做法 |
|---|---|
| 读取自己的知识库 | 登录管理界面，自己建库、上传文档，然后在「我的密钥」里创建密钥 |
| 应用长期使用 | 请平台管理员创建一个**服务账号**并为它创建密钥，再由各知识库的管理者把知识库授权给这个服务账号（或它所在的分组） |

创建密钥时可以加三种限制，创建后也可以随时修改，改动立刻生效：

| 限制 | 效果 |
|---|---|
| 限定知识库 | 只能访问勾选的知识库。实际权限是「账号本人的权限」与「勾选范围」的交集：账号失去某个库的权限后，密钥也随之失去 |
| 每分钟调用上限 | 超过后返回 `429 RATE_LIMITED`，响应头 `Retry-After` 给出需要等待的秒数，下一分钟恢复 |
| 过期时间 | 到期后密钥失效 |

交给某个程序使用的密钥，建议限定它需要的知识库并设置调用上限。

密钥只在创建时显示一次。泄露后在管理界面吊销即可，吊销立刻生效。

验证密钥是否可用，并查看它代表哪个账号、有哪些限制：

```bash
curl http://平台地址:8200/open/v1/me -H "Authorization: Bearer $KB_KEY"
```

```json
{
  "id": "…", "username": "diag-assistant", "display_name": "诊断助手", "account_type": "service",
  "key": {
    "id": "…", "name": "诊断助手生产环境", "key_prefix": "kbp_ab12cd34",
    "expires_at": null, "rate_limit_per_minute": 60,
    "scopes": {"kb": [{"id": "3f2a…", "name": "调阻机常见问题"}]}
  }
}
```

`key.scopes` 为 `null` 表示这把密钥没有限定范围，等同所属账号的全部权限；否则按资源类型列出限定的范围（`kb` 是知识库）。

## 2. 查看能检索哪些知识库

```bash
curl http://平台地址:8200/open/v1/knowledge-bases -H "Authorization: Bearer $KB_KEY"
```

```json
[
  {"id": "3f2a…", "name": "调阻机常见问题", "description": "", "my_level": "read", "document_count": 12}
]
```

`id` 就是检索时要用的知识库编号。限定了知识库的密钥只列出范围内的库。

## 3. 检索

```bash
curl -X POST http://平台地址:8200/open/v1/retrieval/search \
  -H "Authorization: Bearer $KB_KEY" -H "Content-Type: application/json" \
  -d '{"query": "划线机中转台卡料怎么处理", "kb_ids": ["3f2a…"]}'
```

不指定知识库，在密钥能访问的全部库里检索：

```bash
curl -X POST http://平台地址:8200/open/v1/retrieval/search \
  -H "Authorization: Bearer $KB_KEY" -H "Content-Type: application/json" \
  -d '{"query": "划线机中转台卡料怎么处理"}'
```

**指定和不指定的区别**：指定的知识库里只要有一个不能检索（没有权限、正在重建索引等），整个请求报错，不会悄悄少查；不指定时，暂时不能检索的库会被跳过，并在响应的 `skipped` 里说明。

### 请求参数

| 参数 | 必填 | 说明 |
|---|---|---|
| `query` | 是 | 问题，最长 2000 字 |
| `kb_ids` | 否 | 要检索的知识库编号，1 到 20 个。**不传时在这把密钥能访问的全部知识库里检索**，超过 20 个时报错 `TOO_MANY_KBS`，请改为指定或给密钥限定知识库 |
| `mode` | 否 | `hybrid` 融合（默认）、`vector` 向量、`keyword` 关键字 |
| `top_k` | 否 | **已废弃，会被忽略**（2026-12-08 起）。返回多少条由各知识库「设置」里的「召回数量」「返回数量」决定，见下文。仍然接受 1~50 的值，老程序不用改 |
| `score_threshold` | 否 | 只在 `vector` 模式下有效，在重排序之前丢弃相似度低于该值的结果 |
| `rerank` | 否 | 默认 `true`：知识库设置了重排序模型时，先召回候选，再重排序后保留「返回数量」条。传 `false` 跳过重排序 |
| `filter.doc_ids` | 否 | 只在这些文档里检索 |
| `filter.tags` | 否 | 只检索标签全部相符的文档，如 `{"产品线": "划线机"}` |
| `trace_id` | 否 | 调用方自己的追踪号，例如对话 ID。1 到 128 个字符，只能用字母、数字和 `_ . : -`。平台原样保存，在检索记录里可以按它查找 |

### 三种检索方式怎么选

| 方式 | 特点 | 耗时参考 |
|---|---|---|
| `hybrid` | 向量和关键字各取一批再合并，两种都能命中的排在前面。一般用这个 | 约 100 毫秒 |
| `vector` | 按意思相近找，问法和原文用词不同也能找到；但对型号、报警码这类精确的词不敏感 | 约 100 毫秒 |
| `keyword` | 只返回真正包含查询词的切片，适合查型号、料号、报警码。可能一条也不返回 | 约 10 毫秒 |

关键字检索不区分大小写，型号可以只输入一部分：输入 `ydflp` 能找到含 `YDFLP-20-M8` 的内容。

### 响应

```json
{
  "mode": "hybrid",
  "score_type": "rerank",
  "reranked": true,
  "took_ms": 186,
  "retrieval_id": "5d0c…",
  "results": [
    {
      "chunk_id": "9c1e…",
      "kb_id": "3f2a…",
      "kb_name": "调阻机常见问题",
      "doc_id": "77ab…",
      "doc_name": "调阻机常见问题.txt",
      "seq": 0,
      "content": "## query：200W红外划线机中转台尺寸偏小导致卡料，该如何排查处理？\n answer：…",
      "score": 0.9312,
      "metadata": {"heading_path": null, "page": null, "tags": {"产品线": "划线机"}}
    }
  ],
  "kb_ids": ["3f2a…"],
  "skipped": [],
  "warnings": []
}
```

| 字段 | 说明 |
|---|---|
| `retrieval_id` | 这次检索的编号。把它记在自己的日志里，排查「为什么没搜到」时交给知识库管理者，可以在平台上看到这次检索的完整过程 |
| `content` | 切片原文 |
| `seq` | 切片在文档中的序号，从 0 开始 |
| `metadata.heading_path` | 所在章节的标题路径，如「3. 软件 > 3.1 使用说明」；没有则为空 |
| `metadata.page` | 所在页码，只有 PDF 有 |
| `metadata.tags` | 文档上传时填写的标签 |
| `score_type` | 这次 `score` 的含义，见下表 |
| `kb_ids` | 这次实际检索了哪些知识库 |
| `reranked` | 这次结果是否经过重排序 |
| `skipped` | 不指定知识库时，因暂时不能检索而跳过的库：`kb_id`、`kb_name`、`reason` |
| `warnings` | 不影响返回结果的问题。例如重排序模型暂时不可用：这时照常返回未重排序的结果，`reranked` 为 `false`，不会报错 |

### 分数的含义

| `score_type` | 什么时候出现 | 含义 |
|---|---|---|
| `cosine` | `vector` 模式 | 余弦相似度，越接近 1 越相似。可以跨请求比较，可以设阈值 |
| `bm25` | `keyword` 模式 | 关键字相关度，只能在这一次结果内比较大小 |
| `rrf` | `hybrid` 模式且没有重排序 | 向量、关键字两路按名次融合得到，只表示先后顺序，数值本身没有意义 |
| `rerank` | 经过重排序 | 重排序模型给出的相关度，越高越相关。同一个模型下可以跨请求比较 |

### 返回多少条

由每个知识库自己的设置决定（知识库「设置 → 召回数量」，新建时默认召回 30 条、返回 10 条）：

1. 每个知识库先找出「召回数量」条候选；设置了重排序模型的，用它重新打分。
2. 每个知识库最多保留自己的「返回数量」条。
3. 所有知识库的结果放在一起，按分数从高到低排序，取前 N 条返回。N 是这些知识库「返回数量」中的最大值。

所以同时查多个库时，不保证每个库都有结果，留下的都是分数最高的。排序与 `kb_ids` 的先后顺序无关。

各知识库应使用同一个向量模型和同一个重排序模型，分数才能直接比较。用了不同模型时平台仍然按分数排，并在 `warnings` 里提示。

## 4. 取切片的上下文

检索到的切片内容不完整时，可以取它前后相邻的切片：

```bash
curl "http://平台地址:8200/open/v1/knowledge-bases/3f2a…/chunks/9c1e…/neighbors?before=1&after=1" \
  -H "Authorization: Bearer $KB_KEY"
```

返回 `before`、`chunk`、`after` 三部分，`before` 和 `after` 各最多 5 条。

也可以按编号取单个切片：`GET /open/v1/knowledge-bases/{kb_id}/chunks/{chunk_id}`。

## 5. 错误

错误响应的格式统一为：

```json
{"code": "KB_FORBIDDEN", "message": "以下知识库不存在或没有权限", "detail": {"kb_ids": ["…"], "retrieval_id": "5d0c…"}}
```

参数校验通过之后的错误（权限、模型、向量库等）`detail` 里都带 `retrieval_id`，失败的检索同样有记录可查。

| HTTP 状态 | `code` | 原因与处理 |
|---|---|---|
| 400 | `INVALID_PARAM` | 参数不对，`detail.errors` 里有具体字段 |
| 400 | `TOO_MANY_KBS` | 没有指定知识库，而密钥能访问的超过 20 个。请用 `kb_ids` 指定，或给密钥限定知识库 |
| 401 | `INVALID_KEY` | 密钥不存在、已过期、已吊销，或所属账号已停用 |
| 403 | `KB_FORBIDDEN` | `kb_ids` 里有不存在、没有权限或不在密钥限定范围内的知识库，`detail.kb_ids` 列出是哪些。**只要有一个不行，整个请求都被拒绝**，不会只返回有权限的那部分 |
| 404 | `NOT_FOUND` | 切片不存在，或已被停用、删除 |
| 409 | `KB_REBUILDING` | 知识库正在重建索引，稍后再试 |
| 409 | `KB_MODEL_UNAVAILABLE` | 知识库使用的向量模型暂时不能调用（模型连接停用、模型已从网关下线等），不能做向量检索；可以先用 `keyword` 模式，或请知识库管理者更换向量模型 |
| 429 | `RATE_LIMITED` | 超过了这把密钥的每分钟调用上限。按响应头 `Retry-After` 等待后重试 |
| 503 | `EMBEDDING_UNAVAILABLE` | 向量模型服务暂时不可用或被限流。可以稍后重试，或改用 `keyword` 模式 |
| 503 | `VECTOR_STORE_UNAVAILABLE` | 向量库暂时不可用 |
| 503 | `AUTH_UNAVAILABLE` | 认证服务暂时不可用，无法校验密钥。稍后重试 |

## 6. 接入时的注意事项

- **停用和删除立刻生效**。管理者停用或删除的切片，下一次检索就不会返回，按编号也取不到。应用不要长期缓存检索结果。
- **权限变更立刻生效**。授权被取消后，原来能查的知识库会返回 `KB_FORBIDDEN`。
- **每个知识库有自己的向量模型**。知识库的管理者在平台的「设置」里选择和更换，调用方不用关心；一次检索多个用不同模型的库时，平台分别向量化后仍按分数统一排序，并在检索记录里提示分数不完全可比。
- **相同的问题会用缓存**。同一句查询的向量在平台缓存 24 小时，重复提问不再消耗向量接口的额度。
- **向量模型有限流**。`vector` 和 `hybrid` 模式每次请求要为每个用到的向量模型各调用一次，短时间内大量请求会触发限流并返回 503。批量任务请控制频率，或使用 `keyword` 模式。
- **每次调用都有记录**。平台会记录调用的账号、密钥、知识库、问题文本、耗时和返回条数，以及检索过程（各步骤召回了哪些切片、名次和分数，切片只保存前 200 字摘要）。默认永久保存，部署时可以设置保留天数。知识库的管理者和平台管理员可以查看；你自己在平台的「我的检索记录」里可以看到用自己名下密钥发起的检索。

## Python 示例

```python
import httpx

BASE = "http://平台地址:8200/open/v1"
HEADERS = {"Authorization": "Bearer kb-…"}

def search(query: str, kb_ids: list[str] | None = None, mode: str = "hybrid") -> list[dict]:
    """kb_ids 不传时检索密钥能访问的全部知识库。返回多少条由知识库的设置决定。"""
    body = {"query": query, "mode": mode}
    if kb_ids:
        body["kb_ids"] = kb_ids
    response = httpx.post(f"{BASE}/retrieval/search", headers=HEADERS, json=body, timeout=30)
    if response.status_code != 200:
        error = response.json()
        raise RuntimeError(f"检索失败：{error['code']} {error['message']}")
    return response.json()["results"]

for hit in search("划线机中转台卡料怎么处理", ["3f2a…"]):
    print(hit["doc_name"], hit["seq"], hit["content"][:60])
```
