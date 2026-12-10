// 门户管理（/manage/，设计文档 24.6 节）：助手、对话模型、对话记录、反馈。只有平台管理员能进。
import {
  ApiOutlined,
  DislikeOutlined,
  DownOutlined,
  LogoutOutlined,
  MessageOutlined,
  RobotOutlined,
} from "@ant-design/icons";
import { Dropdown, Layout, Menu } from "antd";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../auth";
import AppSwitcher from "../platform/components/AppSwitcher";
import Assistants from "./pages/Assistants";
import ConversationLogs from "./pages/ConversationLogs";
import FeedbackList from "./pages/FeedbackList";
import Models from "./pages/Models";

const MENU = [
  { key: "/manage/assistants", icon: <RobotOutlined />, label: "助手" },
  { key: "/manage/models", icon: <ApiOutlined />, label: "对话模型" },
  { key: "/manage/conversations", icon: <MessageOutlined />, label: "对话记录" },
  { key: "/manage/feedback", icon: <DislikeOutlined />, label: "反馈" },
];

export default function ManageApp() {
  const { account, signOut } = useAuth();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const selected = MENU.find((m) => pathname.startsWith(m.key))?.key ?? MENU[0].key;
  return (
    <Layout className="manage">
      <Layout.Sider width={208} breakpoint="lg" collapsedWidth={0}>
        <div className="manage-logo" onClick={() => navigate("/manage/assistants")}>
          门户管理
        </div>
        <Menu theme="dark" mode="inline" selectedKeys={[selected]} items={MENU} onClick={(e) => navigate(e.key)} />
      </Layout.Sider>
      <Layout>
        <Layout.Header className="manage-header">
          <div style={{ flex: 1 }} />
          <AppSwitcher current="manage" isAdmin />
          <Dropdown
            placement="bottomRight"
            menu={{ items: [{ key: "logout", icon: <LogoutOutlined />, label: "退出登录", onClick: signOut }] }}
          >
            <span style={{ cursor: "pointer" }}>
              {account!.display_name} <DownOutlined style={{ fontSize: 10 }} />
            </span>
          </Dropdown>
        </Layout.Header>
        <Layout.Content className="manage-content">
          <Routes>
            <Route path="assistants" element={<Assistants />} />
            <Route path="models" element={<Models />} />
            <Route path="conversations" element={<ConversationLogs />} />
            <Route path="feedback" element={<FeedbackList />} />
            <Route path="*" element={<Navigate to="/manage/assistants" replace />} />
          </Routes>
        </Layout.Content>
      </Layout>
    </Layout>
  );
}
