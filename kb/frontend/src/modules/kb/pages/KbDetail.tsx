import { SearchOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Descriptions, Result, Spin, Tag } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { canEdit, canManage, errorText, http, Kb, LEVEL_TEXT } from "../../../api";
import { OperationLogTable } from "../../../platform/components/LogTables";
import PageContainer from "../../../platform/components/PageContainer";
import { RetrievalLogTable } from "../components/RetrievalLogTable";
import DocumentsTab from "./detail/DocumentsTab";
import GrantsTab from "./detail/GrantsTab";
import SettingsTab from "./detail/SettingsTab";

export default function KbDetail() {
  const { kbId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const [kb, setKb] = useState<Kb | null>(null);
  const [error, setError] = useState("");
  const timer = useRef<number>();

  const load = useCallback(async () => {
    try {
      setKb((await http.get<Kb>(`/knowledge-bases/${kbId}`)).data);
      setError("");
    } catch (e) {
      setError(errorText(e));
    }
  }, [kbId]);

  useEffect(() => {
    void load();
  }, [load]);

  // 重建索引期间定时刷新，直到完成或失败
  useEffect(() => {
    window.clearTimeout(timer.current);
    if (kb?.status === "rebuilding" && !kb.rebuild_error) {
      timer.current = window.setTimeout(() => void load(), 2000);
    }
    return () => window.clearTimeout(timer.current);
  }, [kb, load]);

  if (error) return <Result status="warning" title={error} extra={<Link to="/bases">回到知识库列表</Link>} />;
  if (!kb)
    return (
      <div className="center-spin">
        <Spin />
      </div>
    );

  const tabs = [
    { key: "docs", label: "文档", children: <DocumentsTab kb={kb} onChanged={load} /> },
    ...(canManage(kb.my_level) ? [{ key: "grants", label: "授权", children: <GrantsTab kb={kb} /> }] : []),
    ...(canEdit(kb.my_level)
      ? [{ key: "settings", label: "设置", children: <SettingsTab key={kb.id + kb.status} kb={kb} onChanged={load} /> }]
      : []),
    ...(canManage(kb.my_level)
      ? [
          { key: "operations", label: "操作日志", children: <OperationLogTable kbId={kb.id} /> },
          { key: "retrievals", label: "检索记录", children: <RetrievalLogTable kbId={kb.id} /> },
        ]
      : []),
  ];

  const active = tabs.some((t) => t.key === params.get("tab")) ? params.get("tab")! : "docs";

  return (
    <PageContainer
      breadcrumb={[{ title: "工作台" }, { title: "知识库", to: "/bases" }, { title: kb.name }]}
      title={kb.name}
      tags={
        <>
          <Tag color={kb.my_level === "manage" ? "blue" : undefined} bordered={false}>
            {LEVEL_TEXT[kb.my_level]}
          </Tag>
          {kb.is_public && (
            <Tag color="green" bordered={false}>
              公开
            </Tag>
          )}
        </>
      }
      description={
        <>
          {kb.description && <div style={{ marginBottom: 8 }}>{kb.description}</div>}
          <Descriptions
            size="small"
            column={{ xs: 1, md: 3 }}
            items={[
              { key: "docs", label: "文档", children: <span className="num">{kb.document_count} 份</span> },
              {
                key: "embed",
                label: "向量模型",
                children: `${kb.embedding_model}（${kb.embedding_dim} 维）`,
              },
              { key: "rerank", label: "重排序模型", children: kb.rerank_model ?? "不重排序" },
            ]}
          />
        </>
      }
      extra={
        <Link to={`/recall?kb=${kb.id}`}>
          <Button icon={<SearchOutlined />}>召回测试</Button>
        </Link>
      }
      tabs={{
        items: tabs.map(({ key, label }) => ({ key, label })),
        activeKey: active,
        onChange: (tab) => setParams({ tab }, { replace: true }),
      }}
    >
      {kb.status === "rebuilding" && (
        <Alert
          type={kb.rebuild_error ? "error" : "info"}
          showIcon
          style={{ marginBottom: 16 }}
          message={
            kb.rebuild_error
              ? `重建索引失败：${kb.rebuild_error}。在「设置」里可以重新发起，完成之前这个知识库不能检索。`
              : "正在重建索引，完成之前这个知识库不能检索。"
          }
        />
      )}
      {kb.model_problem && kb.status === "active" && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message={`${kb.model_problem}。暂时不能入库和做向量检索，关键字检索不受影响；可以在「设置」里更换向量模型。`}
        />
      )}
      {active === "settings" ? (
        tabs.find((t) => t.key === active)?.children
      ) : (
        <Card>{tabs.find((t) => t.key === active)?.children}</Card>
      )}
    </PageContainer>
  );
}
