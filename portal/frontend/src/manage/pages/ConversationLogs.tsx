// 对话记录：管理员查看全部对话（设计文档 25.2 节第 11 条）。查看详情记操作日志。
import { Button, DatePicker, Drawer, Empty, Input, Select, Space, Switch, Table, Tag } from "antd";
import dayjs, { Dayjs } from "dayjs";
import { useCallback, useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { http, MessagesPage } from "../../api";
import SubjectSelect from "../SubjectSelect";

interface Row {
  id: string;
  title: string;
  account_name: string | null;
  assistant_name: string | null;
  message_count: number;
  disliked: boolean;
  deleted: boolean;
  last_active_at: string;
}

interface Detail extends MessagesPage {
  account_name: string | null;
  deleted: boolean;
  steps: {
    message_id: string;
    type: string;
    assistant: string | null;
    input: Record<string, unknown>;
    output: string;
    hits: number | null;
    retrieval_id: string | null;
    error: string | null;
    took_ms: number | null;
  }[];
  feedback: { message_id: string; account_name: string | null; rating: string; reasons: string[]; comment: string }[];
  inactive_answers: { id: string; text: string; model_name: string | null }[];
}

const STEP_NAMES: Record<string, string> = {
  dispatch: "分派",
  search: "检索",
  answer: "助手回答",
  summarize: "汇总",
  clarify: "直接回答",
};

function DetailView({ id }: { id: string }) {
  const [detail, setDetail] = useState<Detail | null>(null);
  useEffect(() => {
    http.get<Detail>(`/portal/admin/conversations/${id}`).then((r) => setDetail(r.data));
  }, [id]);
  if (!detail) return null;
  return (
    <div className="transcript">
      <p className="manage-page-desc">
        {detail.account_name}
        {detail.deleted && "（用户已删除这个对话）"}
      </p>
      {detail.messages.map((m) => {
        const steps = detail.steps.filter((s) => s.message_id === m.id);
        const fb = detail.feedback.filter((f) => f.message_id === m.id);
        return (
          <div key={m.id}>
            <strong>{m.role === "user" ? "问" : `答${m.model_name ? `（${m.model_name}）` : ""}`}</strong>
            {m.role === "user" ? (
              <div style={{ whiteSpace: "pre-wrap" }}>{m.text}</div>
            ) : (
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.text || "（没有内容）"}</ReactMarkdown>
            )}
            {m.error_message && <Tag color="orange">{m.error_message}</Tag>}
            {fb.map((f, i) => (
              <div key={i}>
                <Tag color={f.rating === "up" ? "green" : "red"}>{f.rating === "up" ? "赞" : "踩"}</Tag>
                {f.reasons.join("、")} {f.comment}
              </div>
            ))}
            {steps.length > 0 && (
              <details className="transcript-steps">
                <summary>完整过程（{steps.length} 步）</summary>
                {steps.map((s, i) => (
                  <div key={i} style={{ marginTop: 8 }}>
                    <Tag bordered={false}>{STEP_NAMES[s.type] ?? s.type}</Tag>
                    {s.assistant}
                    {s.took_ms != null && <span className="muted"> {(s.took_ms / 1000).toFixed(1)} 秒</span>}
                    {s.hits != null && <span className="muted">，命中 {s.hits} 条</span>}
                    {s.retrieval_id && (
                      <a href={`/kb/retrievals/${s.retrieval_id}?from=all`} target="_blank" rel="noreferrer">
                        {" "}
                        召回明细
                      </a>
                    )}
                    {Object.keys(s.input).length > 0 && <pre>{JSON.stringify(s.input, null, 1)}</pre>}
                    {s.output && <pre>{s.output}</pre>}
                    {s.error && <pre style={{ color: "#b42318" }}>{s.error}</pre>}
                  </div>
                ))}
              </details>
            )}
          </div>
        );
      })}
      {detail.inactive_answers.length > 0 && (
        <details className="transcript-steps">
          <summary>重新生成前的旧回答（{detail.inactive_answers.length}）</summary>
          {detail.inactive_answers.map((a) => (
            <pre key={a.id}>{a.text}</pre>
          ))}
        </details>
      )}
    </div>
  );
}

