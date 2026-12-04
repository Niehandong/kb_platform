// 密钥的列表、创建、修改、吊销。basePath 是 /me/keys 或 /accounts/<id>/keys。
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
  Typography,
} from "antd";
import dayjs, { Dayjs } from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { ApiKey, errorText, http, Kb } from "../api";

interface KeyForm {
  name: string;
  expires_at?: Dayjs | null;
  scope: "all" | "some";
  kb_ids?: string[];
  rate_limit_per_minute?: number | null;
}

interface Props {
  basePath: string;
  canCreate?: boolean;
  /** 能否修改范围和频率；个人账号的密钥只能由本人修改 */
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
  const [kbs, setKbs] = useState<Kb[]>([]);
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
    if (kbs.length === 0) {
      try {
        setKbs((await http.get<Kb[]>("/knowledge-bases")).data);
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
            scope: editing.kb_scope === null ? "all" : "some",
            kb_ids: editing.kb_scope?.map((kb) => kb.id),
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
      kb_ids: values.scope === "some" ? values.kb_ids : null,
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

  const revoke = async (key: ApiKey) => {
    try {
      await http.delete(`${basePath}/${key.id}`);
      message.success("密钥已吊销");
      await load();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  const state = (key: ApiKey) => {
    if (key.revoked_at) return <Tag>已吊销</Tag>;
    if (key.expires_at && dayjs(key.expires_at).isBefore(dayjs())) return <Tag color="orange">已过期</Tag>;
    return <Tag color="green">有效</Tag>;
  };

  return (
    <>
      {canCreate && (
        <Button type="primary" onClick={() => open("new")} style={{ marginBottom: 16 }}>
          创建密钥
        </Button>
      )}
      <Table<ApiKey>
        rowKey="id"
        loading={loading}
        dataSource={keys}
        pagination={false}
        locale={{ emptyText: "还没有密钥" }}
        columns={[
          { title: "名称", dataIndex: "name" },
          { title: "密钥开头", render: (_, k) => <code>{k.key_prefix}…</code> },
          { title: "状态", width: 90, render: (_, k) => state(k) },
          {
            title: "可访问的知识库",
            render: (_, k) =>
              k.kb_scope === null ? (
                <span className="muted">不限（与{ownerHint}的权限相同）</span>
              ) : k.kb_scope.length === 0 ? (
                <Tag color="orange">限定的知识库都已删除</Tag>
              ) : (
                k.kb_scope.map((kb) => <Tag key={kb.id}>{kb.name}</Tag>)
              ),
          },
          {
            title: "每分钟上限",
            width: 110,
            render: (_, k) => (k.rate_limit_per_minute ? <span className="num">{k.rate_limit_per_minute} 次</span> : "不限"),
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
            title: "",
            width: 120,
            render: (_, k) =>
              !k.revoked_at && (
                <Space size={0}>
                  {canEdit && (
                    <Button type="link" size="small" onClick={() => open(k)}>
                      修改
                    </Button>
                  )}
                  <Popconfirm
                    title="吊销这把密钥？"
                    description="使用它的程序会立刻无法调用，且不能恢复。"
                    okText="吊销"
                    okButtonProps={{ danger: true }}
                    onConfirm={() => revoke(k)}
                  >
                    <Button type="link" danger size="small">
                      吊销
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
        <Form<KeyForm>
          form={form}
          layout="vertical"
          preserve={false}
        >
          <Form.Item label="名称" name="name" rules={[{ required: true, whitespace: true, message: "请填写名称" }]}>
            <Input maxLength={64} placeholder="用在哪里，例如 诊断助手生产环境" />
          </Form.Item>
          <Form.Item label="可访问的知识库" name="scope" style={{ marginBottom: scope === "some" ? 8 : undefined }}>
            <Radio.Group
              options={[
                { value: "all", label: `不限（与${ownerHint}的权限相同）` },
                { value: "some", label: "只限以下知识库" },
              ]}
            />
          </Form.Item>
          {scope === "some" && (
            <Form.Item
              name="kb_ids"
              rules={[{ required: true, message: "请至少选择一个知识库" }]}
              extra={`只能选${ownerHint}本身能访问的知识库；${ownerHint}失去某个库的权限后，这把密钥也随之失去。`}
            >
              <Select
                mode="multiple"
                allowClear
                placeholder="选择知识库"
                optionFilterProp="label"
                options={kbs.map((kb) => ({ value: kb.id, label: kb.name }))}
              />
            </Form.Item>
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
