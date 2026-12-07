// 知识库模块的前端：知识库、文档、召回测试、检索记录。
import { DatabaseOutlined, HistoryOutlined, SearchOutlined } from "@ant-design/icons";
import { FrontendModule } from "../types";
import { RetrievalLogTable } from "./components/RetrievalLogTable";
import DocDetail from "./pages/DocDetail";
import KbDetail from "./pages/KbDetail";
import KbList from "./pages/KbList";
import MyRetrievals from "./pages/MyRetrievals";
import RecallTest from "./pages/RecallTest";
import RetrievalDetail from "./pages/RetrievalDetail";

const kbModule: FrontendModule = {
  name: "kb",
  menu: [
    { key: "/kb", icon: <DatabaseOutlined />, label: "知识库" },
    { key: "/recall", icon: <SearchOutlined />, label: "召回测试" },
    { key: "/my-retrievals", icon: <HistoryOutlined />, label: "我的检索记录" },
  ],
  routes: [
    { path: "/kb", element: <KbList /> },
    { path: "/kb/:kbId", element: <KbDetail /> },
    { path: "/doc/:docId", element: <DocDetail /> },
    { path: "/recall", element: <RecallTest /> },
    { path: "/my-retrievals", element: <MyRetrievals /> },
    { path: "/retrievals/:retrievalId", element: <RetrievalDetail /> },
  ],
  menuAliases: { "/doc": "/kb", "/retrievals": "/my-retrievals" },
  logTabs: [{ key: "retrievals", label: "检索记录", children: <RetrievalLogTable /> }],
};
export default kbModule;
