# PgBouncer has no official image, so it is installed from the PostgreSQL project's
# own packages, which the postgres image already trusts.
FROM postgres:17
RUN apt-get update \
    && apt-get install -y --no-install-recommends pgbouncer \
    && rm -rf /var/lib/apt/lists/*
COPY --chmod=755 entrypoint.sh /usr/local/bin/pgbouncer-entrypoint
USER postgres
ENTRYPOINT ["pgbouncer-entrypoint"]
