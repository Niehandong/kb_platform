// 密钥范围的可选项，按资源类型由各模块提供。只引用各模块的 scope.ts，不引用页面，避免循环引用。
import { kbScopeOptions } from "./kb/scope";

export const scopeOptionLoaders: Record<string, () => Promise<{ id: string; name: string }[]>> = {
  kb: kbScopeOptions,
};
