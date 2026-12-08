import { Alert, App, Button, Card, Checkbox, Divider, Form, Input, Select, Space } from "antd";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { canManage, errorText, http, Kb, modelLabel, SelectableModel } from "../../../../api";
import ChunkConfigFields from "../../components/ChunkConfigFields";
import RecallCountFields from "../../components/RecallCountFields";

export default function SettingsTab({ kb, onChanged }: { kb: Kb; onChanged: () => void }) {
  const { message, modal } = App.useApp();
  const navigate = useNavigate();
  const [saving, setSaving] = useState(false);
  const [models, setModels] = useState<SelectableModel[] | null>(null);
  const [target, setTarget] = useState<string | undefined>();
  const manage = canManage(kb.my_level);
  const [rerankers, setRerankers] = useState<SelectableModel[] | null>(null);
  const [rerankSaving, setRerankSaving] = useState(false);
  const [countSaving, setCountSaving] = useState(false);

  const saveCounts = async (values: { recall_top_k: number; rerank_top_n: number }) => {
    setCountSaving(true);
    try {
      await http.patch(`/knowledge-bases/${kb.id}`, values);
      message.success("召回数量已保存，立即生效");
      onChanged();
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setCountSaving(false);
    }
  };

  useEffect(() => {
    if (!manage) return;
    http
      .get<SelectableModel[]>("/rerank-models")
      .then((r) => setRerankers(r.data))
      .catch(() => setRerankers([]));
  }, [manage]);

  const saveReranker = async (modelId: string | null) => {
    setRerankSaving(true);
    try {
      await http.patch(`/knowledge-bases/${kb.id}`, { rerank_model_id: modelId });
      message.success(modelId ? "已设置重排序模型，立即生效" : "已关闭重排序");
      onChanged();
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setRerankSaving(false);
    }
  };

  // 当前选用的重排序模型不在可选列表里（停用、下线）时也要能显示出来
  const rerankOptions = [
    ...(rerankers ?? []).map((m) => ({ value: m.id, label: modelLabel(m) })),
    ...(kb.rerank_model_id && !(rerankers ?? []).some((m) => m.id === kb.rerank_model_id)
      ? [{ value: kb.rerank_model_id, label: `${kb.rerank_model ?? "已移除的模型"}（当前不可用）` }]
      : []),
  ];

  const save = async (values: Record<string, unknown>) => {
    setSaving(true);
    try {
      // 只有管理权限能改名称、描述和是否公开；编辑权限只提交切分设置
      const body = manage ? values : { chunk_config: values.chunk_config };
      await http.patch(`/knowledge-bases/${kb.id}`, body);
      message.success("设置已保存");
      onChanged();
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setSaving(false);
    }
  };

  const rebuild = () =>
    modal.confirm({
      title: "重建索引？",
      content: `用向量模型 ${kb.embedding_model} 按数据库里的切片重新生成这个知识库的检索数据。重建期间这个知识库不能检索，也不能上传或修改文档，文档多时需要几分钟。`,
      okText: "开始重建",
      onOk: async () => {
        try {
          await http.post(`/knowledge-bases/${kb.id}/rebuild`);
          message.success("已开始重建索引");
          onChanged();
        } catch (e) {
          message.error(errorText(e));
        }
      },
    });

  const loadModels = async () => {
    try {
      setModels((await http.get<SelectableModel[]>("/embedding-models")).data);
    } catch (e) {
      message.error(errorText(e));
    }
  };

  const switchModel = () => {
    const model = models?.find((m) => m.id === target);
    if (!model) return;
    modal.confirm({
      title: `改用 ${model.name}？`,
      content: `会立即用 ${model.name} 重新生成全部 ${kb.document_count} 份文档的向量。重建期间这个知识库不能检索，也不能上传或修改文档；重建失败可以重试，也可以换回原来的模型。`,
      okText: "更换并重建",
      onOk: async () => {
        try {
          await http.post(`/knowledge-bases/${kb.id}/switch-model`, { embedding_model_id: model.id });
          message.success("已开始用新模型重建索引");
          setTarget(undefined);
          onChanged();
        } catch (e) {
          message.error(errorText(e));
        }
      },
    });
  };

  const busy = kb.status === "rebuilding" && !kb.rebuild_error;

  const remove = () => {
    const purge = { checked: false };
    modal.confirm({
      title: `删除知识库「${kb.name}」？`,
      content: (
        <>
          <p>里面的 {kb.document_count} 份文档、全部切片和原始文件都会删除，不能恢复。</p>
          <Checkbox onChange={(e) => (purge.checked = e.target.checked)}>
            同时清除检索记录里这个知识库的切片摘要和文档名
          </Checkbox>
        </>
      ),
      okText: "删除知识库",
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await http.delete(`/knowledge-bases/${kb.id}`, {
            params: purge.checked ? { purge_retrieval: true } : undefined,
          });
          message.success("知识库已删除");
          navigate("/kb");
        } catch (e) {
          message.error(errorText(e));
        }
      },
    });
  };

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card title="基本设置">
        <Form
          style={{ maxWidth: 640 }}
          layout="vertical"
          onFinish={save}
          initialValues={{
            name: kb.name,
            description: kb.description,
            is_public: kb.is_public,
            chunk_config: { ...kb.chunk_config },
          }}
        >
          <Form.Item label="名称" name="name" rules={[{ required: true, whitespace: true, message: "请填写名称" }]}>
            <Input maxLength={128} disabled={!manage} />
          </Form.Item>
          <Form.Item label="描述" name="description">
            <Input.TextArea maxLength={2000} rows={2} disabled={!manage} />
          </Form.Item>
          <Form.Item name="is_public" valuePropName="checked" extra="公开后，平台上所有账号都能查看和检索这个知识库。">
            <Checkbox disabled={!manage}>公开</Checkbox>
          </Form.Item>
          <Divider orientation="left" plain>
            默认切分设置
          </Divider>
          <p className="muted">只影响以后上传的文档；已有文档要按新参数切分，请到文档页重新切分。</p>
          <ChunkConfigFields lockedMode={kb.chunk_config.mode} />
          <Button type="primary" htmlType="submit" loading={saving}>
            保存设置
          </Button>
        </Form>
      </Card>

      {manage && (
        <>
          <Card title="向量模型与索引">
            <div style={{ maxWidth: 640 }}>
              {kb.model_problem && (
                <Alert
                  type="warning"
                  showIcon
                  style={{ marginBottom: 12 }}
                  message={`${kb.model_problem}。请更换向量模型，或请平台管理员处理模型连接。`}
                />
              )}
              {kb.rebuild_error && (
                <Alert
                  type="error"
                  showIcon
                  style={{ marginBottom: 12 }}
                  message={`上一次重建索引失败：${kb.rebuild_error}`}
                />
              )}
              <Space direction="vertical" size={12} style={{ width: "100%" }}>
                <span className="muted">
                  向量模型：{kb.embedding_model}（{kb.embedding_dim} 维
                  {kb.embedding_provider ? `，${kb.embedding_provider}` : ""}）
                </span>
                <Button onClick={rebuild} disabled={busy}>
                  {busy ? "正在重建索引…" : "重建索引"}
                </Button>
                <Space.Compact style={{ width: "100%" }}>
                  <Select
                    style={{ flex: 1 }}
                    placeholder="选择另一个向量模型"
                    value={target}
                    onChange={setTarget}
                    onDropdownVisibleChange={(open) => open && models === null && void loadModels()}
                    loading={models === null}
                    disabled={busy}
                    options={(models ?? [])
                      .filter((m) => m.id !== kb.embedding_model_id || kb.status === "rebuilding")
                      .map((m) => ({ value: m.id, label: modelLabel(m) }))}
                  />
                  <Button onClick={switchModel} disabled={!target || busy}>
                    更换向量模型并重建
                  </Button>
                </Space.Compact>
              </Space>
            </div>
          </Card>
          <Card title="重排序">
            <div style={{ maxWidth: 640 }}>
              <p className="muted">
                设置后，检索时先多召回一些候选，再用重排序模型按与问题的相关程度重新排序，通常能让最相关的内容排在前面。
                修改后立即生效，不需要重建索引；重排序模型暂时不可用时，检索照常返回未重排序的结果。
              </p>
              {kb.rerank_problem && kb.rerank_model_id && (
                <Alert
                  type="warning"
                  showIcon
                  style={{ marginBottom: 12 }}
                  message={`${kb.rerank_problem}，检索时不会重排序。`}
                />
              )}
              <Select
                style={{ width: "100%" }}
                allowClear
                placeholder={
                  rerankers?.length === 0 ? "还没有可用的重排序模型，请平台管理员在「模型连接」中添加" : "不重排序"
                }
                value={kb.rerank_model_id ?? undefined}
                loading={rerankers === null || rerankSaving}
                disabled={rerankSaving}
                options={rerankOptions}
                onChange={(v?: string) => void saveReranker(v ?? null)}
              />
            </div>
          </Card>
          <Card title="召回数量">
            <p className="muted" style={{ marginTop: 0, maxWidth: 640 }}>
              每次检索先从这个知识库找出「召回数量」条候选，有重排序模型时重排序，再保留「返回数量」条。
              同时检索多个知识库时，各库的结果统一按分数排序，取各库返回数量中的最大值条。修改后立即生效。
            </p>
            <Form
              key={`${kb.recall_top_k}-${kb.rerank_top_n}`}
              layout="vertical"
              initialValues={{ recall_top_k: kb.recall_top_k, rerank_top_n: kb.rerank_top_n }}
              onFinish={saveCounts}
            >
              <RecallCountFields />
              <Button type="primary" htmlType="submit" loading={countSaving}>
                保存
              </Button>
            </Form>
          </Card>
          <Card title="删除知识库" className="danger-card">
            <p className="muted" style={{ marginTop: 0 }}>
              知识库里的全部文档、切片和原始文件都会删除，不能恢复。
            </p>
            <Button danger onClick={remove}>
              删除这个知识库
            </Button>
          </Card>
        </>
      )}
    </Space>
  );
}
