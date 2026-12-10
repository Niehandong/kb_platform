// 对话模型：连接（OpenAI 兼容接口）与模型。用户在聊天界面选择可见的模型，新对话用默认模型。
import { App, Button, Card, Empty, Form, Input, InputNumber, Modal, Popconfirm, Select, Space, Switch, Table, Tag, Tooltip } from "antd";
import { useCallback, useEffect, useState } from "react";
import { errorText, http } from "../../api";

interface ChatModel {
  id: string;
  provider_id: string;
  name: string;
  display_name: string;
  is_local: boolean;
  supports_tools: boolean | null;
  assistant_mode: "agent" | "fixed";
  visible: boolean;
  is_default: boolean;
  max_concurrency: number;
  sort_order: number;
}

interface Provider {
  id: string;
  name: string;
  base_url: string;
  has_api_key: boolean;
  models: ChatModel[];
}

function ToolsTag({ value }: { value: boolean | null }) {
  if (value === null) return <Tag>未检测</Tag>;
  return value ? <Tag color="green">支持</Tag> : <Tooltip title="自动分派需要工具调用；这个模型只能用在指定了助手的对话里（固定流程）"><Tag color="orange">不支持</Tag></Tooltip>;
}

function AddModel({ provider, onDone }: { provider: Provider; onDone: () => void }) {
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const [names, setNames] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [form] = Form.useForm();

  const start = async () => {
    setOpen(true);
    form.resetFields();
    try {
      const r = await http.post<{ models: string[]; added: string[] }>(`/portal/admin/providers/${provider.id}/discover`);
      setNames(r.data.models.filter((n) => !r.data.added.includes(n)));
    } catch (e) {
      setNames([]);
      message.warning(`读取模型列表失败，可以手动填写模型名：${errorText(e)}`);
    }
  };

  const save = async () => {
    const values = await form.validateFields();
    setBusy(true);
    try {
      await http.post("/portal/admin/models", { provider_id: provider.id, ...values });
      message.success("已添加，并检测了工具调用");
      setOpen(false);
      onDone();
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Button size="small" onClick={start}>
        添加模型
      </Button>
      <Modal title={`添加模型：${provider.name}`} open={open} onCancel={() => setOpen(false)} onOk={save} okText="添加" confirmLoading={busy} destroyOnClose>
        <Form form={form} layout="vertical" initialValues={{ is_local: false, assistant_mode: "agent", max_concurrency: 4, visible: true }}>
          <Form.Item name="name" label="模型名" rules={[{ required: true, message: "请选择或填写模型名" }]}>
            <Select
              showSearch
              options={names.map((n) => ({ value: n, label: n }))}
              placeholder="从连接上的模型里选择"
              notFoundContent="没有读到模型列表"
            />
          </Form.Item>
          <Form.Item name="display_name" label="显示名称" extra="聊天界面里显示的名字，不填就用模型名">
            <Input maxLength={128} />
          </Form.Item>
          <Space size="large" wrap>
            <Form.Item name="is_local" label="本地模型" valuePropName="checked">
              <Switch />
            </Form.Item>
            <Form.Item name="visible" label="对用户可见" valuePropName="checked">
              <Switch />
            </Form.Item>
            <Form.Item name="max_concurrency" label="同时调用上限">
              <InputNumber min={1} max={100} />
            </Form.Item>
          </Space>
        </Form>
      </Modal>
    </>
  );
}

export default function Models() {
  const { message } = App.useApp();
  const [providers, setProviders] = useState<Provider[]>([]);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState<Provider | "new" | null>(null);
  const [form] = Form.useForm();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setProviders((await http.get<Provider[]>("/portal/admin/providers")).data);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const patch = async (model: ChatModel, body: Partial<ChatModel>) => {
    try {
      await http.patch(`/portal/admin/models/${model.id}`, body);
      await load();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  const saveProvider = async () => {
    const values = await form.validateFields();
    try {
      if (editing === "new") await http.post("/portal/admin/providers", values);
      else if (editing) {
        const body: Record<string, string> = { name: values.name, base_url: values.base_url };
        if (values.api_key) body.api_key = values.api_key;
        await http.patch(`/portal/admin/providers/${editing.id}`, body);
      }
      setEditing(null);
      await load();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  return (
    <>
      <h2 className="manage-page-title">对话模型</h2>
      <p className="manage-page-desc">
        用户在聊天时自己选模型，新对话总是用默认模型，系统不会自动切换。固定流程适合工具调用不稳定的模型：改写问题、检索一次、再回答。
      </p>
      <Button
        type="primary"
        style={{ marginBottom: 16 }}
        onClick={() => {
          form.resetFields();
          setEditing("new");
        }}
      >
        添加连接
      </Button>
      {!loading && providers.length === 0 && <Empty description="还没有对话模型连接" />}
      <Space direction="vertical" size={16} style={{ width: "100%" }}>
        {providers.map((p) => (
          <Card
            key={p.id}
            title={p.name}
            extra={
              <Space>
                <span className="muted">{p.base_url}</span>
                <AddModel provider={p} onDone={load} />
                <Button
                  size="small"
                  onClick={() => {
                    form.setFieldsValue({ name: p.name, base_url: p.base_url, api_key: "" });
                    setEditing(p);
                  }}
                >
                  修改
                </Button>
                <Popconfirm title={`删除连接「${p.name}」及其模型？`} onConfirm={async () => {
                  try {
                    await http.delete(`/portal/admin/providers/${p.id}`);
                    await load();
                  } catch (e) {
                    message.error(errorText(e));
                  }
                }}>
                  <Button size="small" danger>
                    删除
                  </Button>
                </Popconfirm>
              </Space>
            }
          >
            <Table<ChatModel>
              rowKey="id"
              size="small"
              pagination={false}
              dataSource={p.models}
              columns={[
                {
                  title: "模型",
                  render: (_, m) => (
                    <span>
                      {m.display_name}
                      {m.display_name !== m.name && <span className="muted">（{m.name}）</span>}{" "}
                      {m.is_local && <Tag color="cyan">本地</Tag>}
                      {m.is_default && <Tag color="blue">默认</Tag>}
                    </span>
                  ),
                },
                { title: "工具调用", width: 100, render: (_, m) => <ToolsTag value={m.supports_tools} /> },
                {
                  title: "助手执行方式",
                  width: 150,
                  render: (_, m) => (
                    <Select
                      size="small"
                      value={m.assistant_mode}
                      style={{ width: 120 }}
                      onChange={(v) => patch(m, { assistant_mode: v })}
                      options={[
                        { value: "agent", label: "自主检索" },
                        { value: "fixed", label: "固定流程" },
                      ]}
                    />
                  ),
                },
                {
                  title: "可见",
                  width: 70,
                  render: (_, m) => <Switch size="small" checked={m.visible} disabled={m.is_default} onChange={(v) => patch(m, { visible: v })} />,
                },
                {
                  title: "同时调用",
                  width: 100,
                  render: (_, m) => (
                    <InputNumber size="small" min={1} max={100} defaultValue={m.max_concurrency} onBlur={(e) => {
                      const v = Number(e.target.value);
                      if (v && v !== m.max_concurrency) void patch(m, { max_concurrency: v });
                    }} />
                  ),
                },
                {
                  title: "操作",
                  width: 220,
                  render: (_, m) => (
                    <Space size={0}>
                      {!m.is_default && (
                        <Button type="link" size="small" onClick={() => patch(m, { is_default: true })}>
                          设为默认
                        </Button>
                      )}
                      <Button
                        type="link"
                        size="small"
                        onClick={async () => {
                          try {
                            await http.post(`/portal/admin/models/${m.id}/check`);
                            await load();
                          } catch (e) {
                            message.error(errorText(e));
                          }
                        }}
                      >
                        检测
                      </Button>
                      {!m.is_default && (
                        <Popconfirm title={`删除模型「${m.display_name}」？`} onConfirm={async () => {
                          await http.delete(`/portal/admin/models/${m.id}`);
                          await load();
                        }}>
                          <Button type="link" size="small" danger>
                            删除
                          </Button>
                        </Popconfirm>
                      )}
                    </Space>
                  ),
                },
              ]}
            />
          </Card>
        ))}
      </Space>
      <Modal
        title={editing === "new" ? "添加连接" : "修改连接"}
        open={editing !== null}
        onCancel={() => setEditing(null)}
        onOk={saveProvider}
        okText="保存"
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="名称" rules={[{ required: true, message: "请填写名称" }]}>
            <Input maxLength={64} placeholder="例如：模型网关" />
          </Form.Item>
          <Form.Item name="base_url" label="接口地址" rules={[{ required: true, message: "请填写接口地址" }]} extra="OpenAI 兼容接口，到 /v1 为止">
            <Input placeholder="https://example.com/v1" />
          </Form.Item>
          <Form.Item name="api_key" label="API Key" extra={editing !== "new" && editing?.has_api_key ? "已保存；不改就留空" : undefined}>
            <Input.Password autoComplete="new-password" />
          </Form.Item>
        </Form>
      </Modal>
    </>
  );
}
