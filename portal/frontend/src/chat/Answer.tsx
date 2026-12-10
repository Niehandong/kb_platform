// 一条回答：过程摘要（默认折叠）、正文（Markdown，引用编号显示成检修标签）、参考资料、操作。
import {
  CheckOutlined,
  CopyOutlined,
  DislikeFilled,
  DislikeOutlined,
  LikeFilled,
  LikeOutlined,
  RedoOutlined,
} from "@ant-design/icons";
import { Alert, Button, Checkbox, Input, Modal, Popover, Tooltip } from "antd";
import { ReactNode, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Feedback, Source, Step } from "../api";

export interface AnswerView {
  id: string | null;
  text: string;
  status: "generating" | "done" | "stopped" | "error";
  errorMessage: string | null;
  modelName: string | null;
  steps: Step[];
  searches: number | null;
  feedback: Feedback | null;
  queued?: boolean;
}

const CITE = /\[(\d+)\]/g;

/** 把 [3] 换成 Markdown 链接，渲染时再换成引用标签；代码块里的不动 */
function linkCitations(text: string): string {
  return text
    .split(/(```[\s\S]*?```)/g)
    .map((part) => (part.startsWith("```") ? part : part.replace(CITE, (_, n) => `[${n}](#ref-${n})`)))
    .join("");
}

export function citedRefs(text: string): number[] {
  return [...new Set([...text.matchAll(CITE)].map((m) => Number(m[1])))].sort((a, b) => a - b);
}

function SourceCard({ source }: { source: Source }) {
  return (
    <div className="source-card">
      <div className="source-card-head">
        <span className="ref-tag">{source.ref_no}</span>
        <span className="source-doc">{source.doc_name}</span>
      </div>
      <div className="source-kb">
        {source.kb_name}
        {source.assistant ? `，由${source.assistant}检索` : ""}
      </div>
      <div className="source-text">{source.content}</div>
    </div>
  );
}

function Citation({ n, sources }: { n: number; sources: Map<number, Source> }) {
  const source = sources.get(n);
  const tag = (
    <span className={source ? "ref-tag" : "ref-tag ref-tag-missing"} tabIndex={0}>
      {n}
    </span>
  );
  if (!source) return <Tooltip title="找不到这条资料">{tag}</Tooltip>;
  return (
    <Popover content={<SourceCard source={source} />} trigger={["hover", "click"]} overlayClassName="source-popover">
      {tag}
    </Popover>
  );
}

function Process({ steps, searches, live }: { steps: Step[]; searches: number | null; live: boolean }) {
  const [open, setOpen] = useState(false);
  if (!steps.length) return null;
  const assistants = [...new Set(steps.filter((s) => s.assistant).map((s) => s.assistant))];
  const count = searches ?? steps.filter((s) => s.type === "search").length;
  const summary = live
    ? steps[steps.length - 1].text
    : `${assistants.length ? `由${assistants.join("、")}处理` : "处理过程"}，检索 ${count} 次`;
  return (
    <div className={`process ${open ? "process-open" : ""}`}>
      <button type="button" className="process-toggle" onClick={() => setOpen(!open)} aria-expanded={open}>
        {live && <span className="process-pulse" aria-hidden />}
        <span>{summary}</span>
        <span className="process-caret" aria-hidden>
          {open ? "收起" : "展开"}
        </span>
      </button>
      {open && (
        <ol className="process-steps">
          {steps.map((s, i) => (
            <li key={i}>{s.text}</li>
          ))}
        </ol>
      )}
    </div>
  );
}

