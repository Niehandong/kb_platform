// 助手：新建、修改、停用、删除；绑定知识库；授权（显示每个授权对象缺哪些知识库的只读权限，可一键补授）。
import { App, Button, Drawer, Form, Input, InputNumber, Popconfirm, Select, Space, Switch, Table, Tag, Tooltip } from "antd";
import { useCallback, useEffect, useState } from "react";
import { errorText, http } from "../../api";
import SubjectSelect from "../SubjectSelect";

interface Assistant {
  id: string;
  name: string;
  expertise: string;
  prompt: string;
  enabled: boolean;
  is_public: boolean;
  max_searches: number;
  sort_order: number;
  knowledge_bases: { kb_id: string; kb_name: string }[];
}

interface Kb {
  id: string;
  name: string;
  is_public: boolean;
}

interface Grant {
  id: string;
  subject_type: "account" | "group";
  subject_id: string;
  subject_name: string | null;
  level: string;
  missing_kbs: { kb_id: string; kb_name: string }[];
}

function Grants({ assistant }: { assistant: Assistant }) {
  const { message } = App.useApp();
  const [grants, setGrants] = useState<Grant[]>([]);
  const [loading, setLoading] = useState(false);
  const [subject, setSubject] = useState<string>();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setGrants((await http.get<Grant[]>(`/portal/admin/assistants/${assistant.id}/grants`)).data);
    } finally {
      setLoading(false);
    }
  }, [assistant.id]);

  useEffect(() => {
    void load();
  }, [load]);

  const add = async () => {
    if (!subject) return;
    const [subject_type, subject_id] = subject.split(":");
    try {
      await http.put(`/portal/admin/assistants/${assistant.id}/grants`, { subject_type, subject_id, level: "read" });
      setSubject(undefined);
      await load();
    } catch (e) {
      message.error(errorText(e));
    }
  };

  return (
    <>
      <p className="manage-page-desc">
        用户要有助手的授权，还要对助手绑定的知识库有只读权限，才能使用这个助手；只能查到两者的交集。
        {assistant.is_public && " 这个助手是公开的，所有登录的人都有使用权限。"}
      </p>
      <Space.Compact style={{ width: "100%", marginBottom: 16 }}>
        <SubjectSelect value={subject} onChange={(v) => setSubject(v as string)} placeholder="查找账号或分组" />
        <Button type="primary" onClick={add} disabled={!subject}>
          授权使用
        </Button>
      </Space.Compact>
      <Table<Grant>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={grants}
        pagination={false}
        columns={[
          {
            title: "授权对象",
            render: (_, g) => (
              <span>
                <Tag bordered={false}>{g.subject_type === "group" ? "分组" : "账号"}</Tag>
                {g.subject_name ?? g.subject_id}
              </span>
            ),
          },
          {
            title: "知识库权限",
            render: (_, g) =>
              g.missing_kbs.length === 0 ? (
                <span className="muted">齐全</span>
              ) : (
                <Space size={[4, 4]} wrap>
                  {g.missing_kbs.map((k) => (
                    <Tooltip key={k.kb_id} title="没有这个知识库的只读权限">
                      <Tag className="gap-tag">缺 {k.kb_name}</Tag>
                    </Tooltip>
                  ))}
                </Space>
              ),
          },
          {
            title: "操作",
            width: 170,
            render: (_, g) => (
              <Space>
                {g.missing_kbs.length > 0 && (
                  <Button
                    size="small"
                    type="link"
                    onClick={async () => {
                      try {
                        await http.post(`/portal/admin/assistants/${assistant.id}/grants/${g.id}/fill-gaps`);
                        message.success("已补授只读权限");
                        await load();
                      } catch (e) {
                        message.error(errorText(e));
                      }
                    }}
                  >
                    补授只读权限
                  </Button>
                )}
                <Popconfirm
                  title="取消这个授权？"
                  onConfirm={async () => {
                    await http.delete(`/portal/admin/assistants/${assistant.id}/grants/${g.id}`);
                    await load();
                  }}
                >
                  <Button size="small" type="link" danger>
                    取消授权
                  </Button>
                </Popconfirm>
              </Space>
            ),
          },
        ]}
      />
    </>
  );
}

