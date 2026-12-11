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
# Coordinate the two stores during a scheduled maintenance window.
# No external writers may access either store during this window.
umask 077
mkdir -p "${BACKUP_ROOT}"
LOCK_DIR="${BACKUP_ROOT}/.atc-backup-lock"
mkdir "${LOCK_DIR}" || { echo "Another backup is running (or stale lock exists)." >&2; exit 1; }
STOPPED=()
COMPLETE=false
wait_ready() {
    local service="$1" status attempt
    for ((attempt=0; attempt<120; attempt++)); do
        status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$service")" || return 1
        case "$status" in healthy|running) return 0;; exited|dead) return 1;; esac
        sleep 1
    done
    return 1
}
cleanup() {
    local rc=$? i
    trap - EXIT
    for ((i=${#STOPPED[@]}-1; i>=0; i--)); do
        if ! docker start "${STOPPED[i]}" >/dev/null || ! wait_ready "${STOPPED[i]}"; then
            echo "Failed to restart/verify ${STOPPED[i]}; manual recovery required" >&2
            rc=1
        fi
    done
    if [[ "${COMPLETE}" != true ]]; then
        echo "Backup incomplete; do not use ${RUN_DIR}" >&2
    fi
    rmdir "${LOCK_DIR}" || rc=1
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
for service in "${NGINX_CONTAINER:-atc-prod-nginx}" "${BACKEND_CONTAINER:-atc-prod-backend}" "${AI_CONTAINER:-atc-prod-ai-service}" "${MINIO_CONTAINER}"; do
    running="$(docker inspect -f '{{.State.Running}}' "$service")"
    if [[ "$running" == true ]]; then
        [[ "${ALLOW_MAINTENANCE_DOWNTIME:-false}" == true ]] || { echo "Running services detected; set ALLOW_MAINTENANCE_DOWNTIME=true during an approved maintenance window." >&2; exit 1; }
        STOPPED+=("$service")
        docker stop -t 60 "$service" >/dev/null
    fi
done
# Publish only a fully completed backup. Failed runs remain hidden.
FINAL_DIR="${RUN_DIR}"
RUN_DIR="${BACKUP_ROOT}/.partial-${TIMESTAMP}"
mkdir "${RUN_DIR}"

DB_DUMP_FILE="postgres_${POSTGRES_DB}_${TIMESTAMP}.sql.gz"
MINIO_ARCHIVE_FILE="minio_objects_${TIMESTAMP}.tar.gz"

echo "[1/4] Dumping PostgreSQL + pgvector database '${POSTGRES_DB}' from '${POSTGRES_CONTAINER}'..."
docker exec "${POSTGRES_CONTAINER}" \
    pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" \
    --no-owner --no-privileges \
    | gzip -9 > "${RUN_DIR}/${DB_DUMP_FILE}"

# Verify gzip stream integrity immediately
gzip -t "${RUN_DIR}/${DB_DUMP_FILE}"

echo "[2/4] Archiving MinIO object storage buckets from '${MINIO_CONTAINER}'..."
MSYS_NO_PATHCONV=1 docker run --rm --volumes-from "${MINIO_CONTAINER}" alpine:3.20 \
    sh -c "cd /data && tar -czf - --exclude='.minio.sys/tmp' ." \
    > "${RUN_DIR}/${MINIO_ARCHIVE_FILE}"

gzip -t "${RUN_DIR}/${MINIO_ARCHIVE_FILE}"

echo "[3/4] Recording row-count manifest and SHA-256 checksums..."
COUNTS_CSV="$(docker exec "${POSTGRES_CONTAINER}" psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Atc "
SELECT
  (SELECT COUNT(*) FROM users) || ',' ||
  (SELECT COUNT(*) FROM workspaces) || ',' ||
  (SELECT COUNT(*) FROM documents) || ',' ||
  (SELECT COUNT(*) FROM document_chunks) || ',' ||
  (SELECT COUNT(*) FROM generated_contents) || ',' ||
  (SELECT COUNT(*) FROM content_citations);
")"

[[ "$COUNTS_CSV" =~ ^[0-9]+(,[0-9]+){5}$ ]] || { echo "Invalid backup row counts" >&2; exit 1; }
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

(
    cd "${RUN_DIR}"
    sha256sum backup_manifest.json >> SHA256SUMS.txt
)
test ! -e "${FINAL_DIR}"
mv "${RUN_DIR}" "${FINAL_DIR}"
COMPLETE=true
RUN_DIR="${FINAL_DIR}"

echo "[4/4] Applying ${RETENTION_DAYS}-day backup retention policy in '${BACKUP_ROOT}'..."
find "${BACKUP_ROOT}" -mindepth 1 -maxdepth 1 -type d -name "????????T??????Z" -mtime "+${RETENTION_DAYS}" -exec rm -rf {} + 2>/dev/null || true

echo "Backup completed successfully: ${RUN_DIR}"
