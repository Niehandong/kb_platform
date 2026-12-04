// 检索记录表格。kbId 给出时只看这个知识库的。
import { DatePicker, Input, Select, Space, Table, Tag } from "antd";
import { useState } from "react";
import { Range, rangeParams, time, useLogs } from "../../../platform/components/LogTables";

interface RetrievalLog {
  id: string;
  created_at: string;
  account_name: string;
  via_api_key: boolean;
  query: string;
  mode: string;
  top_k: number;
  result_count: number;
  took_ms: number;
  status: string;
  error_code: string | null;
}

const MODE: Record<string, string> = { vector: "向量", keyword: "关键字", hybrid: "融合" };

export function RetrievalLogTable({ kbId }: { kbId?: string }) {
  const [status, setStatus] = useState<string>();
  const [keyword, setKeyword] = useState("");
  const [range, setRange] = useState<Range>(null);
  const { data, loading, pagination } = useLogs<RetrievalLog>("/logs/retrievals", {
    kb_id: kbId,
    status,
    keyword,
    ...rangeParams(range),
  });
  return (
    <>
      <Space style={{ marginBottom: 16 }} wrap>
        <Input.Search allowClear placeholder="查询文本包含" style={{ width: 220 }} onSearch={setKeyword} />
        <Select
          allowClear
          placeholder="全部结果"
          style={{ width: 130 }}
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
        columns={[
          { title: "时间", width: 150, render: (_, x) => time(x.created_at) },
          {
            title: "调用者",
            width: 200,
            render: (_, x) => (
              <>
                {x.account_name}
                {!x.via_api_key && <Tag style={{ marginLeft: 6 }}>召回测试</Tag>}
              </>
            ),
          },
          { title: "查询文本", dataIndex: "query", ellipsis: true },
          { title: "方式", width: 80, render: (_, x) => MODE[x.mode] ?? x.mode },
          { title: "返回", width: 70, align: "right", render: (_, x) => <span className="num">{x.result_count}</span> },
          { title: "耗时", width: 90, align: "right", render: (_, x) => <span className="num">{x.took_ms} 毫秒</span> },
          {
            title: "结果",
            width: 100,
            render: (_, x) =>
              x.status === "ok" ? (
                <Tag color="green">成功</Tag>
              ) : (
                <Tag color={x.status === "forbidden" ? "orange" : "red"} title={x.error_code ?? ""}>
                  {x.status === "forbidden" ? "无权限" : "出错"}
                </Tag>
              ),
          },
        ]}
      />
    </>
  );
}
