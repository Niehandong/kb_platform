"""聊天界面的接口（设计文档 25.7 节）：选项、会话、消息、发送问题（流式）、重新生成、停止、反馈。"""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from portal_app.agent.runner import AssistantInfo, Turn
from portal_app.authclient import Account, CurrentAccount
from portal_app.chat import access, catalog, runs
from portal_app.common.db import get_db, mark_deleted
from portal_app.common.errors import AppError
from portal_app.config import get_settings
from portal_app.models import (
    MODE_FIXED,
    RATING_DOWN,
    RATING_UP,
    ROLE_ASSISTANT,
    ROLE_USER,
    STATUS_DONE,
    STATUS_GENERATING,
    STATUS_STOPPED,
    Assistant,
    ChatModel,
    Conversation,
    Message,
    MessageFeedback,
    MessageSource,
    MessageStep,
)

router = APIRouter(prefix="/portal", tags=["门户"])
Db = Annotated[Session, Depends(get_db)]

NOTICE = "对话内容会被记录，管理员可能查看以改进回答质量"
FEEDBACK_REASONS = ["答非所问", "内容不对", "没有找到资料", "引用不对", "回答不完整", "其他"]


# ---------- 选项 ----------


class ModelOption(BaseModel):
    id: str
    display_name: str
    is_local: bool
    is_default: bool


class AssistantOption(BaseModel):
    id: str
    name: str
    expertise: str
    available: bool
    reason: str | None = Field(description="不可用的原因")


class OptionsOut(BaseModel):
    models: list[ModelOption]
    default_model_id: str | None
    assistants: list[AssistantOption]
    notice: str
    feedback_reasons: list[str]


@router.get("/options", response_model=OptionsOut, summary="聊天界面的选项：可见的模型、我可用的助手")
def options(account: CurrentAccount, db: Db) -> OptionsOut:
    models = catalog.visible_models(db)
    default = catalog.default_model(db)
    return OptionsOut(
        models=[
            ModelOption(
                id=m.id,
                display_name=m.display_name,
                is_local=m.is_local,
                is_default=m.id == (default and default.id),
            )
            for m in models
        ],
        default_model_id=default.id if default else None,
        assistants=[
            AssistantOption(
                id=u.assistant.id,
                name=u.assistant.name,
                expertise=u.assistant.expertise,
                available=u.available,
                reason=None if u.available else access.NO_KB_REASON,
            )
            for u in access.assistants_for(db, account.id)
        ],
        notice=NOTICE,
        feedback_reasons=FEEDBACK_REASONS,
    )


# ---------- 会话 ----------


class ConversationOut(BaseModel):
    id: str
    title: str
    assistant_id: str | None
    assistant_name: str | None
    model_id: str | None
    last_active_at: datetime
    created_at: datetime


def _conversation_out(db: Session, c: Conversation) -> ConversationOut:
    assistant = (
        db.get(Assistant, c.assistant_id, execution_options={"include_deleted": True})
        if c.assistant_id
        else None
    )
    return ConversationOut(
        id=c.id,
        title=c.title,
        assistant_id=c.assistant_id,
        assistant_name=assistant.name if assistant else None,
        model_id=c.model_id,
        last_active_at=c.last_active_at,
        created_at=c.created_at,
    )


def own_conversation(db: Session, account: Account, conversation_id: str) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    # 会话只有本人能看；别人的会话按不存在处理
    if conversation is None or conversation.account_id != account.id:
        raise AppError(404, "NOT_FOUND", "会话不存在")
    return conversation


@router.get("/conversations", response_model=list[ConversationOut], summary="我的会话，最近活动的在前")
def list_conversations(account: CurrentAccount, db: Db) -> list[ConversationOut]:
    rows = db.scalars(
        select(Conversation)
        .where(Conversation.account_id == account.id)
        .order_by(Conversation.last_active_at.desc())
        .limit(500)
    ).all()
    return [_conversation_out(db, c) for c in rows]


class ConversationIn(BaseModel):
    assistant_id: str | None = Field(default=None, description="指定的助手；不传表示自动（主智能体分派）")


def _check_assistant(db: Session, account: Account, assistant_id: str) -> access.UsableAssistant:
    found = next((u for u in access.assistants_for(db, account.id) if u.assistant.id == assistant_id), None)
    if found is None:
        raise AppError(404, "ASSISTANT_NOT_FOUND", "助手不存在或没有权限")
    if not found.available:
        raise AppError(403, "ASSISTANT_UNAVAILABLE", access.NO_KB_REASON)
    return found


