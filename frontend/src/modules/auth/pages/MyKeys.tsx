import { Card } from "antd";
import PageContainer from "../../../platform/components/PageContainer";
import KeyManager from "../components/KeyManager";

export default function MyKeys() {
  return (
    <PageContainer
      title="我的密钥"
      description={
        <>
          用密钥可以让程序以你的身份调用召回接口，读取知识库里的内容。不加限制的密钥能访问的知识库和你本人完全一样；
          交给某个程序用时，建议只限定它需要的知识库，并设置每分钟调用上限。调用方法见平台的召回接口说明。
        </>
      }
    >
      <Card>
        <KeyManager basePath="/me/keys" />
      </Card>
    </PageContainer>
  );
}
