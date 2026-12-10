# 知识库平台

把文档解析、切分、向量化后存入 Milvus，并提供带权限校验的基础召回接口；在此之上是诊断助手门户：
用户像使用 ChatGPT 一样提问，由助手查阅知识库、给出带出处的回答。

- 设计文档：[docs/design.md](docs/design.md)
- 给接入应用的开发者：[docs/retrieval-api.md](docs/retrieval-api.md)

## 一键部署

需要 Docker 和 Docker Compose。

```bash
cd deploy
cp .env.example .env      # 按文件内注释修改标有【必改】的项
docker compose up -d      # 首次会构建镜像，需要几分钟
```

启动后访问 `http://服务器地址:8200`：

| 地址 | 界面 |
|---|---|
| `/` | 诊断助手（提问、会话） |
| `/manage/` | 门户管理：助手、对话模型、对话记录、反馈（平台管理员） |
| `/kb/` | 知识库管理 |
| `/auth/` | 认证管理：账号、分组、密钥、操作日志；统一登录页 `/auth/login` |

四个界面共用一次登录，顶栏的「切换」可以互相跳转。原来知识库管理的页面地址会自动跳到新地址。

**服务划分**（设计文档第 20 章）：

| 容器 | 作用 |
|---|---|
| `nginx` | 统一入口 8200，按路径分发；不对外转发 `/internal/` |
| `auth` | 认证服务：登录、账号、分组、密钥、授权和权限判定；启动时执行数据库迁移 |
| `kb` | 知识库服务：知识库、文档、检索、模型连接、系统状态。每个请求先交给认证服务鉴权，通过后才查询 |
| `worker` | 知识库的后台任务（入库、重建索引、删除） |
| `portal` | 门户服务：会话、智能体、助手与对话模型的管理。检索时带着用户的凭证调用知识库服务 |
| `postgres`、`redis`、`minio`、`etcd`、`milvus` | 基础组件 |

调用方只需要访问 8200，地址和拆分前相同。例如召回接口是 `POST /open/v1/retrieval/search`，请求头带 `Authorization: Bearer <密钥>`，请求体只有 `{"query": "问题"}`，查哪些知识库由密钥所属账号的权限决定，用法见 [docs/retrieval-api.md](docs/retrieval-api.md)。

**首次登录**：登录名 `admin`，初始密码在 `deploy/volumes/secrets/initial_admin_password`，登录后必须修改。改完请删除这个文件。

**数据位置**：数据库、原始文件、向量数据、日志、密钥都在 `deploy/volumes/` 下。备份和迁移时整个目录一起处理。

### 关于镜像

所有镜像都从公共镜像仓库拉取，不需要手工准备。其中 MinIO 用的是 Milvus 官方托管的 `milvusdb/minio`（MinIO 自己的 `minio/minio` 已从公共仓库下架），与 Milvus 2.6 官方部署文件中引用的版本一致。

服务器不能访问公共镜像仓库时，在 `deploy/.env` 里把各组件的镜像地址改成内部仓库的地址；或者在能联网的机器上用 `docker save` 导出、到服务器上用 `docker load` 导入。

### 常用操作

```bash
docker compose ps                    # 查看各组件状态
docker compose logs -f auth kb worker portal   # 查看各服务的输出
docker compose up -d --build         # 更新代码后重新构建并启动
docker compose down                  # 停止，数据保留
curl http://127.0.0.1:8200/api/v1/health        # 知识库服务的健康检查（含认证服务是否可用）
curl http://127.0.0.1:8200/api/v1/auth/health   # 认证服务的健康检查
curl http://127.0.0.1:8200/api/v1/portal/health # 门户服务的健康检查
```

运行日志在 `deploy/volumes/logs/auth/app.log`（认证服务）、`deploy/volumes/logs/api/app.log`（知识库服务）、`deploy/volumes/logs/worker/app.log`（任务进程）和 `deploy/volumes/logs/portal/app.log`（门户服务），每天午夜归档，保留 30 天。容器自身的输出每个容器最多保留 3 个 20MB 的文件。

