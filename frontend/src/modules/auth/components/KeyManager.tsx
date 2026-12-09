// 密钥的列表、创建、修改、删除、复制。basePath 是 /me/keys 或 /accounts/<id>/keys。
import { CopyOutlined, PlusOutlined } from "@ant-design/icons";
import {
  App,
  Button,
  DatePicker,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Radio,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import dayjs, { Dayjs } from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { ApiKey, errorText, http } from "../../../api";
import { useAuth } from "../../../auth";
import { copyText } from "../../../platform/copyText";
import { scopeOptionLoaders } from "../../scopes";

interface KeyForm {
  name: string;
  expires_at?: Dayjs | null;
  scope: "all" | "some";
  /** 按资源类型选择的编号，如 { kb: [...] } */
  scopes?: Record<string, string[]>;
  rate_limit_per_minute?: number | null;
}

interface Props {
  basePath: string;
  canCreate?: boolean;
  /** 能否修改范围和频率、复制完整密钥；个人账号的密钥只能由本人修改和复制 */
  canEdit?: boolean;
  /** 说明文字里对密钥所属账号的称呼 */
  ownerHint?: string;
}

export default function KeyManager({ basePath, canCreate = true, canEdit = canCreate, ownerHint = "你" }: Props) {
  const { message } = App.useApp();
  const [keys, setKeys] = useState<ApiKey[]>([]);
  const [loading, setLoading] = useState(true);
  /** null 不显示；"new" 创建；否则是正在修改的密钥 */
  const [editing, setEditing] = useState<"new" | ApiKey | null>(null);
  const { modules } = useAuth();
  // 已启用模块中、前端提供了可选项的资源类型
  const resourceTypes = (modules?.resource_types ?? []).filter((rt) => scopeOptionLoaders[rt.type]);
  const typeLabel = (type: string) => modules?.resource_types.find((rt) => rt.type === type)?.label ?? type;
  const [options, setOptions] = useState<Record<string, { id: string; name: string }[]> | null>(null);
  const [created, setCreated] = useState<string | null>(null);
  const [form] = Form.useForm<KeyForm>();
  const scope = Form.useWatch("scope", form);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setKeys((await http.get<ApiKey[]>(basePath)).data);
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setLoading(false);
    }
  }, [basePath, message]);

  useEffect(() => {
    void load();
  }, [load]);

  const open = async (target: "new" | ApiKey) => {
    setEditing(target);
    if (options === null) {
      try {
        const loaded = await Promise.all(
          resourceTypes.map(async (rt) => [rt.type, await scopeOptionLoaders[rt.type]()]),
        );
        setOptions(Object.fromEntries(loaded));
      } catch (e) {
        message.error(errorText(e));
      }
    }
  };

  // 表单对象跨多次打开复用，initialValues 只在第一次生效，所以每次打开时显式填入
  useEffect(() => {
    if (editing === null) return;
    form.resetFields();
    form.setFieldsValue(
      editing === "new"
        ? { scope: "all" }
        : {
            name: editing.name,
            expires_at: editing.expires_at ? dayjs(editing.expires_at) : null,
            scope: editing.scopes === null ? "all" : "some",
            scopes: Object.fromEntries(
              Object.entries(editing.scopes ?? {}).map(([type, items]) => [type, items.map((i) => i.id)]),
            ),
            rate_limit_per_minute: editing.rate_limit_per_minute,
          },
    );
  }, [editing, form]);

  const submit = async () => {
    const values = await form.validateFields().catch(() => null);
    if (!values) return; // 表单上已经显示了哪一项不对
    const body = {
      name: values.name,
      expires_at: values.expires_at ? values.expires_at.endOf("day").toISOString() : null,
      scopes:
        values.scope === "some"
          ? Object.fromEntries(Object.entries(values.scopes ?? {}).filter(([, ids]) => ids && ids.length > 0))
          : null,
      rate_limit_per_minute: values.rate_limit_per_minute || null,
    };
    try {
      if (editing === "new") {
        const { data } = await http.post<{ key: string }>(basePath, body);
        setCreated(data.key);
      } else if (editing) {
        await http.patch(`${basePath}/${editing.id}`, body);
        message.success("密钥已修改，立即生效");
      }
      setEditing(null);
      await load();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  const remove = async (key: ApiKey) => {
    try {
      await http.delete(`${basePath}/${key.id}`);
      message.success("密钥已删除");
      await load();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  const [copying, setCopying] = useState<string | null>(null);
  const copy = async (key: ApiKey) => {
    setCopying(key.id);
    try {
      const { data } = await http.get<{ key: string }>(`${basePath}/${key.id}/secret`);
      await copyText(data.key);
      message.success(`已复制「${key.name}」的完整密钥`);
    } catch (e) {
      message.error(e instanceof Error && !("response" in e) ? e.message : errorText(e));
    } finally {
      setCopying(null);
    }
  };

  const state = (key: ApiKey) => {
    if (key.expires_at && dayjs(key.expires_at).isBefore(dayjs())) return <Tag color="orange">已过期</Tag>;
    return <Tag color="green">有效</Tag>;
  };

  return (
    <>
      <div className="toolbar">
        <span className="toolbar-title">密钥列表</span>
        {canCreate && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => open("new")}>
            创建密钥
          </Button>
        )}
      </div>
      <Table<ApiKey>
        rowKey="id"
        loading={loading}
        dataSource={keys}
        pagination={false}
        locale={{ emptyText: "还没有密钥" }}
        columns={[
          { title: "名称", dataIndex: "name" },
          {
            title: "密钥",
            width: 200,
            render: (_, k) => (
              <Space size={4}>
                <code>{k.key_prefix}…</code>
                {canEdit && (
                  <Tooltip title={k.copyable ? "复制完整密钥" : "这把密钥创建较早，无法复制；需要时请删除后重新创建"}>
                    <Button
                      type="text"
                      size="small"
                      icon={<CopyOutlined />}
                      aria-label={`复制「${k.name}」的完整密钥`}
                      disabled={!k.copyable}
                      loading={copying === k.id}
                      onClick={() => copy(k)}
                    />
                  </Tooltip>
                )}
              </Space>
            ),
          },
          { title: "状态", width: 90, render: (_, k) => state(k) },
          {
            title: "可访问范围",
            render: (_, k) => {
              if (k.scopes === null) return <span className="muted">不限（与{ownerHint}的权限相同）</span>;
              const groups = Object.entries(k.scopes).filter(([, items]) => items.length > 0);
              if (groups.length === 0) return <Tag color="orange">限定的资源都已删除</Tag>;
              return groups.map(([type, items]) => (
                <div key={type}>
                  <span className="muted">{typeLabel(type)}：</span>
                  {items.map((i) => (
                    <Tag key={i.id}>{i.name}</Tag>
                  ))}
                </div>
              ));
            },
          },
          {
            title: "每分钟上限",
            width: 110,
            render: (_, k) =>
              k.rate_limit_per_minute ? <span className="num">{k.rate_limit_per_minute} 次</span> : "不限",
          },
          {
            title: "过期时间",
            width: 130,
            render: (_, k) => (k.expires_at ? dayjs(k.expires_at).format("YYYY-MM-DD") : "不过期"),
          },
          {
            title: "最近使用",
            width: 150,
            render: (_, k) => (k.last_used_at ? dayjs(k.last_used_at).format("MM-DD HH:mm") : "从未使用"),
          },
          {
            title: "操作",
            width: 120,
            render: (_, k) => (
              <Space size={0}>
                {canEdit && (
                  <Button type="link" size="small" onClick={() => open(k)}>
                    修改
                  </Button>
                )}
                <Popconfirm
                  title="删除这把密钥？"
                  description="使用它的程序会立刻无法调用，删除后不能恢复。"
                  okText="删除"
                  okButtonProps={{ danger: true }}
                  onConfirm={() => remove(k)}
                >
                  <Button type="link" danger size="small">
                    删除
                  </Button>
                </Popconfirm>
              </Space>
            ),
          },
        ]}
      />

      <Modal
        title={editing === "new" ? "创建密钥" : "修改密钥"}
        open={editing !== null}
        onCancel={() => setEditing(null)}
        onOk={submit}
        okText={editing === "new" ? "创建" : "保存"}
        destroyOnHidden
      >
        <Form<KeyForm> form={form} layout="vertical" preserve={false}>
          <Form.Item label="名称" name="name" rules={[{ required: true, whitespace: true, message: "请填写名称" }]}>
            <Input maxLength={64} placeholder="用在哪里，例如 诊断助手生产环境" />
          </Form.Item>
          <Form.Item label="可访问范围" name="scope" style={{ marginBottom: scope === "some" ? 8 : undefined }}>
            <Radio.Group
              options={[
                { value: "all", label: `不限（与${ownerHint}的权限相同）` },
                { value: "some", label: "只限以下所选" },
              ]}
            />
          </Form.Item>
          {scope === "some" && (
            <>
              {resourceTypes.map((rt) => (
                <Form.Item key={rt.type} label={rt.label} name={["scopes", rt.type]} style={{ marginBottom: 8 }}>
                  <Select
                    mode="multiple"
                    allowClear
                    placeholder={`选择${rt.label}`}
                    optionFilterProp="label"
                    options={(options?.[rt.type] ?? []).map((o) => ({ value: o.id, label: o.name }))}
                  />
                </Form.Item>
              ))}
              <Form.Item
                name="scope_hint"
                rules={[
                  {
                    validator: () =>
                      Object.values(form.getFieldValue("scopes") ?? {}).some((ids) => (ids as string[])?.length)
                        ? Promise.resolve()
                        : Promise.reject(new Error("请至少选择一项")),
                  },
                ]}
                extra={`只能选${ownerHint}本身能访问的；${ownerHint}失去某项权限后，这把密钥也随之失去。没有列出的类别一律不能访问。`}
              >
                <span />
              </Form.Item>
            </>
          )}
          <Form.Item
            label="每分钟最多调用"
            name="rate_limit_per_minute"
            extra="不填表示不限。超过时接口返回 429，下一分钟恢复。"
          >
            <InputNumber min={1} max={100000} precision={0} addonAfter="次" style={{ width: 180 }} />
          </Form.Item>
          <Form.Item label="过期时间" name="expires_at" extra="不填表示不过期。" style={{ marginBottom: 0 }}>
            <DatePicker disabledDate={(d) => d.isBefore(dayjs().startOf("day"))} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="密钥已创建"
        open={created !== null}
        closable={false}
        maskClosable={false}
        footer={
          <Button type="primary" onClick={() => setCreated(null)}>
            我已保存
          </Button>
        }
      >
        <p>这把密钥只显示这一次，关闭后无法再查看。请现在复制并保存好。</p>
        <Typography.Paragraph className="key-once" copyable={{ text: created ?? "", tooltips: ["复制", "已复制"] }}>
          {created}
        </Typography.Paragraph>
        <p className="muted" style={{ marginBottom: 0 }}>
          调用时放在请求头里：<code>Authorization: Bearer 密钥</code>
        </p>
      </Modal>
    </>
  );
}
