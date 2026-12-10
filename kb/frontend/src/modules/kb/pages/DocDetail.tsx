import { PlusOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Descriptions,
  Empty,
  Form,
  Input,
  Modal,
  Pagination,
  Result,
  Segmented,
  Space,
  Spin,
  Switch,
  Tag,
} from "antd";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import {
  canEdit,
  canManage,
  Chunk,
  Doc,
  errorCode,
  errorDetail,
  errorText,
  fileSize,
  http,
  Kb,
  MODE_TEXT,
} from "../../../api";
import PageContainer from "../../../platform/components/PageContainer";
import ChunkConfigFields from "../components/ChunkConfigFields";
import { RetrievalLogTable } from "../components/RetrievalLogTable";
import StatusTag from "../components/StatusTag";
import UploadModal from "../components/UploadModal";

const PAGE_SIZE = 30;
type View = "pending" | "active";
interface ChunkPage {
  /** 通用切片或父段的总数，分页按它计 */
  total: number;
  /** 子段总数；通用分段的文档为 0 */
  child_total: number;
  view: View;
  items: Chunk[];
}

/** 正在编辑或新增的切片：chunk 有值是修改；否则是在 position 处新增，parent 有值时新增的是它的子段 */
interface Editing {
  chunk?: Chunk;
  parent?: Chunk;
  position?: number;
}

/** 切片在页面上的叫法：父子分段时父段叫「第 N 段」，子段叫「N-M」 */
function chunkLabel(chunk: Chunk, parent?: Chunk): string {
  if (chunk.kind === "child" && parent) return `子段 ${parent.seq + 1}-${chunk.seq + 1}`;
  return chunk.kind === "parent" ? `第 ${chunk.seq + 1} 段` : `第 ${chunk.seq + 1} 片`;
}

