// 接口调用。所有请求带登录凭证；登录失效时回到统一登录页。
import axios, { AxiosError } from "axios";
import { changePasswordUrl, loginUrl } from "./platform/apps";

const TOKEN_KEY = "kb_platform_token";

export const tokenStore = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (token: string) => localStorage.setItem(TOKEN_KEY, token),
  clear: () => localStorage.removeItem(TOKEN_KEY),
};

export const http = axios.create({ baseURL: "/api/v1", timeout: 120000 });

http.interceptors.request.use((config) => {
  const token = tokenStore.get();
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

http.interceptors.response.use(
  (response) => response,
  (error: AxiosError<ApiError>) => {
    const code = error.response?.data?.code;
    const onLogin = location.pathname === "/auth/login";
    if (error.response?.status === 401 && !onLogin && code !== "LOGIN_FAILED") {
      tokenStore.clear();
      location.href = loginUrl();
    } else if (code === "PASSWORD_CHANGE_REQUIRED" && location.pathname !== "/auth/change-password") {
      location.href = changePasswordUrl();
    }
    return Promise.reject(error);
  },
);

export interface ApiError {
  code: string;
  message: string;
  detail: Record<string, unknown>;
}

/** 把接口错误转成给人看的一句话 */
export function errorText(error: unknown): string {
  const e = error as AxiosError<ApiError>;
  if (e.response?.data?.message) {
    const errors = (e.response.data.detail as { errors?: { field: string; reason: string }[] })?.errors;
    if (errors?.length) return errors.map((x) => `${x.field}：${x.reason}`).join("；");
    return e.response.data.message;
  }
  if (e.code === "ECONNABORTED") return "请求超时，请稍后重试";
  if (e.message === "Network Error") return "连接不上服务器";
  return "操作失败，请稍后重试";
}

export function errorCode(error: unknown): string | undefined {
  return (error as AxiosError<ApiError>).response?.data?.code;
}

export function errorDetail(error: unknown): Record<string, unknown> {
  return (error as AxiosError<ApiError>).response?.data?.detail ?? {};
}

// ---------- 数据结构 ----------

export type Level = "read" | "edit" | "manage";

/** 已启用的模块及其声明的能力、资源类型（GET /modules） */
export interface ModulesInfo {
  modules: { name: string; title: string }[];
  capabilities: { code: string; label: string; default_for_person: boolean }[];
  resource_types: { type: string; label: string }[];
}

export interface Account {
  id: string;
  username: string;
  display_name: string;
  account_type: "person" | "service";
  is_admin: boolean;
  /** 账号能力，如 { "kb.create": true }；能力由已启用的模块声明 */
  capabilities: Record<string, boolean>;
  status: "active" | "disabled";
  must_change_password: boolean;
  last_login_at: string | null;
  created_at: string;
}

/** 切分方式：建库时选定，之后不能改（设计文档第 22 章） */
export type ChunkMode = "general" | "parent_child";

/** 切分设置。通用分段用 separator、max_length、overlap；父子分段用 separator、max_length 和子段两项 */
export interface ChunkConfig {
  mode: ChunkMode;
  separator: string;
  max_length: number;
  overlap?: number;
  child_separator?: string;
  child_max_length?: number;
}

export interface Kb {
  id: string;
  name: string;
  description: string;
  is_public: boolean;
  status: "active" | "rebuilding" | "deleting";
  embedding_model_id: string | null;
  embedding_model: string;
  embedding_dim: number;
  embedding_provider: string | null;
  model_problem: string | null;
  /** 检索时用来重排序的模型；为空表示不重排序 */
  rerank_model_id: string | null;
  rerank_model: string | null;
  rerank_provider: string | null;
  rerank_problem: string | null;
  /** 召回数量：每次检索从这个知识库取出的候选数 */
  recall_top_k: number;
  /** 返回数量：这个知识库最多保留的结果数 */
  rerank_top_n: number;
  chunk_config: ChunkConfig;
  my_level: Level;
  document_count: number;
  rebuild_error: string | null;
  created_at: string;
}

export type ModelType = "embedding" | "rerank";
export const modelTypeLabel: Record<ModelType, string> = { embedding: "向量模型", rerank: "重排序模型" };

/** 建库、更换模型、设置重排序时可选的模型 */
export interface SelectableModel {
  id: string;
  name: string;
  /** 向量维度；重排序模型为空 */
  dim: number | null;
  provider_name: string;
  is_default: boolean;
}

/** 连接下添加的模型 */
export interface ProviderModel {
  id: string;
  provider_id: string;
  name: string;
  model_type: ModelType;
  dim: number | null;
  status: "available" | "offline";
  enabled: boolean;
  is_default: boolean;
  checked_at: string | null;
  /** 正在使用这个模型的对象数（如知识库） */
  usage_count: number;
}

export interface ModelProvider {
  id: string;
  name: string;
  base_url: string;
  api_key_hint: string;
  enabled: boolean;
  last_checked_at: string | null;
  last_check_error: string | null;
  models: ProviderModel[];
  created_at: string;
}

/** 测试连接时，逐个试调已添加模型的结果 */
export interface ModelCheck {
  model_id: string;
  name: string;
  model_type: ModelType;
  ok: boolean;
  took_ms: number;
  dim: number | null;
  error: string | null;
}

export interface TestResult {
  ok: boolean;
  took_ms: number;
  /** 接口返回的模型数 */
  model_count: number;
  error: string | null;
  /** 测试已保存的连接时才有：它下面已添加模型的试调结果 */
  models: ModelCheck[];
}

/** 获取模型列表时连接里的一个模型 */
export interface DiscoveredModel {
  name: string;
  /** 试调识别出的类型；都调不通（如对话模型）时为空 */
  detected_type: ModelType | null;
  dim: number | null;
  /** 已经添加过时的模型编号 */
  added_model_id: string | null;
  added_type: ModelType | null;
}

export interface DiscoverResult {
  models: DiscoveredModel[];
  provider: ModelProvider;
}

export interface AddModelsResult {
  added: string[];
  failed: { name: string; reason: string }[];
  provider: ModelProvider;
}

export const modelLabel = (m: SelectableModel) =>
  m.dim ? `${m.name}（${m.dim} 维，${m.provider_name}）` : `${m.name}（${m.provider_name}）`;

export type DocStatus = "parsing" | "pending_confirm" | "embedding" | "ready" | "failed";

export interface Doc {
  id: string;
  kb_id: string;
  name: string;
  file_type: string;
  file_size: number;
  status: DocStatus;
  failed_stage: string | null;
  error_message: string | null;
  auto_confirm: boolean;
  enabled: boolean;
  searchable: boolean;
  replacing: boolean;
  edited_chunks: number;
  /** 替换文件期间新文件的信息 */
  pending_file: { name: string; file_type: string; file_size: number } | null;
  chunk_config: ChunkConfig;
  chunk_count: number;
  tags: Record<string, string>;
  created_at: string;
  updated_at: string;
}

export interface Chunk {
  id: string;
  /** chunk 通用切片；parent 父段；child 子段 */
  kind: "chunk" | "parent" | "child";
  parent_id: string | null;
  /** 父段下的子段；通用切片和子段为空 */
  children: Chunk[] | null;
  seq: number;
  content: string;
  char_count: number;
  enabled: boolean;
  origin: "auto" | "manual";
  is_edited: boolean;
  metadata: { heading_path?: string | null; page?: number | null; tags?: Record<string, string> };
  sync_status: string;
}

export interface Grant {
  id: string;
  subject_type: "group" | "account";
  subject_id: string;
  subject_name: string;
  level: Level;
  created_at: string;
}

export interface SearchHit {
  chunk_id: string;
  kb_id: string;
  kb_name: string;
  doc_id: string;
  doc_name: string;
  seq: number;
  content: string;
  score: number;
  metadata: { heading_path?: string | null; page?: number | null; tags?: Record<string, string> };
  /** 父子分段的库：这条结果是父段，这里是命中的子段；通用切片为空 */
  matched_children: { chunk_id: string; seq: number; content: string; score: number }[];
}

export interface SearchResult {
  mode: string;
  score_type: "cosine" | "bm25" | "rrf" | "rerank";
  /** 这次结果是否经过了重排序 */
  reranked: boolean;
  took_ms: number;
  results: SearchHit[];
  /** 不影响结果的问题，如重排序模型暂时不可用 */
  warnings: string[];
  /** 本次检索的编号，可在检索记录里查看过程 */
  retrieval_id: string;
}

export interface ApiKey {
  id: string;
  name: string;
  key_prefix: string;
  /** 能否取回完整密钥复制；2026-12-09 之前创建的密钥不能 */
  copyable: boolean;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  /** 限定的资源，按资源类型分组（如 kb 知识库）；null 表示不限定，等同所属账号的全部权限 */
  scopes: Record<string, { id: string; name: string }[]> | null;
  rate_limit_per_minute: number | null;
  created_at: string;
}

export interface Group {
  id: string;
  name: string;
  description: string;
  member_count: number;
  created_at: string;
}

export interface Brief {
  id: string;
  username: string;
  display_name: string;
  account_type: string;
}

export interface Page<T> {
  total: number;
  items: T[];
}

// ---------- 显示用的文字 ----------

export const LEVEL_TEXT: Record<Level, string> = { read: "只读", edit: "编辑", manage: "管理" };
export const MODE_TEXT: Record<string, string> = { general: "通用分段", parent_child: "父子分段" };
export const STATUS_TEXT: Record<DocStatus, string> = {
  parsing: "解析中",
  pending_confirm: "待确认",
  embedding: "向量化中",
  ready: "可用",
  failed: "失败",
};
/** 各切分方式的默认参数，与后端一致 */
export const DEFAULT_CHUNK_CONFIGS: Record<ChunkMode, ChunkConfig> = {
  general: { mode: "general", separator: "\\n\\n", max_length: 500, overlap: 50 },
  parent_child: {
    mode: "parent_child",
    separator: "\\n\\n",
    max_length: 1000,
    child_separator: "\\n",
    child_max_length: 200,
  },
};
export const DEFAULT_CHUNK_CONFIG = DEFAULT_CHUNK_CONFIGS.general;

export const canEdit = (level: Level) => level === "edit" || level === "manage";
export const canManage = (level: Level) => level === "manage";

export function fileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
