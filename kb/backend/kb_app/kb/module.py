"""知识库模块：知识库、文档、切片、入库、检索、检索记录。"""

from kb_app.kb import api_chunks, api_documents, api_kb, api_logs, hooks
from kb_app.kb.permissions import CAPABILITY_CREATE, RESOURCE_TYPE, all_kbs
from kb_app.kb.retrieval import api as retrieval_api
from kb_app.registry import Capability, Module, ResourceType

MODULE = Module(
    name="kb",
    title="知识库",
    routers=[
        (api_kb.router, "/api/v1"),
        (api_documents.router, "/api/v1"),
        (api_chunks.router, "/api/v1"),
        (api_logs.router, "/api/v1"),
        (retrieval_api.console_router, "/api/v1"),
        (retrieval_api.open_router, "/open/v1"),
    ],
    capabilities=[Capability(CAPABILITY_CREATE, "创建知识库", default_for_person=True)],
    resource_types=[ResourceType(RESOURCE_TYPE, "知识库", list_all=all_kbs)],
    on_startup=hooks.on_startup,
    recover=hooks.recover,
    status=hooks.status,
    daily=hooks.daily,
    model_usage=hooks.model_usage,
    job_names=hooks.JOB_NAMES,
)
