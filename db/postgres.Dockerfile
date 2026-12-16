# The init script is copied in rather than mounted, so it works where Docker may not
# read the project folder (macOS protects ~/Documents).
FROM postgres:17
COPY --chmod=755 init/ /docker-entrypoint-initdb.d/
