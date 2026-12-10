// 三个界面之间的跳转（设计文档 24.6 节）。门户、知识库管理、认证管理同一个端口，登录凭证共用。
// 这个文件在 auth/frontend、kb/frontend、portal/frontend 各有一份，改动时一起改。

export interface AppLink {
  key: string;
  label: string;
  href: string;
  adminOnly?: boolean;
}

export const APPS: AppLink[] = [
  { key: "portal", label: "诊断助手", href: "/" },
  { key: "manage", label: "门户管理", href: "/manage/", adminOnly: true },
  { key: "kb", label: "知识库管理", href: "/kb/" },
  { key: "auth", label: "认证管理", href: "/auth/" },
];

/** 只接受本站的路径（以单个 / 开头），防止登录后被带去别的网站 */
export function safeRedirect(value: string | null | undefined, fallback = "/"): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return fallback;
  // 不跳回登录页、改密页本身，免得来回打转
  if (/^\/auth\/(login|change-password)(\/|\?|$)/.test(value)) return fallback;
  return value;
}

function here(): string {
  return location.pathname + location.search + location.hash;
}

/** 统一登录页的地址，登录后回到 redirect（默认当前页） */
export function loginUrl(redirect: string = here()): string {
  return `/auth/login?redirect=${encodeURIComponent(redirect)}`;
}

/** 修改密码页的地址，改完后回到 redirect（默认当前页） */
export function changePasswordUrl(redirect: string = here()): string {
  return `/auth/change-password?redirect=${encodeURIComponent(redirect)}`;
}
