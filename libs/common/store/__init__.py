"""The only place that talks to PostgreSQL. Services call these functions; they never write SQL.

One module per area: import it as, say, `from common.store import customers`.
Every value goes to the server as a bind parameter.
"""
