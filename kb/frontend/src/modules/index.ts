// 知识库管理界面（/kb/）的模块。账号、分组、密钥、操作日志在认证管理界面（auth/frontend），
// modules/auth 下只留授权页面用到的「选择账号或分组」组件和操作日志的中文名。
import kbModule from "./kb";
import { FrontendModule } from "./types";

export function enabledModules(): FrontendModule[] {
  return [kbModule];
}
