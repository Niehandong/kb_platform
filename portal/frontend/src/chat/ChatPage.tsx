// 门户聊天页（设计文档 25.3 节）：左侧会话列表，右侧对话；新对话可指定助手（默认自动），输入框旁选模型。
import {
  ArrowUpOutlined,
  BorderOutlined,
  DeleteOutlined,
  EditOutlined,
  LogoutOutlined,
  MenuOutlined,
  MoreOutlined,
  PlusOutlined,
} from "@ant-design/icons";
import { App, Button, Dropdown, Input, Select, Tooltip } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ChatMessage, Conversation, errorText, Feedback, http, MessagesPage, Options, Source, Step } from "../api";
import { useAuth } from "../auth";
import { APPS } from "../platform/apps";
import Answer, { AnswerView } from "./Answer";
import { StreamError, streamAnswer } from "./stream";

interface Live {
  question: string | null;
  answer: AnswerView;
}

function toView(m: ChatMessage): AnswerView {
  return {
    id: m.id,
    text: m.text,
    status: m.status,
    errorMessage: m.error_message,
    modelName: m.model_name,
    steps: m.steps,
    searches: m.usage?.searches ?? null,
    feedback: m.feedback,
  };
}

function Sidebar({
  conversations,
  currentId,
  open,
  onNew,
  onPick,
  onRename,
  onDelete,
}: {
  conversations: Conversation[];
  currentId: string | undefined;
  open: boolean;
  onNew: () => void;
  onPick: (id: string) => void;
  onRename: (c: Conversation) => void;
  onDelete: (c: Conversation) => void;
}) {
  const { account, signOut } = useAuth();
  const apps = APPS.filter((a) => a.key !== "portal" && (account!.is_admin || !a.adminOnly));
  return (
    <aside className={`side ${open ? "side-open" : ""}`}>
      <div className="side-brand">诊断助手</div>
      <Button className="side-new" icon={<PlusOutlined />} onClick={onNew} block>
        新对话
      </Button>
      <nav className="side-list" aria-label="我的对话">
        {conversations.length === 0 && <p className="side-empty">还没有对话。问第一个问题吧。</p>}
        {conversations.map((c) => (
          <div key={c.id} className={`side-item ${c.id === currentId ? "side-item-on" : ""}`}>
            <button type="button" className="side-item-title" onClick={() => onPick(c.id)} title={c.title}>
              {c.title}
            </button>
            <Dropdown
              trigger={["click"]}
              menu={{
                items: [
                  { key: "rename", icon: <EditOutlined />, label: "改名", onClick: () => onRename(c) },
                  { key: "delete", icon: <DeleteOutlined />, label: "删除", danger: true, onClick: () => onDelete(c) },
                ],
              }}
            >
              <Button type="text" size="small" className="side-item-more" aria-label="更多操作" icon={<MoreOutlined />} />
            </Dropdown>
          </div>
        ))}
      </nav>
      <Dropdown
        trigger={["click"]}
        placement="topLeft"
        menu={{
          items: [
            ...apps.map((a) => ({ key: a.key, label: <a href={a.href}>{a.label}</a> })),
            { type: "divider" as const },
            { key: "logout", icon: <LogoutOutlined />, label: "退出登录", onClick: signOut },
          ],
        }}
      >
        <button type="button" className="side-user">
          <span className="side-avatar" aria-hidden>
            {account!.display_name.slice(0, 1)}
          </span>
          <span className="side-user-name">{account!.display_name}</span>
        </button>
      </Dropdown>
    </aside>
  );
}

