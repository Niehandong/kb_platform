import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 开发时把接口请求转给本机的认证服务和知识库服务；部署时由 nginx 转发（规则与 deploy/nginx/default.conf 一致）
const API_TARGET = process.env.KB_API_TARGET || "http://127.0.0.1:8210";
const AUTH_TARGET = process.env.KB_AUTH_TARGET || "http://127.0.0.1:8211";

export default defineConfig({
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
    },
  },
  build: { chunkSizeWarningLimit: 1500 },
});