检索记录（每次召回的汇总、检索过程和切片摘要）存在数据库里，按月分区，**默认永久保存**。平台管理员在「系统管理 → 检索记录」查看全平台的检索，可按知识库、调用者筛选；每个人在「我的检索记录」看自己发起的。需要限制时在 `deploy/.env` 里设置 `RETRIEVAL_LOG_KEEP_DAYS`（天数），每日维护会删除整个月份都已过期的分区。删除文档或知识库时可以勾选「同时清除检索记录里的摘要」，清除后检索记录只保留名次和分数。

### 运行状态与故障恢复

平台管理员在界面的「系统状态」页可以看到各组件、任务进程、排队情况和数据盘余量；数据盘剩余不足 10% 或 5GB、任务进程停止或卡死、组件不可用时，页面顶部会列出告警。

- **任务中断会自动恢复**。任务进程崩溃重启、Redis 数据丢失（例如磁盘写满）之后，停在「解析中」「向量化中」的文档和「重建中」「删除中」的知识库，会在 5 分钟内被自动重新排队；也可以在「系统状态」页点「立即恢复中断的任务」。
- **磁盘写满**会让 Redis 和数据库拒绝写入。清理出空间后 Redis 会自动恢复写入，中断的任务按上一条自动恢复。
- **内存不足**时 Milvus 依赖的 etcd 会超时，Milvus 会自行重启；重启期间检索返回 503，恢复后无需处理。机器内存紧张时请减少同机运行的其他服务。
- **Milvus 数据损坏或丢失**：在知识库「设置」里点「重建索引」，从数据库里的切片重新生成。
- **检索记录的告警**：下个月的分区不存在、兜底分区里有数据、近 24 小时有检索过程保存失败，都会在「系统状态」页列出。前两项说明每日维护没有正常执行；第三项的原因在运行日志里。
- Redis 内存上限默认 512MB（`deploy/.env` 里的 `REDIS_MAXMEMORY`），满了只淘汰查询缓存等带过期时间的数据，任务队列不受影响。

### 备份

```bash
cd deploy && ./backup.sh        # 备份到 deploy/volumes/backups/<时间>/，默认保留 14 天
```

备份包括数据库、平台密钥文件（登录凭证和模型连接的密钥都用它加密）和上传的原始文件。Milvus 不需要备份，恢复数据库后在各知识库里重建索引即可。建议用 cron 每天执行，并把备份目录同步到另一台机器。

恢复（导入到空的数据库，例如新机器，或先移走 `deploy/volumes/postgres`）：停止服务后，把备份里的 `secrets/` 放回 `deploy/volumes/secrets/`，`minio.tar.gz` 解压到 `deploy/volumes/`，再导入数据库：

```bash
docker compose up -d postgres
gunzip -c volumes/backups/<时间>/postgres.sql.gz | docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
docker compose up -d
```

### 使用已有的 PostgreSQL、Redis、MinIO 或 Milvus

从 `deploy/.env` 的 `COMPOSE_PROFILES` 里去掉对应的名字，再取消「外部组件地址」一节的注释并填写。

### 模型连接、向量模型与重排序模型

模型在界面上维护，`deploy/.env` 里的 `EMBEDDING_*` 只在首次启动时用来生成「默认连接」。

