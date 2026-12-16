#!/bin/sh
# Writes the config from the environment, then runs PgBouncer in transaction mode:
# many client connections share a few server connections.
set -eu
umask 077

cat > /tmp/userlist.txt <<USERS
"neoji_app" "${NEOJI_APP_PASSWORD:?}"
"neoji_owner" "${NEOJI_OWNER_PASSWORD:?}"
USERS

cat > /tmp/pgbouncer.ini <<INI
[databases]
* = host=${DB_HOST:-postgres} port=${DB_PORT:-5432}

[pgbouncer]
listen_addr = 0.0.0.0
listen_port = 6432
auth_type = scram-sha-256
auth_file = /tmp/userlist.txt
pool_mode = transaction
default_pool_size = 20
max_client_conn = 1000
ignore_startup_parameters = extra_float_digits
INI

exec pgbouncer /tmp/pgbouncer.ini
