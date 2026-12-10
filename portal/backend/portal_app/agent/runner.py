"""一次回答的执行（设计文档 25.9 节）。在后台线程里运行，过程通过 emit 交给流式接口，同时写库。

- 自动：主智能体把可用的助手当作工具，自己决定直接回答、追问，还是交给一个或多个助手。
  只交给一个助手时，助手的回答直接流式输出；交给多个时各自并行执行，完成后主智能体汇总并流式输出。
- 指定了助手：跳过主智能体，问题连同对话历史直接交给该助手。
- 助手 agent 方式自主检索（search_kb，有次数上限）；fixed 方式改写问题、检索一次、生成回答。
- 引用编号在会话内连续。停止生成时已输出的内容保留。
"""

import logging
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from portal_app.agent import kbclient, llm, prompts
from portal_app.agent.llm import Cancelled, Completion, ModelSpec
from portal_app.common.errors import AppError
from portal_app.config import get_settings
from portal_app.models import (
    MODE_FIXED,
    STATUS_DONE,
    STATUS_ERROR,
    STATUS_STOPPED,
    STEP_ANSWER,
    STEP_CLARIFY,
    STEP_DISPATCH,
    STEP_SEARCH,
    STEP_SUMMARIZE,
    Conversation,
    Message,
    MessageSource,
    MessageStep,
)

logger = logging.getLogger(__name__)

Emit = Callable[[str, dict[str, Any]], None]
HITS_PER_SEARCH = 6
CITATION = re.compile(r"\[(\d+)\]")
SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "search_kb",
        "description": "在本助手的资料库里检索，返回最相关的若干段资料，每段开头是引用编号",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索词：包含设备名称或型号和现象的短句"}
            },
            "required": ["query"],
        },
    },
}


@dataclass(frozen=True)
class AssistantInfo:
    id: str
    name: str
    expertise: str
    prompt: str
    max_searches: int
    kb_ids: list[str]


@dataclass
class Turn:
    """一次回答需要的全部输入。由接口层准备好，交给后台线程。"""

    conversation_id: str
    message_id: str
    account_id: str
    token: str
    model: ModelSpec
    assistant_mode: str
    question: str
    history: list[dict[str, Any]]
    assistants: list[AssistantInfo]
    # 指定了助手的会话：只用这一个
    fixed_assistant: AssistantInfo | None
    is_first_answer: bool
    cancel: threading.Event = field(default_factory=threading.Event)


