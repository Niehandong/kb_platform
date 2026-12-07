// 检索记录详情（设计文档 17.7 节）：一次检索从条件到各步骤名次的完整过程。
// 点击任何列表里的切片即「追踪」它：所有列表高亮这个切片，顶部汇总它在各步骤的名次。
import { AimOutlined, CloseOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Empty, Result, Space, Spin, Table, Tabs, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import dayjs from "dayjs";
import { ReactNode, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { errorText, http } from "../../../api";
import PageContainer from "../../../platform/components/PageContainer";
import { DETAIL_STATUS, MODE, RetrievalLog } from "../components/RetrievalLogTable";

type ChunkState = "exists" | "chunk_gone" | "doc_deleted" | "purged";

interface ChunkInfo {
  kb_id: string;
  kb_name: string;
  doc_id: string;
  doc_name: string | null;
  seq: number;
  snippet: string | null;
  final_rank: number | null;
  current: ChunkState;
}

interface Ranked {
  chunk_id: string | null;
  rank: number;
  score: number;
  hidden?: boolean;
}

interface RerankItem {
  chunk_id: string | null;
  before_rank: number;
  after_rank: number;
  score: number;
  hidden?: boolean;
}

interface CollectionCond {
  kb_id: string;
  kb_name: string;
  collection_name: string;
  embedding_model: { id: string; name: string; dim: number } | null;
  vector_cache_hit: boolean | null;
  rerank_model: { id: string; name: string } | null;
  limit: number;
}

interface CollectionStage {
  kb_id: string;
  dense: Ranked[];
  sparse: Ranked[];
  threshold_dropped: number;
}

interface Detail extends RetrievalLog {
  kb_ids: string[];
  conditions: {
    request?: Record<string, unknown> & { top_k?: number; filter?: unknown };
    keyword_tokens?: string[];
    milvus_filter?: string | null;
    collections?: CollectionCond[];
    skipped?: { kb_id: string; kb_name: string; reason: string }[];
    rerank_pool_size?: number;
    timings_ms?: Record<string, number>;
  } | null;
  stages: {
    collections?: CollectionStage[];
    fusion?: { score_type: string; list: Ranked[] };
    rerank?: {
      executed: boolean;
      skipped_reason: string | null;
      error: string | null;
      groups: { rerank_model_id: string | null; candidates: number }[];
      score_type: string;
      list: RerankItem[];
    };
    final?: { score_type: string; reranked: boolean; list: Ranked[] };
    warnings?: string[];
  } | null;
  error: { stage?: string; code?: string; message?: string } | null;
  chunks: Record<string, ChunkInfo>;
  hidden_kb_count: number;
}

const STATE: Record<ChunkState, { text: string; color?: string }> = {
  exists: { text: "现存", color: "green" },
  chunk_gone: { text: "切片已不存在", color: "orange" },
  doc_deleted: { text: "文档已删除", color: "red" },
  purged: { text: "已清除" },
};

const STAGE_TEXT: Record<string, string> = {
  resolve: "权限与知识库判定",
  embedding: "查询向量化",
  vector_store: "向量库检索",
  merge: "合并",
  rerank: "重排序",
  internal: "其他",
};

const SCORE_TYPE: Record<string, string> = {
  cosine: "余弦相似度",
  bm25: "关键字相关度",
  rrf: "按名次融合",
  rerank: "重排序相关度",
};

const score = (s: number) => <span className="num">{s.toFixed(4)}</span>;

export default function RetrievalDetail() {
  const { retrievalId } = useParams();
  const { message } = App.useApp();
  const [data, setData] = useState<Detail | null>(null);
  const [error, setError] = useState("");
  const [traced, setTraced] = useState<string | null>(null);

  useEffect(() => {
    http
      .get<Detail>(`/logs/retrievals/${retrievalId}`)
      .then((r) => setData(r.data))
      .catch((e) => setError(errorText(e)));
  }, [retrievalId, message]);

  const ranks = useMemo(() => (data ? tracePath(data, traced) : null), [data, traced]);

  if (error) return <Result status="warning" title={error} extra={<Link to="/my-retrievals">我的检索记录</Link>} />;
  if (!data)
    return (
      <div className="center-spin">
        <Spin />
      </div>
    );

  const { conditions: cond, stages } = data;
  const topK = (cond?.request?.top_k as number | undefined) ?? data.top_k;
  const status = DETAIL_STATUS[data.detail_status];

  // 切片单元格：文档名、序号、知识库；点击即追踪
  const chunkCell = (id: string | null, hidden?: boolean): ReactNode => {
    if (hidden || !id) return <span className="muted">无权查看</span>;
    const c = data.chunks[id];
    if (!c) return <span className="muted">{id}</span>;
    return (
      <a
        onClick={(e) => {
          e.stopPropagation();
          setTraced(traced === id ? null : id);
        }}
        title="点击追踪这个切片在各步骤的名次"
      >
        {c.doc_name ?? <span className="muted">（已清除）</span>} · 第 {c.seq + 1} 片
      </a>
    );
  };
  const rowProps = (id: string | null, hidden?: boolean) => ({
    className: hidden ? "trace-hidden" : id && id === traced ? "trace-row" : undefined,
  });
  const kbCell = (id: string | null) => (id && data.chunks[id] ? data.chunks[id].kb_name : "");
  const multiKb = (cond?.collections?.length ?? 0) > 1;

  const rankedColumns = (withSnippet: boolean): ColumnsType<Ranked> => [
    { title: "名次", width: 64, render: (_, x) => <span className="num">{x.rank}</span> },
    { title: "分数", width: 100, render: (_, x) => score(x.score) },
    { title: "切片", width: 260, render: (_, x) => chunkCell(x.chunk_id, x.hidden) },
    ...(multiKb ? [{ title: "知识库", width: 140, render: (_: unknown, x: Ranked) => kbCell(x.chunk_id) }] : []),
    ...(withSnippet
      ? [
          {
            title: "摘要",
            ellipsis: true,
            render: (_: unknown, x: Ranked) => (x.chunk_id ? data.chunks[x.chunk_id]?.snippet ?? "" : ""),
          },
        ]
      : []),
  ];

  return (
    <PageContainer
      breadcrumb={[{ title: "检索记录", to: "/my-retrievals" }, { title: data.id }]}
      title="检索过程"
      tags={
        <Tag color={status?.color} bordered={false}>
          过程详情：{status?.text ?? data.detail_status}
        </Tag>
      }
      description={
        <Descriptions
          size="small"
          column={{ xs: 1, md: 3 }}
          items={[
            { key: "time", label: "时间", children: dayjs(data.created_at).format("YYYY-MM-DD HH:mm:ss") },
            { key: "who", label: "发起人", children: data.account_name },
            {
              key: "key",
              label: "密钥",
              children: data.via_api_key ? data.api_key_name : "无（管理界面召回测试）",
            },
            { key: "trace", label: "追踪号", children: data.trace_id ?? "—" },
            { key: "query", label: "查询文本", children: data.query, span: 2 },
            { key: "mode", label: "检索方式", children: MODE[data.mode] ?? data.mode },
            { key: "top_k", label: "返回条数", children: <span className="num">{data.top_k}</span> },
            {
              key: "status",
              label: "结果",
              children:
                data.status === "ok" ? (
                  <Tag color="green">成功，返回 {data.result_count} 条</Tag>
                ) : (
                  <Tag color={data.status === "forbidden" ? "orange" : "red"}>
                    {data.status === "forbidden" ? "无权限" : "出错"} {data.error_code}
                  </Tag>
                ),
            },
            { key: "took", label: "总耗时", children: <span className="num">{data.took_ms} 毫秒</span> },
            {
              key: "id",
              label: "检索编号",
              children: <Typography.Text copyable={{ text: data.id }}>{data.id}</Typography.Text>,
            },
          ]}
        />
      }
    >
      {data.detail_status === "none" ? (
        <Alert type="info" showIcon message="该记录产生于功能上线之前，没有保存检索过程。" />
      ) : data.detail_status === "missing" ? (
        <Alert type="warning" showIcon message="本次检索的过程详情保存失败。" />
      ) : (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          {data.hidden_kb_count > 0 && (
            <Alert
              type="info"
              showIcon
              message={`本次还查询了 ${data.hidden_kb_count} 个你无权查看的知识库，相关条目只显示名次和分数。`}
            />
          )}
          {data.error && (
            <Alert
              type="error"
              showIcon
              message={`检索在「${STAGE_TEXT[data.error.stage ?? ""] ?? data.error.stage}」这一步失败：${data.error.message ?? ""}`}
              description={data.error.code}
            />
          )}
          {stages?.warnings?.map((w) => <Alert key={w} type="warning" showIcon message={w} />)}

          {traced && ranks && (
            <Alert
              className="trace-bar"
              type="success"
              icon={<AimOutlined />}
              showIcon
              message={
                <Space wrap>
                  <span>
                    正在追踪：{data.chunks[traced]?.doc_name ?? "（已清除）"} · 第 {(data.chunks[traced]?.seq ?? 0) + 1}{" "}
                    片
                  </span>
                  <span className="num">{ranks}</span>
                </Space>
              }
              action={
                <Button size="small" type="text" icon={<CloseOutlined />} onClick={() => setTraced(null)}>
                  取消
                </Button>
              }
            />
          )}

          <Conditions data={data} />

          <Card title="最终结果" extra={stages?.final && <span className="muted">{SCORE_TYPE[stages.final.score_type]}</span>}>
            <Table<Ranked>
              rowKey={(x) => `${x.rank}`}
              size="small"
              pagination={false}
              dataSource={stages?.final?.list ?? []}
              onRow={(x) => rowProps(x.chunk_id, x.hidden)}
              locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有返回结果" /> }}
              columns={[
                ...rankedColumns(true),
                {
                  title: "切片现状",
                  width: 120,
                  render: (_, x) => {
                    const c = x.chunk_id ? data.chunks[x.chunk_id] : null;
                    if (!c) return null;
                    const s = STATE[c.current];
                    return c.current === "exists" ? (
                      <Link to={`/doc/${c.doc_id}`}>
                        <Tag color={s.color} bordered={false}>
                          {s.text}
                        </Tag>
                      </Link>
                    ) : (
                      <Tag color={s.color} bordered={false}>
                        {s.text}
                      </Tag>
                    );
                  },
                },
              ]}
            />
          </Card>

          <RerankCard data={data} topK={topK} chunkCell={chunkCell} rowProps={rowProps} />

          <Card
            title="粗排（融合后的候选）"
            extra={stages?.fusion && <span className="muted">{SCORE_TYPE[stages.fusion.score_type]}</span>}
          >
            <Table<Ranked>
              rowKey={(x) => `${x.rank}`}
              size="small"
              pagination={{ pageSize: 20, hideOnSinglePage: true, showSizeChanger: false }}
              dataSource={stages?.fusion?.list ?? []}
              onRow={(x) => rowProps(x.chunk_id, x.hidden)}
              columns={rankedColumns(true)}
            />
          </Card>

          <Card title="各知识库的两路召回">
            {stages?.collections?.length ? (
              <Tabs
                items={stages.collections.map((c) => {
                  const name = cond?.collections?.find((x) => x.kb_id === c.kb_id)?.kb_name ?? c.kb_id;
                  const side = (title: string, list: Ranked[]) => (
                    <div style={{ flex: 1, minWidth: 320 }}>
                      <Typography.Title level={5}>{title}</Typography.Title>
                      <Table<Ranked>
                        rowKey={(x) => `${x.rank}`}
                        size="small"
                        pagination={{ pageSize: 20, hideOnSinglePage: true, showSizeChanger: false }}
                        dataSource={list}
                        onRow={(x) => rowProps(x.chunk_id, x.hidden)}
                        locale={{ emptyText: "本次没有走这一路" }}
                        columns={[
                          { title: "名次", width: 56, render: (_, x) => <span className="num">{x.rank}</span> },
                          { title: "分数", width: 90, render: (_, x) => score(x.score) },
                          { title: "切片", render: (_, x) => chunkCell(x.chunk_id, x.hidden) },
                        ]}
                      />
                    </div>
                  );
                  return {
                    key: c.kb_id,
                    label: name,
                    children: (
                      <>
                        {c.threshold_dropped > 0 && (
                          <p className="muted">按分数下限过滤掉了 {c.threshold_dropped} 条。</p>
                        )}
                        <div style={{ display: "flex", gap: 24, flexWrap: "wrap" }}>
                          {side("关键字一路", c.sparse)}
                          {side("向量一路", c.dense)}
                        </div>
                      </>
                    ),
                  };
                })}
              />
            ) : (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="这次检索没有走到向量库" />
            )}
          </Card>
        </Space>
      )}
    </PageContainer>
  );
}

function Conditions({ data }: { data: Detail }) {
  const cond = data.conditions;
  if (!cond) return null;
  const order = Object.keys(STAGE_TEXT);
  const timings = Object.entries(cond.timings_ms ?? {})
    .filter(([k]) => k !== "total")
    .sort(([a], [b]) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99));
  const rerank = data.stages?.rerank;
  const total = cond.timings_ms?.total ?? Math.max(1, ...timings.map(([, v]) => v));
  const filter = cond.request?.filter as { doc_ids?: string[] | null; tags?: Record<string, string> | null } | undefined;
  return (
    <Card title="检索条件">
      <Descriptions
        size="small"
        column={{ xs: 1, md: 2 }}
        items={[
          {
            key: "tokens",
            label: "分词结果",
            children: (
              <Space size={[4, 4]} wrap>
                {(cond.keyword_tokens ?? []).map((t) => (
                  <Tag key={t} bordered={false}>
                    {t}
                  </Tag>
                ))}
              </Space>
            ),
          },
          {
            key: "rerank",
            label: "重排序",
            children: rerank?.executed
              ? `候选 ${cond.rerank_pool_size ?? "—"} 条`
              : rerank?.error
                ? "调用失败"
                : rerank?.skipped_reason ?? "未执行",
          },
          {
            key: "filter",
            label: "过滤条件",
            children:
              filter && (filter.doc_ids?.length || Object.keys(filter.tags ?? {}).length)
                ? [
                    filter.doc_ids?.length ? `限定 ${filter.doc_ids.length} 份文档` : "",
                    ...Object.entries(filter.tags ?? {}).map(([k, v]) => `${k}=${v}`),
                  ]
                    .filter(Boolean)
                    .join("；")
                : "无",
          },
          {
            key: "threshold",
            label: "分数下限",
            children: (cond.request?.score_threshold as number | null | undefined) ?? "无",
          },
          ...(cond.milvus_filter
            ? [{ key: "expr", label: "Milvus 表达式", span: 2, children: <code>{cond.milvus_filter}</code> }]
            : []),
        ]}
      />
      {cond.collections?.length ? (
        <Table<CollectionCond>
          style={{ marginTop: 12 }}
          rowKey="kb_id"
          size="small"
          pagination={false}
          dataSource={cond.collections}
          columns={[
            { title: "知识库", dataIndex: "kb_name" },
            {
              title: "向量模型",
              render: (_, c) => (c.embedding_model ? `${c.embedding_model.name}（${c.embedding_model.dim} 维）` : "—"),
            },
            {
              title: "查询向量",
              width: 110,
              render: (_, c) => (c.vector_cache_hit == null ? "—" : c.vector_cache_hit ? "取自缓存" : "现算"),
            },
            { title: "重排序模型", render: (_, c) => c.rerank_model?.name ?? "未设置" },
            { title: "召回数量", width: 90, align: "right", render: (_, c) => <span className="num">{c.limit}</span> },
          ]}
        />
      ) : null}
      {cond.skipped?.length ? (
        <Alert
          style={{ marginTop: 12 }}
          type="warning"
          showIcon
          message="跳过的知识库"
          description={cond.skipped.map((s) => `${s.kb_name}：${s.reason}`).join("；")}
        />
      ) : null}
      {timings.length > 0 && (
        <div className="timing-bars">
          <Typography.Text type="secondary">各步骤耗时（总计 {total} 毫秒）</Typography.Text>
          {timings.map(([k, v]) => (
            <div key={k} className="timing-row">
              <span className="timing-label">{STAGE_TEXT[k] ?? k}</span>
              <span className="timing-track">
                <span className="timing-fill" style={{ width: `${Math.max(1, (v / total) * 100)}%` }} />
              </span>
              <span className="num timing-value">{v} 毫秒</span>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

function RerankCard({
  data,
  topK,
  chunkCell,
  rowProps,
}: {
  data: Detail;
  topK: number;
  chunkCell: (id: string | null, hidden?: boolean) => ReactNode;
  rowProps: (id: string | null, hidden?: boolean) => { className?: string };
}) {
  const rerank = data.stages?.rerank;
  if (!rerank) return null;
  return (
    <Card
      title="精排（重排序）"
      extra={
        rerank.executed && (
          <span className="muted">
            {rerank.groups.length > 1 ? `${rerank.groups.length} 组模型，按名次融合` : SCORE_TYPE[rerank.score_type]}
          </span>
        )
      }
    >
      {!rerank.executed ? (
        rerank.error ? (
          <Alert type="error" showIcon message={`重排序失败，结果是粗排结果：${rerank.error}`} />
        ) : (
          <Alert type="info" showIcon message={`没有执行重排序：${rerank.skipped_reason ?? "原因未知"}`} />
        )
      ) : (
        <Table<RerankItem>
          rowKey={(x) => `${x.before_rank}`}
          size="small"
          pagination={{ pageSize: 20, hideOnSinglePage: true, showSizeChanger: false }}
          dataSource={rerank.list}
          onRow={(x) => rowProps(x.chunk_id, x.hidden)}
          columns={[
            {
              title: "名次变化",
              width: 170,
              render: (_, x) => (
                <span className="num">
                  {x.before_rank} → {x.after_rank}
                </span>
              ),
            },
            {
              title: "",
              width: 120,
              render: (_, x) =>
                x.before_rank <= topK && x.after_rank > topK ? (
                  <Tag color="red">掉出返回范围</Tag>
                ) : x.before_rank > topK && x.after_rank <= topK ? (
                  <Tag color="green">提进返回范围</Tag>
                ) : null,
            },
            { title: "分数", width: 100, render: (_, x) => score(x.score) },
            { title: "切片", render: (_, x) => chunkCell(x.chunk_id, x.hidden) },
          ]}
        />
      )}
    </Card>
  );
}

/** 追踪切片在各步骤的名次，例如「关键字 3 → 向量 未召回 → 粗排 6 → 精排 14 → 未返回」 */
function tracePath(data: Detail, id: string | null): string | null {
  if (!id || !data.stages) return null;
  const s = data.stages;
  const kb = data.chunks[id]?.kb_id;
  const col = s.collections?.find((c) => c.kb_id === kb);
  const find = (list?: Ranked[]) => list?.find((x) => x.chunk_id === id)?.rank;
  const parts: string[] = [];
  if (col) {
    if (col.sparse.length) parts.push(`关键字 ${find(col.sparse) ?? "未召回"}`);
    if (col.dense.length) parts.push(`向量 ${find(col.dense) ?? "未召回"}`);
  }
  if (s.fusion) parts.push(`粗排 ${find(s.fusion.list) ?? "未进入"}`);
  if (s.rerank?.executed) parts.push(`精排 ${s.rerank.list.find((x) => x.chunk_id === id)?.after_rank ?? "未进入"}`);
  const final = find(s.final?.list);
  parts.push(final ? `最终第 ${final} 名` : "未返回");
  return parts.join(" → ");
}
