#!/usr/bin/env bash
# ==============================================================================
# AI Teacher Copilot — Automated PostgreSQL (pgvector) & MinIO Backup [OPS-010]
# ==============================================================================
# Features:
#   1. Consistent compressed dump (.sql.gz) of PostgreSQL 16 + pgvector tables & HNSW indexes
#   2. Compressed archive (.tar.gz) of MinIO buckets (`documents` & `exports`)
#   3. Cryptographic SHA-256 checksum verification manifest (`SHA256SUMS.txt`)
#   4. Row-count metadata audit (`backup_manifest.json`)
#   5. Automatic retention pruning (default: 14 days)
#
# Usage:
#   ./scripts/backup/backup_db.sh [BACKUP_ROOT_DIR]
# ==============================================================================

set -euo pipefail

BACKUP_ROOT="${1:-${BACKUP_DIR:-./backups}}"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-atc-prod-postgres}"
MINIO_CONTAINER="${MINIO_CONTAINER:-atc-prod-minio}"
POSTGRES_DB="${POSTGRES_DB:-aiteachercopilot}"
POSTGRES_USER="${POSTGRES_USER:-aiteacher}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RUN_DIR="${BACKUP_ROOT}/${TIMESTAMP}"
mkdir -p "${RUN_DIR}"

DB_DUMP_FILE="postgres_${POSTGRES_DB}_${TIMESTAMP}.sql.gz"
MINIO_ARCHIVE_FILE="minio_objects_${TIMESTAMP}.tar.gz"

echo "[1/4] Dumping PostgreSQL + pgvector database '${POSTGRES_DB}' from '${POSTGRES_CONTAINER}'..."
docker exec "${POSTGRES_CONTAINER}" \
    pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" \
    --clean --if-exists --no-owner --no-privileges \
    | gzip -9 > "${RUN_DIR}/${DB_DUMP_FILE}"

# Verify gzip stream integrity immediately
gzip -t "${RUN_DIR}/${DB_DUMP_FILE}"

echo "[2/4] Archiving MinIO object storage buckets from '${MINIO_CONTAINER}'..."
MSYS_NO_PATHCONV=1 docker run --rm --volumes-from "${MINIO_CONTAINER}" alpine:3.20 \
    sh -c "cd /data && tar -czf - --exclude='.minio.sys/tmp' ." \
    > "${RUN_DIR}/${MINIO_ARCHIVE_FILE}"

gzip -t "${RUN_DIR}/${MINIO_ARCHIVE_FILE}"

echo "[3/4] Recording row-count manifest and SHA-256 checksums..."
COUNTS_CSV="$(docker exec "${POSTGRES_CONTAINER}" psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Atc "
SELECT
  (SELECT COUNT(*) FROM users) || ',' ||
  (SELECT COUNT(*) FROM workspaces) || ',' ||
  (SELECT COUNT(*) FROM documents) || ',' ||
  (SELECT COUNT(*) FROM document_chunks) || ',' ||
  (SELECT COUNT(*) FROM generated_contents) || ',' ||
  (SELECT COUNT(*) FROM content_citations);
")"

IFS=',' read -r C_USERS C_WS C_DOCS C_CHUNKS C_GEN C_CIT <<< "${COUNTS_CSV}"

(
    cd "${RUN_DIR}"
    sha256sum "${DB_DUMP_FILE}" "${MINIO_ARCHIVE_FILE}" > SHA256SUMS.txt
)

cat > "${RUN_DIR}/backup_manifest.json" <<EOF
{
  "timestamp_utc": "${TIMESTAMP}",
  "postgres_container": "${POSTGRES_CONTAINER}",
  "minio_container": "${MINIO_CONTAINER}",
  "database": "${POSTGRES_DB}",
  "db_dump_file": "${DB_DUMP_FILE}",
  "minio_archive_file": "${MINIO_ARCHIVE_FILE}",
  "row_counts": {
    "users": ${C_USERS:-0},
    "workspaces": ${C_WS:-0},
    "documents": ${C_DOCS:-0},
    "document_chunks": ${C_CHUNKS:-0},
    "generated_contents": ${C_GEN:-0},
    "content_citations": ${C_CIT:-0}
  }
}
EOF

echo "[4/4] Applying ${RETENTION_DAYS}-day backup retention policy in '${BACKUP_ROOT}'..."
find "${BACKUP_ROOT}" -mindepth 1 -maxdepth 1 -type d -mtime "+${RETENTION_DAYS}" -exec rm -rf {} + 2>/dev/null || true

echo "Backup completed successfully: ${RUN_DIR}"