@router.post("/conversations", response_model=ConversationOut, summary="新建会话")
def create_conversation(body: ConversationIn, account: CurrentAccount, db: Db) -> ConversationOut:
    if body.assistant_id:
        _check_assistant(db, account, body.assistant_id)
    conversation = Conversation(account_id=account.id, assistant_id=body.assistant_id)
    db.add(conversation)
    db.commit()
    return _conversation_out(db, conversation)


class ConversationUpdateIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


@router.patch("/conversations/{conversation_id}", response_model=ConversationOut, summary="会话改名")
def rename_conversation(
    conversation_id: str, body: ConversationUpdateIn, account: CurrentAccount, db: Db
) -> ConversationOut:
    conversation = own_conversation(db, account, conversation_id)
    conversation.title = body.title.strip() or conversation.title
    conversation.title_edited = True
    db.commit()
    return _conversation_out(db, conversation)


@router.delete("/conversations/{conversation_id}", summary="删除会话（逻辑删除，管理员仍可查看）")
def delete_conversation(conversation_id: str, account: CurrentAccount, db: Db) -> dict:
    conversation = own_conversation(db, account, conversation_id)
    run = runs.running_in(conversation.id)
    if run is not None:
        run.stop()
    mark_deleted(conversation)
    db.commit()
    return {"ok": True}


# ---------- 消息 ----------


class StepOut(BaseModel):
    type: str
    assistant: str | None
    text: str
    hits: int | None
    took_ms: int | None


class SourceOut(BaseModel):
    ref_no: int
    kb_name: str
    doc_name: str
    content: str
    score: float
    assistant: str | None


class MessageOut(BaseModel):
    id: str
    seq: int
    role: str
    text: str
    status: str
    error_code: str | None
    error_message: str | None
    model_name: str | None
    took_ms: int | None
    usage: dict[str, Any]
    steps: list[StepOut]
    feedback: dict[str, Any] | None
    created_at: datetime


class MessagesOut(BaseModel):
    conversation: ConversationOut
    messages: list[MessageOut]
    sources: list[SourceOut] = Field(description="会话内全部引用资料，按编号")


def text_of(message: Message) -> str:
    return "".join(part.get("text", "") for part in message.content or [] if part.get("type") == "text")


def step_text(step: MessageStep) -> str:
    """过程摘要的一句话：交给了谁、检索了什么、命中几条。"""
    name = step.assistant_name or ""
    if step.step_type == "dispatch":
        return f"已交给：{name}"
    if step.step_type == "search":
        query = step.input.get("query", "")
        if step.error:
            return f"检索失败：{query}"
        return f"检索：{query}（命中 {step.hits or 0} 条）"
    if step.step_type == "answer":
        return f"{name} 已回答" if not step.error else f"{name} 出错"
    if step.step_type == "summarize":
        return "整理回答"
    return "直接回答"


def assistant_names(db: Session, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows = db.execute(
        select(Assistant.id, Assistant.name)
        .where(Assistant.id.in_(ids))
        .execution_options(include_deleted=True)
    ).all()
    return dict(rows)  # type: ignore[arg-type]


def conversation_messages(db: Session, conversation: Conversation, viewer_id: str | None) -> MessagesOut:
    """会话的有效消息，含过程摘要和引用。viewer_id 给出时带上他的反馈。"""
    messages = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id, Message.is_active.is_(True))
        .order_by(Message.seq)
    ).all()
    ids = [m.id for m in messages]
    steps: dict[str, list[StepOut]] = {}
    for step in db.scalars(
        select(MessageStep).where(MessageStep.message_id.in_(ids)).order_by(MessageStep.seq)
    ):
        if step.step_type in ("clarify", "summarize"):
            continue
        steps.setdefault(step.message_id, []).append(
            StepOut(
                type=step.step_type,
                assistant=step.assistant_name,
                text=step_text(step),
                hits=step.hits,
                took_ms=step.took_ms,
            )
        )
    feedback = {}
    if viewer_id:
        for f in db.scalars(
            select(MessageFeedback).where(
                MessageFeedback.message_id.in_(ids), MessageFeedback.account_id == viewer_id
            )
        ):
            feedback[f.message_id] = {"rating": f.rating, "reasons": f.reasons, "comment": f.comment}
    sources = db.scalars(
        select(MessageSource)
        .where(MessageSource.conversation_id == conversation.id)
        .order_by(MessageSource.ref_no)
    ).all()
    names = assistant_names(db, {s.assistant_id for s in sources if s.assistant_id})
    return MessagesOut(
        conversation=_conversation_out(db, conversation),
        messages=[
            MessageOut(
                id=m.id,
                seq=m.seq,
                role=m.role,
                text=text_of(m),
                status=m.status,
                error_code=m.error_code,
                error_message=m.error_message,
                model_name=m.model_name,
                took_ms=m.took_ms,
                usage=m.usage or {},
                steps=steps.get(m.id, []),
                feedback=feedback.get(m.id),
                created_at=m.created_at,
            )
            for m in messages
        ],
        sources=[
            SourceOut(
                ref_no=s.ref_no,
                kb_name=s.kb_name,
                doc_name=s.doc_name,
                content=s.content,
                score=s.score,
                assistant=names.get(s.assistant_id or ""),
            )
            for s in sources
        ],
    )


