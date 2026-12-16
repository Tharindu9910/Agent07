"""Delete expired rows and keep audit_log partitions ahead of the calendar.

    python scripts/db_maintenance.py              # one pass, for cron or a timer
    python scripts/db_maintenance.py --every 60   # or keep running

Uses MIGRATIONS_DATABASE_URL (the schema owner): creating partitions needs it.
Old audit partitions are never dropped; how long to keep them is a policy decision.
"""
import argparse
import os
import sys
import time

import psycopg
from psycopg import sql

EXPIRING = ("otps", "rate_limits", "verified_sessions", "conversation_locks",
            "conversation_messages", "conversations", "whatsapp_jobs")
BATCH = 5_000
MONTHS_AHEAD = 3
LOCAL_URL = "postgresql://neoji_owner:neoji_owner_local@127.0.0.1:5432/neoji"


def run(url: str, batch: int = BATCH) -> dict[str, int]:
    """One pass. Returns how many rows were deleted from each table."""
    deleted = {}
    with psycopg.connect(url, autocommit=True, connect_timeout=5) as conn:
        for table in EXPIRING:
            # Small batches, each its own transaction, so no lock is held for long.
            # SKIP LOCKED leaves rows a request is using to the next pass.
            query = sql.SQL("DELETE FROM {table} WHERE ctid = ANY (ARRAY("
                            "SELECT ctid FROM {table} WHERE expires_at <= now() "
                            "LIMIT %s FOR UPDATE SKIP LOCKED))").format(table=sql.Identifier(table))
            total = 0
            while True:
                count = conn.execute(query, (batch,)).rowcount
                total += count
                if count < batch:
                    break
            deleted[table] = total
        conn.execute("SELECT ensure_audit_partitions(%s)", (MONTHS_AHEAD,))
    return deleted


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--every", type=int, metavar="SECONDS", help="repeat at this interval")
    args = parser.parse_args()
    url = os.environ.get("MIGRATIONS_DATABASE_URL", LOCAL_URL)
    while True:
        try:
            removed = {table: count for table, count in run(url).items() if count}
            print(f"Removed {removed}" if removed else "Nothing expired.", flush=True)
        except psycopg.Error as err:
            if not args.every:
                sys.exit(f"Maintenance failed: {err}")
            print(f"Maintenance failed, will retry: {err}", file=sys.stderr, flush=True)
        if not args.every:
            return
        time.sleep(args.every)


if __name__ == "__main__":
    main()
