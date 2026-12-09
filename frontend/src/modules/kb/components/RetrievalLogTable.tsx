// 检索记录表格。kbId 给出时只看这个知识库的；mine 只看自己发起的；all 是平台管理员看全平台，可按知识库、调用者筛选；
// docId / chunkId 反查涉及它的检索。每一行点开是检索记录详情页 /retrievals/:id，链接带上来源（设计文档 19.2 节）。
import { DatePicker, Input, Select, Space, Table, Tag } from "antd";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { http, Kb } from "../../../api";
import { Range, rangeParams, time, useLogs } from "../../../platform/components/LogTables";
import SubjectSelect from "../../auth/components/SubjectSelect";
import { retrievalLink } from "../retrievalSource";

export interface RetrievalLog {
  id: string;
  created_at: string;
  account_name: string;
  kb_names: string[];
  via_api_key: boolean;
  api_key_name: string | null;
  trace_id: string | null;
  query: string;
  mode: string;
  top_k: number;
  result_count: number;
  took_ms: number;
  status: string;
  error_code: string | null;
  detail_status: "saved" | "missing" | "none";
  failed_stage: string | null;
}

export const MODE: Record<string, string> = { vector: "向量", keyword: "关键字", hybrid: "融合" };

export const DETAIL_STATUS: Record<string, { text: string; color?: string }> = {
  saved: { text: "已保存", color: "green" },
  missing: { text: "保存失败", color: "red" },
  none: { text: "无（旧记录）" },
};

interface Props {
  kbId?: string;
  mine?: boolean;
  all?: boolean;
  docId?: string;
  chunkId?: string;
}

const ID_PATTERN = /^[0-9a-f]{32}$/;

export function RetrievalLogTable({ kbId, mine, all, docId, chunkId }: Props) {
  const navigate = useNavigate();
  const [kbFilter, setKbFilter] = useState<string>();
  const [accountFilter, setAccountFilter] = useState<string>();
  const [kbOptions, setKbOptions] = useState<{ value: string; label: string }[]>([]);
  const [status, setStatus] = useState<string>();
  const [keyword, setKeyword] = useState("");
  const [lookup, setLookup] = useState("");
  const [outcome, setOutcome] = useState<string>();
  const [range, setRange] = useState<Range>(null);
  const reverse = Boolean(docId || chunkId);
  // 一个搜索框同时支持检索编号和追踪号：32 位十六进制按检索编号查，其他按追踪号查
  const id = lookup.trim();
  useEffect(() => {
    if (!all) return;
    http
      .get<Kb[]>("/knowledge-bases")
      .then((r) => setKbOptions(r.data.map((kb) => ({ value: kb.id, label: kb.name }))));
  }, [all]);
  const { data, loading, pagination } = useLogs<RetrievalLog>("/logs/retrievals", {
    kb_id: kbId ?? kbFilter,
    account_id: accountFilter,
    mine: mine || undefined,
    doc_id: docId,
    chunk_id: chunkId,
    hit_outcome: reverse ? outcome : undefined,
    status,
    keyword,
    retrieval_id: ID_PATTERN.test(id) ? id : undefined,
    trace_id: id && !ID_PATTERN.test(id) ? id : undefined,
    ...rangeParams(range),
  });
  return (
    <>
      <Space style={{ marginBottom: 16 }} wrap>
        <Input.Search allowClear placeholder="检索编号或追踪号" style={{ width: 240 }} onSearch={setLookup} />
        <Input.Search allowClear placeholder="查询文本包含" style={{ width: 200 }} onSearch={setKeyword} />
        {all && (
          <Select
            allowClear
            showSearch
            optionFilterProp="label"
            placeholder="全部知识库"
            style={{ width: 180 }}
            options={kbOptions}
            onChange={setKbFilter}
          />
        )}
        {all && (
          <div style={{ width: 220 }}>
            <SubjectSelect
              kinds={["account"]}
              allowClear
              placeholder="全部调用者"
              value={accountFilter && `account:${accountFilter}`}
              onChange={(v) => setAccountFilter(typeof v === "string" ? v.replace(/^account:/, "") : undefined)}
            />
          </div>
        )}
        {reverse && (
          <Select
            allowClear
            placeholder="全部命中情况"
            style={{ width: 170 }}
            options={[
              { value: "returned", label: "已返回" },
              { value: "not_returned", label: "进了候选但没返回" },
            ]}
            onChange={setOutcome}
          />
        )}
        <Select
          allowClear
          placeholder="全部结果"
          style={{ width: 120 }}
          options={[
            { value: "ok", label: "成功" },
            { value: "forbidden", label: "无权限" },
            { value: "error", label: "出错" },
          ]}
          onChange={setStatus}
        />
        <DatePicker.RangePicker onChange={(v) => setRange(v as Range)} />
      </Space>
      <Table<RetrievalLog>
        rowKey="id"
        size="middle"
        loading={loading}
        dataSource={data.items}
        pagination={pagination}
        scroll={{ x: kbId || reverse ? 1100 : 1280 }}
        locale={{
          emptyText: chunkId
            ? "这个切片还没有被检索到过"
            : docId
              ? "这份文档还没有被检索到过"
              : "没有符合条件的检索记录",
        }}
        onRow={(x) => ({
          onClick: () => navigate(retrievalLink(x.id, all ? { from: "all" } : kbId ? { from: "kb", kbId } : undefined)),
          style: { cursor: "pointer" },
        })}
        columns={[
          { title: "时间", width: 140, render: (_, x) => time(x.created_at) },
          ...(mine
            ? []
            : [
                {
                  title: "调用者",
                  width: 180,
                  render: (_: unknown, x: RetrievalLog) => x.account_name,
                },
              ]),
          // 看一个知识库、一份文档或一个切片时，知识库都是确定的，不再单列
          ...(kbId || reverse
            ? []
            : [
                {
                  title: "知识库",
                  width: 180,
                  ellipsis: { showTitle: false },
                  render: (_: unknown, x: RetrievalLog) => {
                    const text = x.kb_names.join("、");
                    return <span title={text}>{text}</span>;
                  },
                },
              ]),
          {
            title: "密钥",
            width: 130,
            ellipsis: true,
            render: (_, x) => (x.via_api_key ? x.api_key_name : <Tag bordered={false}>召回测试</Tag>),
          },
          {
            title: "追踪号",
            width: 140,
            ellipsis: true,
            render: (_, x) => x.trace_id ?? <span className="muted">—</span>,
          },
          { title: "查询文本", dataIndex: "query", ellipsis: true },
          { title: "方式", width: 70, render: (_, x) => MODE[x.mode] ?? x.mode },
          { title: "返回", width: 60, align: "right", render: (_, x) => <span className="num">{x.result_count}</span> },
          { title: "耗时", width: 90, align: "right", render: (_, x) => <span className="num">{x.took_ms} 毫秒</span> },
          {
            title: "结果",
            width: 80,
            render: (_, x) =>
              x.status === "ok" ? (
                <Tag color="green">成功</Tag>
              ) : (
                <Tag color={x.status === "forbidden" ? "orange" : "red"} title={x.error_code ?? ""}>
                  {x.status === "forbidden" ? "无权限" : "出错"}
                </Tag>
              ),
          },
          {
            title: "过程详情",
            width: 100,
            render: (_, x) => {
              const s = DETAIL_STATUS[x.detail_status];
              return (
                <Tag color={s?.color} bordered={false}>
                  {s?.text ?? x.detail_status}
                </Tag>
              );
            },
          },
        ]}
      />
    </>
  );
}
