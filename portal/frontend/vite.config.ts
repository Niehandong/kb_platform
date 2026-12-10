import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 门户（/）与门户管理（/manage/）（设计文档 24.6 节）。登录页在认证管理界面（/auth/login）。
// 开发时把接口请求按与 nginx 相同的规则转给本机的各服务，/auth/ 和 /kb/ 转给另外两个界面的开发服务器。
const PORTAL_TARGET = process.env.PORTAL_API_TARGET || "http://127.0.0.1:8212";
const AUTH_TARGET = process.env.AUTH_API_TARGET || "http://127.0.0.1:8211";
const KB_TARGET = process.env.KB_API_TARGET || "http://127.0.0.1:8210";

export default defineConfig({
  base: "/",
  plugins: [react()],
  server: {
    host: process.env.PORTAL_WEB_HOST || "127.0.0.1",
    port: 8222,
    proxy: {
      "/api/v1/portal/": { target: PORTAL_TARGET, changeOrigin: false },
      "^/api/v1/(auth|me)/": AUTH_TARGET,
      "^/api/v1/(accounts|groups|directory|modules|logs/operations)(/|$|\\?)": AUTH_TARGET,
      "/api": KB_TARGET,
      "/auth/": process.env.AUTH_WEB_TARGET || "http://127.0.0.1:8221",
      "/kb/": process.env.KB_WEB_TARGET || "http://127.0.0.1:8220",
    },
  },
  build: { chunkSizeWarningLimit: 2000 },
});
