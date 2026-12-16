-- Roles and databases. Run once by a superuser: the postgres image runs it on first
-- start; CI and production run it with psql. Passwords come from the environment.
\set ON_ERROR_STOP on
\getenv owner_password NEOJI_OWNER_PASSWORD
\getenv app_password NEOJI_APP_PASSWORD

-- neoji_owner owns the schema and runs migrations. neoji_app is what the services use:
-- it can read and write rows but cannot change the schema.
CREATE ROLE neoji_owner LOGIN PASSWORD :'owner_password';
CREATE ROLE neoji_app LOGIN PASSWORD :'app_password';

-- A stuck query or forgotten transaction must not hold connections or row locks.
ALTER ROLE neoji_app SET statement_timeout = '5s';
ALTER ROLE neoji_app SET lock_timeout = '2s';
ALTER ROLE neoji_app SET idle_in_transaction_session_timeout = '10s';
-- A migration that cannot get its lock gives up instead of queueing all traffic behind it.
ALTER ROLE neoji_owner SET lock_timeout = '5s';

CREATE DATABASE neoji OWNER neoji_owner;
CREATE DATABASE neoji_test OWNER neoji_owner;
REVOKE CONNECT ON DATABASE neoji, neoji_test FROM PUBLIC;
GRANT CONNECT ON DATABASE neoji, neoji_test TO neoji_app;

\connect neoji
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
ALTER SCHEMA public OWNER TO neoji_owner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

\connect neoji_test
ALTER SCHEMA public OWNER TO neoji_owner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
