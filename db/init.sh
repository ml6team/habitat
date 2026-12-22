#!/bin/sh
# db-init: the one-shot service that owns every schema (design note 150 §2).
#
# It runs before the other services, as the database's administrator, and is the only holder
# of the administrator's password. For every environment of the workspace (design note 159
# §2a) it creates, if absent, a record database, a sealed database and six roles, sets each
# role's password from its secret file, keeps every database closed to every role but its own
# environment's, applies the versioned SQL files in order, each once and in one transaction,
# recording it in `<schema>.schema_versions`, and writes `harness.scope` once. A service that
# finds a version it does not expect refuses to start; no service can change a schema.
#
#   db/record/NNN_*.sql   an environment's record: database `habitat_<environment>`, schemas
#                         `record`, `harness`, `analysis` and `analysis_held_out`
#   db/sealed/NNN_*.sql   its sealed zone: database `habitat_<environment>_sealed`
#
# The schema files grant to six roles that cannot log in (`habitat_control`, `habitat_reader`,
# `habitat_measurer`, `habitat_tracker`, `habitat_grader`, and `habitat_intake`, the
# `adapters` server's of design note 163). An environment's own roles
# (`habitat_<environment>_control` and so on) are members of them, and only they may connect
# to its databases, so a role of one environment reaches no other's (B159.20).
#
# Settings: HABITAT_ENVIRONMENTS (required: the environments' ids, separated by spaces),
# HABITAT_WORKSPACE_NAME (required: the workspace's name), and optionally PGHOST (postgres),
# PGPORT (5432), PGUSER (habitat), HABITAT_DB_DIR (/db), HABITAT_DB_SECRETS (/run/secrets),
# HABITAT_DB_WAIT (60 seconds).
set -eu

export PGHOST="${PGHOST:-postgres}"
export PGPORT="${PGPORT:-5432}"
export PGUSER="${PGUSER:-habitat}"
DB_DIR="${HABITAT_DB_DIR:-/db}"
SECRETS="${HABITAT_DB_SECRETS:-/run/secrets}"
WAIT="${HABITAT_DB_WAIT:-60}"

GATEWAY_DB=habitat_gateway

secret() {
  # A secret file's first line, without its newline.
  [ -r "$SECRETS/$1" ] || { echo "db-init: no secret file $SECRETS/$1" >&2; exit 2; }
  head -n 1 "$SECRETS/$1" | tr -d '\r\n'
}

PGPASSWORD="$(secret postgres-password)"
export PGPASSWORD

sql() {
  # psql on one database, stopping at the first error; statements come on standard input.
  database="$1"
  shift
  psql --no-psqlrc --quiet --set ON_ERROR_STOP=1 --dbname "$database" "$@"
}

waited=0
until pg_isready --quiet --dbname postgres; do
  waited=$((waited + 1))
  if [ "$waited" -ge "$WAIT" ]; then
    echo "db-init: the database at $PGHOST:$PGPORT did not answer in $WAIT seconds" >&2
    exit 1
  fi
  sleep 1
done

role() {
  # Create the role if absent and set its password from its secret file.
  sql postgres --set role="$1" --set password="$(secret "$2")" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN', :'role')
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'role') \gexec
ALTER ROLE :"role" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'password';
SQL
}

database() {
  # Create the database if absent; only its own role may connect to it.
  sql postgres --set database="$1" --set role="$2" <<'SQL'
SELECT format('CREATE DATABASE %I', :'database')
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'database') \gexec
REVOKE ALL ON DATABASE :"database" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"database" TO :"role";
SQL
  # No role but the administrator makes anything in `public` (the default since Postgres 15).
  sql "$1" <<'SQL'
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SQL
}

apply() {
  # Apply the directory's files to the database, in order, each once.
  directory="$1"
  database="$2"
  schema="$3"
  ls "$DB_DIR/$directory"/[0-9][0-9][0-9]_*.sql >/dev/null 2>&1 || return 0
  sql "$database" --set schema="$schema" <<'SQL'
CREATE SCHEMA IF NOT EXISTS :"schema";
CREATE TABLE IF NOT EXISTS :"schema".schema_versions (
  version    integer PRIMARY KEY CHECK (version > 0),
  name       text NOT NULL,
  applied_at timestamptz NOT NULL DEFAULT now()
);
SQL
  expected=1
  for file in "$DB_DIR/$directory"/[0-9][0-9][0-9]_*.sql; do
    name="$(basename "$file")"
    number="$(printf '%s' "$name" | cut -c1-3 | sed 's/^0*//')"
    if [ "$number" != "$expected" ]; then
      echo "db-init: $directory/$name is out of order: version $expected was expected" >&2
      exit 1
    fi
    expected=$((expected + 1))
    applied="$(sql "$database" --tuples-only --no-align \
      --command "SELECT name FROM \"$schema\".schema_versions WHERE version = $number")"
    if [ -n "$applied" ]; then
      if [ "$applied" != "$name" ]; then
        echo "db-init: $database has version $number as $applied, the files say $name" >&2
        exit 1
      fi
      continue
    fi
    # The schema files name the roles they grant to as psql variables (`:"reader"`).
    sql "$database" --single-transaction \
      --set control=habitat_control --set reader=habitat_reader --set measurer=habitat_measurer \
      --set tracker=habitat_tracker --set grader=habitat_grader --set intake=habitat_intake \
      --file "$file" \
      --command "INSERT INTO \"$schema\".schema_versions (version, name) VALUES ($number, '$name')"
    echo "db-init: $database: applied $directory/$name"
  done
  newest="$(sql "$database" --tuples-only --no-align \
    --command "SELECT coalesce(max(version), 0) FROM \"$schema\".schema_versions")"
  if [ "$newest" -ge "$expected" ]; then
    echo "db-init: $database is at version $newest, newer than these files ($((expected - 1)))" >&2
    exit 1
  fi
  echo "db-init: $database: schema $schema at version $newest"
}

