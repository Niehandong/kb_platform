// 认证模块的前端：账号、分组、我的密钥。总是启用。
import { KeyOutlined, TeamOutlined, UserOutlined } from "@ant-design/icons";
import { FrontendModule } from "../types";
import Accounts from "./pages/Accounts";
import Groups from "./pages/Groups";
import MyKeys from "./pages/MyKeys";

const authModule: FrontendModule = {
  name: "auth",
  menu: [{ key: "/keys", icon: <KeyOutlined />, label: "我的密钥" }],
  routes: [{ path: "/keys", element: <MyKeys /> }],
  adminMenu: [
    { key: "/accounts", icon: <UserOutlined />, label: "账号" },
    { key: "/groups", icon: <TeamOutlined />, label: "分组" },
  ],
  adminRoutes: [
    { path: "/accounts", element: <Accounts /> },
    { path: "/groups", element: <Groups /> },
  ],
};
export default authModule;
