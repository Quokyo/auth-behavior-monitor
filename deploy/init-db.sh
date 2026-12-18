#!/bin/sh
set -eu
# First initialization runs against the temporary PostgreSQL socket only.
export PGPASSWORD="$POSTGRES_PASSWORD"
export APP_PASSWORD="$(cat /run/secrets/password)"
psql --no-psqlrc --no-password --set=ON_ERROR_STOP=1 --username postgres --dbname postgres <<'SQL'
\getenv app_password APP_PASSWORD
\getenv node_role ABM_ROLE
CREATE ROLE abm_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'app_password';
CREATE DATABASE abm OWNER abm_app;
REVOKE ALL ON DATABASE postgres FROM PUBLIC;
REVOKE ALL ON DATABASE template1 FROM PUBLIC;
\connect abm
REVOKE ALL ON DATABASE abm FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SET ROLE abm_app;
CREATE TABLE abm_node_marker (role text PRIMARY KEY);
INSERT INTO abm_node_marker VALUES (:'node_role');
SQL
unset PGPASSWORD APP_PASSWORD