export default function ConversationLogs() {
  const [rows, setRows] = useState<Row[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [subject, setSubject] = useState<string>();
  const [assistant, setAssistant] = useState<string>();
  const [assistants, setAssistants] = useState<{ id: string; name: string }[]>([]);
  const [range, setRange] = useState<[Dayjs | null, Dayjs | null] | null>(null);
  const [disliked, setDisliked] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [viewing, setViewing] = useState<Row | null>(null);

  useEffect(() => {
    http.get<{ id: string; name: string }[]>("/portal/admin/assistants").then((r) => setAssistants(r.data));
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const params = {
        page,
        page_size: 20,
        account_id: subject?.split(":")[1],
        assistant_id: assistant,
        start: range?.[0]?.startOf("day").toISOString(),
        end: range?.[1]?.endOf("day").toISOString(),
        disliked: disliked || undefined,
        keyword: keyword || undefined,
      };
      const r = await http.get<{ total: number; items: Row[] }>("/portal/admin/conversations", { params });
      setRows(r.data.items);
      setTotal(r.data.total);
    } finally {
      setLoading(false);
    }
  }, [page, subject, assistant, range, disliked, keyword]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <>
      <h2 className="manage-page-title">对话记录</h2>
      <p className="manage-page-desc">全部用户的对话，包括用户删除了的。打开详情会记入操作日志。</p>
      <Space wrap style={{ marginBottom: 16 }}>
        <div style={{ width: 220 }}>
          <SubjectSelect kinds={["account"]} value={subject} onChange={(v) => setSubject(v as string)} placeholder="用户" allowClear />
        </div>
        <Select
          allowClear
          placeholder="助手"
          style={{ width: 180 }}
          value={assistant}
          onChange={setAssistant}
          options={assistants.map((a) => ({ value: a.id, label: a.name }))}
        />
        <DatePicker.RangePicker value={range} onChange={(v) => setRange(v)} disabledDate={(d) => d.isAfter(dayjs())} />
        <Input.Search placeholder="标题包含" allowClear onSearch={(v) => setKeyword(v.trim())} style={{ width: 180 }} />
        <span>
          只看被踩的 <Switch size="small" checked={disliked} onChange={setDisliked} />
        </span>
      </Space>
      <Table<Row>
        rowKey="id"
        loading={loading}
        dataSource={rows}
        locale={{ emptyText: <Empty description="没有符合条件的对话" /> }}
        pagination={{ current: page, total, pageSize: 20, onChange: setPage, showTotal: (t) => `共 ${t} 个` }}
        columns={[
          {
            title: "标题",
            render: (_, r) => (
              <span>
                {r.title} {r.deleted && <Tag>已删除</Tag>} {r.disliked && <Tag color="red">被踩</Tag>}
              </span>
            ),
          },
          { title: "用户", dataIndex: "account_name", width: 180 },
          { title: "指定助手", dataIndex: "assistant_name", width: 160, render: (v) => v ?? "自动" },
          { title: "消息数", dataIndex: "message_count", width: 80 },
          { title: "最后活动", dataIndex: "last_active_at", width: 160, render: (v) => dayjs(v).format("MM-DD HH:mm") },
          {
            title: "",
            width: 80,
            render: (_, r) => (
              <Button type="link" size="small" onClick={() => setViewing(r)}>
                查看
              </Button>
            ),
          },
        ]}
      />
      <Drawer title={viewing?.title} width={760} open={viewing !== null} onClose={() => setViewing(null)} destroyOnClose>
        {viewing && <DetailView id={viewing.id} />}
      </Drawer>
    </>
  );
}
