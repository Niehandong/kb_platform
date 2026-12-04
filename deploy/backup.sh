#!/usr/bin/env bash
# 备份知识库平台的数据。用法：./backup.sh [保留天数，默认 14]
#
# 备份内容（写到 volumes/backups/<时间>/）：
#   postgres.sql.gz  数据库：账号、知识库、文档、全部切片、授权、日志
#   secrets/         平台密钥文件。登录凭证和模型连接的密钥都用它加密，丢了就无法解开
#   minio.tar.gz     上传的原始文件
# 不备份 Milvus：检索数据可以在知识库「设置」里用「重建索引」从数据库里的切片重新生成。
#
# 建议用 cron 每天执行，并把 volumes/backups 同步到另一台机器，例如：
#   30 2 * * * cd /path/to/kb_platform/deploy && ./backup.sh >> /var/log/kb_platform_backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")"
KEEP_DAYS="${1:-14}"
STAMP="$(date +%Y%m%d-%H%M%S)"
DEST="backups/${STAMP}"
# volumes 下的目录由容器创建、属于 root，文件操作放在一个临时容器里做，不需要 sudo
HELPER_IMAGE="$(docker compose config --images redis 2>/dev/null | head -1)"
HELPER_IMAGE="${HELPER_IMAGE:-redis:7-alpine}"
in_volumes() { docker run --rm -i -v "$PWD/volumes:/v" -w /v "$HELPER_IMAGE" sh -c "$1"; }

echo "[$(date '+%F %T')] 开始备份到 volumes/${DEST}"
in_volumes "mkdir -p ${DEST}"
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner' | gzip \
  | in_volumes "cat > ${DEST}/postgres.sql.gz"
in_volumes "cp -r secrets ${DEST}/secrets && tar -czf ${DEST}/minio.tar.gz minio && du -sh ${DEST}"
in_volumes "find backups -mindepth 1 -maxdepth 1 -type d -name '20*' -mtime +${KEEP_DAYS} -print -exec rm -rf {} +"
echo "[$(date '+%F %T')] 备份完成"
