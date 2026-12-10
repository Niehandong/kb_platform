// 我的检索记录：自己发起的检索（召回接口和召回测试），所有人可见。
import { Card } from "antd";
import PageContainer from "../../../platform/components/PageContainer";
import { RetrievalLogTable } from "../components/RetrievalLogTable";

export default function MyRetrievals() {
  return (
    <PageContainer
      title="我的检索记录"
      description="自己发起的检索，包括用自己名下的密钥调用召回接口和在这里做的召回测试。点开一条可以看到这次检索的完整过程。"
    >
      <Card>
        <RetrievalLogTable mine />
      </Card>
    </PageContainer>
  );
}