export default function DocDetail() {
  const { docId = "" } = useParams();
  const { message, modal } = App.useApp();
  const [hitChunk, setHitChunk] = useState<{ chunk: Chunk; parent?: Chunk } | null>(null);
  // 页头标签：切片 / 检索命中（只有管理者能看检索命中）
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "hits" ? "hits" : "chunks";
  const showTab = (key: string) => setParams(key === "hits" ? { tab: "hits" } : {}, { replace: true });
  const [doc, setDoc] = useState<Doc | null>(null);
  const [kb, setKb] = useState<Kb | null>(null);
  const [error, setError] = useState("");
  const [chunks, setChunks] = useState<ChunkPage | null>(null);
  const [view, setView] = useState<View | undefined>();
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<Editing | null>(null);
  // 展开了子段的父段；allOpen 为真时全部展开
  const [opened, setOpened] = useState<Set<string>>(new Set());
  const [allOpen, setAllOpen] = useState(false);
  const [rechunking, setRechunking] = useState(false);
  const [replacing, setReplacing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [editForm] = Form.useForm();
  const [rechunkForm] = Form.useForm();
  const timer = useRef<number>();

  // 知识库信息只在第一次或换了知识库时读取，处理中的定时刷新只读文档
  const kbIdRef = useRef<string>();
  const loadDoc = useCallback(async () => {
    try {
      const { data } = await http.get<Doc>(`/documents/${docId}`);
      setDoc(data);
      if (kbIdRef.current !== data.kb_id) {
        setKb((await http.get<Kb>(`/knowledge-bases/${data.kb_id}`)).data);
        kbIdRef.current = data.kb_id;
      }
      return data;
    } catch (e) {
      setError(errorText(e));
      return null;
    }
  }, [docId]);

  const loadChunks = useCallback(async () => {
    try {
      const { data } = await http.get<ChunkPage>(`/documents/${docId}/chunks`, {
        params: { view, page, page_size: PAGE_SIZE },
      });
      setChunks(data);
    } catch (e) {
      message.error(errorText(e));
    }
  }, [docId, view, page, message]);

  const reload = useCallback(async () => {
    await loadDoc();
    await loadChunks();
  }, [loadDoc, loadChunks]);

  useEffect(() => {
    void reload();
  }, [reload]);

  // 处理中时定时刷新；处理结束后回到默认视图
  useEffect(() => {
    window.clearTimeout(timer.current);
    if (doc && (doc.status === "parsing" || doc.status === "embedding")) {
      timer.current = window.setTimeout(async () => {
        const next = await loadDoc();
        if (next && next.status !== doc.status) {
          setView(undefined);
          setPage(1);
          await loadChunks();
        }
      }, 1500);
    }
    return () => window.clearTimeout(timer.current);
  }, [doc, loadDoc, loadChunks]);

  if (error) return <Result status="warning" title={error} extra={<Link to="/bases">回到知识库列表</Link>} />;
  if (!doc || !kb)
    return (
      <div className="center-spin">
        <Spin />
      </div>
    );

  const editable = canEdit(kb.my_level);
  const manageable = canManage(kb.my_level);
  const shown: View = chunks?.view ?? "active";
  // 能改的只有两种：已入库且文档可用；或待确认的新版本
  const chunksEditable =
    editable &&
    ((shown === "active" && doc.status === "ready") || (shown === "pending" && doc.status === "pending_confirm"));

  const act = async (run: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await run();
      message.success(done);
      setView(undefined);
      await reload();
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const saveChunk = async (discardEdits = false) => {
    const { content, regenerate } = await editForm.validateFields();
    setBusy(true);
    try {
      if (editing?.chunk) {
        await http.patch(`/chunks/${editing.chunk.id}`, {
          content,
          ...(editing.chunk.kind === "parent" ? { regenerate_children: regenerate, discard_edits: discardEdits } : {}),
        });
      } else {
        await http.post(`/documents/${doc.id}/chunks`, {
          content,
          position: editing?.position,
          parent_id: editing?.parent?.id,
        });
        if (editing?.parent) setOpened((prev) => new Set(prev).add(editing.parent!.id));
      }
      message.success(editing?.chunk ? "已修改" : "已添加");
      setEditing(null);
      await reload();
    } catch (e) {
      if (errorCode(e) === "EDITS_WILL_BE_LOST") {
        modal.confirm({
          title: "这个父段下有手工修改过的子段",
          content: `有 ${errorDetail(e).edited_chunks} 个手工修改或新增的子段，按新正文重新生成后它们会被覆盖。`,
          okText: "覆盖并重新生成",
          okButtonProps: { danger: true },
          cancelText: "再想想",
          onOk: () => saveChunk(true),
        });
      } else {
        message.error(errorText(e));
      }
    } finally {
      setBusy(false);
    }
  };

  const toggleChunk = async (chunk: Chunk, enabled: boolean) => {
    try {
      await http.patch(`/chunks/${chunk.id}`, { enabled });
      const children = chunk.kind === "parent" ? "，它的子段也跟着" + (enabled ? "恢复" : "停用") : "";
      message.success(enabled ? `已启用${children}` : `已停用，不再参与检索${children}`);
      await loadChunks();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  const removeChunk = (chunk: Chunk, parent?: Chunk) =>
    modal.confirm({
      title: `删除${chunkLabel(chunk, parent)}？`,
      content:
        (chunk.kind === "parent" ? `它下面的 ${chunk.children?.length ?? 0} 个子段会一起删除。` : "") +
        "删除后不能恢复。只是暂时不想让它被搜到，可以改用停用。",
      okText: "删除",
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await http.delete(`/chunks/${chunk.id}`);
          message.success("已删除");
          await reload();
        } catch (e) {
          message.error(errorText(e));
        }
      },
    });

  const submitRechunk = async (discardEdits = false) => {
    const values = await rechunkForm.validateFields();
    setBusy(true);
    try {
      await http.post(`/documents/${doc.id}/rechunk`, {
        chunk_config: values.chunk_config,
        discard_edits: discardEdits,
      });
      message.success("正在按新设置重新切分");
      setRechunking(false);
      setView(undefined);
      setPage(1);
      await reload();
    } catch (e) {
      if (errorCode(e) === "EDITS_WILL_BE_LOST") {
        modal.confirm({
          title: "这份文档有手工修改过的切片",
          content: `已入库的版本里有 ${errorDetail(e).edited_chunks} 个手工修改或新增的切片，重新切分并入库后它们将丢失。`,
          okText: "丢弃手工修改并重新切分",
          okButtonProps: { danger: true },
          cancelText: "不重新切分",
          onOk: () => submitRechunk(true),
        });
      } else {
        message.error(errorText(e));
      }
    } finally {
      setBusy(false);
    }
  };

  const parentChild = doc.chunk_config.mode === "parent_child";
  const unit = parentChild ? "段" : "片";
  const isOpen = (chunk: Chunk) => allOpen || opened.has(chunk.id);
  const toggleOpen = (chunk: Chunk) =>
    setOpened((prev) => {
      const next = new Set(prev);
      if (next.has(chunk.id)) next.delete(chunk.id);
      else next.add(chunk.id);
      return next;
    });

  // 一个切片的标题栏：标签、启停、修改、删除
  const chunkMeta = (chunk: Chunk, parent?: Chunk) => (
    <div className="chunk-meta">
      <span className="grow">
        {chunk.kind === "child" && <span className="chunk-child-seq num">{chunkLabel(chunk, parent)}</span>}
        {chunk.metadata.heading_path && <span>{chunk.metadata.heading_path}</span>}
        {chunk.metadata.page != null && <span style={{ marginLeft: 8 }}>第 {chunk.metadata.page} 页</span>}
        {!chunk.metadata.heading_path && chunk.metadata.page == null && (
          <span className="num" style={chunk.kind === "child" ? { marginLeft: 8 } : undefined}>
            {chunk.char_count} 字
          </span>
        )}
      </span>
      {chunk.origin === "manual" && <Tag color="blue">手工新增</Tag>}
      {chunk.is_edited && <Tag color="blue">已修改</Tag>}
      {!chunk.enabled && <Tag>已停用</Tag>}
      {manageable && shown === "active" && (
        <Button
          type="link"
          size="small"
          onClick={() => {
            setHitChunk({ chunk, parent });
            showTab("hits");
          }}
        >
          检索命中
        </Button>
      )}
      {chunksEditable && (
        <Space size={2}>
          <Switch
            size="small"
            checked={chunk.enabled}
            aria-label={`${chunkLabel(chunk, parent)}是否参与检索`}
            onChange={(v) => toggleChunk(chunk, v)}
          />
          <Button
            type="link"
            size="small"
            onClick={() => {
              setEditing({ chunk, parent });
              editForm.setFieldsValue({ content: chunk.content, regenerate: true });
            }}
          >
            修改
          </Button>
          <Button type="link" size="small" danger onClick={() => removeChunk(chunk, parent)}>
            删除
          </Button>
        </Space>
      )}
    </div>
  );

  // 父段下的子段：默认收起，展开后可以逐个维护
  const childList = (parent: Chunk) => {
    const children = parent.children ?? [];
    const open = isOpen(parent);
    return (
      <div className="chunk-children">
        <Button type="link" size="small" className="chunk-children-toggle" onClick={() => toggleOpen(parent)}>
          {open ? "收起子段" : `展开子段（${children.length} 个）`}
        </Button>
        {open && (
          <>
            {children.map((child) => (
              <div key={child.id} className={`chunk-child${child.enabled && parent.enabled ? "" : " is-disabled"}`}>
                {chunkMeta(child, parent)}
                <pre className="chunk-text">{child.content}</pre>
              </div>
            ))}
            {chunksEditable && (
              <Button
                type="text"
                size="small"
                icon={<PlusOutlined />}
                className="muted"
                onClick={() => {
                  setEditing({ parent, position: children.length });
                  editForm.setFieldsValue({ content: "" });
                }}
              >
                添加子段
              </Button>
            )}
          </>
        )}
      </div>
    );
  };

  return (
    <PageContainer
      breadcrumb={[
        { title: "工作台" },
        { title: "知识库", to: "/bases" },
        { title: kb.name, to: `/bases/${kb.id}` },
        { title: doc.name },
      ]}
      title={doc.name}
      tags={<StatusTag doc={doc} />}
      tabs={
        manageable
          ? {
              activeKey: tab,
              onChange: showTab,
              items: [
                { key: "chunks", label: `切片${doc.chunk_count ? ` ${doc.chunk_count}` : ""}` },
                { key: "hits", label: "检索命中" },
              ],
            }
          : undefined
      }
      description={
        <Descriptions
          size="small"
          column={{ xs: 1, md: 3 }}
          items={[
            { key: "size", label: "文件大小", children: fileSize(doc.file_size) },
            { key: "mode", label: "切分方式", children: MODE_TEXT[doc.chunk_config.mode] },
            {
              key: "count",
              label: "切片",
              children: (
                <span className="num">
                  {doc.chunk_count} {unit}
                  {parentChild && chunks ? `，子段 ${chunks.child_total} 个` : ""}
                </span>
              ),
            },
            ...(doc.pending_file
              ? [
                  {
                    key: "pending",
                    label: "正在替换为",
                    children: `「${doc.pending_file.name}」（${fileSize(doc.pending_file.file_size)}）`,
                  },
                ]
              : []),
            ...(Object.keys(doc.tags).length
              ? [
                  {
                    key: "tags",
                    label: "标签",
                    children: (
                      <Space size={[4, 4]} wrap>
                        {Object.entries(doc.tags).map(([k, v]) => (
                          <Tag key={k} bordered={false}>
                            {k}：{v}
                          </Tag>
                        ))}
                      </Space>
                    ),
                  },
                ]
              : []),
          ]}
        />
      }
      extra={
        editable && (
          <Space wrap>
            {doc.status === "pending_confirm" && (
              <Button
                type="primary"
                loading={busy}
                onClick={() => act(() => http.post(`/documents/${doc.id}/confirm`), "已确认，正在入库")}
              >
                确认入库
              </Button>
            )}
            {doc.status === "failed" && (
              <Button
                type="primary"
                loading={busy}
                onClick={() => act(() => http.post(`/documents/${doc.id}/retry`), "已重新开始处理")}
              >
                重试
              </Button>
            )}
            {["pending_confirm", "failed", "ready"].includes(doc.status) && (
              <Button onClick={() => setRechunking(true)}>重新切分</Button>
            )}
            {doc.status === "ready" && <Button onClick={() => setReplacing(true)}>用新文件替换</Button>}
            {doc.replacing && ["pending_confirm", "failed"].includes(doc.status) && (
              <Button
                loading={busy}
                onClick={() => act(() => http.post(`/documents/${doc.id}/cancel-replace`), "已放弃新版本")}
              >
                放弃新版本
              </Button>
            )}
          </Space>
        )
      }
    >
      {doc.status === "failed" && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 16 }}
          message={`${doc.failed_stage === "embed" ? "入库" : "解析"}失败：${doc.error_message ?? "原因未知"}`}
          description={doc.replacing ? "已入库的版本不受影响，照常可以检索。可以重试，也可以放弃新版本。" : undefined}
        />
      )}
      {doc.status === "pending_confirm" && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message={
            doc.replacing
              ? "新版本已切分好，还没有入库。现在能搜到的仍是原来的版本。检查下面的切片，无误后确认入库。"
              : "已切分好，还没有入库，现在搜不到。检查下面的切片，无误后确认入库；切得不对可以重新切分，也可以直接修改个别切片。"
          }
        />
      )}

      {tab === "chunks" && (
        <Card
          title={
            <span className="muted num" style={{ fontWeight: "normal" }}>
              {chunks ? `共 ${chunks.total} ${unit}` + (parentChild ? `，子段 ${chunks.child_total} 个` : "") : "切片"}
            </span>
          }
          extra={
            <Space size={12}>
              {doc.replacing && doc.status !== "parsing" && (
                <Segmented<View>
                  value={shown}
                  onChange={(v) => {
                    setView(v);
                    setPage(1);
                  }}
                  options={[
                    { value: "pending", label: "新版本（未入库）" },
                    { value: "active", label: "已入库的版本" },
                  ]}
                />
              )}
              {parentChild && (
                <Button size="small" onClick={() => setAllOpen((v) => !v)}>
                  {allOpen ? "全部收起" : "全部展开子段"}
                </Button>
              )}
            </Space>
          }
        >
          {doc.status === "parsing" ? (
            <Spin tip="正在解析和切分…" style={{ margin: 48 }}>
              <div style={{ height: 80 }} />
            </Spin>
          ) : !chunks ? (
            <div className="center-spin">
              <Spin />
            </div>
          ) : (
            <>
              <div className="chunk-list">
                {chunks.items.map((chunk) => (
                  <div key={chunk.id} className={`chunk${chunk.enabled ? "" : " is-disabled"}`}>
                    <span className="chunk-seq">{chunk.seq + 1}</span>
                    <div className="chunk-body">
                      {chunkMeta(chunk)}
                      <pre className="chunk-text">{chunk.content}</pre>
                      {chunk.kind === "parent" && childList(chunk)}
                    </div>
                    {chunksEditable && (
                      <Button
                        type="text"
                        size="small"
                        icon={<PlusOutlined />}
                        className="muted"
                        style={{ marginTop: 6 }}
                        onClick={() => {
                          setEditing({ position: chunk.seq + 1 });
                          editForm.setFieldsValue({ content: "" });
                        }}
                      >
                        在这一{unit}后面添加
                      </Button>
                    )}
                  </div>
                ))}
              </div>
              {chunks.total === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="这个版本没有切片" />}
              {chunks.total > PAGE_SIZE && (
                <Pagination
                  style={{ marginTop: 8, textAlign: "right" }}
                  current={page}
                  total={chunks.total}
                  pageSize={PAGE_SIZE}
                  showSizeChanger={false}
                  onChange={setPage}
                />
              )}
            </>
          )}
        </Card>
      )}

      {manageable && tab === "hits" && (
        <Card
          title={
            hitChunk ? (
              <Tag closable bordered={false} color="blue" onClose={() => setHitChunk(null)}>
                只看{chunkLabel(hitChunk.chunk, hitChunk.parent)}
              </Tag>
            ) : (
              <span style={{ fontWeight: "normal" }}>这份文档被检索命中的记录</span>
            )
          }
          extra={<span className="muted">「进了候选但没返回」：被召回了，但排在返回条数之外</span>}
        >
          <RetrievalLogTable
            key={hitChunk?.chunk.id ?? "doc"}
            docId={hitChunk ? undefined : doc.id}
            chunkId={hitChunk?.chunk.id}
          />
        </Card>
      )}

      <Modal
        title={
          editing?.chunk
            ? `修改${chunkLabel(editing.chunk, editing.parent)}`
            : editing?.parent
              ? `在${chunkLabel(editing.parent)}下添加子段`
              : parentChild
                ? "添加父段"
                : "添加切片"
        }
        open={Boolean(editing)}
        onCancel={() => setEditing(null)}
        onOk={() => saveChunk()}
        okText="保存"
        confirmLoading={busy}
        width={720}
      >
        <Form form={editForm} layout="vertical">
          <Form.Item
            name="content"
            rules={[{ required: true, whitespace: true, message: "请填写内容" }]}
            extra={
              shown === "active" ? "保存后立刻生效，下一次检索就按新内容。" : "保存后只是改了预览，确认入库后才能搜到。"
            }
          >
            <Input.TextArea autoSize={{ minRows: 8, maxRows: 22 }} maxLength={4000} showCount />
          </Form.Item>
          {editing?.chunk?.kind === "parent" && (
            <Form.Item
              name="regenerate"
              valuePropName="checked"
              extra="勾上：按子段规则把新正文重新切成子段，替换原来的子段。不勾：只改父段，子段保持不变。"
            >
              <Checkbox>按新正文重新生成子段</Checkbox>
            </Form.Item>
          )}
          {!editing?.chunk && parentChild && !editing?.parent && (
            <p className="muted" style={{ margin: 0 }}>
              保存后会按子段规则自动切出子段。
            </p>
          )}
        </Form>
      </Modal>

      <Modal
        title="重新切分"
        open={rechunking}
        onCancel={() => setRechunking(false)}
        onOk={() => submitRechunk()}
        okText="重新切分"
        confirmLoading={busy}
        destroyOnHidden
      >
        <p className="muted">
          {doc.searchable
            ? "用原文件按新设置切一遍，先给你预览。确认入库之前，现在的版本照常可以检索。"
            : "按新设置重新切一遍，之后可以再预览。"}
        </p>
        <Form
          form={rechunkForm}
          layout="vertical"
          preserve={false}
          initialValues={{ chunk_config: { ...doc.chunk_config } }}
        >
          <ChunkConfigFields lockedMode={kb.chunk_config.mode} />
        </Form>
      </Modal>

      <UploadModal
        open={replacing}
        kbId={kb.id}
        defaultConfig={kb.chunk_config}
        replacing={doc}
        onClose={() => setReplacing(false)}
        onDone={() => {
          setView(undefined);
          setPage(1);
          void reload();
        }}
      />
    </PageContainer>
  );
}
