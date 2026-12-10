// 知识库模块在操作日志中的中文名
import { ModuleLabels } from "../labels";

const labels: ModuleLabels = {
  actions: {
    "kb.create": "创建知识库",
    "kb.update": "修改知识库",
    "kb.delete": "删除知识库",
    "kb.purge_retrieval": "清除检索记录中的知识库内容",
    "kb.rebuild": "重建索引",
    "kb.switch_model": "更换向量模型",
    "kb.grant": "授权",
    "kb.revoke": "取消授权",
    "doc.upload": "上传文档",
    "doc.rechunk": "重新切分",
    "doc.confirm": "确认入库",
    "doc.retry": "重试",
    "doc.replace": "替换文档",
    "doc.cancel_replace": "取消新版本",
    "doc.update": "修改文档",
    "doc.delete": "删除文档",
    "doc.purge_retrieval": "清除检索记录中的文档内容",
    "chunk.update": "修改切片",
    "chunk.create": "新增切片",
    "chunk.delete": "删除切片",
  },
  // 知识库详情页的日志只显示这几类
  actionGroups: [
    { value: "doc", label: "文档", kbScoped: true },
    { value: "chunk", label: "切片", kbScoped: true },
    { value: "kb", label: "知识库与授权", kbScoped: true },
  ],
  details: {
    document: "文档",
    seq: "序号",
    content: "内容",
    size: "大小",
    chunks: "切片数",
    documents: "文档数",
    old_name: "原文件",
    new_name: "新文件",
    stage: "步骤",
    chunk_config: "切分设置",
    parse_document: "解析文档",
    embed_document: "向量化入库",
    rebuild_knowledge_base: "重建索引",
    delete_knowledge_base: "删除知识库",
  },
};
export default labels;
