"""知识库服务的基线：模型连接、知识库、文档、切片、检索记录（按月分区）。

由拆分服务之前的 15 个迁移合并而成（设计文档 24.2 节第 2 条）。操作日志表归认证服务，不在这里。

版本：kb0001
上一版本：
创建时间：2026-12-10 19:00:59.568979
"""

import sqlalchemy as sa
from alembic import op
from kb_app.kb import partitions
from sqlalchemy.dialects import postgresql

revision = "kb0001"
down_revision = None
branch_labels = None
depends_on = None

# 拆分服务之前，各服务共用一套迁移，版本记在 alembic_version 表里，最后一版是 e6b1c4d8f027（20261209_1000）。
LEGACY_TABLE = "alembic_version"
LEGACY_HEAD = "e6b1c4d8f027"


def _tables_already_exist(marker_table: str) -> bool:
    """旧库升级过来时表已经存在：不再建表，只登记版本。旧库没有升到最后一版时报错。"""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(marker_table):
        return False
    if inspector.has_table(LEGACY_TABLE):
        current = bind.execute(sa.text(f"select version_num from {LEGACY_TABLE}")).scalar()
        if current != LEGACY_HEAD:
            raise RuntimeError(
                f"数据库是拆分服务之前的旧版本（{current}），请先用旧版本的代码执行 alembic upgrade head "
                f"升到 {LEGACY_HEAD}，再升级到本版本"
            )
    return True