@router.get("/conversations/{conversation_id}/messages", response_model=MessagesOut, summary="会话的消息")
def get_messages(conversation_id: str, account: CurrentAccount, db: Db) -> MessagesOut:
    return conversation_messages(db, own_conversation(db, account, conversation_id), account.id)


class AskIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000, description="问题")
    model_id: str | None = Field(default=None, description="这一轮用的模型；不传用默认模型")

    @field_validator("text")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("问题不能为空")
        return value


class RegenerateIn(BaseModel):
    model_id: str | None = None


def _history(db: Session, conversation: Conversation, before_seq: int) -> list[dict[str, Any]]:
    """之前的对话，只带文字；过长时只带最近的若干轮（按字数上限截断）。"""
    rows = db.scalars(
        select(Message)
        .where(
            Message.conversation_id == conversation.id,
            Message.is_active.is_(True),
            Message.seq < before_seq,
            Message.status.in_([STATUS_DONE, STATUS_STOPPED]),
        )
        .order_by(Message.seq)
    ).all()
    items = [{"role": m.role, "content": text_of(m)} for m in rows if text_of(m).strip()]
    budget = get_settings().AGENT_HISTORY_MAX_CHARS
    kept: list[dict[str, Any]] = []
    for item in reversed(items):
        budget -= len(item["content"])
        if budget < 0:
            break
        kept.append(item)
    kept.reverse()
    # 历史要从用户的问题开始
    while kept and kept[0]["role"] != ROLE_USER:
        kept.pop(0)
    return kept


def _info(u: access.UsableAssistant) -> AssistantInfo:
    a = u.assistant
    return AssistantInfo(
        id=a.id,
        name=a.name,
        expertise=a.expertise,
        prompt=a.prompt,
        max_searches=a.max_searches,
        kb_ids=u.kb_ids,
    )


def _start_answer(
    db: Session,
    account: Account,
    conversation: Conversation,
    question: str,
    model_id: str | None,
    user_message_id: str,
) -> StreamingResponse:
    if runs.running_in(conversation.id) is not None:
        raise AppError(409, "ANSWER_IN_PROGRESS", "上一条回答还在生成，请等它结束或先停止")
    model = catalog.choose(db, model_id)
    spec = catalog.spec_for(db, model)
    mode = MODE_FIXED if model.supports_tools is False else model.assistant_mode
    fixed = None
    assistants: list[AssistantInfo] = []
    if conversation.assistant_id:
        fixed = _info(_check_assistant(db, account, conversation.assistant_id))
    else:
        if model.supports_tools is False:
            raise AppError(400, "MODEL_NO_TOOLS", "这个模型不支持自动分派，请指定一个助手，或换一个模型")
        assistants = [_info(u) for u in access.usable(db, account.id)]

    seq = (
        db.scalar(select(func.max(Message.seq)).where(Message.conversation_id == conversation.id)) or 0
    ) + 1
    is_first = not db.scalar(
        select(func.count())
        .select_from(Message)
        .where(Message.conversation_id == conversation.id, Message.role == ROLE_ASSISTANT)
    )
    answer = Message(
        conversation_id=conversation.id,
        seq=seq,
        role=ROLE_ASSISTANT,
        content=[],
        status=STATUS_GENERATING,
        model_id=model.id,
        model_name=model.display_name,
        assistant_id=conversation.assistant_id,
        usage={},
    )
    db.add(answer)
    conversation.model_id = model.id
    conversation.last_active_at = func.now()
    db.commit()
    turn = Turn(
        conversation_id=conversation.id,
        message_id=answer.id,
        account_id=account.id,
        token=account.token,
        model=spec,
        assistant_mode=mode,
        question=question,
        history=_history(db, conversation, seq - 1),
        assistants=assistants,
        fixed_assistant=fixed,
        is_first_answer=is_first and not conversation.title_edited,
    )
    run = runs.start(turn)
    first = {"user_message_id": user_message_id, "message_id": answer.id, "model": model.display_name}
    return StreamingResponse(
        runs.stream(run, first),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    summary="发送问题，流式返回回答（text/event-stream，事件见设计文档 25.8 节）",
    response_class=StreamingResponse,
)
def ask(conversation_id: str, body: AskIn, account: CurrentAccount, db: Db) -> StreamingResponse:
    conversation = own_conversation(db, account, conversation_id)
    if runs.running_in(conversation.id) is not None:
        raise AppError(409, "ANSWER_IN_PROGRESS", "上一条回答还在生成，请等它结束或先停止")
    seq = (
        db.scalar(select(func.max(Message.seq)).where(Message.conversation_id == conversation.id)) or 0
    ) + 1
    question = Message(
        conversation_id=conversation.id,
        seq=seq,
        role=ROLE_USER,
        content=[{"type": "text", "text": body.text}],
    )
    db.add(question)
    db.flush()
    return _start_answer(db, account, conversation, body.text, body.model_id, question.id)


