# 知识库服务和任务进程的镜像。构建上下文为仓库根目录（三个服务共用根目录的 requirements.txt）。
FROM python:3.12-slim

ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/srv/backend TZ=Asia/Shanghai

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -i ${PIP_INDEX_URL} -r requirements.txt

COPY kb/backend/ backend/
WORKDIR /srv/backend
