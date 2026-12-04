// 前端已有的全部模块。新增模块：在 modules 下建目录、写 index.tsx，再加到这里；
// 是否显示由后端的 MODULES 配置决定（GET /modules）。
import authModule from "./auth";
import kbModule from "./kb";
import { FrontendModule } from "./types";

// 顺序就是菜单顺序：业务模块在前，认证模块（我的密钥）在后
const ALL: FrontendModule[] = [kbModule, authModule];

/** 后端已启用的模块。还没读到后端信息时只有认证模块。 */
export function enabledModules(names: string[] | undefined): FrontendModule[] {
  const enabled = new Set(names ?? ["auth"]);
  return ALL.filter((m) => enabled.has(m.name));
}
