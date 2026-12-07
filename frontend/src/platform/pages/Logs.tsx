import { Card } from "antd";
import { useState } from "react";
import { useAuth } from "../../auth";
import { enabledModules } from "../../modules";
import PageContainer from "../components/PageContainer";
import { OperationLogTable } from "../components/LogTables";

export default function Logs() {
  const { modules } = useAuth();
  const moduleTabs = enabledModules(modules?.modules.map((m) => m.name)).flatMap((m) => m.logTabs ?? []);
  const tabs = [{ key: "operations", label: "操作日志", children: <OperationLogTable /> }, ...moduleTabs];
  const [active, setActive] = useState("operations");
  return (
    <PageContainer
      title="日志"
      description={`全平台的操作日志${moduleTabs.length ? "，以及各模块的记录（检索记录保留 30 天）" : ""}。`}
      tabs={{ items: tabs.map(({ key, label }) => ({ key, label })), activeKey: active, onChange: setActive }}
    >
      <Card>{tabs.find((t) => t.key === active)?.children}</Card>
    </PageContainer>
  );
}
