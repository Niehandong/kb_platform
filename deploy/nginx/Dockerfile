# 统一入口的镜像：构建各个前端工程，交给 nginx 提供。构建上下文为仓库根目录。
FROM node:22-alpine AS kb
ARG NPM_REGISTRY=https://registry.npmjs.org/
WORKDIR /web
COPY kb/frontend/package.json kb/frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund --registry=${NPM_REGISTRY}
COPY kb/frontend/ ./
RUN npm run build

FROM nginx:alpine
COPY --from=kb /web/dist /usr/share/nginx/html