@router.post(
    "/conversations/{conversation_id}/regenerate",
    summary="重新生成最后一条回答，流式返回；旧回答置为无效但保留",
    response_class=StreamingResponse,
)
def regenerate(
    conversation_id: str, body: RegenerateIn, account: CurrentAccount, db: Db
) -> StreamingResponse:
    conversation = own_conversation(db, account, conversation_id)
    if runs.running_in(conversation.id) is not None:
        raise AppError(409, "ANSWER_IN_PROGRESS", "上一条回答还在生成，请等它结束或先停止")
    last = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id, Message.is_active.is_(True))
        .order_by(Message.seq.desc())
        .limit(2)
    ).all()
    if not last:
        raise AppError(400, "NOTHING_TO_REGENERATE", "还没有可以重新生成的回答")
    if last[0].role == ROLE_ASSISTANT:
        old, question = last[0], (last[1] if len(last) > 1 else None)
        old.is_active = False
    else:
        old, question = None, last[0]
    if question is None or question.role != ROLE_USER:
        raise AppError(400, "NOTHING_TO_REGENERATE", "还没有可以重新生成的回答")
    db.flush()
    del old
    return _start_answer(db, account, conversation, text_of(question), body.model_id, question.id)


def _own_message(db: Session, account: Account, message_id: str) -> Message:
    message = db.get(Message, message_id)
    if message is None:
        raise AppError(404, "NOT_FOUND", "消息不存在")
    own_conversation(db, account, message.conversation_id)
    return message


@router.post("/messages/{message_id}/stop", summary="停止生成；已输出的内容保留")
def stop(message_id: str, account: CurrentAccount, db: Db) -> dict:
    message = _own_message(db, account, message_id)
    run = runs.get(message.id)
    if run is not None:
        run.stop()
        return {"ok": True, "stopping": True}
    if message.status == STATUS_GENERATING:
        # 已经没有在执行（例如服务重启过），直接记为停止
        db.execute(update(Message).where(Message.id == message.id).values(status=STATUS_STOPPED))
        db.commit()
    return {"ok": True, "stopping": False}


class FeedbackIn(BaseModel):
    rating: Literal["up", "down"]
    reasons: list[str] = Field(default_factory=list, max_length=10)
    comment: str = Field(default="", max_length=2000)


@router.put("/messages/{message_id}/feedback", summary="点赞或点踩（点踩可选原因并填写说明）")
def put_feedback(message_id: str, body: FeedbackIn, account: CurrentAccount, db: Db) -> dict:
    message = _own_message(db, account, message_id)
    if message.role != ROLE_ASSISTANT:
        raise AppError(400, "INVALID_PARAM", "只能对回答反馈")
    feedback = db.scalar(
        select(MessageFeedback).where(
            MessageFeedback.message_id == message.id, MessageFeedback.account_id == account.id
        )
    )
    if feedback is None:
        feedback = MessageFeedback(message_id=message.id, account_id=account.id)
        db.add(feedback)
    feedback.rating = RATING_UP if body.rating == "up" else RATING_DOWN
    feedback.reasons = [r for r in body.reasons if r in FEEDBACK_REASONS] if body.rating == "down" else []
    feedback.comment = body.comment.strip() if body.rating == "down" else ""
    db.commit()
    return {"rating": feedback.rating, "reasons": feedback.reasons, "comment": feedback.comment}


@router.delete("/messages/{message_id}/feedback", summary="取消反馈")
def delete_feedback(message_id: str, account: CurrentAccount, db: Db) -> dict:
    message = _own_message(db, account, message_id)
    feedback = db.scalar(
        select(MessageFeedback).where(
            MessageFeedback.message_id == message.id, MessageFeedback.account_id == account.id
        )
    )
    if feedback is not None:
        mark_deleted(feedback)
        db.commit()
    return {"ok": True}


def model_names(db: Session, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows = db.execute(
        select(ChatModel.id, ChatModel.display_name)
        .where(ChatModel.id.in_(ids))
        .execution_options(include_deleted=True)
    ).all()
    return dict(rows)  # type: ignore[arg-type]
