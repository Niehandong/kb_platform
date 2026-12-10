import { SearchOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Empty, Form, Input, Radio, Select, Space, Switch, Tag } from "antd";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { errorDetail, errorText, http, Kb, SearchHit, SearchResult } from "../../../api";
import PageContainer from "../../../platform/components/PageContainer";

const SCORE_TEXT: Record<string, string> = {
  cosine: "分数是余弦相似度，越接近 1 越相似，可以跨次比较。",
  bm25: "分数是关键字相关度，只能在这一次结果内比较大小。",
  rrf: "分数是按名次融合得到的，只表示先后顺序，数值本身没有意义。",
  rerank: "分数是重排序模型给出的相关度，越高越相关。",
};

export default function RecallTest() {
  const { message } = App.useApp();
  const [params] = useSearchParams();
  const [kbs, setKbs] = useState<Kb[]>([]);
  const [result, setResult] = useState<SearchResult | null>(null);
  const [error, setError] = useState("");
  const [failedId, setFailedId] = useState("");
  const [busy, setBusy] = useState(false);
  const [form] = Form.useForm();

  useEffect(() => {
    http
      .get<Kb[]>("/knowledge-bases")
      .then((r) => {
        setKbs(r.data);
        const preset = params.get("kb");
        if (preset && r.data.some((k) => k.id === preset)) form.setFieldsValue({ kb_ids: [preset] });
      })
      .catch((e) => message.error(errorText(e)));
  }, [form, message, params]);

  const submit = async (values: Record<string, unknown>) => {
    setBusy(true);
    setError("");
    setFailedId("");
    try {
      setResult((await http.post<SearchResult>("/recall-test", values)).data);
    } catch (e) {
      setResult(null);
      setError(errorText(e));
      setFailedId((errorDetail(e).retrieval_id as string | undefined) ?? "");
    } finally {
      setBusy(false);
    }
  };

  const resultHead = result && (
    <Space size={12} wrap className="recall-result-meta">
      <span>
        返回 <span className="num">{result.results.length}</span> 条，用时 <span className="num">{result.took_ms}</span>{" "}
        毫秒
      </span>
      {result.reranked && (
        <Tag color="purple" bordered={false}>
          已重排序
        </Tag>
      )}
      <Link to={`/retrievals/${result.retrieval_id}`}>查看检索过程</Link>
    </Space>
  );

  return (
    <PageContainer title="召回测试" description="看一个问题会从知识库里取回哪些切片，和应用调用召回接口时拿到的一样。">
      <div className="recall-layout">
        <Card title="检索条件" className="recall-side">
          <Form form={form} layout="vertical" onFinish={submit} initialValues={{ mode: "hybrid", rerank: true }}>
            <Form.Item label="知识库" name="kb_ids" rules={[{ required: true, message: "请至少选择一个知识库" }]}>
              <Select
                mode="multiple"
                maxCount={10}
                placeholder="最多选 10 个"
                optionFilterProp="label"
                options={kbs.map((k) => ({ value: k.id, label: k.name, disabled: k.status !== "active" }))}
              />
            </Form.Item>
            <Form.Item
              label="问题"
              name="query"
              rules={[{ required: true, whitespace: true, message: "请输入问题" }]}
              extra="按 Ctrl+Enter 检索"
            >
              <Input.TextArea
                autoSize={{ minRows: 3, maxRows: 8 }}
                maxLength={2000}
                placeholder="例如 划线机中转台卡料怎么处理"
                onKeyDown={(e) => {
                  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                    e.preventDefault();
                    form.submit();
                  }
                }}
              />
            </Form.Item>
            <Form.Item label="检索方式" name="mode">
              <Radio.Group
                block
                optionType="button"
                buttonStyle="solid"
                options={[
                  { value: "hybrid", label: "融合" },
                  { value: "vector", label: "向量" },
                  { value: "keyword", label: "关键字" },
                ]}
              />
            </Form.Item>
            <div className="recall-switch-row">
              <span>
                重排序
                <span className="recall-switch-hint">知识库设置了重排序模型时才生效</span>
              </span>
              <Form.Item name="rerank" valuePropName="checked" noStyle>
                <Switch size="small" />
              </Form.Item>
            </div>
            <Button type="primary" htmlType="submit" icon={<SearchOutlined />} loading={busy} block>
              检索
            </Button>
          </Form>
        </Card>

        <Card title="检索结果" extra={resultHead} className="recall-main">
          {error && (
            <Alert
              type="error"
              showIcon
              message={error}
              action={failedId && <Link to={`/retrievals/${failedId}`}>查看检索过程</Link>}
            />
          )}
          {!error && !result && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="选好知识库、输入问题后检索" />}
          {result && (
            <>
              {result.warnings.map((w) => (
                <Alert key={w} type="warning" showIcon message={w} style={{ marginBottom: 12 }} />
              ))}
              {result.results.length > 0 && (
                <p className="muted" style={{ marginTop: 0 }}>
                  {SCORE_TEXT[result.score_type]}
                </p>
              )}
              {result.results.length === 0 && (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description="没有找到相关的切片。关键字检索只返回包含查询词的内容，可以换成融合或向量再试。"
                />
              )}
              {result.results.map((hit, i) => (
                <div className="hit" key={hit.chunk_id}>
                  <div className="hit-head">
                    <span className="hit-rank">{i + 1}</span>
                    <Link to={`/doc/${hit.doc_id}`}>{hit.doc_name}</Link>
                    <span>
                      第 {hit.seq + 1} {hit.matched_children.length ? "段" : "片"}
                    </span>
                    {hit.metadata.heading_path && <span>{hit.metadata.heading_path}</span>}
                    {hit.metadata.page != null && <span>第 {hit.metadata.page} 页</span>}
                    {form.getFieldValue("kb_ids")?.length > 1 && <Tag bordered={false}>{hit.kb_name}</Tag>}
                    <span className="hit-score">{hit.score.toFixed(4)}</span>
                  </div>
                  <pre className="chunk-text" style={{ padding: 0 }}>
                    {hit.matched_children.length ? (
                      <MarkedText text={hit.content} marks={hit.matched_children.map((c) => c.content)} />
                    ) : (
                      hit.content
                    )}
                  </pre>
                  {hit.matched_children.length > 0 && <MatchedChildren hit={hit} />}
                </div>
              ))}
            </>
          )}
        </Card>
      </div>
    </PageContainer>
  );
}

