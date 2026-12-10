// 管理界面的外壳（Ant Design Pro 风格）：深色侧边菜单 + 顶栏 + 内容区。
// 菜单和页面由已启用的模块组装（见 modules/index.ts），平台公共页面固定在后面。
import {
  ApiOutlined,
  AuditOutlined,
  DashboardOutlined,
  DownOutlined,
  LockOutlined,
  LogoutOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  ReadOutlined,
  SettingOutlined,
  UserOutlined,
} from "@ant-design/icons";
import { Avatar, Button, Dropdown, Layout, Menu, MenuProps, Spin, Tag } from "antd";
import { useMemo, useState } from "react";
import { Navigate, Outlet, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "./auth";
import { enabledModules } from "./modules";
import { MenuEntry } from "./modules/types";
import { Crumb, MenuTrailContext } from "./platform/components/PageContainer";
import ChangePassword from "./platform/pages/ChangePassword";
import Login from "./platform/pages/Login";
import Logs from "./platform/pages/Logs";
import Models from "./platform/pages/Models";
import SystemStatus from "./platform/pages/SystemStatus";

// 平台公共部分的管理页面
const PLATFORM_ADMIN_MENU: MenuEntry[] = [
  { key: "/models", icon: <ApiOutlined />, label: "模型连接" },
  { key: "/logs", icon: <AuditOutlined />, label: "操作日志" },
  { key: "/system", icon: <DashboardOutlined />, label: "系统状态" },
];

const ADMIN_GROUP = "admin";
const COLLAPSED_KEY = "kb.sider.collapsed";

function useModules() {
  const { modules } = useAuth();
  return enabledModules(modules?.modules.map((m) => m.name));
}

/** 登录后的首页：第一个模块的第一个菜单 */
function homeOf(modules: ReturnType<typeof enabledModules>) {
  return modules.flatMap((m) => m.menu ?? [])[0]?.key ?? "/keys";
}

function useHome() {
  return homeOf(useModules());
}

function Shell() {
  const { account, signOut } = useAuth();
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const modules = useModules();
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(COLLAPSED_KEY) === "1");
  const [openKeys, setOpenKeys] = useState<string[]>([ADMIN_GROUP]);

  const userMenu = useMemo(() => modules.flatMap((m) => m.menu ?? []), [modules]);
  const adminMenu = useMemo(
    () => (account?.is_admin ? [...modules.flatMap((m) => m.adminMenu ?? []), ...PLATFORM_ADMIN_MENU] : []),
    [modules, account?.is_admin],
  );

  if (!account) return <Navigate to="/login" replace />;
  if (account.must_change_password) return <Navigate to="/change-password" replace />;

  const items: MenuProps["items"] = [
    ...userMenu,
    ...(adminMenu.length
      ? [{ key: ADMIN_GROUP, icon: <SettingOutlined />, label: "系统管理", children: adminMenu }]
      : []),
  ];
  const aliases: Record<string, string> = Object.assign({}, ...modules.map((m) => m.menuAliases ?? {}));
  // 菜单高亮：路径正好是某个菜单项就是它；否则先问模块（可按查询参数区分），再按路径第一段找别名
  const first = `/${pathname.split("/")[1]}`;
  const exact = [...userMenu, ...adminMenu].some((m) => m.key === pathname);
  const params = new URLSearchParams(search);
  const selected =
    (exact ? pathname : undefined) ??
    modules.map((m) => m.menuFor?.(pathname, params)).find(Boolean) ??
    aliases[first] ??
    first;

  const adminItem = adminMenu.find((m) => m.key === selected);
  const userItem = userMenu.find((m) => m.key === selected);
  const trail: Crumb[] = adminItem
    ? [{ title: "系统管理" }, { title: adminItem.label, to: adminItem.key }]
    : userItem
      ? [{ title: "工作台" }, { title: userItem.label, to: userItem.key }]
      : [];

  const toggle = () => {
    localStorage.setItem(COLLAPSED_KEY, collapsed ? "0" : "1");
    setCollapsed(!collapsed);
  };

  return (
    <Layout className="shell">
      <Layout.Sider
        className="shell-sider"
        width={220}
        collapsedWidth={64}
        collapsed={collapsed}
        trigger={null}
        theme="dark"
        breakpoint="lg"
        onBreakpoint={(narrow) => setCollapsed(narrow || localStorage.getItem(COLLAPSED_KEY) === "1")}
      >
        <div className="shell-logo" onClick={() => navigate(homeOf(modules))}>
          <span className="shell-logo-mark">
            <ReadOutlined />
          </span>
          {!collapsed && <span className="shell-logo-text">知识库平台</span>}
        </div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={[selected]}
          openKeys={collapsed ? undefined : openKeys}
          onOpenChange={setOpenKeys}
          items={items}
          onClick={(e) => navigate(e.key)}
        />
      </Layout.Sider>
      <Layout className="shell-main" style={{ marginInlineStart: collapsed ? 64 : 220 }}>
        <Layout.Header className="shell-header">
          <Button
            type="text"
            className="shell-trigger"
            aria-label={collapsed ? "展开菜单" : "收起菜单"}
            icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={toggle}
          />
          <div style={{ flex: 1 }} />
          <Dropdown
            placement="bottomRight"
            menu={{
              items: [
                {
                  key: "password",
                  icon: <LockOutlined />,
                  label: "修改密码",
                  onClick: () => navigate("/change-password"),
                },
                { type: "divider" },
                {
                  key: "logout",
                  icon: <LogoutOutlined />,
                  label: "退出登录",
                  onClick: () => {
                    signOut();
                    navigate("/login");
                  },
                },
              ],
            }}
          >
            <span className="shell-user">
              <Avatar size="small" icon={<UserOutlined />} style={{ background: "#1677ff" }} />
              <span>{account.display_name}</span>
              {account.is_admin && (
                <Tag color="blue" bordered={false}>
                  平台管理员
                </Tag>
              )}
              <DownOutlined style={{ fontSize: 10 }} />
            </span>
          </Dropdown>
        </Layout.Header>
        <Layout.Content className="shell-content">
          <MenuTrailContext.Provider value={trail}>
            <Outlet />
          </MenuTrailContext.Provider>
        </Layout.Content>
        <Layout.Footer className="shell-footer">知识库平台 · 文档入库与检索</Layout.Footer>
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
        {modules
          .flatMap((m) => m.routes ?? [])
          .map((r) => (
            <Route key={r.path} path={r.path} element={r.element} />
          ))}
        <Route element={<AdminOnly />}>
          {modules
            .flatMap((m) => m.adminRoutes ?? [])
            .map((r) => (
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
