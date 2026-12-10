import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 知识库管理界面，部署在 /kb/ 下（设计文档 24.6 节）。登录页在认证管理界面，开发时一并启动 auth/frontend（8221）。
// 开发时把接口请求转给本机的认证服务和知识库服务；部署时由 nginx 转发（规则与 deploy/nginx/default.conf 一致）
const API_TARGET = process.env.KB_API_TARGET || "http://127.0.0.1:8210";
const AUTH_TARGET = process.env.KB_AUTH_TARGET || "http://127.0.0.1:8211";

const AUTH_WEB = process.env.AUTH_WEB_TARGET || "http://127.0.0.1:8221";

export default defineConfig({
  base: "/kb/",
  plugins: [react()],
  server: {
    host: process.env.KB_WEB_HOST || "127.0.0.1",
    port: 8220,
    proxy: {
      "^/api/v1/(auth|me)/": AUTH_TARGET,
      "^/api/v1/(accounts|groups|directory|modules|logs/operations)(/|$|\\?)": AUTH_TARGET,
      "^/open/v1/me$": AUTH_TARGET,
      "/api": API_TARGET,
      "/open": API_TARGET,
      "/auth/": AUTH_WEB,
    },
  },
  build: { chunkSizeWarningLimit: 1500 },
});
