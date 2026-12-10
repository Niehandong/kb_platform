// 检索记录详情（设计文档 17.7 节）：一次检索从条件到各步骤名次的完整过程。
// 点击任何列表里的切片即「追踪」它：所有列表高亮这个切片，顶部汇总它在各步骤的名次。
import { AimOutlined, CloseOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Descriptions,
  Empty,
  Popover,
  Result,
  Space,
  Spin,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import dayjs from "dayjs";
import { ReactNode, useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { errorText, http } from "../../../api";
import PageContainer from "../../../platform/components/PageContainer";
import { DETAIL_STATUS, MODE, RetrievalLog } from "../components/RetrievalLogTable";
import { parseSource, RetrievalSource } from "../retrievalSource";

type ChunkState = "exists" | "chunk_gone" | "doc_deleted" | "purged";

interface ChunkInfo {
  kb_id: string;
  kb_name: string;
  doc_id: string;
  doc_name: string | null;
  seq: number;
  snippet: string | null;
  /** 切片仍然存在时的当前完整内容 */
  content: string | null;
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
  kept?: boolean;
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
  top_n?: number;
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
    /** 父子分段的库：子段合并成父段，children 是合成它的子段（设计文档 22.6 节） */
    parents?: { list: (Ranked & { children?: string[] })[] };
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
  merge_parents: "合并父段",
  rerank: "重排序",
  internal: "其他",
};

const SCORE_TYPE: Record<string, string> = {
  cosine: "余弦相似度",
  bm25: "关键字相关度",
  rrf: "按名次融合",
  rerank: "重排序相关度",
};

const MODE_DESC: Record<string, string> = {
  vector: "向量检索（只走向量一路）",
  keyword: "关键字检索（只走关键字一路）",
  hybrid: "混合检索（向量、关键字两路并行，按名次融合）",
};

const score = (s: number) => <span className="num">{s.toFixed(4)}</span>;

/** 子段编号 → 所属父段编号；通用分段的检索为空 */
function parentOf(data: Detail): Map<string, string> {
  const map = new Map<string, string>();
  for (const p of data.stages?.parents?.list ?? []) {
    if (!p.chunk_id) continue;
    for (const child of p.children ?? []) map.set(child, p.chunk_id);
  }
  return map;
}

/** 切片的叫法：通用切片「第 N 片」，父段「第 N 段」，子段「子段 N-M」 */
function chunkName(data: Detail, id: string, parents: Map<string, string>): string {
  const c = data.chunks[id];
  if (!c) return id;
  const parentId = parents.get(id);
  if (parentId) {
    const p = data.chunks[parentId];
    return p ? `子段 ${p.seq + 1}-${c.seq + 1}` : `子段 ${c.seq + 1}`;
  }
  const isParent = (data.stages?.parents?.list ?? []).some((x) => x.chunk_id === id && x.children?.length);
  return isParent ? `第 ${c.seq + 1} 段` : `第 ${c.seq + 1} 片`;
}

export default function RetrievalDetail() {
  const { retrievalId } = useParams();
  const [params] = useSearchParams();
  const source = parseSource(params);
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

  if (error) {
    const back = backCrumbs(source).find((c) => c.to);
    return <Result status="warning" title={error} extra={back && <Link to={back.to!}>回到{back.title}</Link>} />;
  }
  if (!data)
    return (
      <div className="center-spin">
        <Spin />
      </div>
    );

  const { conditions: cond, stages } = data;
  const topK = (cond?.request?.top_k as number | undefined) ?? data.top_k;
  const status = DETAIL_STATUS[data.detail_status];

  const parents = parentOf(data);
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
        {c.doc_name ?? <span className="muted">（已清除）</span>} · {chunkName(data, id, parents)}
      </a>
    );
  };
  const multiKb = (cond?.collections?.length ?? 0) > 1;

  return (
    <PageContainer
      breadcrumb={[...backCrumbs(source, data), { title: data.id }]}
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
            {
              key: "time",
              label: "时间",
              children: dayjs(data.created_at).format("YYYY-MM-DD HH:mm:ss"),
            },
            { key: "who", label: "发起人", children: data.account_name },
            {
              key: "key",
              label: "密钥",
              children: data.via_api_key ? data.api_key_name : "无（管理界面召回测试）",
            },
            { key: "trace", label: "追踪号", children: data.trace_id ?? "—" },
            { key: "query", label: "查询文本", children: data.query, span: 2 },
            {
              key: "mode",
              label: "检索方式",
              children: MODE_DESC[data.mode] ?? data.mode,
            },
            {
              key: "top_k",
              label: "返回上限",
              children: <span className="num">{data.top_k}</span>,
            },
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
            {
              key: "took",
              label: "总耗时",
              children: <span className="num">{data.took_ms} 毫秒</span>,
            },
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
          {stages?.warnings?.map((w) => (
            <Alert key={w} type="warning" showIcon message={w} />
          ))}

          {traced && ranks && (
            <Alert
              className="trace-bar"
              type="success"
              icon={<AimOutlined />}
              showIcon
              message={
                <Space wrap>
                  <span>
                    正在追踪：{data.chunks[traced]?.doc_name ?? "（已清除）"} · {chunkName(data, traced, parents)}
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

          {/* 按检索的先后顺序：先是各路召回，再是候选与重排序 */}
          <RecallCard data={data} chunkCell={chunkCell} traced={traced} />

          <ResultCard data={data} topK={topK} chunkCell={chunkCell} traced={traced} multiKb={multiKb} />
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
  const filter = cond.request?.filter as
    { doc_ids?: string[] | null; tags?: Record<string, string> | null } | undefined;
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
              ? `候选 ${data.stages?.fusion?.list.length ?? cond.rerank_pool_size ?? "—"} 条`
              : rerank?.error
                ? "调用失败"
                : (rerank?.skipped_reason ?? "未执行"),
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
            ? [
                {
                  key: "expr",
                  label: "Milvus 表达式",
                  span: 2,
                  children: <code>{cond.milvus_filter}</code>,
                },
              ]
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
            {
              title: "重排序模型",
              render: (_, c) => c.rerank_model?.name ?? "未设置",
            },
            {
              title: "召回数量",
              width: 90,
              align: "right",
              render: (_, c) => <span className="num">{c.limit}</span>,
            },
            {
              title: "返回数量",
              width: 90,
              align: "right",
              render: (_, c) => (c.top_n == null ? "—" : <span className="num">{c.top_n}</span>),
            },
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

/** 摘要单元格：表格里截断显示，鼠标移上去显示完整内容（切片已不存在时只有检索当时保存的前 200 字） */
function SnippetCell({ chunk }: { chunk?: ChunkInfo }) {
  if (!chunk) return null;
  const text = chunk.content ?? chunk.snippet;
  if (!text) return <span className="muted">（已清除）</span>;
  return (
    <Popover
      placement="left"
      mouseEnterDelay={0.2}
      title={
        chunk.content
          ? `${chunk.doc_name ?? ""} · 第 ${chunk.seq + 1} 片（共 ${chunk.content.length} 字）`
          : `${chunk.doc_name ?? ""} · 第 ${chunk.seq + 1} 片`
      }
      content={
        <div className="snippet-full">
          {!chunk.content && <div className="muted">原切片已不存在，以下是检索当时保存的前 200 字。</div>}
          {text}
        </div>
      }
    >
      <span className="snippet-cell">{chunk.snippet ?? text}</span>
    </Popover>
  );
}

type ChunkCell = (id: string | null, hidden?: boolean) => ReactNode;

/** 行样式：正在追踪 > 无权查看 > 最终返回（绿）/ 被重排序丢弃（灰） */
function rowClass(id: string | null, hidden: boolean | undefined, traced: string | null, mark?: "final" | "dropped") {
  if (hidden) return "trace-hidden";
  if (id && id === traced) return "trace-row";
  if (mark === "final") return "final-row";
  if (mark === "dropped") return "dropped-row";
  return undefined;
}

function stateTag(data: Detail, id: string | null) {
  const c = id ? data.chunks[id] : null;
  if (!c) return null;
  const s = STATE[c.current];
  const tag = (
    <Tag color={s.color} bordered={false}>
      {s.text}
    </Tag>
  );
  return c.current === "exists" ? <Link to={`/doc/${c.doc_id}`}>{tag}</Link> : tag;
}

/**
 * 检索结果。执行了重排序：列出送进重排序的全部候选，最终返回的高亮、被重排序丢弃的置灰；
 * 没有执行重排序：直接列出返回的全部结果。
 */
function ResultCard({
  data,
  topK,
  chunkCell,
  traced,
  multiKb,
}: {
  data: Detail;
  topK: number;
  chunkCell: ChunkCell;
  traced: string | null;
  multiKb: boolean;
}) {
  const s = data.stages;
  const rerank = s?.rerank;
  const recallType =
    ({ cosine: "相似度", bm25: "关键字分数", rrf: "融合分数" } as Record<string, string>)[
      s?.fusion?.score_type ?? ""
    ] ?? "召回分数";
  // 分数下限只在向量检索时生效，单路且单库时不再展示召回明细，在这里说明
  const thresholdDropped = (s?.collections ?? []).reduce((n, c) => n + c.threshold_dropped, 0);
  const thresholdNote = thresholdDropped > 0 && (
    <p className="muted">按分数下限过滤掉了 {thresholdDropped} 条召回结果。</p>
  );
  const childrenOf = new Map((s?.parents?.list ?? []).map((p) => [p.chunk_id, p.children ?? []]));
  const snippet = (id: string | null) => {
    const kids = id ? (childrenOf.get(id) ?? []) : [];
    return (
      <>
        {kids.length > 0 && <MatchedTag data={data} ids={kids} />}
        <SnippetCell chunk={id ? data.chunks[id] : undefined} />
      </>
    );
  };
  const kbCol = multiKb
    ? [
        {
          title: "知识库",
          width: 140,
          render: (_: unknown, x: { chunk_id: string | null }) => (x.chunk_id ? data.chunks[x.chunk_id]?.kb_name : ""),
        },
      ]
    : [];

  if (!rerank?.executed) {
    const note = rerank?.error
      ? `重排序调用失败，下面是未经重排序的结果：${rerank.error}`
      : `没有执行重排序（${rerank?.skipped_reason ?? "原因未知"}），下面是返回的全部结果。`;
    return (
      <Card title="检索结果" extra={s?.final && <span className="muted">{SCORE_TYPE[s.final.score_type]}</span>}>
        <Alert type={rerank?.error ? "warning" : "info"} showIcon message={note} style={{ marginBottom: 12 }} />
        {thresholdNote}
        <Table<Ranked>
          rowKey={(x) => `${x.rank}`}
          size="small"
          pagination={false}
          dataSource={s?.final?.list ?? []}
          onRow={(x) => ({ className: rowClass(x.chunk_id, x.hidden, traced) })}
          locale={{
            emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有返回结果" />,
          }}
          columns={[
            {
              title: "名次",
              width: 64,
              render: (_, x) => <span className="num">{x.rank}</span>,
            },
            { title: "分数", width: 100, render: (_, x) => score(x.score) },
            {
              title: "切片",
              width: 260,
              render: (_, x) => chunkCell(x.chunk_id, x.hidden),
            },
            ...kbCol,
            {
              title: "摘要",
              ellipsis: { showTitle: false },
              render: (_, x) => snippet(x.chunk_id),
            },
            {
              title: "切片现状",
              width: 120,
              render: (_, x) => stateTag(data, x.chunk_id),
            },
          ]}
        />
      </Card>
    );
  }

  // 左：送进重排序的全部候选，按召回分数排序；右：重排序后返回的结果，按重排序分数排序。
  // 父子分段时候选是合并后的父段
  const recall = s?.parents?.list ?? s?.fusion?.list ?? [];
  const finalList = s?.final?.list ?? [];
  const kept = new Set(finalList.map((x) => x.chunk_id).filter(Boolean));
  // 2026-12-08 起记录里有 kept；更早的记录按当时的 top_k 判断
  const keptRanks = new Set(rerank.list.filter((x) => x.kept ?? x.after_rank <= topK).map((x) => x.before_rank));
  const beforeRank = new Map(rerank.list.map((x) => [x.after_rank, x.before_rank]));
  const isKept = (x: Ranked) => (x.chunk_id ? kept.has(x.chunk_id) : keptRanks.has(x.rank));
  const rerankType = rerank.score_type === "rerank" ? "重排序分数" : SCORE_TYPE[rerank.score_type];
  const half = { flex: "1 1 520px", minWidth: 0 };
  return (
    <Card title={`检索结果（${data.mode === "hybrid" ? "候选" : "召回"} → 重排序）`}>
      {thresholdNote}
      <div className="split-panes">
        <div style={half}>
          <div className="pane-head">
            <b>{s?.parents ? "合并父段后的候选" : data.mode === "hybrid" ? "融合候选" : "召回"}</b>
            <span className="num">{recall.length} 条</span>
            <span className="muted">按{recallType}排序</span>
            <span className="legend">
              <i className="legend-final" />
              进入重排序结果 {keptRanks.size} 条
            </span>
            <span className="legend">
              <i className="legend-dropped" />
              被丢弃 {recall.length - keptRanks.size} 条
            </span>
          </div>
          <Table<Ranked>
            rowKey={(x) => `${x.rank}`}
            size="small"
            tableLayout="fixed"
            pagination={false}
            scroll={longList(recall)}
            dataSource={recall}
            onRow={(x) => ({ className: rowClass(x.chunk_id, x.hidden, traced, isKept(x) ? "final" : "dropped") })}
            columns={[
              { title: "名次", width: 48, render: (_, x) => <span className="num">{x.rank}</span> },
              { title: recallType, width: 88, render: (_, x) => score(x.score) },
              {
                title: "切片",
                width: 150,
                render: (_, x) => chunkCell(x.chunk_id, x.hidden),
              },
              ...kbCol,
              { title: "摘要", ellipsis: { showTitle: false }, render: (_, x) => snippet(x.chunk_id) },
            ]}
          />
        </div>
        <div style={half}>
          <div className="pane-head">
            <b>重排序后返回</b>
            <span className="num">{finalList.length} 条</span>
            <span className="muted">按{rerankType}排序</span>
            {rerank.groups.length > 1 && <span className="muted">涉及 {rerank.groups.length} 组重排序模型</span>}
          </div>
          <Table<Ranked>
            rowKey={(x) => `${x.rank}`}
            size="small"
            tableLayout="fixed"
            pagination={false}
            dataSource={finalList}
            onRow={(x) => ({ className: rowClass(x.chunk_id, x.hidden, traced, "final") })}
            columns={[
              { title: "名次", width: 48, render: (_, x) => <span className="num">{x.rank}</span> },
              { title: rerankType, width: 88, render: (_, x) => score(x.score) },
              {
                title: data.mode === "hybrid" ? "候选名次" : "召回名次",
                width: 80,
                render: (_, x) => {
                  const b = beforeRank.get(x.rank);
                  if (b == null) return null;
                  const d = b - x.rank;
                  return (
                    <span className="num">
                      {b}
                      {d !== 0 && (
                        <span className={d > 0 ? "rank-up" : "rank-down"}>{d > 0 ? ` ↑${d}` : ` ↓${-d}`}</span>
                      )}
                    </span>
                  );
                },
              },
              {
                title: "切片",
                width: 150,
                render: (_, x) => chunkCell(x.chunk_id, x.hidden),
              },
              ...kbCol,
              { title: "摘要", ellipsis: { showTitle: false }, render: (_, x) => snippet(x.chunk_id) },
              { title: "现状", width: 76, render: (_, x) => stateTag(data, x.chunk_id) },
            ]}
          />
        </div>
      </div>
    </Card>
  );
}

/** 超过这个条数时表格在内部滚动（表头固定），不分页，免得翻页时表格高度变化、分页器上下跳动 */
const SCROLL_ROWS = 30;
function longList(list: unknown[]) {
  return list.length > SCROLL_ROWS ? { y: 640 } : undefined;
}

/**
 * 各知识库的召回明细：只列出本次检索方式实际走的那一路（混合检索才有两路）。
 * 每一行标出它后来怎样了：最终返回（绿）、进入候选但没返回（普通）、没进候选（灰）；
 * 混合检索时还列出它在另一路的名次，看得出两路都召回的切片为什么在融合时排得靠前。
 */
function RecallCard({ data, chunkCell, traced }: { data: Detail; chunkCell: ChunkCell; traced: string | null }) {
  const s = data.stages;
  const cond = data.conditions;
  const hybrid = data.mode === "hybrid";
  const parents = parentOf(data);
  // 父子分段时，子段算「最终返回」看的是它的父段有没有返回
  const finalParents = new Set((s?.final?.list ?? []).map((x) => x.chunk_id).filter(Boolean));
  const finals = {
    has: (id: string) => finalParents.has(id) || finalParents.has(parents.get(id) ?? ""),
  };
  const candidateRank = new Map(
    (s?.fusion?.list ?? []).filter((x) => x.chunk_id).map((x) => [x.chunk_id as string, x.rank]),
  );
  const routes: { key: "sparse" | "dense"; title: string; score: string }[] = [
    ...(data.mode !== "keyword" ? [{ key: "dense" as const, title: "向量召回", score: "相似度" }] : []),
    ...(data.mode !== "vector" ? [{ key: "sparse" as const, title: "关键字召回", score: "BM25 分数" }] : []),
  ];
  const limits = [...new Set((cond?.collections ?? []).map((c) => c.limit))];
  const candidates = s?.fusion?.list.length ?? 0;
  const title = hybrid
    ? `召回明细（混合检索：两路各取 ${limits.length === 1 ? limits[0] : "召回数量"} 条，按名次融合后保留 ${candidates} 条候选）`
    : `召回明细（${MODE[data.mode]}检索）`;
  // 单一检索方式且只查了一个知识库时，召回列表就是下面的候选列表，不再重复展示
  if (!hybrid && (s?.collections?.length ?? 0) <= 1) return null;
  if (!s?.collections?.length)
    return (
      <Card title={title}>
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="这次检索没有走到向量库" />
      </Card>
    );

  const mark = (id: string | null) =>
    !id ? undefined : finals.has(id) ? "final" : candidateRank.has(id) ? undefined : "dropped";
  const rankOrDash = (rank: number | undefined) =>
    rank == null ? <span className="muted">—</span> : <span className="num">{rank}</span>;

  const side = (route: (typeof routes)[number], c: CollectionStage) => {
    const list = c[route.key];
    const other = routes.find((r) => r.key !== route.key);
    const otherRank = other
      ? new Map(c[other.key].filter((x) => x.chunk_id).map((x) => [x.chunk_id as string, x.rank]))
      : null;
    const inCandidates = list.filter((x) => x.chunk_id && candidateRank.has(x.chunk_id)).length;
    return (
      <div key={route.key} style={{ flex: "1 1 480px", minWidth: 0 }}>
        <div className="pane-head">
          <b>{route.title}</b>
          <span className="num">{list.length} 条</span>
          <span className="muted">
            按{route.score}排序，{inCandidates} 条进入候选
          </span>
        </div>
        <Table<Ranked>
          rowKey={(x) => `${x.rank}`}
          size="small"
          tableLayout="fixed"
          pagination={false}
          scroll={longList(list)}
          dataSource={list}
          onRow={(x) => ({ className: rowClass(x.chunk_id, x.hidden, traced, mark(x.chunk_id)) })}
          locale={{ emptyText: "没有召回结果" }}
          columns={[
            { title: "名次", width: 48, render: (_, x) => <span className="num">{x.rank}</span> },
            { title: route.score, width: 88, render: (_, x) => score(x.score) },
            { title: "切片", render: (_, x) => chunkCell(x.chunk_id, x.hidden) },
            ...(other && otherRank
              ? [
                  {
                    title: `${other.title.replace("召回", "")}名次`,
                    width: 96,
                    render: (_: unknown, x: Ranked) => rankOrDash(x.chunk_id ? otherRank.get(x.chunk_id) : undefined),
                  },
                ]
              : []),
            {
              title: "候选名次",
              width: 76,
              render: (_, x) => rankOrDash(x.chunk_id ? candidateRank.get(x.chunk_id) : undefined),
            },
          ]}
        />
      </div>
    );
  };

  const body = (c: CollectionStage) => {
    const ids = new Set(routes.flatMap((r) => c[r.key].map((x) => x.chunk_id)).filter(Boolean) as string[]);
    const both = hybrid
      ? [...ids].filter((id) => c.dense.some((x) => x.chunk_id === id) && c.sparse.some((x) => x.chunk_id === id))
          .length
      : 0;
    const kept = [...ids].filter((id) => finals.has(id)).length;
    const candidate = [...ids].filter((id) => candidateRank.has(id)).length;
    return (
      <>
        <div className="legend-row">
          {hybrid && (
            <span className="muted">
              两路共召回 {ids.size} 个切片，其中 {both} 个两路都有。
            </span>
          )}
          <span className="legend">
            <i className="legend-final" />
            最终返回 {kept}
          </span>
          <span className="legend">
            <i className="legend-plain" />
            进入候选未返回 {candidate - kept}
          </span>
          <span className="legend">
            <i className="legend-dropped" />
            未进入候选 {ids.size - candidate}
          </span>
        </div>
        <div className="split-panes">{routes.map((r) => side(r, c))}</div>
      </>
    );
  };

  return (
    <Card title={title}>
      {s.collections.length === 1 ? (
        body(s.collections[0])
      ) : (
        <Tabs
          items={s.collections.map((c) => ({
            key: c.kb_id,
            label: cond?.collections?.find((x) => x.kb_id === c.kb_id)?.kb_name ?? c.kb_id,
            children: body(c),
          }))}
        />
      )}
    </Card>
  );
}

function tracePath(data: Detail, id: string | null): string | null {
  if (!id || !data.stages) return null;
  const s = data.stages;
  const kb = data.chunks[id]?.kb_id;
  const col = s.collections?.find((c) => c.kb_id === kb);
  const find = (list?: Ranked[]) => list?.find((x) => x.chunk_id === id)?.rank;
  const parts: string[] = [];
  if (col) {
    if (data.mode !== "keyword") parts.push(`向量 ${find(col.dense) ?? "未召回"}`);
    if (data.mode !== "vector") parts.push(`关键字 ${find(col.sparse) ?? "未召回"}`);
  }
  // 混合检索或多个知识库时，合并后的名次和单路名次不同，才单独列出
  if (s.fusion && (data.mode === "hybrid" || (s.collections?.length ?? 0) > 1))
    parts.push(`${data.mode === "hybrid" ? "融合" : "合并"} ${find(s.fusion.list) ?? "未进入"}`);
  // 父子分段：之后的步骤以父段为单位，追踪子段时看它的父段
  const parentId = parentOf(data).get(id);
  const later = parentId ?? id;
  if (s.parents) {
    const p = s.parents.list.find((x) => x.chunk_id === later);
    parts.push(`合并父段 ${p ? p.rank : "未进入"}`);
  }
  if (s.rerank?.executed) {
    const r = s.rerank.list.find((x) => x.chunk_id === later);
    parts.push(`重排序 ${r ? r.after_rank : "未进入"}`);
  }
  const final = s.final?.list.find((x) => x.chunk_id === later)?.rank;
  parts.push(final ? `最终第 ${final} 名` : s.rerank?.executed ? "被重排序丢弃" : "未返回");
  return parts.join(" → ");
}

/** 父段的结果前面标出命中了几个子段，悬停列出子段摘要 */
function MatchedTag({ data, ids }: { data: Detail; ids: string[] }) {
  return (
    <Popover
      placement="left"
      title={`命中子段 ${ids.length} 个`}
      content={
        <div className="snippet-full">
          {ids.map((id) => (
            <div key={id} style={{ marginBottom: 6 }}>
              {data.chunks[id]?.content ?? data.chunks[id]?.snippet ?? id}
            </div>
          ))}
        </div>
      }
    >
      <Tag bordered={false} color="gold" style={{ marginRight: 6 }}>
        子段 {ids.length}
      </Tag>
    </Popover>
  );
}

/** 面包屑按来源回到原来的列表（设计文档 19.2 节） */
function backCrumbs(source: RetrievalSource, data?: Detail): { title: string; to?: string }[] {
  if (source.from === "all") return [{ title: "系统管理" }, { title: "检索记录", to: "/retrievals" }];
  if (source.from === "kb") {
    const index = data?.kb_ids.indexOf(source.kbId) ?? -1;
    const name = index >= 0 ? data!.kb_names[index] : "知识库详情";
    return [
      { title: "工作台" },
      { title: "知识库", to: "/bases" },
      { title: name, to: `/bases/${source.kbId}?tab=retrievals` },
    ];
  }
  return [{ title: "工作台" }, { title: "我的检索记录", to: "/my-retrievals" }];
}
