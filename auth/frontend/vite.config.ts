import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 认证管理界面，部署在 /auth/ 下（设计文档 24.6 节）。
// 开发时把接口请求转给本机的认证服务和知识库服务（密钥范围要列出知识库）；部署时由 nginx 转发。
const AUTH_TARGET = process.env.AUTH_API_TARGET || "http://127.0.0.1:8211";
const KB_TARGET = process.env.KB_API_TARGET || "http://127.0.0.1:8210";

export default defineConfig({
  base: "/auth/",
  plugins: [react()],
  server: {
    host: process.env.AUTH_WEB_HOST || "127.0.0.1",
    port: 8221,
    proxy: {
      "^/api/v1/(auth|me)/": AUTH_TARGET,
      "^/api/v1/(accounts|groups|directory|modules|logs/operations)(/|$|\\?)": AUTH_TARGET,
      "/api": KB_TARGET,
    },
  },
  build: { chunkSizeWarningLimit: 1500 },
});
