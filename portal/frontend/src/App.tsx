// 门户的路由：/ 与 /c/<会话> 是聊天，/manage/ 是门户管理（只有平台管理员能进，设计文档 24.6 节）。
import { Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth";
import ChatPage from "./chat/ChatPage";
import ManageApp from "./manage/ManageApp";

export default function App() {
  const { account } = useAuth();
  return (
    <Routes>
      <Route path="/" element={<ChatPage />} />
      <Route path="/c/:conversationId" element={<ChatPage />} />
      <Route path="/manage/*" element={account?.is_admin ? <ManageApp /> : <Navigate to="/" replace />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