function FeedbackButtons({
  value,
  reasons,
  onChange,
}: {
  value: Feedback | null;
  reasons: string[];
  onChange: (f: Feedback | null) => Promise<void>;
}) {
  const [asking, setAsking] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [comment, setComment] = useState("");
  return (
    <>
      <Tooltip title="有帮助">
        <Button
          type="text"
          size="small"
          aria-label="有帮助"
          icon={value?.rating === "up" ? <LikeFilled /> : <LikeOutlined />}
          onClick={() => onChange(value?.rating === "up" ? null : { rating: "up", reasons: [], comment: "" })}
        />
      </Tooltip>
      <Tooltip title="没帮助">
        <Button
          type="text"
          size="small"
          aria-label="没帮助"
          icon={value?.rating === "down" ? <DislikeFilled /> : <DislikeOutlined />}
          onClick={() => {
            if (value?.rating === "down") return void onChange(null);
            setPicked([]);
            setComment("");
            setAsking(true);
          }}
        />
      </Tooltip>
      <Modal
        title="这条回答哪里不好？"
        open={asking}
        okText="提交"
        cancelText="取消"
        onCancel={() => setAsking(false)}
        onOk={async () => {
          await onChange({ rating: "down", reasons: picked, comment });
          setAsking(false);
        }}
      >
        <Checkbox.Group options={reasons} value={picked} onChange={(v) => setPicked(v as string[])} />
        <Input.TextArea
          style={{ marginTop: 12 }}
          rows={3}
          maxLength={2000}
          placeholder="补充说明（可不填），例如正确的做法是什么"
          value={comment}
          onChange={(e) => setComment(e.target.value)}
        />
      </Modal>
    </>
  );
}

export default function Answer({
  answer,
  sources,
  reasons,
  canRegenerate,
  onRegenerate,
  onFeedback,
}: {
  answer: AnswerView;
  sources: Map<number, Source>;
  reasons: string[];
  canRegenerate: boolean;
  onRegenerate: () => void;
  onFeedback: (f: Feedback | null) => Promise<void>;
}) {
  const [copied, setCopied] = useState(false);
  const live = answer.status === "generating";
  const markdown = useMemo(() => linkCitations(answer.text), [answer.text]);
  const refs = citedRefs(answer.text).filter((n) => sources.has(n));

  const components = {
    a: ({ href, children }: { href?: string; children?: ReactNode }) => {
      const m = href?.match(/^#ref-(\d+)$/);
      if (m) return <Citation n={Number(m[1])} sources={sources} />;
      return (
        <a href={href} target="_blank" rel="noreferrer">
          {children}
        </a>
      );
    },
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(answer.text);
    } catch {
      const area = document.createElement("textarea");
      area.value = answer.text;
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      area.remove();
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="answer">
      <Process steps={answer.steps} searches={answer.searches} live={live && !answer.text} />
      {answer.queued && live && !answer.text && <div className="answer-wait">模型繁忙，正在排队…</div>}
      {live && !answer.text && !answer.steps.length && !answer.queued && <div className="answer-wait">正在思考…</div>}
      {answer.text && (
        <div className={`answer-body ${live ? "answer-live" : ""}`}>
          <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
            {markdown}
          </ReactMarkdown>
        </div>
      )}
      {answer.status === "stopped" && <div className="answer-note">已停止生成</div>}
      {answer.status === "error" && (
        <Alert type="warning" showIcon message={answer.errorMessage ?? "生成回答时出错"} style={{ marginTop: 8 }} />
      )}
      {!live && refs.length > 0 && (
        <details className="answer-refs">
          <summary>参考资料 {refs.length} 段</summary>
          <div className="answer-refs-list">
            {refs.map((n) => (
              <SourceCard key={n} source={sources.get(n)!} />
            ))}
          </div>
        </details>
      )}
      {!live && answer.id && (
        <div className="answer-actions">
          <Tooltip title={copied ? "已复制" : "复制"}>
            <Button
              type="text"
              size="small"
              aria-label="复制"
              icon={copied ? <CheckOutlined /> : <CopyOutlined />}
              onClick={copy}
            />
          </Tooltip>
          {answer.status !== "error" && <FeedbackButtons value={answer.feedback} reasons={reasons} onChange={onFeedback} />}
          {canRegenerate && (
            <Tooltip title="重新生成">
              <Button type="text" size="small" aria-label="重新生成" icon={<RedoOutlined />} onClick={onRegenerate} />
            </Tooltip>
          )}
          {answer.modelName && <span className="answer-model">{answer.modelName}</span>}
        </div>
      )}
    </div>
  );
}
