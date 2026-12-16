"""Direct access for tests to set up and inspect rows, connected as the schema owner."""
import psycopg
from psycopg import sql
from psycopg.rows import dict_row


class Database:
    def __init__(self, url: str):
        self.conn = psycopg.connect(url, autocommit=True, row_factory=dict_row, connect_timeout=5)

    def run(self, query, *params):
        return self.conn.execute(query, params or None)

    def all(self, query, *params) -> list[dict]:
        return self.run(query, *params).fetchall()

    def one(self, query, *params) -> dict | None:
        return self.run(query, *params).fetchone()

    def add(self, table: str, **row) -> None:
        query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, row)),
            sql.SQL(", ").join(sql.Placeholder() * len(row)))
        self.conn.execute(query, list(row.values()))

    def empty(self) -> None:
        self.run("TRUNCATE customers, customer_history, staff, otps, rate_limits, verified_sessions, "
                 "conversations, conversation_messages, conversation_locks, audit_log, whatsapp_jobs RESTART IDENTITY")

    def close(self) -> None:
        self.conn.close()
