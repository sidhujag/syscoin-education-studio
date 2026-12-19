#!/bin/sh
# Run once inside the database container on a new volume. Never auto-reset it.
set -eu
umask 077
cd /var/lib/postgresql/data
test ! -e cluster || { echo "Store exists. Refusing to reinitialize." >&2; exit 1; }
test "$(id -un)" = postgres
test "$(id -u nobody)" = 65534
initdb -D cluster -U postgres --data-checksums -E UTF8 --locale=C --auth-local=peer --auth-host=scram-sha-256 >/dev/null
cat > cluster/pg_hba.conf <<'HBA'
local all    postgres    peer
local agents agent_store peer map=worker
HBA
printf 'worker nobody agent_store\n' > cluster/pg_ident.conf
pg_ctl -D cluster -w -o "-h '' -k /var/run/postgresql" -l /tmp/init-log start
trap 'pg_ctl -D cluster -m fast -w stop' EXIT
psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres <<'SQL'
CREATE ROLE agent_store LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 12;
CREATE DATABASE agents OWNER postgres;
REVOKE ALL ON DATABASE postgres, template1, agents FROM PUBLIC;
GRANT CONNECT ON DATABASE agents TO agent_store;
\c agents
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO agent_store;
SQL
