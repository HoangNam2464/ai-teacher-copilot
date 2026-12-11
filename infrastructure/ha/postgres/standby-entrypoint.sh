#!/bin/sh
set -eu

PGDATA="${PGDATA:-/var/lib/postgresql/data}"
PRIMARY_HOST="${POSTGRES_PRIMARY_HOST:-pg-primary}"
PRIMARY_PORT="${POSTGRES_PRIMARY_PORT:-5432}"
REPL_USER="${POSTGRES_REPLICATION_USER:-replicator}"
REPL_PASSWORD="${POSTGRES_REPLICATION_PASSWORD:?POSTGRES_REPLICATION_PASSWORD is required}"

mkdir -p "$PGDATA"
chown -R postgres:postgres "$PGDATA"
chmod 0700 "$PGDATA"

if [ ! -s "${PGDATA}/PG_VERSION" ]; then
    echo "[ha-standby] Waiting for primary ${PRIMARY_HOST}:${PRIMARY_PORT}..."
    until pg_isready -h "$PRIMARY_HOST" -p "$PRIMARY_PORT" -U "$REPL_USER" >/dev/null 2>&1; do
        sleep 2
    done

    echo "[ha-standby] Running pg_basebackup from ${PRIMARY_HOST}:${PRIMARY_PORT}..."
    rm -rf "${PGDATA:?}"/*
    export PGPASSWORD="$REPL_PASSWORD"
    gosu postgres pg_basebackup \
        -h "$PRIMARY_HOST" \
        -p "$PRIMARY_PORT" \
        -U "$REPL_USER" \
        -D "$PGDATA" \
        -Fp -Xs -P -R \
        -S ha_standby_slot
    unset PGPASSWORD
    chmod 0700 "$PGDATA"
    echo "[ha-standby] Base backup complete. Starting PostgreSQL in Hot Standby mode."
else
    echo "[ha-standby] Existing PGDATA detected. Starting PostgreSQL directly."
fi

exec gosu postgres postgres -c config_file=/etc/postgresql/postgresql.ha.conf