function Composer({
  busy,
  models,
  modelId,
  onModel,
  onSend,
  onStop,
  notice,
  placeholder,
}: {
  busy: boolean;
  models: Options["models"];
  modelId: string | undefined;
  onModel: (id: string) => void;
  onSend: (text: string) => void;
  onStop: () => void;
  notice: string;
  placeholder: string;
}) {
  const [text, setText] = useState("");
  const send = () => {
    const value = text.trim();
    if (!value || busy) return;
    onSend(value);
    setText("");
  };
  return (
    <div className="composer-wrap">
      <div className="composer">
        <Input.TextArea
          value={text}
          onChange={(e) => setText(e.target.value)}
          autoSize={{ minRows: 1, maxRows: 8 }}
          variant="borderless"
          placeholder={placeholder}
          aria-label="输入问题"
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              send();
            }
          }}
        />
        <div className="composer-bar">
          <Select
            size="small"
            variant="borderless"
            className="composer-model"
            value={modelId}
            onChange={onModel}
            popupMatchSelectWidth={false}
            aria-label="选择模型"
            options={models.map((m) => ({
              value: m.id,
              label: (
                <span>
                  {m.display_name}
                  {m.is_local && <span className="model-local">本地</span>}
                </span>
              ),
            }))}
          />
          {busy ? (
            <Tooltip title="停止生成">
              <Button shape="circle" className="composer-send" icon={<BorderOutlined />} onClick={onStop} aria-label="停止生成" />
            </Tooltip>
          ) : (
            <Button
              shape="circle"
              type="primary"
              className="composer-send"
              icon={<ArrowUpOutlined />}
              disabled={!text.trim()}
              onClick={send}
              aria-label="发送"
            />
          )}
        </div>
      </div>
      <p className="composer-notice">{notice}</p>
    </div>
  );
}

