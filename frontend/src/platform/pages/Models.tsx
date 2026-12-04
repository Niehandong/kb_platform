import { PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Empty, Form, Input, Modal, Space, Spin, Switch, Table, Tag } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { DetectResult, EmbeddingModelInfo, errorText, http, ModelProvider } from "../../api";

/** 平台管理员维护模型连接：填接口地址和密钥，平台读取模型列表并逐个试调，识别出向量模型。 */
export default function Models() {
  const { message, modal } = App.useApp();
  const [providers, setProviders] = useState<ModelProvider[] | null>(null);
  const [editing, setEditing] = useState<ModelProvider | "new" | null>(null);
  const [saving, setSaving] = useState(false);
  const [detecting, setDetecting] = useState<string | null>(null);
  const [form] = Form.useForm();

  const load = useCallback(async () => {
    try {
      setProviders((await http.get<ModelProvider[]>("/model-providers")).data);
    } catch (e) {
      message.error(errorText(e));
      setProviders([]);
    }
  }, [message]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!editing) return;
    form.resetFields();
    if (editing !== "new") form.setFieldsValue({ name: editing.name, base_url: editing.base_url });
  }, [editing, form]);

  const report = (r: DetectResult) => {
    const parts = [`共 ${r.total_models} 个模型，其中向量模型 ${r.embedding_models.length} 个`];
    if (r.added.length) parts.push(`新增：${r.added.join("、")}`);
    if (r.dim_changed.length) parts.push(`维度有变化：${r.dim_changed.join("、")}`);
    if (r.offline.length) parts.push(`已从连接里消失：${r.offline.join("、")}`);
    modal.info({ title: "检测完成", content: parts.map((p) => <div key={p}>{p}</div>) });
  };

  const save = async () => {
    let values: { name: string; base_url: string; api_key?: string };
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    setSaving(true);
    try {
      if (editing === "new") {
        const { data } = await http.post<DetectResult>("/model-providers", values);
        report(data);
      } else if (editing) {
        const body: Record<string, string> = { name: values.name, base_url: values.base_url };
        if (values.api_key) body.api_key = values.api_key;
        await http.patch(`/model-providers/${editing.id}`, body);
        message.success("已保存，地址或密钥改过的话请重新检测");
      }
      setEditing(null);
    } catch (e) {
      message.error(errorText(e));
      if (editing === "new") setEditing(null); // 检测失败时连接已保存，在列表里能看到失败原因
    } finally {
      setSaving(false);
      await load();
    }
  };

  const detect = async (p: ModelProvider) => {
    setDetecting(p.id);
    try {
      report((await http.post<DetectResult>(`/model-providers/${p.id}/detect`)).data);
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setDetecting(null);
      await load();
    }
  };

  const toggleProvider = async (p: ModelProvider, enabled: boolean) => {
    try {
      await http.patch(`/model-providers/${p.id}`, { enabled });
      await load();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  const removeProvider = (p: ModelProvider) =>
    modal.confirm({
      title: `删除模型连接「${p.name}」？`,
      content: "有知识库在用它下面的模型时不能删除，可以改为停用。",
      okText: "删除",
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await http.delete(`/model-providers/${p.id}`);
          message.success("已删除");
          await load();
        } catch (e) {
          message.error(errorText(e));
        }
      },
    });

  const updateModel = async (m: EmbeddingModelInfo, body: { enabled?: boolean; is_default?: boolean }) => {
    try {
      await http.patch(`/embedding-models/${m.id}`, body);
      await load();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>模型</h1>
          <p>
            添加 OpenAI 兼容的模型接口，平台会读取它的模型列表并逐个试调，能返回向量的就是向量模型。
            创建知识库时从这里的向量模型中选择，之后这个库的入库和检索都用它。
          </p>
        </div>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing("new")}>
          添加模型连接
        </Button>
      </div>

      {providers === null ? (
        <Spin />
      ) : providers.length === 0 ? (
        <Empty description="还没有模型连接。添加一个之后才能创建知识库。" />
      ) : (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          {providers.map((p) => (
            <Card
              key={p.id}
              title={
                <Space>
                  {p.name}
                  {!p.enabled && <Tag>已停用</Tag>}
                </Space>
              }
              extra={
                <Space>
                  <Button loading={detecting === p.id} onClick={() => detect(p)}>
                    检测模型列表
                  </Button>
                  <Button onClick={() => setEditing(p)}>修改</Button>
                  <Button onClick={() => toggleProvider(p, !p.enabled)}>{p.enabled ? "停用" : "启用"}</Button>
                  <Button danger onClick={() => removeProvider(p)}>
                    删除
                  </Button>
                </Space>
              }
            >
              <p className="muted" style={{ marginTop: 0 }}>
                {p.base_url} · 密钥 {p.api_key_hint} ·{" "}
                {p.last_checked_at ? `${dayjs(p.last_checked_at).format("MM-DD HH:mm")} 检测` : "尚未检测"}
              </p>
              {p.last_check_error && (
                <Alert type="error" showIcon style={{ marginBottom: 12 }} message={`最近一次检测失败：${p.last_check_error}`} />
              )}
              <Table<EmbeddingModelInfo>
                rowKey="id"
                size="small"
                pagination={false}
                dataSource={p.models}
                locale={{ emptyText: "没有识别到向量模型，请检测模型列表" }}
                columns={[
                  {
                    title: "向量模型",
                    render: (_, m) => (
                      <Space>
                        {m.name}
                        {m.is_default && <Tag color="cyan">默认</Tag>}
                      </Space>
                    ),
                  },
                  { title: "维度", dataIndex: "dim", width: 80 },
                  {
                    title: "状态",
                    width: 140,
                    render: (_, m) =>
                      m.status === "offline" ? (
                        <Tag color="red">连接里已没有</Tag>
                      ) : !m.enabled ? (
                        <Tag>停用</Tag>
                      ) : (
                        <Tag color="green">可用</Tag>
                      ),
                  },
                  { title: "使用中", dataIndex: "usage_count", width: 90, render: (n: number) => (n ? `${n} 个知识库` : "—") },
                  {
                    title: "允许新建库选用",
                    width: 130,
                    render: (_, m) => (
                      <Switch size="small" checked={m.enabled} onChange={(v) => updateModel(m, { enabled: v })} />
                    ),
                  },
                  {
                    title: "",
                    width: 110,
                    render: (_, m) =>
                      !m.is_default && (
                        <Button
                          type="link"
                          size="small"
                          disabled={!m.enabled || m.status !== "available" || !p.enabled}
                          onClick={() => updateModel(m, { is_default: true })}
                        >
                          设为默认
                        </Button>
                      ),
                  },
                ]}
              />
            </Card>
          ))}
        </Space>
      )}

      <Modal
        title={editing === "new" ? "添加模型连接" : "修改模型连接"}
        open={editing !== null}
        onCancel={() => setEditing(null)}
        onOk={save}
        okText={editing === "new" ? "添加并检测" : "保存"}
        confirmLoading={saving}
        width={560}
      >
        <Form form={form} layout="vertical">
          <Form.Item label="名称" name="name" rules={[{ required: true, whitespace: true, message: "请填写名称" }]}>
            <Input maxLength={64} placeholder="例如 公司模型网关" />
          </Form.Item>
          <Form.Item
            label="接口地址"
            name="base_url"
            rules={[{ required: true, whitespace: true, message: "请填写接口地址" }]}
            extra="到 /v1 为止，例如 https://aigate.example.com/v1。平台会访问它下面的 /models 和 /embeddings。"
          >
            <Input maxLength={255} />
          </Form.Item>
          <Form.Item
            label="密钥"
            name="api_key"
            rules={editing === "new" ? [{ required: true, whitespace: true, message: "请填写密钥" }] : []}
            extra={editing === "new" ? "加密保存，之后界面上只显示开头几位。" : "不填表示不修改。"}
          >
            <Input.Password maxLength={512} autoComplete="new-password" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
