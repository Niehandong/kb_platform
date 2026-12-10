// 操作日志表格（kbId 给出时只看这个知识库的），以及各模块日志表格共用的分页、时间范围。
// 操作类型和内容字段的中文名由各模块的 labels.ts 提供。
import { App, DatePicker, Select, Space, Table, Typography } from "antd";
import dayjs, { Dayjs } from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { errorText, http, Page } from "../../api";
import { ActionGroup, moduleLabels } from "../../modules/labels";

interface OperationLog {
  id: string;
  created_at: string;
  account_name: string;
  action: string;
  detail: Record<string, unknown>;
}


const ACTION_TEXT: Record<string, string> = {
  "model.provider_create": "添加模型连接",
  "model.provider_update": "修改模型连接",
  "model.provider_detect": "获取模型列表",
  "model.add": "添加模型",
  "model.remove": "移除模型",
  "model.provider_delete": "删除模型连接",
  "model.update": "修改模型设置",
  "system.recover": "恢复中断的任务",
  ...moduleLabels.actions,
};

const ACTION_GROUPS: ActionGroup[] = [
  ...moduleLabels.actionGroups,
  { value: "model", label: "模型" },
  { value: "system", label: "系统" },
];

export type Range = [Dayjs | null, Dayjs | null] | null;

export function rangeParams(range: Range) {
  return {
    start: range?.[0]?.startOf("day").toISOString(),
    end: range?.[1]?.add(1, "day").startOf("day").toISOString(),
  };
}

export function useLogs<T>(path: string, params: Record<string, unknown>) {
  const { message } = App.useApp();
  const [page, setPage] = useState(1);
  const [data, setData] = useState<Page<T>>({ total: 0, items: [] });
  const [loading, setLoading] = useState(true);
  const key = JSON.stringify(params);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData((await http.get<Page<T>>(path, { params: { ...JSON.parse(key), page, page_size: 20 } })).data);
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setLoading(false);
    }
  }, [path, key, page, message]);

  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => setPage(1), [key]);

  const pagination = {
    current: page,
    total: data.total,
    pageSize: 20,
    showSizeChanger: false,
    showTotal: (t: number) => `共 ${t} 条`,
    onChange: setPage,
  };
  return { data, loading, pagination };
}

export const time = (value: string) => <span className="num">{dayjs(value).format("MM-DD HH:mm:ss")}</span>;

export function OperationLogTable({ kbId }: { kbId?: string }) {
  const [action, setAction] = useState<string>();
  const [range, setRange] = useState<Range>(null);
  const { data, loading, pagination } = useLogs<OperationLog>("/logs/operations", {
    kb_id: kbId,
    action,
    ...rangeParams(range),
  });
  return (
    <>
      <Space style={{ marginBottom: 16 }} wrap>
        <Select
          allowClear
          placeholder="全部操作"
          style={{ width: 160 }}
          options={kbId ? ACTION_GROUPS.filter((g) => g.kbScoped) : ACTION_GROUPS}
          onChange={setAction}
        />
        <DatePicker.RangePicker onChange={(v) => setRange(v as Range)} />
      </Space>
      <Table<OperationLog>
        rowKey="id"
        size="middle"
        loading={loading}
        dataSource={data.items}
        pagination={pagination}
        columns={[
          { title: "时间", width: 150, render: (_, x) => time(x.created_at) },
          { title: "操作人", dataIndex: "account_name", width: 180 },
          { title: "操作", width: 140, render: (_, x) => ACTION_TEXT[x.action] ?? x.action },
          {
            title: "内容",
            render: (_, x) => (
              <Typography.Paragraph
                type="secondary"
                style={{ margin: 0, fontSize: 13 }}
                ellipsis={{ rows: 2, expandable: "collapsible" }}
              >
                {describe(x.detail)}
              </Typography.Paragraph>
            ),
          },
        ]}
      />
    </>
  );
}

const DETAIL_NAMES: Record<string, string> = {
  name: "名称",
  before: "修改前",
  after: "修改后",
  enabled: "启用",
  base_url: "接口地址",
  api_key: "密钥",
  is_default: "设为默认",
  model: "向量模型",
  ...moduleLabels.details,
};

function describe(detail: Record<string, unknown>): string {
  return Object.entries(detail)
    .map(([k, v]) => `${DETAIL_NAMES[k] ?? k}：${typeof v === "object" && v !== null ? JSON.stringify(v) : String(v)}`)
    .join("；");
}