- 平台管理员在「系统管理 → 模型连接」页添加模型连接（OpenAI 兼容接口的地址和密钥），可以添加多个。每个连接可以「测试连通性」（读取 `/models`）。
- 点「获取模型列表」，平台逐个试调 `/embeddings` 和 `/rerank`，识别出向量模型（记下维度）和重排序模型；管理员勾选要用的模型、确认类型后添加。网关上下线了已添加的模型时，再次获取会把它标为「连接里已没有」。
- 知识库「设置」里可以选重排序模型，检索时先多召回候选再重排序，立即生效、不用重建索引；重排序模型调用失败时检索照常返回未重排序的结果。
- 每个知识库可以设置「召回数量」（先找多少条候选，默认 30）和「返回数量」（最终保留多少条，默认 10），新建时不填就用默认值，之后在「设置」里修改。召回接口请求里的 `top_k` 已废弃、会被忽略。同时检索多个知识库时，各库结果统一按分数排序，取各库返回数量中的最大值条。
- 创建知识库时选择向量模型（默认选中管理员设的默认模型），这个库的入库、切片修改和检索都用它。
- 要换模型，在知识库「设置」里选「更换向量模型并重建」。重建期间这个库不能检索，也不能上传或修改文档；失败可以重试或换回原模型。

### 诊断助手（设计文档第 25 章）

- **对话模型**：`deploy/.env` 里的 `CHAT_*` 只在首次启动时用来生成「默认连接」和模型（默认 `qwen3.8-27b` 本地模型，另有 `deepseek-v4-flash`、`glm-5.3-flash`），`CHAT_API_KEY` 不填时沿用 `EMBEDDING_API_KEY`。之后在「门户管理 → 对话模型」维护：添加模型时会试调一次，检测是否支持工具调用；可设默认模型、每个模型同时调用的上限。用户聊天时自己选模型，新对话总用默认模型，系统不会自动切换。
- **助手**：平台管理员在「门户管理 → 助手」新建，绑定若干知识库，写清「擅长什么」（自动模式下靠它分派问题）。用户要同时有助手的授权和助手所绑知识库的只读权限才能使用，只查有权限的那部分；授权列表会标出每个授权对象缺哪些知识库的只读权限，可一键补授。
- **提问**：默认「自动」，由主智能体判断直接回答、追问，或交给一个或多个助手；也可以指定一个助手。回答里的 `[n]` 是引用编号，悬停可看原文；过程摘要默认折叠。
- **记录**：会话和消息都存在门户自己的表里；用户删除只是标记删除。平台管理员在「门户管理 → 对话记录」能看全部对话（含已删除的）和完整过程，每次查看记入操作日志；助手每次检索在知识库的检索记录里也有一条，可按会话追查召回明细。

### 模块

认证服务总是启用；业务模块在 `deploy/.env` 的 `MODULES` 里启用（默认 `MODULES=kb,portal`）。业务服务启动时向认证服务登记自己的能力（如「创建知识库」）、资源类型（知识库、助手）和资源，界面的菜单、账号能力和密钥可限定的范围都按已启用的模块生成。模块的划分见设计文档第 15、20、24 章。

**所有删除都是逻辑删除**（设计文档 24.3 节）：记录只标记删除时间，界面和接口里不再出现，数据库里保留。

## 本机开发

基础组件用 Docker 运行，接口进程、任务进程和界面直接在本机运行。

```bash
# 1. Python 环境（只需一次）
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. 基础组件
cd deploy && cp .env.example .env          # 填写密码
docker compose up -d postgres redis minio etcd milvus

# 3. 认证服务（先启动；其他服务都依赖它）
cd ../auth/backend && cp .env.example .env # 密码与 deploy/.env 保持一致
./manage.sh migrate
./manage.sh start

# 4. 知识库服务与任务进程
cd ../../kb/backend && cp .env.example .env # 密码与 deploy/.env 保持一致，填写向量模型的密钥
./manage.sh migrate
./manage.sh start

# 5. 门户服务
cd ../../portal/backend && cp .env.example .env # 密码与 deploy/.env 保持一致，填写对话模型的密钥
./manage.sh migrate
./manage.sh start

# 6. 界面：认证管理（含统一登录页）必须启动，其余按需
cd ../../auth/frontend && npm install && npm run dev     # http://127.0.0.1:8221/auth/
cd ../../kb/frontend && npm install && npm run dev       # http://127.0.0.1:8220/kb/
cd ../../portal/frontend && npm install && npm run dev   # http://127.0.0.1:8222/ 与 /manage/
```

