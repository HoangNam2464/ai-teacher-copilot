#!/bin/sh
set -eu

REPL_USER="${POSTGRES_REPLICATION_USER:-replicator}"
REPL_PASSWORD="${POSTGRES_REPLICATION_PASSWORD:?POSTGRES_REPLICATION_PASSWORD is required}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    DO \$\$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${REPL_USER}') THEN
            CREATE ROLE ${REPL_USER} WITH REPLICATION LOGIN PASSWORD '${REPL_PASSWORD}';
        END IF;
    END
    \$\$;
    SELECT pg_create_physical_replication_slot('ha_standby_slot', true)
    WHERE NOT EXISTS (
        SELECT 1 FROM pg_replication_slots WHERE slot_name = 'ha_standby_slot'
    );
EOSQL

cat >> "${PGDATA}/pg_hba.conf" <<EOF
host replication ${REPL_USER} 0.0.0.0/0 scram-sha-256
host replication ${REPL_USER} ::/0 scram-sha-256
EOF

pg_ctl -D "$PGDATA" reload
