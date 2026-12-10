// 接口调用。所有请求带登录凭证（与认证管理、知识库管理共用）；登录失效时回到统一登录页。
import axios, { AxiosError } from "axios";
import { changePasswordUrl, loginUrl } from "./platform/apps";

const TOKEN_KEY = "kb_platform_token";

export const tokenStore = {
  get: () => localStorage.getItem(TOKEN_KEY),
  clear: () => localStorage.removeItem(TOKEN_KEY),
};

export const http = axios.create({ baseURL: "/api/v1", timeout: 120000 });

http.interceptors.request.use((config) => {
  const token = tokenStore.get();
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

export function onAuthError(status: number | undefined, code: string | undefined) {
  if (status === 401) {
    tokenStore.clear();
    location.href = loginUrl();
    return true;
  }
  if (code === "PASSWORD_CHANGE_REQUIRED") {
    location.href = changePasswordUrl();
    return true;
  }
  return false;
}

http.interceptors.response.use(
  (response) => response,
  (error: AxiosError<ApiError>) => {
    onAuthError(error.response?.status, error.response?.data?.code);
    return Promise.reject(error);
  },
);

export interface ApiError {
  code: string;
  message: string;
  detail: Record<string, unknown>;
}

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

// ---------- 数据结构 ----------

export interface Account {
  id: string;
  username: string;
  display_name: string;
  is_admin: boolean;
  must_change_password: boolean;
}

export interface ModelOption {
  id: string;
  display_name: string;
  is_local: boolean;
  is_default: boolean;
}

export interface AssistantOption {
  id: string;
  name: string;
  expertise: string;
  available: boolean;
  reason: string | null;
}

export interface Options {
  models: ModelOption[];
  default_model_id: string | null;
  assistants: AssistantOption[];
  notice: string;
  feedback_reasons: string[];
}

export interface Conversation {
  id: string;
  title: string;
  assistant_id: string | null;
  assistant_name: string | null;
  model_id: string | null;
  last_active_at: string;
  created_at: string;
}

export interface Step {
  type: string;
  assistant: string | null;
  text: string;
  hits: number | null;
  took_ms?: number | null;
}

export interface Source {
  ref_no: number;
  kb_name: string;
  doc_name: string;
  content: string;
  score?: number;
  assistant: string | null;
}

export interface Feedback {
  rating: "up" | "down";
  reasons: string[];
  comment: string;
}

export interface ChatMessage {
  id: string;
  seq: number;
  role: "user" | "assistant";
  text: string;
  status: "generating" | "done" | "stopped" | "error";
  error_code: string | null;
  error_message: string | null;
  model_name: string | null;
  took_ms: number | null;
  usage: { searches?: number; cited?: number };
  steps: Step[];
  feedback: Feedback | null;
  created_at: string;
}

export interface MessagesPage {
  conversation: Conversation;
  messages: ChatMessage[];
  sources: Source[];
}

/** 账号的简要信息（查找账号、分组时返回） */
export interface Brief {
  id: string;
  username: string;
  display_name: string;
  account_type: string;
}
