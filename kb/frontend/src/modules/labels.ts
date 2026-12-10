// 各模块在操作日志中用到的中文名汇总。只引用各模块的 labels.ts，不引用页面，避免循环引用。
import auth from "./auth/labels";
import kb from "./kb/labels";

export interface ActionGroup {
  value: string;
  label: string;
  /** 在知识库详情页的日志里也显示 */
  kbScoped?: boolean;
}

export interface ModuleLabels {
  actions: Record<string, string>;
  actionGroups: ActionGroup[];
  details: Record<string, string>;
}

const all: ModuleLabels[] = [kb, auth];

export const moduleLabels: ModuleLabels = {
  actions: Object.assign({}, ...all.map((m) => m.actions)),
  actionGroups: all.flatMap((m) => m.actionGroups),
  details: Object.assign({}, ...all.map((m) => m.details)),
};