export default function ChatPage() {
  const { message, modal } = App.useApp();
  const { conversationId } = useParams();
  const navigate = useNavigate();
  const [options, setOptions] = useState<Options | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [page, setPage] = useState<MessagesPage | null>(null);
  const [live, setLive] = useState<Live | null>(null);
  const [liveSources, setLiveSources] = useState<Source[]>([]);
  const [modelId, setModelId] = useState<string>();
  const [assistantId, setAssistantId] = useState<string | null>(null);
  const [sideOpen, setSideOpen] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const liveId = useRef<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);

  const loadConversations = useCallback(async () => {
    setConversations((await http.get<Conversation[]>("/portal/conversations")).data);
  }, []);

  useEffect(() => {
    http.get<Options>("/portal/options").then((r) => {
      setOptions(r.data);
      setModelId(r.data.default_model_id ?? undefined);
    });
    void loadConversations();
  }, [loadConversations]);

  const loadPage = useCallback(
    async (id: string) => {
      try {
        setPage((await http.get<MessagesPage>(`/portal/conversations/${id}/messages`)).data);
      } catch (e) {
        message.error(errorText(e));
        navigate("/", { replace: true });
      }
    },
    [message, navigate],
  );

  useEffect(() => {
    setSideOpen(false);
    if (!conversationId) {
      setPage(null);
      return;
    }
    if (page?.conversation.id !== conversationId && !live) void loadPage(conversationId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationId]);

  useEffect(() => {
    const el = scroller.current;
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 160) el.scrollTop = el.scrollHeight;
  }, [live, page]);

  const sources = useMemo(() => {
    const map = new Map<number, Source>();
    for (const s of page?.sources ?? []) map.set(s.ref_no, s);
    for (const s of liveSources) map.set(s.ref_no, s);
    return map;
  }, [page, liveSources]);

  const busy = live !== null && live.answer.status === "generating";

  const run = async (conversation: string, path: string, body: unknown, question: string | null) => {
    const controller = new AbortController();
    abort.current = controller;
    const steps: Step[] = [];
    setLiveSources([]);
    setLive({
      question,
      answer: { id: null, text: "", status: "generating", errorMessage: null, modelName: null, steps: [], searches: null, feedback: null },
    });
    const patch = (f: (a: AnswerView) => AnswerView) => setLive((l) => (l ? { ...l, answer: f(l.answer) } : l));
    try {
      await streamAnswer(
        path,
        body,
        (e) => {
          switch (e.event) {
            case "start":
              liveId.current = e.data.message_id;
              patch((a) => ({ ...a, id: e.data.message_id, modelName: e.data.model }));
              break;
            case "queue":
              patch((a) => ({ ...a, queued: true }));
              break;
            case "step":
              steps.push({ type: e.data.type, assistant: e.data.assistant, text: e.data.text, hits: e.data.hits });
              patch((a) => ({ ...a, steps: [...steps] }));
              break;
            case "sources":
              setLiveSources((prev) => [...prev, ...e.data.items.map((i) => ({ ...i, assistant: i.assistant }))]);
              break;
            case "delta":
              patch((a) => ({ ...a, text: a.text + e.data.text }));
              break;
            case "retract":
              patch((a) => ({ ...a, text: e.data.text }));
              break;
            case "title":
              setConversations((cs) => cs.map((c) => (c.id === conversation ? { ...c, title: e.data.title } : c)));
              break;
            case "error":
              patch((a) => ({ ...a, errorMessage: e.data.message }));
              break;
            case "done":
              patch((a) => ({ ...a, status: e.data.status as AnswerView["status"] }));
              break;
          }
        },
        controller.signal,
      );
    } catch (e) {
      if ((e as Error).name !== "AbortError") {
        const text = e instanceof StreamError ? e.message : "连接中断，请重试";
        patch((a) => ({ ...a, status: "error", errorMessage: text }));
      }
    } finally {
      abort.current = null;
      liveId.current = null;
      await loadPage(conversation);
      setLive(null);
      setLiveSources([]);
      void loadConversations();
    }
  };

  const send = async (text: string) => {
    let id = conversationId;
    if (!id) {
      try {
        const created = (await http.post<Conversation>("/portal/conversations", { assistant_id: assistantId })).data;
        id = created.id;
        setConversations((cs) => [created, ...cs]);
        setPage({ conversation: created, messages: [], sources: [] });
        navigate(`/c/${id}`);
      } catch (e) {
        message.error(errorText(e));
        return;
      }
    }
    await run(id, `/conversations/${id}/messages`, { text, model_id: modelId }, text);
  };

  const stop = async () => {
    const id = liveId.current;
    if (id) await http.post(`/portal/messages/${id}/stop`).catch(() => undefined);
    else abort.current?.abort();
  };

  const regenerate = () => {
    if (conversationId) void run(conversationId, `/conversations/${conversationId}/regenerate`, { model_id: modelId }, null);
  };

  const feedback = async (messageId: string, value: Feedback | null) => {
    try {
      if (value) await http.put(`/portal/messages/${messageId}/feedback`, value);
      else await http.delete(`/portal/messages/${messageId}/feedback`);
      setPage((p) => p && { ...p, messages: p.messages.map((m) => (m.id === messageId ? { ...m, feedback: value } : m)) });
      if (value?.rating === "down") message.success("已收到，谢谢反馈");
    } catch (e) {
      message.error(errorText(e));
    }
  };

  const newChat = () => {
    if (busy) return;
    setAssistantId(null);
    // 每次新建会话都回到默认模型（设计文档 25.2 节第 7 条）
    setModelId(options?.default_model_id ?? undefined);
    navigate("/");
  };

  const rename = (c: Conversation) => {
    let title = c.title;
    modal.confirm({
      title: "改名",
      icon: null,
      content: <Input defaultValue={c.title} maxLength={200} onChange={(e) => (title = e.target.value)} autoFocus />,
      okText: "保存",
      cancelText: "取消",
      onOk: async () => {
        if (!title.trim()) return;
        await http.patch(`/portal/conversations/${c.id}`, { title });
        await loadConversations();
        if (page?.conversation.id === c.id) setPage({ ...page, conversation: { ...page.conversation, title } });
      },
    });
  };

  const remove = (c: Conversation) => {
    modal.confirm({
      title: `删除「${c.title}」？`,
      content: "删除后不再出现在你的对话列表里。",
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: async () => {
        await http.delete(`/portal/conversations/${c.id}`);
        await loadConversations();
        if (c.id === conversationId) navigate("/");
      },
    });
  };

  if (!options) return null;
  const all = page?.messages ?? [];
  const lastAnswer = [...all].reverse().find((m) => m.role === "assistant");
  // 重新生成时先不显示旧回答
  const messages = live && live.question === null ? all.filter((m) => m.id !== lastAnswer?.id) : all;
  const currentAssistant = page?.conversation.assistant_name ?? null;
  const chosen = options.assistants.find((a) => a.id === assistantId);
  const empty = !conversationId && !live;

  return (
    <div className="chat">
      <Sidebar
        conversations={conversations}
        currentId={conversationId}
        open={sideOpen}
        onNew={newChat}
        onPick={(id) => navigate(`/c/${id}`)}
        onRename={rename}
        onDelete={remove}
      />
      {sideOpen && <div className="side-mask" onClick={() => setSideOpen(false)} aria-hidden />}
      <main className="main">
        <header className="main-head">
          <Button type="text" className="main-menu" icon={<MenuOutlined />} aria-label="打开对话列表" onClick={() => setSideOpen(true)} />
          <h1 className="main-title">{empty ? "新对话" : page?.conversation.title ?? "新对话"}</h1>
          {currentAssistant && <span className="main-assistant">{currentAssistant}</span>}
        </header>
        <div className="main-scroll" ref={scroller}>
          {empty ? (
            <section className="welcome">
              <h2 className="welcome-title">设备出了什么问题？</h2>
              <p className="welcome-lead">
                写清设备名称或型号、看到的现象和报警信息，回答会附上资料出处。
              </p>
              <div className="pick" role="radiogroup" aria-label="交给谁回答">
                <button
                  type="button"
                  role="radio"
                  aria-checked={assistantId === null}
                  className={`pick-item ${assistantId === null ? "pick-on" : ""}`}
                  onClick={() => setAssistantId(null)}
                >
                  <span className="pick-name">自动</span>
                  <span className="pick-desc">按问题交给合适的助手</span>
                </button>
                {options.assistants.map((a) => (
                  <Tooltip key={a.id} title={a.available ? undefined : a.reason}>
                    <button
                      type="button"
                      role="radio"
                      aria-checked={assistantId === a.id}
                      disabled={!a.available}
                      className={`pick-item ${assistantId === a.id ? "pick-on" : ""}`}
                      onClick={() => setAssistantId(a.id)}
                    >
                      <span className="pick-name">{a.name}</span>
                      <span className="pick-desc">{a.available ? a.expertise : a.reason}</span>
                    </button>
                  </Tooltip>
                ))}
              </div>
              {options.assistants.length === 0 && (
                <p className="welcome-lead">你还没有可用的助手，请联系管理员开通。</p>
              )}
            </section>
          ) : (
            <div className="thread">
              {messages.map((m) =>
                m.role === "user" ? (
                  <div key={m.id} className="ask">
                    {m.text}
                  </div>
                ) : (
                  <Answer
                    key={m.id}
                    answer={toView(m)}
                    sources={sources}
                    reasons={options.feedback_reasons}
                    canRegenerate={!busy && m.id === lastAnswer?.id}
                    onRegenerate={regenerate}
                    onFeedback={(f) => feedback(m.id, f)}
                  />
                ),
              )}
              {live?.question && <div className="ask">{live.question}</div>}
              {live && (
                <Answer
                  answer={live.answer}
                  sources={sources}
                  reasons={options.feedback_reasons}
                  canRegenerate={false}
                  onRegenerate={() => undefined}
                  onFeedback={async () => undefined}
                />
              )}
            </div>
          )}
        </div>
        <Composer
          busy={busy}
          models={options.models}
          modelId={modelId}
          onModel={setModelId}
          onSend={send}
          onStop={stop}
          notice={options.notice}
          placeholder={
            empty && chosen ? `问${chosen.name}` : currentAssistant ? `问${currentAssistant}` : "描述设备和故障现象，Enter 发送，Shift+Enter 换行"
          }
        />
      </main>
    </div>
  );
}
