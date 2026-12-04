// 管理界面的外壳：左侧菜单和页面由已启用的模块组装（见 modules/index.ts），平台公共页面固定在后面。
import { ApiOutlined, AuditOutlined, DashboardOutlined, UserOutlined } from "@ant-design/icons";
import { Dropdown, Layout, Menu, MenuProps, Spin } from "antd";
import { Navigate, Outlet, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "./auth";
import { enabledModules } from "./modules";
import { MenuEntry } from "./modules/types";
import ChangePassword from "./platform/pages/ChangePassword";
import Login from "./platform/pages/Login";
import Logs from "./platform/pages/Logs";
import Models from "./platform/pages/Models";
import SystemStatus from "./platform/pages/SystemStatus";

// 平台公共部分的管理页面
const PLATFORM_ADMIN_MENU: MenuEntry[] = [
  { key: "/models", icon: <ApiOutlined />, label: "模型" },
  { key: "/logs", icon: <AuditOutlined />, label: "日志" },
  { key: "/system", icon: <DashboardOutlined />, label: "系统状态" },
];

function useModules() {
  const { modules } = useAuth();
  return enabledModules(modules?.modules.map((m) => m.name));
}

/** 登录后的首页：第一个模块的第一个菜单 */
function useHome() {
  return useModules().flatMap((m) => m.menu ?? [])[0]?.key ?? "/keys";
}

function Shell() {
  const { account, signOut } = useAuth();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const modules = useModules();
  if (!account) return <Navigate to="/login" replace />;
  if (account.must_change_password) return <Navigate to="/change-password" replace />;

  const items: MenuProps["items"] = [
    ...modules.flatMap((m) => m.menu ?? []),
    ...(account.is_admin
      ? [{ type: "divider" as const }, ...modules.flatMap((m) => m.adminMenu ?? []), ...PLATFORM_ADMIN_MENU]
      : []),
  ];
  const aliases: Record<string, string> = Object.assign({}, ...modules.map((m) => m.menuAliases ?? {}));
  const first = `/${pathname.split("/")[1]}`;
  const selected = aliases[first] ?? first;

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Layout.Sider
        width={208}
        breakpoint="lg"
        collapsedWidth={0}
        zeroWidthTriggerStyle={{ top: 8, insetInlineEnd: -44, border: "1px solid #dde3e6" }}
        style={{ borderRight: "1px solid #dde3e6" }}
      >
        <div className="app-brand">
          知识库平台
          <small>文档入库与检索</small>
        </div>
        <Menu
          mode="inline"
          selectedKeys={[selected]}
          items={items}
          onClick={(e) => navigate(e.key)}
          style={{ border: "none", padding: "8px" }}
        />
      </Layout.Sider>
      <Layout>
        <Layout.Header style={{ display: "flex", justifyContent: "flex-end", borderBottom: "1px solid #dde3e6" }}>
          <Dropdown
            menu={{
              items: [
                { key: "password", label: "修改密码", onClick: () => navigate("/change-password") },
                {
                  key: "logout",
                  label: "退出登录",
                  onClick: () => {
                    signOut();
                    navigate("/login");
                  },
                },
              ],
            }}
          >
            <a onClick={(e) => e.preventDefault()} style={{ color: "inherit" }}>
              <UserOutlined /> {account.display_name}
              {account.is_admin ? "（平台管理员）" : ""}
            </a>
          </Dropdown>
        </Layout.Header>
        <Layout.Content>
          <Outlet />
        </Layout.Content>
      </Layout>
    </Layout>
  );
}

function AdminOnly() {
  const { account } = useAuth();
  const home = useHome();
  return account?.is_admin ? <Outlet /> : <Navigate to={home} replace />;
}

export default function App() {
  const { loading, account, modules: info } = useAuth();
  const modules = useModules();
  const home = useHome();
  // 已登录但还没读到已启用的模块时先等一下，免得把模块页面的地址当成不存在而跳走
  if (loading || (account && !account.must_change_password && !info)) {
    return (
      <div style={{ display: "grid", placeItems: "center", height: "100vh" }}>
        <Spin />
      </div>
    );
  }
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/change-password" element={<ChangePassword />} />
      <Route element={<Shell />}>
        {modules.flatMap((m) => m.routes ?? []).map((r) => (
          <Route key={r.path} path={r.path} element={r.element} />
        ))}
        <Route element={<AdminOnly />}>
          {modules.flatMap((m) => m.adminRoutes ?? []).map((r) => (
            <Route key={r.path} path={r.path} element={r.element} />
          ))}
          <Route path="/models" element={<Models />} />
          <Route path="/logs" element={<Logs />} />
          <Route path="/system" element={<SystemStatus />} />
        </Route>
      </Route>
      <Route path="*" element={<Navigate to={home} replace />} />
    </Routes>
  );
}
