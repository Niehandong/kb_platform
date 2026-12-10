// 认证管理界面的模块：账号、分组、我的密钥（设计文档 24.6 节）。
// 知识库的页面在 kb/frontend，门户的页面在 portal/frontend。
import authModule from "./auth";
import { FrontendModule } from "./types";

export function enabledModules(): FrontendModule[] {
  return [authModule];
}