/** 父段正文里把命中的子段标出来。子段被手工改过、在父段里找不到时不标，仍在下方列出。 */
export function MarkedText({ text, marks }: { text: string; marks: string[] }) {
  const ranges: [number, number][] = [];
  for (const mark of marks) {
    const start = mark ? text.indexOf(mark) : -1;
    if (start >= 0) ranges.push([start, start + mark.length]);
  }
  ranges.sort((a, b) => a[0] - b[0]);
  const parts: React.ReactNode[] = [];
  let cursor = 0;
  ranges.forEach(([start, end], i) => {
    if (start < cursor) return; // 与前一个重叠时跳过
    if (start > cursor) parts.push(text.slice(cursor, start));
    parts.push(
      <mark key={i} className="hit-mark">
        {text.slice(start, end)}
      </mark>,
    );
    cursor = end;
  });
  parts.push(text.slice(cursor));
  return <>{parts}</>;
}

/** 父子分段的结果：命中了父段里的哪几个子段、各自的分数 */
export function MatchedChildren({ hit }: { hit: SearchHit }) {
  return (
    <div className="hit-children">
      <span className="muted">命中子段 {hit.matched_children.length} 个：</span>
      {hit.matched_children.map((c) => (
        <span key={c.chunk_id} className="hit-child">
          <span className="hit-child-text">{c.content}</span>
          <span className="num muted">{c.score.toFixed(4)}</span>
        </span>
      ))}
    </div>
  );
}