def upgrade() -> None:
    if _tables_already_exist("knowledge_base"):
        # 旧的版本表不再使用。认证服务的基线靠 account 表是否存在来判断，不依赖它，所以先后顺序无所谓
        op.execute(f"DROP TABLE IF EXISTS {LEGACY_TABLE}")
        return
    op.create_table(
        "model_provider",
        sa.Column("id", sa.String(length=32), nullable=False, comment="主键"),
        sa.Column("name", sa.String(length=64), nullable=False, comment="连接名称，由管理员填写"),
        sa.Column(
            "base_url",
            sa.String(length=255),
            nullable=False,
            comment="接口地址，到 /v1 为止，例如 https://aigate.example.com/v1",
        ),
        sa.Column(
            "api_key_encrypted",
            sa.Text(),
            nullable=False,
            comment="接口密钥，用平台密钥加密后保存，不保存明文",
        ),
        sa.Column(
            "api_key_hint", sa.String(length=16), nullable=False, comment="密钥开头几位，用于在界面上辨认"
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, comment="是否启用；停用后其下的模型都不能调用"),
        sa.Column(
            "last_checked_at", sa.DateTime(timezone=True), nullable=True, comment="最近一次获取模型列表的时间"
        ),
        sa.Column(
            "last_check_error", sa.Text(), nullable=True, comment="最近一次获取模型列表失败的原因；成功时为空"
        ),
        sa.Column("created_by", sa.String(length=32), nullable=False, comment="创建者账号"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="最后修改时间",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_provider")),
        sa.UniqueConstraint("name", name=op.f("uq_model_provider_name")),
        comment="模型连接：一个 OpenAI 兼容接口的地址和密钥，平台从这里读取模型列表、调用模型",
    )
    op.create_table(
        "retrieval_log",
        sa.Column(
            "id", sa.String(length=32), nullable=False, comment="主键，即对外的 retrieval_id，检索开始时生成"
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="检索开始的时间，由应用赋值；同时是分区键，详情和切片摘要用同一个值",
        ),
        sa.Column("account_id", sa.String(length=32), nullable=False, comment="调用者账号"),
        sa.Column(
            "api_key_id",
            sa.String(length=32),
            nullable=True,
            comment="使用的密钥；在管理界面做召回测试时为空",
        ),
        sa.Column(
            "trace_id",
            sa.String(length=128),
            nullable=True,
            comment="调用方自己的追踪号（如对话 ID），平台原样保存，可按它搜索",
        ),
        sa.Column(
            "kb_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="本次请求检索的知识库"
        ),
        sa.Column("query", sa.Text(), nullable=False, comment="查询文本"),
        sa.Column(
            "mode",
            sa.String(length=16),
            nullable=False,
            comment="检索方式：vector 向量，keyword 关键字，hybrid 融合",
        ),
        sa.Column(
            "top_k",
            sa.Integer(),
            nullable=False,
            comment="本次检索的返回上限：参与检索的各知识库返回数量中的最大值（2026-12-08 前为请求的 top_k）",
        ),
        sa.Column("result_count", sa.Integer(), nullable=False, comment="实际返回的条数"),
        sa.Column("took_ms", sa.Integer(), nullable=False, comment="耗时，毫秒"),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            comment="结果：ok 成功，forbidden 无权限被拒绝，error 出错",
        ),
        sa.Column("error_code", sa.String(length=64), nullable=True, comment="未成功时的错误码"),
        sa.Column(
            "detail_status",
            sa.String(length=16),
            nullable=False,
            comment="检索过程详情：saved 已保存，missing 写入失败，none 功能上线前的旧记录",
        ),
        sa.Column(
            "failed_stage",
            sa.String(length=16),
            nullable=True,
            comment="失败时停在哪一步：resolve 权限与知识库判定，embedding 查询向量化，vector_store 向量库检索，internal 其他",
        ),
        sa.PrimaryKeyConstraint("id", "created_at", name=op.f("pk_retrieval_log")),
        comment="检索记录：每次调用召回接口或召回测试的汇总情况；按月分区，默认永久保存",
        postgresql_partition_by="RANGE (created_at)",
    )
    op.create_index(
        "ix_retrieval_log_account_id_created_at", "retrieval_log", ["account_id", "created_at"], unique=False
    )
    op.create_index("ix_retrieval_log_created_at", "retrieval_log", ["created_at"], unique=False)
    op.create_index("ix_retrieval_log_id", "retrieval_log", ["id"], unique=False)
    op.create_index(
        "ix_retrieval_log_kb_ids", "retrieval_log", ["kb_ids"], unique=False, postgresql_using="gin"
    )
    op.create_index(
        "ix_retrieval_log_trace_id_created_at",
        "retrieval_log",
        ["trace_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("trace_id IS NOT NULL"),
    )
    op.create_table(
        "retrieval_log_detail",
        sa.Column("retrieval_id", sa.String(length=32), nullable=False, comment="对应的检索记录"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="与检索记录的 created_at 相同，分区键",
        ),
        sa.Column(
            "conditions",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="当时的检索条件：请求、分词结果、过滤表达式、各集合的模型与召回数量、被跳过的库、各步骤耗时",
        ),
        sa.Column(
            "stages",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="各步骤的结果：各集合两路召回、粗排、精排、最终结果；只有切片 ID、名次和分数",
        ),
        sa.Column(
            "error",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="检索失败时的 stage、code、message；成功时为空",
        ),
        sa.PrimaryKeyConstraint("retrieval_id", "created_at", name=op.f("pk_retrieval_log_detail")),
        comment="检索过程详情：一次检索一行，保存当时的检索条件和各步骤的名次、分数；按月分区",
        postgresql_partition_by="RANGE (created_at)",
    )
    op.create_table(
        "retrieval_log_hit",
        sa.Column("retrieval_id", sa.String(length=32), nullable=False, comment="对应的检索记录"),
        sa.Column("chunk_id", sa.String(length=32), nullable=False, comment="切片"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="与检索记录的 created_at 相同，分区键",
        ),
        sa.Column("kb_id", sa.String(length=32), nullable=False, comment="切片所属的知识库"),
        sa.Column("doc_id", sa.String(length=32), nullable=False, comment="切片所属的文档"),
        sa.Column("seq", sa.Integer(), nullable=False, comment="当时切片在文档中的序号"),
        sa.Column("doc_name", sa.String(length=255), nullable=True, comment="当时的文档名；彻底清除后为空"),
        sa.Column("snippet", sa.Text(), nullable=True, comment="当时切片内容的前 200 字；彻底清除后为空"),
        sa.Column(
            "final_rank",
            sa.Integer(),
            nullable=True,
            comment="在最终返回结果中的名次，从 1 开始；没有返回为空",
        ),
        sa.Column(
            "purged_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="彻底清除摘要和文档名的时间；没有清除为空",
        ),
        sa.PrimaryKeyConstraint("retrieval_id", "chunk_id", "created_at", name=op.f("pk_retrieval_log_hit")),
        comment="检索涉及的切片快照：一次检索中出现在任何一步的每个不同切片一行；按月分区",
        postgresql_partition_by="RANGE (created_at)",
    )
    op.create_index(
        "ix_retrieval_log_hit_chunk_id_created_at",
        "retrieval_log_hit",
        ["chunk_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_retrieval_log_hit_doc_id_created_at", "retrieval_log_hit", ["doc_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_retrieval_log_hit_kb_id_created_at", "retrieval_log_hit", ["kb_id", "created_at"], unique=False
    )
    op.create_table(
        "provider_model",
        sa.Column("id", sa.String(length=32), nullable=False, comment="主键"),
        sa.Column("provider_id", sa.String(length=32), nullable=False, comment="所属模型连接"),
        sa.Column(
            "name", sa.String(length=128), nullable=False, comment="模型名，调用接口时原样传给 model 参数"
        ),
        sa.Column(
            "model_type",
            sa.String(length=16),
            nullable=False,
            comment="模型类型：embedding 向量模型，rerank 重排序模型",
        ),
        sa.Column("dim", sa.Integer(), nullable=True, comment="向量维度，添加时试调得到；rerank 模型为空"),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            comment="available 可用；offline 最近一次获取模型列表时连接里已没有这个模型",
        ),
        sa.Column(
            "enabled", sa.Boolean(), nullable=False, comment="是否允许知识库选用；停用不影响已在使用的知识库"
        ),
        sa.Column(
            "is_default",
            sa.Boolean(),
            nullable=False,
            comment="是否为新建知识库默认选用的向量模型；只对 embedding 有效，全平台最多一个",
        ),
        sa.Column(
            "checked_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="最近一次在连接的模型列表中看到它的时间",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="最后修改时间",
        ),
        sa.ForeignKeyConstraint(
            ["provider_id"], ["model_provider.id"], name=op.f("fk_provider_model_provider_id_model_provider")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_model")),
        sa.UniqueConstraint("provider_id", "name", name=op.f("uq_provider_model_provider_id_name")),
        comment="连接下的模型：管理员从连接的模型列表中选择添加，分 embedding（向量）和 rerank（重排序）两类",
    )
    op.create_index(op.f("ix_provider_model_provider_id"), "provider_model", ["provider_id"], unique=False)
    op.create_table(
        "knowledge_base",
        sa.Column("id", sa.String(length=32), nullable=False, comment="主键"),
        sa.Column("name", sa.String(length=128), nullable=False, comment="知识库名称"),
        sa.Column("description", sa.Text(), nullable=False, comment="描述"),
        sa.Column("is_public", sa.Boolean(), nullable=False, comment="是否公开；公开时所有账号可只读"),
        sa.Column(
            "collection_name",
            sa.String(length=64),
            nullable=False,
            comment="对应的 Milvus 集合名，格式 kb_<主键>",
        ),
        sa.Column(
            "embedding_model_id",
            sa.String(length=32),
            nullable=True,
            comment="这个知识库使用的向量模型；入库、切片修改、检索都用它。更换后需重建索引",
        ),
        sa.Column(
            "rerank_model_id",
            sa.String(length=32),
            nullable=True,
            comment="检索时用来重排序的 rerank 模型；为空表示不重排序。修改后立即生效，不需要重建索引",
        ),
        sa.Column(
            "recall_top_k",
            sa.Integer(),
            server_default="30",
            nullable=False,
            comment="召回数量：每次检索从这个知识库取出、送去排序的候选数，1~100",
        ),
        sa.Column(
            "rerank_top_n",
            sa.Integer(),
            server_default="10",
            nullable=False,
            comment="返回数量：这个知识库最多保留的结果数（有重排序时为重排序后保留数），1~50，不大于召回数量",
        ),
        sa.Column(
            "embedding_model",
            sa.String(length=128),
            nullable=False,
            comment="向量模型名（冗余保存，便于显示和排查）",
        ),
        sa.Column("embedding_dim", sa.Integer(), nullable=False, comment="向量维度，与集合的向量字段一致"),
        sa.Column(
            "chunk_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="默认切分设置：切分方式（general 通用分段 / parent_child 父子分段，建库后不能改）、分隔符、最大长度、重叠、子段分隔符、子段最大长度",
        ),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            comment="状态：active 正常，rebuilding 正在重建索引，deleting 正在删除",
        ),
        sa.Column(
            "rebuild_error", sa.Text(), nullable=True, comment="最近一次重建索引失败的原因；成功后清空"
        ),
        sa.Column("created_by", sa.String(length=32), nullable=False, comment="创建者账号"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="最后修改时间",
        ),
        sa.CheckConstraint(
            "recall_top_k BETWEEN 1 AND 100 AND rerank_top_n BETWEEN 1 AND 50 AND rerank_top_n <= recall_top_k",
            name=op.f("ck_knowledge_base_recall_counts"),
        ),
        sa.ForeignKeyConstraint(
            ["embedding_model_id"],
            ["provider_model.id"],
            name=op.f("fk_knowledge_base_embedding_model_id_provider_model"),
        ),
        sa.ForeignKeyConstraint(
            ["rerank_model_id"],
            ["provider_model.id"],
            name=op.f("fk_knowledge_base_rerank_model_id_provider_model"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_base")),
        sa.UniqueConstraint("collection_name", name=op.f("uq_knowledge_base_collection_name")),
        comment="知识库：一个知识库对应 Milvus 中的一个集合",
    )
    op.create_index(
        op.f("ix_knowledge_base_embedding_model_id"), "knowledge_base", ["embedding_model_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_base_rerank_model_id"), "knowledge_base", ["rerank_model_id"], unique=False
    )
    op.create_table(
        "document",
        sa.Column("id", sa.String(length=32), nullable=False, comment="主键"),
        sa.Column("kb_id", sa.String(length=32), nullable=False, comment="所属知识库"),
        sa.Column("name", sa.String(length=255), nullable=False, comment="文件名"),
        sa.Column(
            "file_type",
            sa.String(length=16),
            nullable=False,
            comment="文件类型：txt、md、docx、pdf、xlsx、csv",
        ),
        sa.Column("file_size", sa.BigInteger(), nullable=False, comment="文件大小，字节"),
        sa.Column(
            "storage_key", sa.String(length=255), nullable=False, comment="当前生效版本在 MinIO 中的位置"
        ),
        sa.Column(
            "sha256", sa.String(length=64), nullable=False, comment="当前生效文件的内容哈希，用于识别重复上传"
        ),
        sa.Column(
            "generation",
            sa.Integer(),
            nullable=False,
            comment="当前生效的版本号；0 表示还没有任何版本可检索，每次入库成功后加一",
        ),
        sa.Column(
            "pending_storage_key",
            sa.String(length=255),
            nullable=True,
            comment="替换过程中新文件在 MinIO 中的位置，替换完成后清空",
        ),
        sa.Column(
            "pending_info",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="替换过程中新文件的文件名、类型、大小、内容哈希；替换完成后写入正式字段并清空",
        ),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            comment="处理状态：parsing 解析中，pending_confirm 待确认，embedding 向量化中，ready 可用，failed 失败",
        ),
        sa.Column(
            "failed_stage",
            sa.String(length=16),
            nullable=True,
            comment="失败发生在哪一步：parse 解析与切分，embed 向量化与入库；重试时从这一步继续",
        ),
        sa.Column("error_message", sa.Text(), nullable=True, comment="处理失败的原因"),
        sa.Column(
            "auto_confirm", sa.Boolean(), nullable=False, comment="是否跳过人工确认：解析完成后直接向量化入库"
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, comment="是否启用；停用后其切片不参与检索"),
        sa.Column(
            "chunk_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="本文档使用的切分设置，方式与所属知识库相同，参数可以不同",
        ),
        sa.Column(
            "active_chunk_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="准备新版本（替换或重新切分）期间，保存已入库版本的切分设置；放弃新版本时据此恢复，新版本入库后清空",
        ),
        sa.Column(
            "chunk_count",
            sa.Integer(),
            nullable=False,
            comment="最近一次切分得到的切片数；父子分段时是父段数，不含子段",
        ),
        sa.Column(
            "tags",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="上传时填写的自定义标签（键值对），会复制到每个切片的元数据",
        ),
        sa.Column("created_by", sa.String(length=32), nullable=False, comment="上传者账号"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="最后修改时间",
        ),
        sa.ForeignKeyConstraint(
            ["kb_id"], ["knowledge_base.id"], name=op.f("fk_document_kb_id_knowledge_base")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document")),
        comment="文档：上传到知识库的一个文件",
    )
    op.create_index("ix_document_kb_id_created_at", "document", ["kb_id", "created_at"], unique=False)
    op.create_index("ix_document_kb_id_sha256", "document", ["kb_id", "sha256"], unique=False)
    op.create_table(
        "chunk",
        sa.Column("id", sa.String(length=32), nullable=False, comment="主键，同时是 Milvus 中的主键"),
        sa.Column("kb_id", sa.String(length=32), nullable=False, comment="所属知识库"),
        sa.Column("doc_id", sa.String(length=32), nullable=False, comment="所属文档"),
        sa.Column(
            "generation",
            sa.Integer(),
            nullable=False,
            comment="所属的文档版本号；等于文档的 generation 时已生效，大一号时是正在准备的新版本",
        ),
        sa.Column(
            "kind",
            sa.String(length=16),
            nullable=False,
            comment="种类：chunk 通用分段的切片，parent 父段（只在 PG），child 子段（进 Milvus，用于匹配）",
        ),
        sa.Column(
            "parent_id", sa.String(length=32), nullable=True, comment="子段所属的父段；通用切片和父段为空"
        ),
        sa.Column(
            "seq",
            sa.Integer(),
            nullable=False,
            comment="序号，从 0 开始：通用切片和父段是在文档中的顺序，子段是在所属父段内的顺序",
        ),
        sa.Column("content", sa.Text(), nullable=False, comment="切片正文"),
        sa.Column("char_count", sa.Integer(), nullable=False, comment="正文字数"),
        sa.Column("enabled", sa.Boolean(), nullable=False, comment="是否启用"),
        sa.Column(
            "origin", sa.String(length=16), nullable=False, comment="来源：auto 自动切分，manual 手工新增"
        ),
        sa.Column("is_edited", sa.Boolean(), nullable=False, comment="是否被手工修改过"),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="元数据：自定义标签 tags；2026-12-08 前切分的切片还可能带章节标题路径 heading_path、页码 page",
        ),
        sa.Column(
            "sync_status",
            sa.String(length=16),
            nullable=False,
            comment="与 Milvus 的同步状态：pending 待同步，synced 已同步，failed 失败",
        ),
        sa.Column("updated_by", sa.String(length=32), nullable=True, comment="最后修改者账号"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="最后修改时间",
        ),
        sa.ForeignKeyConstraint(
            ["doc_id"], ["document.id"], name=op.f("fk_chunk_doc_id_document"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["chunk.id"], name=op.f("fk_chunk_parent_id_chunk"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chunk")),
        comment="切片：文档切分后的一段文字，是检索的基本单位；父子分段时分父段和子段两层",
    )
    op.create_index("ix_chunk_doc_id_generation_seq", "chunk", ["doc_id", "generation", "seq"], unique=False)
    op.create_index("ix_chunk_kb_id", "chunk", ["kb_id"], unique=False)
    op.create_index("ix_chunk_parent_id", "chunk", ["parent_id"], unique=False)
    # 检索记录三张分区表：兜底分区和当前月起的月分区（之后由每日维护补建）
    bind = op.get_bind()
    for table in partitions.TABLES:
        partitions.create_default(bind, table)
    partitions.ensure_partitions(bind)


def downgrade() -> None:
    op.drop_index("ix_chunk_parent_id", table_name="chunk")
    op.drop_index("ix_chunk_kb_id", table_name="chunk")
    op.drop_index("ix_chunk_doc_id_generation_seq", table_name="chunk")
    op.drop_table("chunk")
    op.drop_index("ix_document_kb_id_sha256", table_name="document")
    op.drop_index("ix_document_kb_id_created_at", table_name="document")
    op.drop_table("document")
    op.drop_index(op.f("ix_knowledge_base_rerank_model_id"), table_name="knowledge_base")
    op.drop_index(op.f("ix_knowledge_base_embedding_model_id"), table_name="knowledge_base")
    op.drop_table("knowledge_base")
    op.drop_index(op.f("ix_provider_model_provider_id"), table_name="provider_model")
    op.drop_table("provider_model")
    op.drop_index("ix_retrieval_log_hit_kb_id_created_at", table_name="retrieval_log_hit")
    op.drop_index("ix_retrieval_log_hit_doc_id_created_at", table_name="retrieval_log_hit")
    op.drop_index("ix_retrieval_log_hit_chunk_id_created_at", table_name="retrieval_log_hit")
    op.drop_table("retrieval_log_hit")
    op.drop_table("retrieval_log_detail")
    op.drop_index(
        "ix_retrieval_log_trace_id_created_at",
        table_name="retrieval_log",
        postgresql_where=sa.text("trace_id IS NOT NULL"),
    )
    op.drop_index("ix_retrieval_log_kb_ids", table_name="retrieval_log", postgresql_using="gin")
    op.drop_index("ix_retrieval_log_id", table_name="retrieval_log")
    op.drop_index("ix_retrieval_log_created_at", table_name="retrieval_log")
    op.drop_index("ix_retrieval_log_account_id_created_at", table_name="retrieval_log")
    op.drop_table("retrieval_log")
    op.drop_table("model_provider")