| 命令 | 作用 |
|---|---|
| `auth/backend/manage.sh start\|stop\|restart\|status` | 启停认证服务（8211） |
| `kb/backend/manage.sh start\|stop\|restart\|status [api\|worker]` | 启停知识库服务（8210）和任务进程，不写进程名表示两个都操作 |
| `portal/backend/manage.sh start\|stop\|restart\|status` | 启停门户服务（8212） |
| `./manage.sh migrate` | 执行本服务的数据库迁移（每个服务一套迁移、各自的版本表） |
| `KB_WEB_HOST=0.0.0.0 npm run dev`、`AUTH_WEB_HOST=0.0.0.0 npm run dev`、`PORTAL_WEB_HOST=0.0.0.0 npm run dev` | 让局域网内其他电脑也能访问开发中的界面 |

- 每个服务的 `backend/main.py` 是启动入口：`python main.py` 或 `uvicorn main:app`。
- 各服务读同一个签名密钥文件，默认是仓库根目录的 `run/secret_key`，由认证服务首次启动时生成。
- 首次启动认证服务时创建 `admin`，初始密码在仓库根目录的 `run/initial_admin_password`。
- 界面的开发服务器按与 nginx 相同的规则，把认证相关的请求转给 8211，`/api/v1/portal/` 转给 8212，其余 `/api`、`/open` 请求转给 8210；知识库管理和门户的开发服务器还把 `/auth/` 转给认证管理界面（8221），所以从 8220 或 8222 打开即可登录。
- 登录会话存在 Redis 里（设计文档 24.5 节），Redis 不可用时不能登录。
- 接口文档：知识库服务 `http://127.0.0.1:8210/api/v1/docs`，认证服务 `http://127.0.0.1:8211/api/v1/auth/docs`，门户服务 `http://127.0.0.1:8212/api/v1/portal/docs`
- 日志在 `auth/backend/logs/auth/app.log`、`kb/backend/logs/api/app.log`、`kb/backend/logs/worker/app.log` 和 `portal/backend/logs/portal/app.log`。
- 修改数据表后生成迁移：在对应服务的 `backend` 目录执行 `PYTHONPATH=. ../../.venv/bin/alembic revision --autogenerate -m "说明"`。表和字段都必须写注释。
- 从拆分服务之前的版本升级：先用旧版本把数据库升到最后一版，再启动新版本；新版本的基线迁移发现表已存在时只登记版本，不改数据。

注意：本机开发用的进程和一键部署的容器不要同时运行。它们连的是同一套数据库和任务队列，同时运行会互相抢任务。

## 目录

```
auth/        认证服务：登录、账号、分组、密钥、授权、权限判定
  backend/   main.py 入口，auth_app/ 代码，migrations/ 迁移，manage.sh，Dockerfile
  frontend/  认证管理界面 /auth/：统一登录页、修改密码、账号、分组、我的密钥、操作日志
kb/          知识库服务
  backend/   main.py 入口，worker.py 任务进程，kb_app/ 代码（kb/ 知识库模块，modelhub、ops、audit、common、authclient）
  frontend/  知识库管理界面 /kb/：知识库、文档、召回测试、检索记录、模型连接、系统状态
portal/      门户服务（诊断助手）
  backend/   main.py 入口，portal_app/ 代码（agent/ 智能体，chat/ 会话，admin/ 门户管理），migrations/，manage.sh，Dockerfile
  frontend/  诊断助手界面 / 与门户管理 /manage/
deploy/      一键部署：docker-compose.yaml、.env.example、nginx 配置与镜像
docs/        设计文档、召回接口使用说明
requirements.txt  三个服务共用的依赖（根目录一个 .venv）
```

各服务之间不导入对方的代码，只通过 HTTP 接口调用；公共代码（数据库、日志、错误、内部凭证）每个服务各有一份。见设计文档第 24 章。
