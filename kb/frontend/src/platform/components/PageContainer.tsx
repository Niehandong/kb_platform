// 所有页面统一的页头和内容区（Ant Design Pro 的 PageContainer 样式）：
// 白色页头里依次是面包屑、标题与操作按钮、说明、可选的标签页；下面是灰底内容区。
import { Breadcrumb, Tabs } from "antd";
import { createContext, ReactNode, useContext } from "react";
import { Link } from "react-router-dom";

export interface Crumb {
  title: ReactNode;
  to?: string;
}

/** 外壳根据当前菜单提供默认面包屑：菜单分组 / 菜单项 */
export const MenuTrailContext = createContext<Crumb[]>([]);

interface Props {
  title: ReactNode;
  /** 标题后面的标签，例如权限、状态 */
  tags?: ReactNode;
  description?: ReactNode;
  /** 标题右侧的操作按钮 */
  extra?: ReactNode;
  /** 不传时用菜单位置作为面包屑 */
  breadcrumb?: Crumb[];
  tabs?: { items: { key: string; label: ReactNode }[]; activeKey: string; onChange: (key: string) => void };
  children?: ReactNode;
}

export default function PageContainer({ title, tags, description, extra, breadcrumb, tabs, children }: Props) {
  const trail = useContext(MenuTrailContext);
  const crumbs = breadcrumb ?? trail;
  return (
    <>
      <div className={`page-header${tabs ? " has-tabs" : ""}`}>
        {crumbs.length > 0 && (
          <Breadcrumb
            className="page-header-crumbs"
            items={crumbs.map((c) => ({ title: c.to ? <Link to={c.to}>{c.title}</Link> : c.title }))}
          />
        )}
        <div className="page-header-main">
          <div className="page-header-title">
            <h1>{title}</h1>
            {tags}
          </div>
          {extra && <div className="page-header-extra">{extra}</div>}
        </div>
        {description && <div className="page-header-desc">{description}</div>}
        {tabs && (
          <Tabs className="page-header-tabs" activeKey={tabs.activeKey} onChange={tabs.onChange} items={tabs.items} />
        )}
      </div>
      <div className="page-body">{children}</div>
    </>
  );
}
