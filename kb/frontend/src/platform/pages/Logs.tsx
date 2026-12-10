// 操作日志：全平台的操作日志，平台管理员可见。检索记录在知识库模块的「检索记录」页（设计文档第 19 章）。
import { Card } from "antd";
import PageContainer from "../components/PageContainer";
import { OperationLogTable } from "../components/LogTables";

export default function Logs() {
  return (
    <PageContainer title="操作日志" description="全平台的操作日志。">
      <Card>
        <OperationLogTable />
      </Card>
    </PageContainer>
  );
}
