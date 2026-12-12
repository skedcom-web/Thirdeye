#!/bin/sh
# Runs once, when the PostgreSQL data volume is first initialised (official
# image's /docker-entrypoint-initdb.d). Creates Third Eye's roles and
# databases with separated privileges. Passwords come from the container
# environment (secrets env file); nothing is printed.
#
#   thirdeye_owner  owns both databases and their schema; runs migrations (DDL)
#   thirdeye_app    the web app: DML only on database `thirdeye`
#   thirdeye_agent  the extraction agent: DML only on its own database `thirdeye_agent`
set -eu
: "${THIRDEYE_OWNER_PASSWORD:?}" "${THIRDEYE_APP_PASSWORD:?}" "${THIRDEYE_AGENT_PASSWORD:?}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v owner_pw="$THIRDEYE_OWNER_PASSWORD" -v app_pw="$THIRDEYE_APP_PASSWORD" -v agent_pw="$THIRDEYE_AGENT_PASSWORD" <<'SQL'
CREATE ROLE thirdeye_owner LOGIN PASSWORD :'owner_pw';
CREATE ROLE thirdeye_app   LOGIN PASSWORD :'app_pw';
CREATE ROLE thirdeye_agent LOGIN PASSWORD :'agent_pw';
CREATE DATABASE thirdeye       OWNER thirdeye_owner ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0;
CREATE DATABASE thirdeye_agent OWNER thirdeye_owner ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0;
REVOKE ALL ON DATABASE thirdeye       FROM PUBLIC;
REVOKE ALL ON DATABASE thirdeye_agent FROM PUBLIC;
GRANT CONNECT ON DATABASE thirdeye       TO thirdeye_app;
GRANT CONNECT ON DATABASE thirdeye_agent TO thirdeye_agent;
SQL

for pair in "thirdeye thirdeye_app" "thirdeye_agent thirdeye_agent"; do
  set -- $pair
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$1" <<SQL
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO $2;
ALTER DEFAULT PRIVILEGES FOR ROLE thirdeye_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO $2;
ALTER DEFAULT PRIVILEGES FOR ROLE thirdeye_owner IN SCHEMA public
    GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO $2;
SQL
done
