#!/usr/bin/env bash
# 备份恢复演练：用 pg_dump 导出当前唯一入口（PostgreSQL），把备份恢复到临时库 radar_drill，
# 对比记录数与任务数一致后删除临时库。全程不触碰 radar 业务库，不覆盖现有数据。
# 用法：bash scripts/backup_drill.sh [--keep-dump]
set -euo pipefail
cd "$(dirname "$0")/.."
KEEP_DUMP=0
[ "${1:-}" = "--keep-dump" ] && KEEP_DUMP=1
STAMP="$(date +%Y%m%d-%H%M%S)"
DUMP="backups/drill-${STAMP}.dump"
DRILL_DB="radar_drill_${STAMP//-/}"
mkdir -p backups

echo "[1/5] 导出当前库到 ${DUMP}"
docker compose exec -T db pg_dump -U radar -d radar -Fc > "${DUMP}"
SIZE="$(wc -c < "${DUMP}" | tr -d ' ')"
[ "${SIZE}" -gt 0 ] || { echo "导出文件为空，演练中止" >&2; exit 1; }
echo "      导出完成：${SIZE} 字节"

echo "[2/5] 创建临时库 ${DRILL_DB}"
docker compose exec -T db psql -U radar -d postgres -v ON_ERROR_STOP=1 -q -c "DROP DATABASE IF EXISTS \"${DRILL_DB}\""
docker compose exec -T db psql -U radar -d postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE \"${DRILL_DB}\""

cleanup() {
  docker compose exec -T db psql -U radar -d postgres -q -c "DROP DATABASE IF EXISTS \"${DRILL_DB}\"" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "[3/5] 恢复到临时库"
docker compose exec -T db pg_restore -U radar -d "${DRILL_DB}" --no-owner --exit-on-error < "${DUMP}"

echo "[4/5] 对比记录数与任务数"
source_counts="$(docker compose exec -T db psql -U radar -d radar -tAc "SELECT coalesce(string_agg(kind || ':' || n, ',' ORDER BY kind), '') FROM (SELECT kind, COUNT(*) n FROM records GROUP BY kind) t")"
drill_counts="$(docker compose exec -T db psql -U radar -d "${DRILL_DB}" -tAc "SELECT coalesce(string_agg(kind || ':' || n, ',' ORDER BY kind), '') FROM (SELECT kind, COUNT(*) n FROM records GROUP BY kind) t")"
source_jobs="$(docker compose exec -T db psql -U radar -d radar -tAc "SELECT COUNT(*) FROM jobs")"
drill_jobs="$(docker compose exec -T db psql -U radar -d "${DRILL_DB}" -tAc "SELECT COUNT(*) FROM jobs")"
echo "      资产：${source_counts:-（空）} ｜ 临时库：${drill_counts:-（空）}"
echo "      任务：${source_jobs} ｜ 临时库：${drill_jobs}"
if [ "${source_counts}" != "${drill_counts}" ] || [ "${source_jobs}" != "${drill_jobs}" ]; then
  echo "恢复后的数量与当前库不一致，演练失败" >&2
  exit 1
fi

echo "[5/5] 清理临时库"
[ "${KEEP_DUMP}" = "1" ] && echo "演练通过：备份保留在 ${DUMP}" || { rm -f "${DUMP}"; echo "演练通过：临时备份已清理（加 --keep-dump 可保留）"; }
