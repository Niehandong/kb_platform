import {
  ApiOutlined,
  AppstoreOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  CloudDownloadOutlined,
  PlusOutlined,
} from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Descriptions,
  Drawer,
  Empty,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Spin,
  Switch,
  Table,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AddModelsResult,
  DiscoveredModel,
  DiscoverResult,
  errorText,
  http,
  ModelProvider,
  ModelType,
  modelTypeLabel,
  ProviderModel,
  TestResult,
} from "../../api";
import PageContainer from "../components/PageContainer";

const TYPE_COLOR: Record<ModelType, string> = { embedding: "blue", rerank: "purple" };

const typeOptions = (Object.keys(modelTypeLabel) as ModelType[]).map((t) => ({ value: t, label: modelTypeLabel[t] }));

interface ProviderForm {
  name: string;
  base_url: string;
  api_key?: string;
}

/**
 * 平台管理员维护模型连接：一个连接是一个 OpenAI 兼容接口的地址和密钥，可以有多个。
 * 每个连接各自修改、测试（只测这个连接和它下面的模型），在「管理模型」里从这个连接的模型列表勾选添加。
 */
export default function Models() {
  const { message } = App.useApp();
  const [providers, setProviders] = useState<ModelProvider[] | null>(null);
  const [editing, setEditing] = useState<ModelProvider | "new" | null>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<{ provider: ModelProvider; result: TestResult } | null>(null);
  const [formTesting, setFormTesting] = useState(false);
  const [formTest, setFormTest] = useState<TestResult | null>(null);
  /** 正在「管理模型」的连接编号；从最新列表里取，操作后自动刷新 */
  const [managingId, setManagingId] = useState<string | null>(null);
  const [form] = Form.useForm<ProviderForm>();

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
    setFormTest(null);
    if (editing !== "new") form.setFieldsValue({ name: editing.name, base_url: editing.base_url });
  }, [editing, form]);

  const managing = providers?.find((p) => p.id === managingId) ?? null;

  /** 弹窗里测试：新建时用填写的地址和密钥；修改时没填新密钥，就用填写的地址和已保存的密钥 */
  const testInForm = async () => {
    const values = await form.validateFields(["base_url", "api_key"]).catch(() => null);
    if (!values) return;
    setFormTesting(true);
    try {
      const r =
        values.api_key || editing === "new"
          ? await http.post<TestResult>("/model-providers/test", { base_url: values.base_url, api_key: values.api_key })
          : await http.post<TestResult>(`/model-providers/${(editing as ModelProvider).id}/test`, {
              base_url: values.base_url,
            });
      setFormTest(r.data);
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setFormTesting(false);
    }
  };

  const save = async () => {
    const values = await form.validateFields().catch(() => null);
    if (!values) return;
    setSaving(true);
    try {
      if (editing === "new") {
        const { data } = await http.post<ModelProvider>("/model-providers", values);
        message.success("连接已添加，接下来从这个连接的模型列表里选择要用的模型");
        setManagingId(data.id);
      } else if (editing) {
        const body: Record<string, string> = { name: values.name, base_url: values.base_url };
        if (values.api_key) body.api_key = values.api_key;
        await http.patch(`/model-providers/${editing.id}`, body);
        message.success("已保存");
      }
      setEditing(null);
      await load();
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setSaving(false);
    }
  };

  const test = async (p: ModelProvider) => {
    setTesting(p.id);
    try {
      setTestResult({ provider: p, result: (await http.post<TestResult>(`/model-providers/${p.id}/test`)).data });
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setTesting(null);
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

  const removeProvider = async (p: ModelProvider) => {
    try {
      await http.delete(`/model-providers/${p.id}`);
      message.success("已删除");
      await load();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  const countText = (p: ModelProvider) => {
    const embed = p.models.filter((m) => m.model_type === "embedding").length;
    const rerank = p.models.filter((m) => m.model_type === "rerank").length;
    if (!embed && !rerank) return <span className="muted">还没有添加</span>;
    return (
      <Space size={4} wrap>
        {embed > 0 && <Tag color={TYPE_COLOR.embedding}>向量 {embed}</Tag>}
        {rerank > 0 && <Tag color={TYPE_COLOR.rerank}>重排序 {rerank}</Tag>}
      </Space>
    );
  };

  return (
    <PageContainer
      title="模型连接"
      description="每个连接是一个 OpenAI 兼容的模型接口（地址 + 密钥），可以添加多个，各自修改、测试。在「管理模型」里从这个连接的模型列表中勾选要用的向量模型（embedding）和重排序模型（rerank）。"
      extra={
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing("new")}>
          添加连接
        </Button>
      }
    >
      <Card styles={{ body: { padding: 0 } }}>
        {providers === null ? (
          <div style={{ padding: 48, textAlign: "center" }}>
            <Spin />
          </div>
        ) : (
          <Table<ModelProvider>
            rowKey="id"
            pagination={false}
            dataSource={providers}
            locale={{
              emptyText: (
                <Empty description="还没有模型连接。添加一个之后才能创建知识库。">
                  <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing("new")}>
                    添加连接
                  </Button>
                </Empty>
              ),
            }}
            columns={[
              {
                title: "名称",
                render: (_, p) => (
                  <Space>
                    <b>{p.name}</b>
                    {!p.enabled && <Tag>已停用</Tag>}
                  </Space>
                ),
              },
              {
                title: "接口地址",
                render: (_, p) => (
                  <Typography.Text ellipsis={{ tooltip: p.base_url }} style={{ maxWidth: 280 }}>
                    {p.base_url}
                  </Typography.Text>
                ),
              },
              { title: "密钥", width: 120, render: (_, p) => <code>{p.api_key_hint}</code> },
              { title: "已添加的模型", width: 190, render: (_, p) => countText(p) },
              {
                title: "最近获取模型列表",
                width: 160,
                render: (_, p) =>
                  p.last_check_error ? (
                    <Tooltip title={p.last_check_error}>
                      <Tag color="red">失败</Tag>
                    </Tooltip>
                  ) : p.last_checked_at ? (
                    dayjs(p.last_checked_at).format("MM-DD HH:mm")
                  ) : (
                    <span className="muted">未获取</span>
                  ),
              },
              {
                title: "操作",
                width: 330,
                render: (_, p) => (
                  <Space size={0} wrap>
                    <Button
                      type="link"
                      size="small"
                      icon={<ApiOutlined />}
                      loading={testing === p.id}
                      onClick={() => test(p)}
                    >
                      测试
                    </Button>
                    <Button type="link" size="small" onClick={() => setEditing(p)}>
                      修改
                    </Button>
                    <Button type="link" size="small" icon={<AppstoreOutlined />} onClick={() => setManagingId(p.id)}>
                      管理模型
                    </Button>
                    <Button type="link" size="small" onClick={() => toggleProvider(p, !p.enabled)}>
                      {p.enabled ? "停用" : "启用"}
                    </Button>
                    <Popconfirm
                      title={`删除连接「${p.name}」？`}
                      description="有知识库在用它下面的模型时不能删除，可以改为停用。"
                      okText="删除"
                      okButtonProps={{ danger: true }}
                      onConfirm={() => removeProvider(p)}
                    >
                      <Button type="link" size="small" danger>
                        删除
                      </Button>
                    </Popconfirm>
                  </Space>
                ),
              },
            ]}
          />
        )}
      </Card>

      <Modal
        title={editing === "new" ? "添加连接" : `修改连接「${editing?.name ?? ""}」`}
        open={editing !== null}
        onCancel={() => setEditing(null)}
        width={560}
        footer={
          <Space>
            <Button icon={<ApiOutlined />} loading={formTesting} onClick={testInForm}>
              测试连通性
            </Button>
            <Button onClick={() => setEditing(null)}>取消</Button>
            <Button type="primary" loading={saving} onClick={save}>
              {editing === "new" ? "添加" : "保存"}
            </Button>
          </Space>
        }
      >
        <Form form={form} layout="vertical" onValuesChange={() => setFormTest(null)}>
          <Form.Item label="名称" name="name" rules={[{ required: true, whitespace: true, message: "请填写名称" }]}>
            <Input maxLength={64} placeholder="例如 公司模型网关" />
          </Form.Item>
          <Form.Item
            label="接口地址"
            name="base_url"
            rules={[{ required: true, whitespace: true, message: "请填写接口地址" }]}
            extra="到 /v1 为止，例如 https://aigate.example.com/v1。平台会访问它下面的 /models、/embeddings 和 /rerank。"
          >
            <Input maxLength={255} />
          </Form.Item>
          <Form.Item
            label="密钥"
            name="api_key"
            rules={editing === "new" ? [{ required: true, whitespace: true, message: "请填写密钥" }] : []}
            extra={
              editing === "new"
                ? "加密保存，之后界面上只显示开头几位。"
                : `当前密钥 ${editing ? (editing as ModelProvider).api_key_hint : ""}，不填表示不修改。`
            }
          >
            <Input.Password maxLength={512} autoComplete="new-password" />
          </Form.Item>
        </Form>
        {formTest && (
          <Alert
            showIcon
            type={formTest.ok ? "success" : "error"}
            message={
              formTest.ok
                ? `连接正常：接口返回 ${formTest.model_count} 个模型，耗时 ${formTest.took_ms} 毫秒`
                : `连接失败：${formTest.error}`
            }
          />
        )}
      </Modal>

      <Modal
        title={testResult ? `测试「${testResult.provider.name}」` : ""}
        open={testResult !== null}
        onCancel={() => setTestResult(null)}
        footer={<Button onClick={() => setTestResult(null)}>关闭</Button>}
        width={640}
      >
        {testResult && <TestReport provider={testResult.provider} result={testResult.result} />}
      </Modal>

      <Drawer
        title={managing ? `管理模型：${managing.name}` : ""}
        open={managing !== null}
        onClose={() => setManagingId(null)}
        width={880}
        destroyOnHidden
      >
        {managing && <ManageModels provider={managing} onChanged={load} />}
      </Drawer>
    </PageContainer>
  );
}

function TestReport({ provider, result }: { provider: ModelProvider; result: TestResult }) {
  if (!result.ok) return <Alert type="error" showIcon message="连接失败" description={result.error} />;
  return (
    <>
      <Descriptions size="small" column={1} style={{ marginBottom: 16 }}>
        <Descriptions.Item label="接口地址">{provider.base_url}</Descriptions.Item>
        <Descriptions.Item label="连接">
          <Space>
            <CheckCircleFilled style={{ color: "#52c41a" }} />
            正常，{result.took_ms} 毫秒，接口返回 {result.model_count} 个模型
          </Space>
        </Descriptions.Item>
      </Descriptions>
      <Table
        rowKey="model_id"
        size="small"
        pagination={false}
        dataSource={result.models}
        locale={{ emptyText: "这个连接下还没有添加模型" }}
        columns={[
          { title: "已添加的模型", dataIndex: "name" },
          {
            title: "类型",
            width: 110,
            render: (_, m) => <Tag color={TYPE_COLOR[m.model_type]}>{modelTypeLabel[m.model_type]}</Tag>,
          },
          {
            title: "结果",
            render: (_, m) =>
              m.ok ? (
                <Space>
                  <CheckCircleFilled style={{ color: "#52c41a" }} />
                  可用{m.dim ? `，${m.dim} 维` : ""}
                </Space>
              ) : (
                <Space>
                  <CloseCircleFilled style={{ color: "#ff4d4f" }} />
                  {m.error}
                </Space>
              ),
          },
          { title: "耗时", width: 90, render: (_, m) => `${m.took_ms} 毫秒` },
        ]}
      />
    </>
  );
}

/** 抽屉里管理一个连接的模型：已添加的模型，以及从这个连接获取模型列表、勾选添加。 */
function ManageModels({ provider, onChanged }: { provider: ModelProvider; onChanged: () => Promise<void> }) {
  const { message } = App.useApp();
  const [discovering, setDiscovering] = useState(false);
  const [found, setFound] = useState<DiscoveredModel[] | null>(null);

  const discover = async () => {
    setDiscovering(true);
    try {
      const { data } = await http.post<DiscoverResult>(`/model-providers/${provider.id}/discover`);
      setFound(data.models);
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setDiscovering(false);
      await onChanged();
    }
  };

  const updateModel = async (m: ProviderModel, body: { enabled?: boolean; is_default?: boolean }) => {
    try {
      await http.patch(`/provider-models/${m.id}`, body);
      await onChanged();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  const removeModel = async (m: ProviderModel) => {
    try {
      await http.delete(`/provider-models/${m.id}`);
      message.success(`已移除 ${m.name}`);
      await onChanged();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  return (
    <>
      <Space style={{ marginBottom: 16, width: "100%", justifyContent: "space-between" }}>
        <span className="muted">
          {provider.base_url} ·{" "}
          {provider.last_checked_at
            ? `${dayjs(provider.last_checked_at).format("MM-DD HH:mm")} 获取过模型列表`
            : "尚未获取模型列表"}
        </span>
        <Button type="primary" icon={<CloudDownloadOutlined />} loading={discovering} onClick={discover}>
          从这个连接获取模型
        </Button>
      </Space>
      {provider.last_check_error && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 12 }}
          message={`最近一次获取模型列表失败：${provider.last_check_error}`}
        />
      )}
      <ModelTable provider={provider} onUpdate={updateModel} onRemove={removeModel} />
      {found && (
        <ModelPicker
          provider={provider}
          models={found}
          onClose={() => setFound(null)}
          onAdded={async () => {
            setFound(null);
            await onChanged();
          }}
        />
      )}
    </>
  );
}

function ModelTable({
  provider,
  onUpdate,
  onRemove,
}: {
  provider: ModelProvider;
  onUpdate: (m: ProviderModel, body: { enabled?: boolean; is_default?: boolean }) => void;
  onRemove: (m: ProviderModel) => void;
}) {
  const models = [...provider.models].sort(
    (a, b) => a.model_type.localeCompare(b.model_type) || a.name.localeCompare(b.name),
  );
  return (
    <Table<ProviderModel>
      rowKey="id"
      size="small"
      pagination={false}
      dataSource={models}
      locale={{ emptyText: "还没有添加模型。点「从这个连接获取模型」，从中选择要用的模型。" }}
      columns={[
        {
          title: "模型",
          render: (_, m) => (
            <Space>
              {m.name}
              {m.is_default && <Tag color="cyan">默认</Tag>}
            </Space>
          ),
        },
        {
          title: "类型",
          width: 120,
          render: (_, m) => <Tag color={TYPE_COLOR[m.model_type]}>{modelTypeLabel[m.model_type]}</Tag>,
        },
        { title: "维度", width: 80, render: (_, m) => m.dim ?? "—" },
        {
          title: "状态",
          width: 130,
          render: (_, m) =>
            m.status === "offline" ? (
              <Tag color="red">连接里已没有</Tag>
            ) : !m.enabled ? (
              <Tag>停用</Tag>
            ) : (
              <Tag color="green">可用</Tag>
            ),
        },
        { title: "使用中", dataIndex: "usage_count", width: 100, render: (n: number) => (n ? `${n} 个知识库` : "—") },
        {
          title: "允许选用",
          width: 90,
          render: (_, m) => <Switch size="small" checked={m.enabled} onChange={(v) => onUpdate(m, { enabled: v })} />,
        },
        {
          title: "操作",
          width: 160,
          render: (_, m) => (
            <Space size={0}>
              {m.model_type === "embedding" && !m.is_default && (
                <Tooltip title="新建知识库时默认选用">
                  <Button
                    type="link"
                    size="small"
                    disabled={!m.enabled || m.status !== "available" || !provider.enabled}
                    onClick={() => onUpdate(m, { is_default: true })}
                  >
                    设为默认
                  </Button>
                </Tooltip>
              )}
              <Popconfirm
                title={`移除 ${m.name}？`}
                description="有知识库在用时不能移除。之后可以从模型列表里重新添加。"
                okText="移除"
                okButtonProps={{ danger: true }}
                onConfirm={() => onRemove(m)}
              >
                <Button type="link" size="small" danger disabled={m.usage_count > 0 || m.is_default}>
                  移除
                </Button>
              </Popconfirm>
            </Space>
          ),
        },
      ]}
    />
  );
}

/** 获取模型列表后的选择框：勾选要添加的模型，类型按试调结果预填，可以改。 */
function ModelPicker({
  provider,
  models,
  onClose,
  onAdded,
}: {
  provider: ModelProvider;
  models: DiscoveredModel[];
  onClose: () => void;
  onAdded: () => void;
}) {
  const { message, modal } = App.useApp();
  const [types, setTypes] = useState<Record<string, ModelType>>(() =>
    Object.fromEntries(models.filter((m) => m.detected_type).map((m) => [m.name, m.detected_type as ModelType])),
  );
  const [selected, setSelected] = useState<string[]>([]);
  const [filter, setFilter] = useState("");
  const [onlyUsable, setOnlyUsable] = useState(true);
  const [adding, setAdding] = useState(false);

  const counts = useMemo(
    () => ({
      embedding: models.filter((m) => m.detected_type === "embedding").length,
      rerank: models.filter((m) => m.detected_type === "rerank").length,
    }),
    [models],
  );
  const rows = models
    .filter((m) => !onlyUsable || m.detected_type || m.added_model_id)
    .filter((m) => m.name.toLowerCase().includes(filter.trim().toLowerCase()))
    .sort((a, b) => Number(!!a.added_model_id) - Number(!!b.added_model_id) || a.name.localeCompare(b.name));

  const add = async () => {
    const missing = selected.filter((n) => !types[n]);
    if (missing.length) {
      message.warning(`请先为 ${missing.join("、")} 选择类型`);
      return;
    }
    setAdding(true);
    try {
      const { data } = await http.post<AddModelsResult>(`/model-providers/${provider.id}/models`, {
        models: selected.map((name) => ({ name, model_type: types[name] })),
      });
      if (data.failed.length) {
        modal.warning({
          title: data.added.length ? `已添加 ${data.added.length} 个，${data.failed.length} 个未添加` : "没有添加成功",
          content: data.failed.map((f) => (
            <div key={f.name}>
              {f.name}：{f.reason}
            </div>
          )),
        });
      } else {
        message.success(`已添加 ${data.added.length} 个模型`);
      }
      onAdded();
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setAdding(false);
    }
  };

  return (
    <Modal
      open
      width={760}
      title={`${provider.name} 的模型列表`}
      onCancel={onClose}
      onOk={add}
      okText={selected.length ? `添加所选（${selected.length}）` : "添加所选"}
      okButtonProps={{ disabled: selected.length === 0 }}
      confirmLoading={adding}
    >
      <Typography.Paragraph type="secondary">
        连接里共 {models.length} 个模型，试调识别出向量模型 {counts.embedding} 个、重排序模型 {counts.rerank} 个。
        勾选要用的模型并确认类型；添加时会按所选类型再试调一次。
      </Typography.Paragraph>
      <Space style={{ marginBottom: 12 }}>
        <Input.Search
          allowClear
          placeholder="按名称筛选"
          onChange={(e) => setFilter(e.target.value)}
          style={{ width: 240 }}
        />
        <Switch checked={onlyUsable} onChange={setOnlyUsable} />
        <span>只看识别出类型的</span>
      </Space>
      <Table<DiscoveredModel>
        rowKey="name"
        size="small"
        dataSource={rows}
        pagination={rows.length > 10 ? { pageSize: 10, size: "small" } : false}
        rowSelection={{
          selectedRowKeys: selected,
          onChange: (keys) => setSelected(keys as string[]),
          getCheckboxProps: (m) => ({ disabled: !!m.added_model_id }),
          preserveSelectedRowKeys: true,
        }}
        locale={{
          emptyText: onlyUsable ? "没有识别出向量或重排序模型，可以关闭「只看识别出类型的」手动选择" : "没有模型",
        }}
        columns={[
          { title: "模型", dataIndex: "name" },
          {
            title: "识别结果",
            width: 150,
            render: (_, m) =>
              m.detected_type ? (
                <Tag color={TYPE_COLOR[m.detected_type]}>
                  {modelTypeLabel[m.detected_type]}
                  {m.dim ? ` · ${m.dim} 维` : ""}
                </Tag>
              ) : (
                <span className="muted">未识别</span>
              ),
          },
          {
            title: "添加为",
            width: 160,
            render: (_, m) =>
              m.added_model_id ? (
                <Tag>已添加为{modelTypeLabel[m.added_type as ModelType]}</Tag>
              ) : (
                <Select
                  size="small"
                  style={{ width: 130 }}
                  placeholder="选择类型"
                  value={types[m.name]}
                  options={typeOptions}
                  onChange={(v: ModelType) => {
                    setTypes((t) => ({ ...t, [m.name]: v }));
                    setSelected((s) => (s.includes(m.name) ? s : [...s, m.name]));
                  }}
                />
              ),
          },
        ]}
      />
    </Modal>
  );
}
