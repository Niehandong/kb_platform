import { Tabs } from "antd";
import { useAuth } from "../../auth";
import { enabledModules } from "../../modules";
import { OperationLogTable } from "../components/LogTables";

export default function Logs() {
  const { modules } = useAuth();
  const moduleTabs = enabledModules(modules?.modules.map((m) => m.name)).flatMap((m) => m.logTabs ?? []);
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>日志</h1>
          <p>全平台的操作日志{moduleTabs.length ? "，以及各模块的记录（检索记录保留 30 天）" : ""}。</p>
        </div>
      </div>
      <Tabs
        destroyOnHidden
        items={[{ key: "operations", label: "操作日志", children: <OperationLogTable /> }, ...moduleTabs]}
      />
    </div>
  );
}
