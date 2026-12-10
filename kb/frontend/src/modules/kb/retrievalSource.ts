// 检索详情页从哪里点进来（设计文档 19.2 节）。来源放在链接的查询参数里，刷新不丢：
// ?from=all 全平台检索记录页；?from=kb&kb=<库编号> 知识库详情的「检索记录」标签；不带则视为「我的检索记录」。
export type RetrievalSource = { from: "all" } | { from: "kb"; kbId: string } | { from: "mine" };

export function retrievalLink(id: string, source?: RetrievalSource): string {
  if (source?.from === "all") return `/retrievals/${id}?from=all`;
  if (source?.from === "kb") return `/retrievals/${id}?from=kb&kb=${encodeURIComponent(source.kbId)}`;
  return `/retrievals/${id}`;
}

export function parseSource(params: URLSearchParams): RetrievalSource {
  const from = params.get("from");
  const kbId = params.get("kb");
  if (from === "all") return { from: "all" };
  if (from === "kb" && kbId) return { from: "kb", kbId };
  return { from: "mine" };
}

/** 详情页应高亮的菜单项 */
export function sourceMenu(source: RetrievalSource): string {
  return source.from === "all" ? "/retrievals" : source.from === "kb" ? "/bases" : "/my-retrievals";
}
