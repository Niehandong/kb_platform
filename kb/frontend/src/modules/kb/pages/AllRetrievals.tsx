// 全平台检索记录（设计文档第 19 章）：平台管理员查看所有人的检索，可按知识库、调用者筛选。
import { Card } from "antd";
import PageContainer from "../../../platform/components/PageContainer";
import { RetrievalLogTable } from "../components/RetrievalLogTable";

export default function AllRetrievals() {
  return (
    <PageContainer
      title="检索记录"
      description="全平台的检索，包括调用召回接口和召回测试。点开一条可以看到这次检索的完整过程。"
    >
      <Card>
        <RetrievalLogTable all />
      </Card>
    </PageContainer>
  );
}
