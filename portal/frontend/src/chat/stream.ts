// 读取回答的流（设计文档 25.8 节）。发送问题是 POST，用 fetch 读 text/event-stream，不能用 EventSource。
import { onAuthError, tokenStore } from "../api";

export type StreamEvent =
  | { event: "start"; data: { user_message_id: string; message_id: string; model: string } }
  | { event: "queue"; data: { text: string } }
  | { event: "step"; data: { type: string; assistant: string | null; text: string; hits: number | null } }
  | { event: "sources"; data: { items: { ref_no: number; doc_name: string; kb_name: string; content: string; assistant: string }[] } }
  | { event: "delta"; data: { text: string } }
  /** 撤回调用工具前输出的文字；text 是撤回后的完整回答 */
  | { event: "retract"; data: { text: string } }
  | { event: "title"; data: { title: string } }
  | { event: "done"; data: { status: string; took_ms: number; searches: number; cited: number; message_id: string } }
  | { event: "error"; data: { code: string; message: string } };

export class StreamError extends Error {
  constructor(
    message: string,
    public code: string,
  ) {
    super(message);
  }
}

export async function streamAnswer(
  path: string,
  body: unknown,
  onEvent: (e: StreamEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch(`/api/v1/portal${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${tokenStore.get() ?? ""}` },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok || !response.body) {
    let data: { code?: string; message?: string } = {};
    try {
      data = await response.json();
    } catch {
      /* 不是 JSON */
    }
    if (onAuthError(response.status, data.code)) return;
    throw new StreamError(data.message ?? `请求失败（HTTP ${response.status}）`, data.code ?? "HTTP_ERROR");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut: number;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      let event = "";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (event && data) onEvent({ event, data: JSON.parse(data) } as StreamEvent);
    }
  }
}