export default function Assistants() {
  const { message } = App.useApp();
  const [items, setItems] = useState<Assistant[]>([]);
  const [kbs, setKbs] = useState<Kb[]>([]);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState<Assistant | "new" | null>(null);
  const [granting, setGranting] = useState<Assistant | null>(null);
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setItems((await http.get<Assistant[]>("/portal/admin/assistants")).data);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    http.get<Kb[]>("/portal/admin/knowledge-bases").then((r) => setKbs(r.data));
  }, [load]);

  const open = (a: Assistant | "new") => {
    setEditing(a);
    form.setFieldsValue(
      a === "new"
        ? { name: "", expertise: "", prompt: "", enabled: true, is_public: false, max_searches: 4, sort_order: 0, kb_ids: [] }
        : { ...a, kb_ids: a.knowledge_bases.map((k) => k.kb_id) },
    );
  };

  const save = async () => {
    const values = await form.validateFields();
    setSaving(true);
    try {
      if (editing === "new") await http.post("/portal/admin/assistants", values);
      else if (editing) await http.patch(`/portal/admin/assistants/${editing.id}`, values);
      message.success("已保存");
      setEditing(null);
      await load();
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <h2 className="manage-page-title">助手</h2>
      <p className="manage-page-desc">
        每个助手绑定若干知识库，只依据这些资料回答。「擅长什么」决定自动模式下问题会不会交给它，写清设备范围和资料类型。
      </p>
      <Button type="primary" style={{ marginBottom: 16 }} onClick={() => open("new")}>
        新建助手
      </Button>
      <Table<Assistant>
        rowKey="id"
        loading={loading}
        dataSource={items}
        pagination={false}
        columns={[
          {
            title: "名称",
            dataIndex: "name",
            render: (name, a) => (
              <span>
                {name} {!a.enabled && <Tag>已停用</Tag>}
                {a.is_public && <Tag color="cyan">公开</Tag>}
              </span>
            ),
          },
          { title: "擅长什么", dataIndex: "expertise", ellipsis: true },
          {
            title: "知识库",
            render: (_, a) => (
              <Space size={[4, 4]} wrap>
                {a.knowledge_bases.map((k) => (
                  <Tag key={k.kb_id} bordered={false}>
                    {k.kb_name}
                  </Tag>
                ))}
              </Space>
            ),
          },
          {
            title: "操作",
            width: 200,
            render: (_, a) => (
              <Space>
                <Button type="link" size="small" onClick={() => open(a)}>
                  修改
                </Button>
                <Button type="link" size="small" onClick={() => setGranting(a)}>
                  授权
                </Button>
                <Popconfirm
                  title={`删除「${a.name}」？`}
                  description="已有的对话保留，用户不能再使用这个助手。"
                  onConfirm={async () => {
                    await http.delete(`/portal/admin/assistants/${a.id}`);
                    await load();
                  }}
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
      <Drawer
        title={editing === "new" ? "新建助手" : "修改助手"}
        width={560}
        open={editing !== null}
        onClose={() => setEditing(null)}
        extra={
          <Button type="primary" loading={saving} onClick={save}>
            保存
          </Button>
        }
        destroyOnClose
      >
        <Form form={form} layout="vertical" requiredMark="optional">
          <Form.Item name="name" label="名称" rules={[{ required: true, message: "请填写名称" }]}>
            <Input maxLength={64} placeholder="例如：调阻机与划线机诊断助手" />
          </Form.Item>
          <Form.Item
            name="expertise"
            label="擅长什么"
            rules={[{ required: true, whitespace: true, message: "请填写助手擅长什么" }]}
            extra="主智能体靠这段话决定把问题交给谁。写清覆盖哪些设备、型号和资料类型。"
          >
            <Input.TextArea rows={3} maxLength={2000} />
          </Form.Item>
          <Form.Item name="kb_ids" label="知识库" rules={[{ required: true, message: "至少绑定一个知识库" }]}>
            <Select
              mode="multiple"
              optionFilterProp="label"
              options={kbs.map((k) => ({ value: k.id, label: k.name }))}
              placeholder="选择这个助手可以查阅的知识库"
            />
          </Form.Item>
          <Form.Item name="prompt" label="补充要求" extra="附加在内置规则之后，例如回答格式、注意事项。可以不填。">
            <Input.TextArea rows={4} maxLength={8000} />
          </Form.Item>
          <Space size="large" wrap>
            <Form.Item name="max_searches" label="每次最多检索">
              <InputNumber min={1} max={10} addonAfter="次" />
            </Form.Item>
            <Form.Item name="sort_order" label="排序">
              <InputNumber min={0} max={999} />
            </Form.Item>
            <Form.Item name="enabled" label="启用" valuePropName="checked">
              <Switch />
            </Form.Item>
            <Form.Item name="is_public" label="公开给所有人" valuePropName="checked">
              <Switch />
            </Form.Item>
          </Space>
        </Form>
      </Drawer>
      <Drawer title={granting ? `授权：${granting.name}` : ""} width={720} open={granting !== null} onClose={() => setGranting(null)} destroyOnClose>
        {granting && <Grants assistant={granting} />}
      </Drawer>
    </>
  );
}
