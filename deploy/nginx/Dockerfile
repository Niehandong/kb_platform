# 统一入口的镜像：构建各个前端工程，交给 nginx 提供（设计文档 24.6 节）。构建上下文为仓库根目录。
#   /auth/  认证管理（auth/frontend），统一登录页 /auth/login
#   /kb/    知识库管理（kb/frontend）
#   /       诊断助手门户与门户管理 /manage/（portal/frontend）
FROM node:22-alpine AS auth
ARG NPM_REGISTRY=https://registry.npmjs.org/
WORKDIR /web
COPY auth/frontend/package.json auth/frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund --registry=${NPM_REGISTRY}
COPY auth/frontend/ ./
RUN npm run build

FROM node:22-alpine AS kb
ARG NPM_REGISTRY=https://registry.npmjs.org/
WORKDIR /web
COPY kb/frontend/package.json kb/frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund --registry=${NPM_REGISTRY}
COPY kb/frontend/ ./
RUN npm run build

FROM node:22-alpine AS portal
ARG NPM_REGISTRY=https://registry.npmjs.org/
WORKDIR /web
COPY portal/frontend/package.json portal/frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund --registry=${NPM_REGISTRY}
COPY portal/frontend/ ./
RUN npm run build

FROM nginx:alpine
COPY --from=auth /web/dist /usr/share/nginx/html/auth
COPY --from=kb /web/dist /usr/share/nginx/html/kb
COPY --from=portal /web/dist /usr/share/nginx/html/portal
