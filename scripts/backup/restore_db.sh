#!/usr/bin/env bash
# ==============================================================================
# AI Teacher Copilot — Disaster Recovery Restoration Script [OPS-010 / OPS-011]
# ==============================================================================
# Restores a timestamped backup directory produced by `backup_db.sh`:
#   1. Validates SHA-256 cryptographic checksums prior to restoration
#   2. Restores PostgreSQL 16 + pgvector schema, data, and HNSW vector indexes
#   3. Optionally restores MinIO object storage buckets (when RESTORE_MINIO=true)
#
# Usage:
#   ./scripts/backup/restore_db.sh <BACKUP_RUN_DIR> [TARGET_DB_NAME]
# ==============================================================================

set -euo pipefail

if [ $# -lt 1 ]; then
    echo "Usage: $0 <BACKUP_RUN_DIR> [TARGET_DB_NAME]" >&2
    exit 1
fi

RUN_DIR="$1"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-atc-prod-postgres}"
MINIO_CONTAINER="${MINIO_CONTAINER:-atc-prod-minio}"
POSTGRES_USER="${POSTGRES_USER:-aiteacher}"
TARGET_DB="${2:-${POSTGRES_DB:-aiteachercopilot}}"
RESTORE_MINIO="${RESTORE_MINIO:-true}"

if [ ! -f "${RUN_DIR}/SHA256SUMS.txt" ]; then
    echo "ERROR: SHA256SUMS.txt missing in ${RUN_DIR}" >&2
    exit 1
fi

echo "[1/4] Verifying SHA-256 checksums in '${RUN_DIR}'..."
(
    cd "${RUN_DIR}"
    sha256sum -c SHA256SUMS.txt
)

DB_DUMP_FILE="$(ls "${RUN_DIR}"/postgres_*.sql.gz | head -n 1)"
MINIO_ARCHIVE_FILE="$(ls "${RUN_DIR}"/minio_objects_*.tar.gz | head -n 1)"

echo "[2/4] Preparing target database '${TARGET_DB}' on '${POSTGRES_CONTAINER}'..."
DB_EXISTS="$(docker exec "${POSTGRES_CONTAINER}" psql -U "${POSTGRES_USER}" -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname='${TARGET_DB}';")"
if [ "${DB_EXISTS}" != "1" ]; then
    docker exec "${POSTGRES_CONTAINER}" psql -U "${POSTGRES_USER}" -d postgres -c "CREATE DATABASE \"${TARGET_DB}\";"
fi
docker exec "${POSTGRES_CONTAINER}" psql -U "${POSTGRES_USER}" -d "${TARGET_DB}" -c 'CREATE EXTENSION IF NOT EXISTS "uuid-ossp"; CREATE EXTENSION IF NOT EXISTS "vector";'

echo "[3/4] Restoring PostgreSQL + pgvector dump '${DB_DUMP_FILE}' into '${TARGET_DB}'..."
gzip -dc "${DB_DUMP_FILE}" | docker exec -i "${POSTGRES_CONTAINER}" psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER}" -d "${TARGET_DB}" >/dev/null

if [ "${RESTORE_MINIO}" = "true" ]; then
    MINIO_TARGET_PATH="${MINIO_TARGET_PATH:-/data}"
    echo "[4/4] Restoring MinIO object archive '${MINIO_ARCHIVE_FILE}' into '${MINIO_CONTAINER}:${MINIO_TARGET_PATH}'..."
    cat "${MINIO_ARCHIVE_FILE}" | MSYS_NO_PATHCONV=1 docker run --rm -i --volumes-from "${MINIO_CONTAINER}" alpine:3.20 \
        sh -c "mkdir -p '${MINIO_TARGET_PATH}' && cd '${MINIO_TARGET_PATH}' && tar -xzf -"
else
    echo "[4/4] Skipping MinIO object restoration (RESTORE_MINIO=${RESTORE_MINIO})."
fi

echo "Restoration completed successfully into database '${TARGET_DB}'."
