// 知识库模块的前端：知识库、文档、召回测试、检索记录（我的、全平台）。
import { DatabaseOutlined, FileSearchOutlined, HistoryOutlined, SearchOutlined } from "@ant-design/icons";
import { FrontendModule } from "../types";
import AllRetrievals from "./pages/AllRetrievals";
import DocDetail from "./pages/DocDetail";
import KbDetail from "./pages/KbDetail";
import KbList from "./pages/KbList";
import MyRetrievals from "./pages/MyRetrievals";
import RecallTest from "./pages/RecallTest";
import RetrievalDetail from "./pages/RetrievalDetail";
import { parseSource, sourceMenu } from "./retrievalSource";

const kbModule: FrontendModule = {
  name: "kb",
  menu: [
    { key: "/bases", icon: <DatabaseOutlined />, label: "知识库" },
    { key: "/recall", icon: <SearchOutlined />, label: "召回测试" },
    { key: "/my-retrievals", icon: <HistoryOutlined />, label: "我的检索记录" },
  ],
  routes: [
    { path: "/bases", element: <KbList /> },
    { path: "/bases/:kbId", element: <KbDetail /> },
    { path: "/doc/:docId", element: <DocDetail /> },
    { path: "/recall", element: <RecallTest /> },
    { path: "/my-retrievals", element: <MyRetrievals /> },
    { path: "/retrievals/:retrievalId", element: <RetrievalDetail /> },
  ],
  adminMenu: [{ key: "/retrievals", icon: <FileSearchOutlined />, label: "检索记录" }],
  adminRoutes: [{ path: "/retrievals", element: <AllRetrievals /> }],
  menuAliases: { "/doc": "/bases" },
  // 检索详情页按来源高亮（19.2 节）
  menuFor: (pathname, search) => (pathname.startsWith("/retrievals/") ? sourceMenu(parseSource(search)) : undefined),
};
export default kbModule;
