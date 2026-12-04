// 知识库模块的前端：知识库、文档、召回测试、检索记录。
import { DatabaseOutlined, SearchOutlined } from "@ant-design/icons";
import { FrontendModule } from "../types";
import { RetrievalLogTable } from "./components/RetrievalLogTable";
import DocDetail from "./pages/DocDetail";
import KbDetail from "./pages/KbDetail";
import KbList from "./pages/KbList";
import RecallTest from "./pages/RecallTest";

const kbModule: FrontendModule = {
  name: "kb",
  menu: [
    { key: "/kb", icon: <DatabaseOutlined />, label: "知识库" },
    { key: "/recall", icon: <SearchOutlined />, label: "召回测试" },
  ],
  routes: [
    { path: "/kb", element: <KbList /> },
    { path: "/kb/:kbId", element: <KbDetail /> },
    { path: "/doc/:docId", element: <DocDetail /> },
    { path: "/recall", element: <RecallTest /> },
  ],
  menuAliases: { "/doc": "/kb" },
  logTabs: [{ key: "retrievals", label: "检索记录", children: <RetrievalLogTable /> }],
};
export default kbModule;
