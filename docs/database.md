# Database

All state lives in PostgreSQL. Services reach it only through `libs/common/store/`,
one module per area; no SQL appears in a service or in an agent tool.

## Why psycopg and plain SQL, not an ORM

The data model is small and the hard part is concurrency: counting passcode
guesses, rate limits and leases correctly when many requests arrive together.
Each of those is one carefully chosen statement (`ON CONFLICT`, `UPDATE …
RETURNING`, row locks), and it should be readable exactly as it runs. An ORM
would sit between the reader and that statement without removing any of it.
Revisit this if the project grows many ad-hoc queries or reports; SQLAlchemy
Core with Alembic would then be the next step.

## Schema

`db/migrations/0001_init.sql` is the reference. Rules are database constraints:
unique card numbers, allowed statuses and roles, non-empty phone numbers.

| Table | Holds | Cleared |
| --- | --- | --- |
| `customers` | customer records | never |
| `customer_history` | old and new row of every change and delete, with the actor | never |
| `staff` | staff accounts and lockout state | never |
| `otps` | hashed passcodes and attempt counts | on use or expiry |
| `rate_limits` | counters per hashed key and window | expiry |
| `verified_sessions` | chats that proved control of a phone number | expiry (15 minutes) |
| `conversations`, `conversation_messages` | chat history | expiry (48 hours) |
| `conversation_locks` | one lease per busy conversation | on release or expiry |
| `audit_log` | every agent tool call, partitioned by month | never |

Readers filter on `expires_at`, so a late cleanup never keeps a session or a
code valid.

## Concurrency

| Need | How |
| --- | --- |
| At most 3 passcode guesses, one use per code | the `UPDATE` that counts a guess locks the row until the code is checked and deleted |
| Exact rate limits across instances | `INSERT … ON CONFLICT DO UPDATE … RETURNING count` |
| One answer at a time per conversation | an expiring lease row; taking an expired one is the same atomic statement |
| No lost or duplicated chat turns | one transaction; primary key `(epoch, seq)` |
| No overwritten customers | unique indexes, reported as 409 |
| Lockout that parallel guesses cannot reset | counter and lock time set in one `UPDATE` |

`tests/test_store.py` runs each of these with 5 to 50 threads released together.

## Roles

`db/init/00_roles.sql` creates them.

- `neoji_app` is what services use. It reads and writes rows, cannot change the
  schema, can only insert into `audit_log`, and cannot touch `customer_history`.
  Statements time out after 5 s, lock waits after 2 s, idle transactions after 10 s.
- `neoji_owner` owns the schema. Only `scripts/migrate.py` and
  `scripts/db_maintenance.py` use it.

## Running it

```sh
docker compose up -d --build postgres   # 127.0.0.1:5432
python scripts/migrate.py               # once per deploy, before the services
python scripts/db_maintenance.py --every 60   # or run it from cron each minute
```

Migrations are numbered `.sql` files. Never edit one that has been applied: the
runner compares checksums and stops. Add the next number instead. On a large,
busy table, plan index changes so they do not block writes.

## Pooling

Each process keeps its own pool (`DB_POOL_MAX`, default 10). Instances times
`DB_POOL_MAX` must stay below the server's `max_connections`; past that, put
PgBouncer in front in transaction mode and set `DB_PGBOUNCER=1`:

```sh
docker compose --profile pooler up -d --build   # 127.0.0.1:6432
```

The pool checks a connection before lending it, so services recover on their own
after a database restart or failover. Only statements that are safe to repeat
are retried.

## Before production

The local setup is one server with local passwords. It is not yet a banking
deployment. Still to do:

- A standby with streaming replication and automatic failover (for example Patroni).
- WAL archiving and point-in-time recovery (for example pgBackRest), with restores rehearsed.
- TLS with `sslmode=verify-full`, encrypted disks and backups, passwords from a secret store.
- Decide how long `audit_log` and `customer_history` are kept. Both only grow, and
  `customer_history` holds old personal data.
- Column encryption for NIC, phone, card number, email and address, if required.
  It belongs in `store/customers.py`, with keyed hashes for the lookups.
- Monitoring: `pg_stat_statements`, slow-query log, connection and replication lag alerts.
- A load test at the expected peak, to size `max_connections` and the pools.
