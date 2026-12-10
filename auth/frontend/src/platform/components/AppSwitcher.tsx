// 顶栏上去往其他界面的入口（设计文档 24.6 节），按权限显示。当前界面不显示。
// 这个文件在 auth/frontend、kb/frontend、portal/frontend 各有一份，改动时一起改。
import { AppstoreOutlined } from "@ant-design/icons";
import { Button, Dropdown } from "antd";
import { APPS } from "../apps";

export default function AppSwitcher({ current, isAdmin }: { current: string; isAdmin: boolean }) {
  const items = APPS.filter((a) => a.key !== current && (isAdmin || !a.adminOnly)).map((a) => ({
    key: a.key,
    label: <a href={a.href}>{a.label}</a>,
  }));
  return (
    <Dropdown placement="bottomRight" menu={{ items }}>
      <Button type="text" icon={<AppstoreOutlined />}>
        切换
      </Button>
    </Dropdown>
  );
}
