import { ReloadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, Descriptions, Progress, Row, Space, Spin, Statistic, Table, Tag } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { errorText, http } from "../../api";
import PageContainer from "../components/PageContainer";

interface Component {
  ok: boolean;
  info?: string;
  error?: string;
  took_ms: number;
}

interface Status {
  checked_at: string;
  warnings: string[];
  components: Record<string, Component>;
  disk: { path: string; total_gb: number; free_gb: number; used_ratio: number } | null;
  queue: { queued: number; running: number; scheduled: number; failed: number } | null;
  workers: { name: string; state: string; seconds_since_heartbeat: number | null; current_job: string | null }[];
  /** 各模块登记的运行计数，如处理中的文档数 */
  work: { module: string; title: string; items: { label: string; value: number }[] }[];
  /** 任务名的中文名，由各模块登记 */
  job_names: Record<string, string>;
}

const COMPONENT_NAMES: Record<string, string> = {
  postgres: "数据库 PostgreSQL",
  redis: "队列与缓存 Redis",
  minio: "文件存储 MinIO",
  milvus: "向量库 Milvus",
  auth: "认证服务",
};

const PLATFORM_JOB_NAMES: Record<string, string> = { daily: "每日维护" };

/** 平台管理员查看各组件、任务进程与磁盘的状态。每 30 秒自动刷新。 */
export default function SystemStatus() {
  const { message } = App.useApp();
  const [status, setStatus] = useState<Status | null>(null);
  const [loading, setLoading] = useState(false);
  const [recovering, setRecovering] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setStatus((await http.get<Status>("/system/status")).data);
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 30000);
    return () => clearInterval(timer);
  }, [load]);

  const recover = async () => {
    setRecovering(true);
    try {
      const { data } = await http.post<{ recovered: Record<string, string[]> }>("/system/recover");
      const names = { ...PLATFORM_JOB_NAMES, ...status?.job_names };
      const parts = Object.entries(data.recovered).map(([k, ids]) => `${names[k] ?? k} ${ids.length} 个`);
      message.success(parts.length ? `已重新入队：${parts.join("，")}` : "没有发现中断的任务");
      await load();
    } catch (e) {
      message.error(errorText(e));
    } finally {
      setRecovering(false);
    }
  };

  return (
    <PageContainer
      title="系统状态"
      description="各组件、任务进程和数据盘的状态，每 30 秒刷新。平台每 5 分钟会自动检查一次中断的任务（任务进程重启或 Redis 数据丢失后停在「处理中」的文档和知识库）并重新排队。"
      extra={
        <Space>
          <Button onClick={recover} loading={recovering}>
            立即恢复中断的任务
          </Button>
          <Button icon={<ReloadOutlined />} onClick={load} loading={loading}>
            刷新
          </Button>
        </Space>
      }
    >
      {status === null ? (
        <div className="center-spin">
          <Spin />
        </div>
      ) : (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          {status.warnings.length === 0 ? (
            <Alert
              type="success"
              showIcon
              message={`一切正常（${dayjs(status.checked_at).format("HH:mm:ss")} 检查）`}
            />
          ) : (
            <Alert
              type="error"
              showIcon
              message={`有 ${status.warnings.length} 项需要处理`}
              description={
                <ul style={{ margin: 0, paddingLeft: 18 }}>
                  {status.warnings.map((w) => (
                    <li key={w}>{w}</li>
                  ))}
                </ul>
              }
            />
          )}

          <Row gutter={[16, 16]}>
            <Col xs={12} lg={6}>
              <Card>
                <Statistic
                  title="组件正常"
                  value={Object.values(status.components).filter((c) => c.ok).length}
                  suffix={`/ ${Object.keys(status.components).length}`}
                  valueStyle={{
                    color: Object.values(status.components).every((c) => c.ok) ? "#52c41a" : "#ff4d4f",
                  }}
                />
              </Card>
            </Col>
            <Col xs={12} lg={6}>
              <Card>
                <Statistic
                  title="数据盘已用"
                  value={status.disk ? Math.round(status.disk.used_ratio * 100) : "—"}
                  suffix={status.disk ? "%" : undefined}
                  valueStyle={status.disk && status.disk.used_ratio > 0.9 ? { color: "#ff4d4f" } : undefined}
                />
              </Card>
            </Col>
            <Col xs={12} lg={6}>
              <Card>
                <Statistic title="排队中的任务" value={status.queue?.queued ?? "—"} />
              </Card>
            </Col>
            <Col xs={12} lg={6}>
              <Card>
                <Statistic title="任务进程" value={status.workers.length} suffix="个" />
              </Card>
            </Col>
          </Row>

          <Card title="组件">
            <Table
              rowKey="name"
              size="small"
              pagination={false}
              dataSource={Object.entries(status.components).map(([name, c]) => ({ name, ...c }))}
              columns={[
                { title: "组件", dataIndex: "name", render: (n: string) => COMPONENT_NAMES[n] ?? n },
                {
                  title: "状态",
                  width: 90,
                  render: (_, c: Component) => (c.ok ? <Tag color="green">正常</Tag> : <Tag color="red">不可用</Tag>),
                },
                { title: "信息", render: (_, c: Component) => c.info ?? c.error },
                { title: "耗时", dataIndex: "took_ms", width: 90, render: (v: number) => `${v} ms` },
              ]}
            />
          </Card>

          <Card title="数据盘">
            {status.disk ? (
              <Space direction="vertical" style={{ width: "100%" }}>
                <Progress
                  percent={Math.round(status.disk.used_ratio * 100)}
                  status={status.disk.used_ratio > 0.9 ? "exception" : "normal"}
                />
                <span className="muted">
                  剩余 {status.disk.free_gb} GB / 共 {status.disk.total_gb} GB（{status.disk.path} 所在的磁盘）
                </span>
              </Space>
            ) : (
              "读取失败"
            )}
          </Card>

          <Card title="后台任务">
            {status.queue && (
              <Descriptions size="small" column={4} style={{ marginBottom: 12 }}>
                <Descriptions.Item label="排队中">{status.queue.queued}</Descriptions.Item>
                <Descriptions.Item label="执行中">{status.queue.running}</Descriptions.Item>
                <Descriptions.Item label="定时">{status.queue.scheduled}</Descriptions.Item>
                <Descriptions.Item label="失败（保留 1 天）">{status.queue.failed}</Descriptions.Item>
              </Descriptions>
            )}
            {status.work.map((w) => (
              <Descriptions key={w.module} size="small" column={4} title={w.title} style={{ marginBottom: 12 }}>
                {w.items.map((i) => (
                  <Descriptions.Item key={i.label} label={i.label}>
                    {i.value}
                  </Descriptions.Item>
                ))}
              </Descriptions>
            ))}
            <Table
              rowKey="name"
              size="small"
              pagination={false}
              locale={{ emptyText: "没有在运行的任务进程" }}
              dataSource={status.workers}
              columns={[
                { title: "任务进程", dataIndex: "name" },
                {
                  title: "状态",
                  dataIndex: "state",
                  width: 100,
                  render: (s: string) => (s === "busy" ? "执行中" : s === "idle" ? "空闲" : s),
                },
                {
                  title: "正在执行",
                  dataIndex: "current_job",
                  render: (j: string | null) => (j ? ({ ...PLATFORM_JOB_NAMES, ...status.job_names }[j] ?? j) : "—"),
                },
                {
                  title: "上次心跳",
                  dataIndex: "seconds_since_heartbeat",
                  width: 120,
                  render: (s: number | null) => (s === null ? "—" : `${s} 秒前`),
                },
              ]}
            />
          </Card>
        </Space>
      )}
    </PageContainer>
  );
}
