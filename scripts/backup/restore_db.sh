#!/usr/bin/env bash
# Restore into an explicitly named database and, optionally, an empty dedicated
# MinIO volume. Never extract an archive over a running MinIO data directory.
set -euo pipefail
umask 077
die() { echo "ERROR: $*" >&2; exit 1; }
[[ $# -eq 2 ]] || die "Usage: restore_db.sh BACKUP_RUN_DIR TARGET_DB (optional RESTORE_MINIO=true MINIO_TARGET_VOLUME=empty_volume)"
RUN_DIR="$1"
TARGET_DB="$2"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-atc-prod-postgres}"
POSTGRES_USER="${POSTGRES_USER:-aiteacher}"
RESTORE_MINIO="${RESTORE_MINIO:-false}"
[[ "$TARGET_DB" =~ ^[a-zA-Z_][a-zA-Z0-9_]{0,62}$ ]] || die "Invalid database name"
case "$TARGET_DB" in postgres|template0|template1) die "System database is forbidden";; esac
[[ "$RESTORE_MINIO" == true || "$RESTORE_MINIO" == false ]] || die "Invalid RESTORE_MINIO"
[[ -f "$RUN_DIR/SHA256SUMS.txt" ]] || die "Missing checksum manifest"
shopt -s nullglob
dumps=("$RUN_DIR"/postgres_*.sql.gz)
archives=("$RUN_DIR"/minio_objects_*.tar.gz)
[[ ${#dumps[@]} -eq 1 && ${#archives[@]} -eq 1 ]] || die "Expected exactly one DB dump and MinIO archive"
DB_DUMP_FILE="${dumps[0]}"
MINIO_ARCHIVE_FILE="${archives[0]}"
(
    cd "$RUN_DIR"
    sha256sum -c SHA256SUMS.txt
    for file in "$(basename "$DB_DUMP_FILE")" "$(basename "$MINIO_ARCHIVE_FILE")"; do
        awk -v name="$file" '$2 == name || $2 == "*" name {found=1} END {exit !found}' SHA256SUMS.txt
    done
)
gzip -t "$DB_DUMP_FILE"
gzip -t "$MINIO_ARCHIVE_FILE"

if [[ "$RESTORE_MINIO" == true ]]; then
    : "${MINIO_TARGET_VOLUME:?Specify a dedicated empty MinIO volume}"
    [[ "$MINIO_TARGET_VOLUME" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || die "Invalid volume name"
    docker volume inspect "$MINIO_TARGET_VOLUME" >/dev/null
    [[ -z "$(docker ps -aq --filter "volume=$MINIO_TARGET_VOLUME")" ]] || die "Volume is attached to a container; use an isolated volume"
    MSYS_NO_PATHCONV=1 docker run --rm -v "$MINIO_TARGET_VOLUME:/data" alpine:3.20 \
        sh -ec 'test -z "$(ls -A /data)"' || die "Target volume must be empty"
fi

DB_EXISTS="$(docker exec "$POSTGRES_CONTAINER" psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname='$TARGET_DB';")"
[[ "$DB_EXISTS" != 1 ]] || die "Target database already exists; restore into a new database"
docker exec "$POSTGRES_CONTAINER" psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c "CREATE DATABASE \"$TARGET_DB\";"
# Transactional restore prevents partially committed schema/data on SQL failure.
gzip -dc "$DB_DUMP_FILE" | docker exec -i "$POSTGRES_CONTAINER" \
    psql -X -v ON_ERROR_STOP=1 --single-transaction -U "$POSTGRES_USER" -d "$TARGET_DB" >/dev/null

if [[ "$RESTORE_MINIO" == true ]]; then
    MSYS_NO_PATHCONV=1 docker run --rm -i -v "$MINIO_TARGET_VOLUME:/data" alpine:3.20 \
        sh -ec 'test -z "$(ls -A /data)"; cd /data; tar -xzf -' < "$MINIO_ARCHIVE_FILE"
fi
echo "Restore completed into new database '$TARGET_DB' (MinIO restore: $RESTORE_MINIO). Validate before cutover."