class Runner:
    def __init__(self, turn: Turn, emit: Emit, session_factory: Callable[[], Session]):
        self.turn = turn
        self.emit = emit
        self.db = session_factory()
        self.lock = threading.Lock()
        self.started = time.perf_counter()
        self.answer = ""
        self.step_seq = 0
        self.searches = 0
        self.usage = {"llm_calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
        conversation = self.db.get(Conversation, turn.conversation_id)
        assert conversation is not None
        self.next_ref = conversation.next_ref
        # 同一会话里同一个切片只编一次号：再次检索到时沿用原来的编号
        self.refs: dict[str, int] = {
            chunk_id: ref_no
            for chunk_id, ref_no in self.db.execute(
                select(MessageSource.chunk_id, MessageSource.ref_no).where(
                    MessageSource.conversation_id == turn.conversation_id
                )
            )
        }
        self.new_sources: list[int] = []
        self.queued = False

    # ---------- 输出与记录 ----------

    def _user_delta(self, text: str) -> None:
        self.answer += text
        self.emit("delta", {"text": text})

    def _streamed(self, messages: list[dict[str, Any]], tools: list[dict] | None) -> Completion:
        """把这一轮的文字流式输出给用户。模型在调用工具前可能先说一句（如「我先查一下」），
        这一轮以调用工具结束时，撤回已经输出的这部分文字，免得混进最终回答。"""
        mark = len(self.answer)
        result = self._chat(messages, tools=tools, on_delta=self._user_delta)
        if result.tool_calls and len(self.answer) > mark:
            self.answer = self.answer[:mark]
            self.emit("retract", {"text": self.answer})
        return result

    def _on_queue(self) -> None:
        if not self.queued:
            self.queued = True
            self.emit("queue", {"text": "模型繁忙，正在排队"})

    def _step(
        self,
        step_type: str,
        text: str | None,
        *,
        assistant: AssistantInfo | None = None,
        input: dict[str, Any] | None = None,
        output: str = "",
        hits: int | None = None,
        retrieval_id: str | None = None,
        error: str | None = None,
        took_ms: int | None = None,
    ) -> None:
        """记一步过程；text 不为空时同时作为过程摘要推给界面。"""
        with self.lock:
            self.step_seq += 1
            self.db.add(
                MessageStep(
                    message_id=self.turn.message_id,
                    seq=self.step_seq,
                    step_type=step_type,
                    assistant_id=assistant.id if assistant else None,
                    assistant_name=assistant.name if assistant else None,
                    input=input or {},
                    output=output,
                    hits=hits,
                    retrieval_id=retrieval_id,
                    error=error,
                    took_ms=took_ms,
                )
            )
            self.db.commit()
        if text:
            self.emit(
                "step",
                {
                    "type": step_type,
                    "assistant": assistant.name if assistant else None,
                    "text": text,
                    "hits": hits,
                },
            )

    def _chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> Completion:
        result = llm.chat(
            self.turn.model, messages, cancel=self.turn.cancel, on_queue=self._on_queue, **kwargs
        )
        with self.lock:
            self.usage["llm_calls"] += 1
            self.usage["prompt_tokens"] += result.usage.get("prompt_tokens", 0)
            self.usage["completion_tokens"] += result.usage.get("completion_tokens", 0)
        return result

    # ---------- 检索 ----------

    def _search(self, assistant: AssistantInfo, query: str) -> str:
        """检索一次，给结果分配会话内的引用编号，返回给模型看的资料文本。"""
        started = time.perf_counter()
        with self.lock:
            self.searches += 1
        try:
            result = kbclient.search(
                self.turn.token,
                query,
                assistant.kb_ids,
                assistant_id=assistant.id,
                conversation_id=self.turn.conversation_id,
            )
        except AppError as exc:
            took = round((time.perf_counter() - started) * 1000)
            self._step(
                STEP_SEARCH,
                f"检索失败：{query}",
                assistant=assistant,
                input={"query": query},
                error=f"{exc.code}: {exc.message}",
                took_ms=took,
                retrieval_id=exc.detail.get("retrieval_id"),
            )
            if exc.code == "KB_FORBIDDEN":
                return "没有可以检索的知识库。"
            return f"检索出错（{exc.message}），本次没有结果。"
        hits = result.hits[:HITS_PER_SEARCH]
        lines = []
        numbered: list[tuple[int, Any]] = []
        fresh: list[tuple[int, Any]] = []
        with self.lock:
            for hit in hits:
                ref = self.refs.get(hit.chunk_id)
                if ref is not None:
                    numbered.append((ref, hit))
                    lines.append(f"[{ref}]（{hit.doc_name}）\n{hit.content}")
                    continue
                ref = self.next_ref
                self.next_ref += 1
                self.refs[hit.chunk_id] = ref
                self.new_sources.append(ref)
                numbered.append((ref, hit))
                fresh.append((ref, hit))
                source = MessageSource(
                    conversation_id=self.turn.conversation_id,
                    ref_no=ref,
                    message_id=self.turn.message_id,
                    assistant_id=assistant.id,
                    kb_id=hit.kb_id,
                    kb_name=hit.kb_name,
                    doc_id=hit.doc_id,
                    doc_name=hit.doc_name,
                    chunk_id=hit.chunk_id,
                    content=hit.content,
                    score=hit.score,
                )
                self.db.add(source)
                lines.append(f"[{ref}]（{hit.doc_name}）\n{hit.content}")
            conversation = self.db.get(Conversation, self.turn.conversation_id)
            assert conversation is not None
            conversation.next_ref = self.next_ref
            self.db.commit()
        if fresh:
            self.emit(
                "sources",
                {
                    "items": [
                        {
                            "ref_no": ref,
                            "doc_name": h.doc_name,
                            "kb_name": h.kb_name,
                            "content": h.content,
                            "assistant": assistant.name,
                        }
                        for ref, h in fresh
                    ]
                },
            )
        took = round((time.perf_counter() - started) * 1000)
        self._step(
            STEP_SEARCH,
            f"检索：{query}（命中 {len(hits)} 条）",
            assistant=assistant,
            input={"query": query},
            output="\n".join(f"[{ref}] {h.doc_name}" for ref, h in numbered),
            hits=len(hits),
            retrieval_id=result.retrieval_id or None,
            took_ms=took,
        )
        return "\n\n".join(lines) or "没有检索到任何资料。"

    # ---------- 助手 ----------

    def _run_assistant(self, assistant: AssistantInfo, messages: list[dict[str, Any]], stream: bool) -> str:
        on_delta = self._user_delta if stream else None
        if self.turn.assistant_mode == MODE_FIXED:
            return self._run_fixed(assistant, messages, on_delta)
        system = prompts.assistant_system(
            assistant.name, assistant.expertise, assistant.prompt, assistant.max_searches
        )
        msgs = [{"role": "system", "content": system}, *messages]
        used = 0
        for _ in range(assistant.max_searches + 2):
            allow = used < assistant.max_searches
            tools = [SEARCH_TOOL] if allow else None
            result = self._streamed(msgs, tools) if stream else self._chat(msgs, tools=tools)
            if not result.tool_calls:
                return result.content
            msgs.append(result.as_message())
            for call in result.tool_calls:
                query = str(call.args().get("query") or "").strip()
                if call.name != "search_kb" or not query:
                    content = "调用格式错误：需要 search_kb(query)，query 是检索词。"
                elif used >= assistant.max_searches:
                    content = "已达到检索次数上限，请根据已有资料回答。"
                else:
                    used += 1
                    content = self._search(assistant, query[:200])
                msgs.append({"role": "tool", "tool_call_id": call.id, "content": content})
        return "检索次数已达上限，仍未能得出结论。资料中没有找到足够的依据。"

    def _run_fixed(
        self, assistant: AssistantInfo, messages: list[dict[str, Any]], on_delta: Callable[[str], None] | None
    ) -> str:
        transcript = "\n".join(
            f"{'用户' if m['role'] == 'user' else '回答'}：{m['content']}" for m in messages
        )
        rewritten = self._chat(
            [{"role": "system", "content": prompts.REWRITE_PROMPT}, {"role": "user", "content": transcript}],
            max_tokens=100,
            temperature=0,
        ).content.strip()
        query = (rewritten or messages[-1]["content"]).strip().strip("\"'“”")[:200]
        material = self._search(assistant, query)
        system = prompts.fixed_system(assistant.name, assistant.expertise, assistant.prompt)
        last = messages[-1]
        question = {"role": "user", "content": f"{last['content']}\n\n资料：\n{material}"}
        return self._chat(
            [{"role": "system", "content": system}, *messages[:-1], question], on_delta=on_delta
        ).content

    def _assistant_job(self, assistant: AssistantInfo, task: str, stream: bool) -> str:
        started = time.perf_counter()
        self._step(STEP_DISPATCH, f"已交给：{assistant.name}", assistant=assistant, input={"task": task})
        try:
            answer = self._run_assistant(assistant, [{"role": "user", "content": task}], stream)
        except AppError as exc:
            self._step(
                STEP_ANSWER,
                None,
                assistant=assistant,
                error=f"{exc.code}: {exc.message}",
                took_ms=round((time.perf_counter() - started) * 1000),
            )
            if stream:
                raise
            return f"（{assistant.name}出错：{exc.message}）"
        self._step(
            STEP_ANSWER,
            None if stream else f"{assistant.name} 已回答",
            assistant=assistant,
            input={"task": task},
            output=answer,
            took_ms=round((time.perf_counter() - started) * 1000),
        )
        return answer

    # ---------- 主智能体 ----------

    def _run_main(self) -> None:
        turn = self.turn
        tools = [
            {
                "type": "function",
                "function": {
                    "name": f"ask_assistant_{i}",
                    "description": f"把问题交给「{a.name}」。它的范围：{a.expertise}",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "task": {
                                "type": "string",
                                "description": "完整、独立的问题，包含设备名称、型号、现象",
                            }
                        },
                        "required": ["task"],
                    },
                },
            }
            for i, a in enumerate(turn.assistants)
        ]
        system = prompts.MAIN_PROMPT
        if not tools:
            system += (
                "\n\n当前没有你可以使用的助手。设备类问题请告诉用户：暂时没有可用的助手，请联系管理员开通。"
            )
        msgs = [
            {"role": "system", "content": system},
            *turn.history,
            {"role": "user", "content": turn.question},
        ]
        for round_no in range(get_settings().AGENT_MAX_STEPS):
            started = time.perf_counter()
            result = self._streamed(msgs, tools or None)
            if not result.tool_calls:
                self._step(
                    STEP_CLARIFY if round_no == 0 else STEP_SUMMARIZE,
                    None,
                    output=result.content,
                    took_ms=round((time.perf_counter() - started) * 1000),
                )
                return
            msgs.append(result.as_message())
            jobs: list[tuple[str, AssistantInfo | None, str]] = []
            for call in result.tool_calls:
                index = call.name.removeprefix("ask_assistant_")
                task = str(call.args().get("task") or "").strip()
                target = (
                    turn.assistants[int(index)]
                    if index.isdigit() and int(index) < len(turn.assistants)
                    else None
                )
                jobs.append((call.id, target if task else None, task))
            valid = [(cid, a, task) for cid, a, task in jobs if a is not None]
            if round_no == 0 and len(valid) == 1 and len(jobs) == 1:
                # 只交给一个助手：助手的回答直接输出（设计文档 25.2 节第 10 条）
                _, assistant, task = valid[0]
                assert assistant is not None
                self._assistant_job(assistant, task, stream=True)
                return
            with ThreadPoolExecutor(max_workers=max(1, len(valid))) as pool:
                futures = {
                    cid: pool.submit(self._assistant_job, a, task, False)
                    for cid, a, task in valid
                    if a is not None
                }
                for cid, assistant, _ in jobs:
                    content = (
                        futures[cid].result()
                        if assistant is not None
                        else "调用错误：没有这个助手，或缺少 task"
                    )
                    msgs.append(
                        {"role": "tool", "tool_call_id": cid, "content": content or "（助手没有给出回答）"}
                    )
            self.emit(
                "step", {"type": STEP_SUMMARIZE, "assistant": None, "text": "正在整理回答", "hits": None}
            )
        if not self.answer:
            self._user_delta("抱歉，处理步数超过上限，没能得出结论。请把问题说得更具体一些再试。")

    def _run_fixed_assistant(self) -> None:
        assistant = self.turn.fixed_assistant
        assert assistant is not None
        started = time.perf_counter()
        messages = [*self.turn.history, {"role": "user", "content": self.turn.question}]
        answer = self._run_assistant(assistant, messages, stream=True)
        self._step(
            STEP_ANSWER,
            None,
            assistant=assistant,
            input={"question": self.turn.question},
            output=answer,
            took_ms=round((time.perf_counter() - started) * 1000),
        )

    # ---------- 收尾 ----------

    def _make_title(self) -> None:
        try:
            title = self._chat(
                [
                    {"role": "system", "content": prompts.TITLE_PROMPT},
                    {"role": "user", "content": self.turn.question},
                ],
                max_tokens=40,
                temperature=0,
            ).content
        except (AppError, Cancelled):
            return
        title = re.sub(r"\s+", " ", title).strip().strip("\"'“”《》。.").strip()[:40]
        if not title:
            return
        conversation = self.db.get(Conversation, self.turn.conversation_id)
        if conversation is None or conversation.title_edited:
            return
        conversation.title = title
        self.db.commit()
        self.emit("title", {"title": title})

    def run(self) -> None:
        status, error = STATUS_DONE, None
        try:
            if self.turn.fixed_assistant is not None:
                self._run_fixed_assistant()
            else:
                self._run_main()
            if self.turn.is_first_answer:
                self._make_title()
        except Cancelled:
            status = STATUS_STOPPED
        except AppError as exc:
            status, error = STATUS_ERROR, exc
        except Exception as exc:
            logger.exception("生成回答出错（%s）", self.turn.message_id)
            status, error = STATUS_ERROR, AppError(500, "INTERNAL_ERROR", "生成回答时出错，请稍后重试")
            del exc
        finally:
            self._finish(status, error)

    def _finish(self, status: str, error: AppError | None) -> None:
        took = round((time.perf_counter() - self.started) * 1000)
        cited = sorted({int(n) for n in CITATION.findall(self.answer)})
        try:
            self.db.rollback()
            message = self.db.get(Message, self.turn.message_id)
            if message is not None:
                message.content = [{"type": "text", "text": self.answer}]
                message.status = status
                message.took_ms = took
                message.finished_at = datetime.now(UTC)
                message.usage = {**self.usage, "searches": self.searches, "cited": len(cited)}
                if error is not None:
                    message.error_code, message.error_message = error.code, error.message
            conversation = self.db.get(Conversation, self.turn.conversation_id)
            if conversation is not None:
                conversation.last_active_at = datetime.now(UTC)
            self.db.commit()
        except Exception:
            logger.exception("保存回答失败（%s）", self.turn.message_id)
        finally:
            self.db.close()
        if error is not None:
            self.emit("error", {"code": error.code, "message": error.message, "detail": error.detail})
        self.emit(
            "done",
            {
                "status": status,
                "took_ms": took,
                "searches": self.searches,
                "cited": len(cited),
                "message_id": self.turn.message_id,
            },
        )
