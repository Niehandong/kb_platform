// 反馈：用户对回答的赞和踩，最新的在前。点踩的原因和说明是改进助手的主要依据。
import { Segmented, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { http } from "../../api";

interface Item {
  id: string;
  conversation_title: string;
  account_name: string | null;
  rating: "up" | "down";
  reasons: string[];
  comment: string;
  answer: string;
  question: string;
  model_name: string | null;
  assistants: string[];
  created_at: string;
}

export default function FeedbackList() {
  const [rating, setRating] = useState<"down" | "up" | "all">("down");
  const [items, setItems] = useState<Item[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const params = { page, page_size: 20, rating: rating === "all" ? undefined : rating };
      const r = await http.get<{ total: number; items: Item[] }>("/portal/admin/feedback", { params });
      setItems(r.data.items);
      setTotal(r.data.total);
    } finally {
      setLoading(false);
    }
  }, [page, rating]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <>
      <h2 className="manage-page-title">反馈</h2>
      <p className="manage-page-desc">用户对回答的评价。被踩的回答可以在「对话记录」里看完整过程，找出是分派、检索还是回答出了问题。</p>
      <Segmented
        style={{ marginBottom: 16 }}
        value={rating}
        onChange={(v) => {
          setRating(v as typeof rating);
          setPage(1);
        }}
        options={[
          { value: "down", label: "踩" },
          { value: "up", label: "赞" },
          { value: "all", label: "全部" },
        ]}
      />
      <Table<Item>
        rowKey="id"
        loading={loading}
        dataSource={items}
        pagination={{ current: page, total, pageSize: 20, onChange: setPage, showTotal: (t) => `共 ${t} 条` }}
        expandable={{
          expandedRowRender: (r) => (
            <Typography.Paragraph style={{ whiteSpace: "pre-wrap", margin: 0 }}>{r.answer}</Typography.Paragraph>
          ),
        }}
        columns={[
          { title: "问题", dataIndex: "question", ellipsis: true },
          {
            title: "评价",
            width: 260,
            render: (_, r) => (
              <span>
                <Tag color={r.rating === "up" ? "green" : "red"}>{r.rating === "up" ? "赞" : "踩"}</Tag>
                {r.reasons.join("、")}
                {r.comment && <div className="muted">{r.comment}</div>}
              </span>
            ),
          },
          { title: "助手", width: 160, render: (_, r) => r.assistants.join("、") || "—" },
          { title: "模型", dataIndex: "model_name", width: 130 },
          { title: "用户", dataIndex: "account_name", width: 150 },
          { title: "时间", dataIndex: "created_at", width: 120, render: (v) => dayjs(v).format("MM-DD HH:mm") },
        ]}
      />
    </>
  );
}
