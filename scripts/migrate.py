"""Apply db/migrations/*.sql in order. Run it as a deploy step, never at service start.

    MIGRATIONS_DATABASE_URL=postgresql://neoji_owner:...@host:5432/neoji python scripts/migrate.py

Each file runs in its own transaction and is recorded with a checksum. An applied
file that has since changed stops the run: add a new file instead of editing one.
"""
import hashlib
import os
import sys
from pathlib import Path

import psycopg

MIGRATIONS = Path(__file__).resolve().parents[1] / "db" / "migrations"
LOCK_ID = 4_211_300_917  # any fixed number: it only has to be the same for every run
LOCAL_URL = "postgresql://neoji_owner:neoji_owner_local@127.0.0.1:5432/neoji"


class ChecksumMismatch(RuntimeError):
    pass


def migrate(url: str, directory: Path = MIGRATIONS) -> list[str]:
    """Apply what is new and return the file names applied."""
    applied_now = []
    with psycopg.connect(url, autocommit=True, connect_timeout=5) as conn:
        # One migration run at a time; a second deploy waits here.
        conn.execute("SET lock_timeout = 0")
        conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_ID,))
        conn.execute("SET lock_timeout = '5s'")
        conn.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
            version text PRIMARY KEY, checksum text NOT NULL,
            applied_at timestamptz NOT NULL DEFAULT now())""")
        applied = dict(conn.execute("SELECT version, checksum FROM schema_migrations").fetchall())
        for path in sorted(directory.glob("*.sql")):
            sql = path.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if path.name in applied:
                if applied[path.name] != checksum:
                    raise ChecksumMismatch(f"{path.name} changed after it was applied")
                continue
            with conn.transaction():
                conn.execute(sql)
                conn.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                             (path.name, checksum))
            applied_now.append(path.name)
    return applied_now


def main():
    url = os.environ.get("MIGRATIONS_DATABASE_URL", LOCAL_URL)
    try:
        applied = migrate(url)
    except (ChecksumMismatch, psycopg.Error) as err:
        sys.exit(f"Migration failed: {err}")
    print("Applied: " + ", ".join(applied) if applied else "Nothing to apply.")


if __name__ == "__main__":
    main()
