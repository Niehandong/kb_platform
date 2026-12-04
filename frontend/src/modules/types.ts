// 前端模块的定义。每个模块在自己目录的 index.tsx 里导出一个，App 按后端返回的已启用模块组装菜单和页面。
import type { ReactNode } from "react";

// 用 type 而不是 interface：antd 的菜单项类型带索引签名，只有 type 能隐式满足
export type MenuEntry = {
  key: string;
  icon: ReactNode;
  label: string;
};

export interface PageRoute {
  path: string;
  element: ReactNode;
}

export interface FrontendModule {
  /** 与后端模块名一致 */
  name: string;
  /** 所有登录账号可见的菜单和页面 */
  menu?: MenuEntry[];
  routes?: PageRoute[];
  /** 仅平台管理员可见的菜单和页面 */
  adminMenu?: MenuEntry[];
  adminRoutes?: PageRoute[];
  /** 不在菜单里的页面路径前缀 -> 应高亮的菜单项，例如 /doc -> /kb */
  menuAliases?: Record<string, string>;
  /** 「日志」页里由这个模块提供的标签页 */
  logTabs?: { key: string; label: string; children: ReactNode }[];
}
