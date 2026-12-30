#!/usr/bin/env bash
# Start PostgreSQL, load the data if this image has a newer copy, then start the app.
set -euo pipefail

export PGDATA=/data/postgres
dump=/opt/autointel.dump
marker=/data/loaded.sha256
bin=/usr/lib/postgresql/17/bin

mkdir -p "$PGDATA"
chown postgres "$PGDATA"
chmod 700 "$PGDATA"
if [ ! -f "$PGDATA/PG_VERSION" ]; then
    gosu postgres "$bin/initdb" --auth=peer --encoding=UTF8 --locale=C.UTF-8 >/dev/null
fi
# Only this machine can connect, and the app only as "web", which can't change the data.
cat >"$PGDATA/pg_hba.conf" <<'EOF'
local all postgres peer
host autointel web 127.0.0.1/32 trust
EOF
mkdir -p /var/run/postgresql
chown postgres /var/run/postgresql
rm -f "$PGDATA/postmaster.pid"
gosu postgres "$bin/pg_ctl" start --wait --silent --options \
    "-c listen_addresses=127.0.0.1 -c shared_buffers=448MB -c max_connections=30 -c logging_collector=off"

as_admin() { gosu postgres "$@"; }
if ! sha256sum --check --status "$marker" 2>/dev/null; then
    echo "Loading the data..."
    # Keep the spending record, so new data never resets the budget.
    if as_admin psql -Atqd autointel -c "SELECT 1 FROM llm_call LIMIT 1" >/dev/null 2>&1; then
        as_admin pg_dump -d autointel --data-only --table=llm_call >/data/spending.sql
    fi
    as_admin dropdb --if-exists autointel
    as_admin createdb autointel
    as_admin pg_restore --exit-on-error --no-owner --jobs=2 -d autointel "$dump"
    if [ -f /data/spending.sql ]; then
        as_admin psql -qd autointel -v ON_ERROR_STOP=1 </data/spending.sql >/dev/null
    fi
    as_admin psql -qd autointel -v ON_ERROR_STOP=1 <<'EOF'
SELECT 'CREATE ROLE web LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'web') \gexec
GRANT SELECT ON ALL TABLES IN SCHEMA public TO web;
GRANT INSERT ON llm_call TO web;
ANALYZE;
EOF
    sha256sum "$dump" >"$marker"
    rm -f /data/spending.sql
fi

# Fly.io's disks are slow, so read the vectors into memory now and not during the first question.
as_admin psql -qd autointel -v ON_ERROR_STOP=1 >/dev/null <<'EOF' &
CREATE EXTENSION IF NOT EXISTS pg_prewarm;
SELECT pg_prewarm(reltoastrelid) FROM pg_class WHERE relname = 'embedding' AND relkind = 'r';
SELECT pg_prewarm(indexrelid) FROM pg_index
    WHERE indrelid = (SELECT reltoastrelid FROM pg_class WHERE relname = 'embedding' AND relkind = 'r');
SELECT pg_prewarm('embedding'), pg_prewarm('embedding_pkey'), pg_prewarm('passage');
EOF

stop() {
    kill -TERM "$app" 2>/dev/null || true
    wait "$app" || true
    as_admin "$bin/pg_ctl" stop --mode=fast --silent
    exit 0
}
gosu app autointel app &
app=$!
trap stop TERM INT
# If the app stops, the machine stops too and Fly.io starts it again.
wait "$app" || true
as_admin "$bin/pg_ctl" stop --mode=fast --silent
exit 1