GROUPS="control reader measurer tracker grader intake"

fail() {
  echo "db-init: $1" >&2
  exit 1
}

database_of() {
  # B159.21: an environment's database name, or a stop when its id makes no valid one.
  case "$1" in
    ""|[!a-z]*|*[!a-z0-9-]*) fail "the environment id '$1' makes no valid database name: lower-case letters, digits and '-', starting with a letter" ;;
  esac
  [ "${#1}" -le 40 ] || fail "the environment id '$1' is too long for a database name (40 characters at most)"
  printf 'habitat_%s' "$(printf '%s' "$1" | tr '-' '_')"
}

secret_file() {
  # A role's secret file: the environment's own (`<environment>-<kind>-db-password`) when it
  # is there, else the stack's (`<kind>-db-password`).
  if [ -r "$SECRETS/$1-$2-db-password" ]; then
    printf '%s' "$1-$2-db-password"
  else
    printf '%s' "$2-db-password"
  fi
}

group() {
  # A role the schema files grant to. It cannot log in: a role that could before (the one
  # database of note 150) keeps its grants and loses its login.
  sql postgres --set role="$1" <<'SQL'
SELECT format('CREATE ROLE %I NOLOGIN', :'role')
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'role') \gexec
ALTER ROLE :"role" WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
SQL
}

member() {
  sql postgres --set role="$1" --set group="$2" <<'SQL'
GRANT :"group" TO :"role";
SQL
}

closed() {
  # Create the database if absent, closed to everybody; `may` lists who may connect.
  sql postgres --set database="$1" <<'SQL'
SELECT format('CREATE DATABASE %I', :'database')
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'database') \gexec
REVOKE ALL ON DATABASE :"database" FROM PUBLIC;
SQL
  for name in $GROUPS; do
    sql postgres --set database="$1" --set role="habitat_$name" <<'SQL'
REVOKE ALL ON DATABASE :"database" FROM :"role";
SQL
  done
  sql "$1" <<'SQL'
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SQL
}

may() {
  sql postgres --set database="$1" --set role="$2" <<'SQL'
GRANT CONNECT ON DATABASE :"database" TO :"role";
SQL
}

exists() {
  [ -n "$(sql postgres --tuples-only --no-align --set database="$1" <<'SQL'
SELECT 1 FROM pg_database WHERE datname = :'database';
SQL
  )" ]
}

scoped() {
  # Whether the database has its `harness.scope` row.
  [ -n "$(sql "$1" --tuples-only --no-align \
    --command "SELECT 1 WHERE to_regclass('harness.scope') IS NOT NULL")" ] || return 1
  [ -n "$(sql "$1" --tuples-only --no-align --command "SELECT 1 FROM harness.scope")" ]
}

renamed() {
  # B159.28: the one database of note 150 becomes the first environment's, as it stands.
  sql postgres --set old="$1" --set new="$2" <<'SQL'
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :'old' \g /dev/null
ALTER DATABASE :"old" RENAME TO :"new";
SQL
  echo "db-init: the database $1 is now $2"
}

scope() {
  # B159.21 and B159.28: the database's one scope row, written once and never changed.
  found="$(sql "$1" --tuples-only --no-align --field-separator ' ' \
    --command "SELECT workspace, environment FROM harness.scope")"
  if [ -z "$found" ]; then
    sql "$1" --set workspace="$WORKSPACE" --set environment="$2" <<'SQL'
INSERT INTO harness.scope (workspace, environment) VALUES (:'workspace', :'environment');
SQL
    echo "db-init: $1: scope $WORKSPACE, $2"
  elif [ "$found" != "$WORKSPACE $2" ]; then
    fail "$1 holds the scope '$found', not '$WORKSPACE $2'"
  fi
}

ENVIRONMENTS="${HABITAT_ENVIRONMENTS:-}"
WORKSPACE="${HABITAT_WORKSPACE_NAME:-}"
[ -n "$ENVIRONMENTS" ] || fail "HABITAT_ENVIRONMENTS names no environment"
[ -n "$WORKSPACE" ] || fail "HABITAT_WORKSPACE_NAME names no workspace"
for environment in $ENVIRONMENTS; do
  database_of "$environment" >/dev/null
done

for name in $GROUPS; do
  group "habitat_$name"
done
role habitat_gateway gateway-db-password
database "$GATEWAY_DB" habitat_gateway

first=1
for environment in $ENVIRONMENTS; do
  record="$(database_of "$environment")"
  sealed="${record}_sealed"
  if [ "$first" = 1 ] && ! exists "$record" && exists habitat && ! scoped habitat; then
    renamed habitat "$record"
    if exists habitat_sealed && ! exists "$sealed"; then
      renamed habitat_sealed "$sealed"
    fi
  fi
  first=0
  for name in $GROUPS; do
    role "${record}_$name" "$(secret_file "$environment" "$name")"
    member "${record}_$name" "habitat_$name"
  done
  closed "$record"
  closed "$sealed"
  for name in control reader measurer tracker intake; do
    may "$record" "${record}_$name"
  done
  may "$sealed" "${record}_grader"
  apply record "$record" record
  apply sealed "$sealed" sealed
  scope "$record" "$environment"
done
