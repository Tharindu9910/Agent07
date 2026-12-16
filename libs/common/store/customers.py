"""Customer records. Each change is one statement; a trigger keeps the history.

Column encryption, if added, belongs here: callers only ever see plain dicts.
"""
from psycopg import errors, sql

from ..errors import Conflict
from .pool import fetch_all, fetch_one, tx

COLUMNS = ("nic", "phone_number", "card_number", "status", "name", "email", "address",
           "created_at", "created_by", "last_update", "updated_by")
# The key and the creation record never change after insert.
CHANGEABLE = frozenset({"phone_number", "card_number", "status", "name", "email", "address"})

_SELECT = sql.SQL("SELECT {} FROM customers ").format(sql.SQL(", ").join(map(sql.Identifier, COLUMNS)))
_RETURNING = sql.SQL(" RETURNING {}").format(sql.SQL(", ").join(map(sql.Identifier, COLUMNS)))


def _record(row: dict | None) -> dict | None:
    """A row without its empty columns, so an unset field is absent rather than null."""
    return None if row is None else {name: value for name, value in row.items() if value is not None}


def _conflict(err: errors.UniqueViolation) -> Conflict:
    field = "card number" if err.diag.constraint_name == "customers_card_number_key" else "NIC"
    return Conflict(f"A customer with this {field} already exists")


def get(nic: str) -> dict | None:
    return _record(fetch_one(_SELECT + sql.SQL("WHERE nic = %s"), (nic,), retry=True))


def get_by_card(card_number: str) -> dict | None:
    return _record(fetch_one(_SELECT + sql.SQL("WHERE card_number = %s"), (card_number,), retry=True))


def list_page(after: str | None, limit: int) -> list[dict]:
    """Keyset pagination: the cost does not grow with how far into the list you are."""
    rows = fetch_all(_SELECT + sql.SQL("WHERE nic > %s ORDER BY nic LIMIT %s"), (after or "", limit), retry=True)
    return [_record(row) for row in rows]


def create(record: dict) -> dict:
    """Insert a new customer; Conflict if the NIC or card number is taken. Never overwrites."""
    unknown = set(record) - set(COLUMNS)
    if unknown:
        raise ValueError(f"Unknown customer columns: {sorted(unknown)}")
    query = sql.SQL("INSERT INTO customers ({}) VALUES ({})").format(
        sql.SQL(", ").join(map(sql.Identifier, record)),
        sql.SQL(", ").join(sql.Placeholder() * len(record)),
    ) + _RETURNING
    try:
        return _record(fetch_one(query, list(record.values())))
    except errors.UniqueViolation as err:
        raise _conflict(err)


def update(nic: str, changes: dict, actor: str) -> dict | None:
    """Apply `changes` and return the new record, or None if there is no such customer."""
    unknown = set(changes) - CHANGEABLE
    if unknown:
        raise ValueError(f"Columns cannot be changed: {sorted(unknown)}")
    assignments = [sql.SQL("{} = %s").format(sql.Identifier(name)) for name in changes]
    assignments += [sql.SQL("last_update = now()"), sql.SQL("updated_by = %s")]
    query = sql.SQL("UPDATE customers SET {} WHERE nic = %s").format(sql.SQL(", ").join(assignments)) + _RETURNING
    try:
        return _record(fetch_one(query, [*changes.values(), actor, nic]))
    except errors.UniqueViolation as err:
        raise _conflict(err)


def delete(nic: str, actor: str) -> bool:
    """Delete a customer, recording who did it. False if there was none."""
    with tx() as conn:
        conn.execute("SELECT set_config('neoji.actor', %s, true)", (actor,))
        return conn.execute("DELETE FROM customers WHERE nic = %s", (nic,)).rowcount > 0
